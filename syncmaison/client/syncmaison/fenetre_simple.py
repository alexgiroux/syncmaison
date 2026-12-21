"""Fenêtre de SyncMaison pour Windows et macOS (Tkinter, inclus avec Python).

Sous Linux, c'est la fenêtre GTK/GNOME (fenetre.py). Ici : relier l'ordinateur au serveur,
voir l'état, synchroniser maintenant, choisir les dossiers, la langue et le démarrage automatique.
La synchro elle-même tourne dans un processus à part (« syncmaison service »), même fenêtre fermée.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import __version__, langue
from .config import (DOSSIER_DONNEES, DOSSIERS_XDG, FICHIER_CONFIG, Config, enregistrer_ca, langue_enregistree,
                     nom_ordinateur, resoudre_dossiers, sauver)
from .langue import T
from .plateforme import SYSTEME

FICHIER_STATUT = DOSSIER_DONNEES / "statut.json"
NOMS_DOSSIERS = {"bureau": "Bureau", "documents": "Documents", "musique": "Musique", "images": "Images",
                 "videos": "Vidéos", "telechargements": "Téléchargements"}
ID_MAC = "io.github.syncmaison.client"


# --- le service de synchro (processus à part) --------------------------------------------------
def commande(*args: str) -> list[str]:
    if getattr(sys, "frozen", False):  # appli construite : SyncMaison.exe / SyncMaison.app
        return [sys.executable, *args]
    py = sys.executable
    if SYSTEME == "windows" and Path(py).with_name("pythonw.exe").exists():
        py = str(Path(py).with_name("pythonw.exe"))  # sans fenêtre noire
    dossier = str(Path(__file__).resolve().parent.parent)  # pour trouver le paquet « syncmaison »
    return [py, "-c", f"import sys; sys.path.insert(0, r'{dossier}'); from syncmaison.principal import main; main()",
            *args]


def service_actif() -> bool:
    try:
        pid = int(json.loads(FICHIER_STATUT.read_text()).get("pid", 0))
    except (OSError, ValueError):
        return False
    if pid <= 0:
        return False
    if SYSTEME == "windows":
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def demarrer_service():
    if service_actif():
        return
    options = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if SYSTEME == "windows":
        options["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000  # détaché, sans fenêtre
    else:
        options["start_new_session"] = True
    subprocess.Popen(commande("service"), **options)


def arreter_service():
    try:
        pid = int(json.loads(FICHIER_STATUT.read_text()).get("pid", 0))
    except (OSError, ValueError):
        return
    if pid > 0 and service_actif():
        if SYSTEME == "windows":
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True,
                           creationflags=0x08000000)
        else:
            import signal
            os.kill(pid, signal.SIGTERM)


def _fichier_demarrage() -> Path:
    if SYSTEME == "windows":
        return (Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "Microsoft" / "Windows" /
                "Start Menu" / "Programs" / "Startup" / "SyncMaison.vbs")
    return Path.home() / "Library" / "LaunchAgents" / f"{ID_MAC}.plist"


def demarrage_auto_actif() -> bool:
    return _fichier_demarrage().exists()


def regler_demarrage_auto(actif: bool):
    """La synchro démarre à l'ouverture de session (sans fenêtre)."""
    f = _fichier_demarrage()
    cmd = commande("service")
    if SYSTEME == "windows":
        if not actif:
            f.unlink(missing_ok=True)
            return
        ligne = " ".join('""' + c.replace('"', "") + '""' for c in cmd)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f'CreateObject("WScript.Shell").Run "{ligne}", 0, False\r\n', encoding="utf-16")
        return
    import plistlib
    cible = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", cible, str(f)], capture_output=True)
    if not actif:
        f.unlink(missing_ok=True)
        return
    f.parent.mkdir(parents=True, exist_ok=True)
    journal = str(Path.home() / "Library" / "Logs" / "SyncMaison.log")
    f.write_bytes(plistlib.dumps({"Label": ID_MAC, "ProgramArguments": cmd, "RunAtLoad": True,
                                  "KeepAlive": {"SuccessfulExit": False}, "ProcessType": "Interactive",
                                  "StandardOutPath": journal, "StandardErrorPath": journal}))


def notifier_windows(titre: str, texte: str):
    """Petite notification Windows 10/11 (PowerShell, textes passés à part : pas d'injection)."""
    script = (
        "[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime]"
        "|Out-Null;$t=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent(1);"
        "$x=$t.GetElementsByTagName('text');$x.Item(0).AppendChild($t.CreateTextNode($env:SM_TITRE))|Out-Null;"
        "$x.Item(1).AppendChild($t.CreateTextNode($env:SM_TEXTE))|Out-Null;"
        "$id='{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($id)"
        ".Show([Windows.UI.Notifications.ToastNotification]::new($t))")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                   timeout=20, env={**os.environ, "SM_TITRE": titre, "SM_TEXTE": texte},
                   creationflags=0x08000000)


def ouvrir(chemin: Path):
    if SYSTEME == "windows":
        os.startfile(chemin)  # noqa: S606 (dossier choisi par l'utilisateur)
    else:
        subprocess.run(["open", str(chemin)])


# --- la fenêtre ------------------------------------------------------------------------------------
def lancer():
    import tkinter as tk
    from tkinter import ttk

    langue.choisir(langue_enregistree())
    from .autres import nettoyer_ancienne_version
    nettoyer_ancienne_version()
    racine = tk.Tk()
    racine.title("SyncMaison")
    racine.geometry("560x620")
    racine.minsize(480, 520)
    try:
        icone = Path(__file__).with_name("donnees") / "icone.png"
        if icone.exists():
            racine.iconphoto(True, tk.PhotoImage(file=str(icone)))
    except tk.TclError:
        pass
    style = ttk.Style()
    if "aqua" not in style.theme_names() and "vista" not in style.theme_names():
        style.theme_use("clam")
    style.configure("Titre.TLabel", font=("TkDefaultFont", 18, "bold"))
    style.configure("Gris.TLabel", foreground="#666")
    cadre = ttk.Frame(racine, padding=18)
    cadre.pack(fill="both", expand=True)

    def vider():
        for w in cadre.winfo_children():
            w.destroy()

    # -- relier -------------------------------------------------------------------------------
    def ecran_relier():
        vider()
        ttk.Label(cadre, text="🏠 SyncMaison", style="Titre.TLabel").pack(anchor="w")
        ttk.Label(cadre, text=T("Relie cet ordinateur à ton serveur SyncMaison."), wraplength=500).pack(
            anchor="w", pady=(4, 14))
        ttk.Label(cadre, text=T("Code ou lien de jumelage (Console Pi ou page « Serveur ») :")).pack(anchor="w")
        e_code = ttk.Entry(cadre)
        e_code.pack(fill="x", pady=(2, 10))
        ttk.Label(cadre, text=T("Adresse du serveur (ex. https://192.168.1.10:8770) :")).pack(anchor="w")
        e_serveur = ttk.Entry(cadre)
        e_serveur.pack(fill="x", pady=(2, 10))
        ttk.Label(cadre, text=T("Phrase secrète (la même sur tous tes appareils, pour le presse-papier) :")).pack(
            anchor="w")
        e_phrase = ttk.Entry(cadre, show="•")
        e_phrase.pack(fill="x", pady=(2, 14))
        etat = ttk.Label(cadre, text="", foreground="#c01c28", wraplength=500)
        bouton = ttk.Button(cadre, text=T("Relier"))
        bouton.pack(anchor="w")
        etat.pack(anchor="w", pady=8)
        ttk.Label(cadre, text=T("🔒 Tes fichiers restent chez toi : aucun nuage, aucun abonnement."),
                  style="Gris.TLabel", wraplength=500).pack(anchor="w", side="bottom")
        lien_info: dict = {"empreinte": "", "locale": ""}

        def code_change(*_):
            from .api import analyser_lien
            lien = analyser_lien(e_code.get())
            if lien["serveur"] and lien["code"]:
                e_serveur.delete(0, "end")
                e_serveur.insert(0, lien["serveur"])
                lien_info.update(empreinte=lien["empreinte"], locale=lien["locale"])
                e_code.delete(0, "end")
                e_code.insert(0, lien["code"])
        e_code.bind("<KeyRelease>", code_change)
        e_code.bind("<<Paste>>", lambda *_: racine.after(50, code_change))

        def relier():
            from .api import Api, est_code
            code_change()  # lien collé sans clavier (menu « Coller ») : on le lit maintenant
            code, serveur = e_code.get().strip(), e_serveur.get().strip().rstrip("/")
            if not est_code(code) or not serveur.startswith(("https://", "http://")):
                etat.config(text=T("Il manque le code ou l'adresse (https://…)"))
                return
            bouton.state(["disabled"])
            etat.config(text=T("Connexion…"), foreground="#666")

            def essai():
                config = Config(serveur=serveur, jeton="", nom_appareil=nom_ordinateur(),
                                adresse_locale=lien_info["locale"], phrase_wifi=e_phrase.get())
                try:
                    api = Api(serveur, "", 15, config.adresse_locale, empreinte_attendue=lien_info["empreinte"])
                    d = api.appairer(code)
                    config.jeton, config.nom_appareil = d["jeton"], d.get("appareil") or config.nom_appareil
                    enregistrer_ca(config, api.ca_pem)
                    config.reglages_dossiers = {i: "auto" for i in DOSSIERS_XDG}
                    config.dossiers = resoudre_dossiers(config.reglages_dossiers)
                    sauver(config)
                    regler_demarrage_auto(True)
                    demarrer_service()
                    racine.after(0, ecran_etat)
                except Exception as e:
                    message = str(e)
                    racine.after(0, lambda: (bouton.state(["!disabled"]),
                                             etat.config(text=message, foreground="#c01c28")))
            threading.Thread(target=essai, daemon=True).start()
        bouton.config(command=relier)

    # -- état -----------------------------------------------------------------------------------
    def ecran_etat():
        vider()
        config = Config.charger()
        demarrer_service()
        haut = ttk.Frame(cadre)
        haut.pack(fill="x")
        ttk.Label(haut, text="🏠 SyncMaison", style="Titre.TLabel").pack(side="left")
        ttk.Label(haut, text=f"v{__version__}", style="Gris.TLabel").pack(side="right")
        l_etat = ttk.Label(cadre, text="…", font=("TkDefaultFont", 12, "bold"))
        l_etat.pack(anchor="w", pady=(10, 0))
        l_detail = ttk.Label(cadre, text="", style="Gris.TLabel", wraplength=500)
        l_detail.pack(anchor="w")
        boutons = ttk.Frame(cadre)
        boutons.pack(fill="x", pady=10)

        def maintenant():
            (DOSSIER_DONNEES / "maintenant").parent.mkdir(parents=True, exist_ok=True)
            (DOSSIER_DONNEES / "maintenant").touch()
            demarrer_service()
            l_etat.config(text=T("Synchronisation…"))
        ttk.Button(boutons, text=T("Synchroniser maintenant"), command=maintenant).pack(side="left")
        ttk.Button(boutons, text=T("Partage et coffres…"),
                   command=lambda: fenetre_espaces(racine, lambda: (arreter_service(), racine.after(800, demarrer_service)))
                   ).pack(side="left", padx=8)
        ttk.Button(boutons, text=T("Apps, Wi-Fi et plus…"),
                   command=lambda: fenetre_plus(racine, lambda: (arreter_service(), racine.after(800, demarrer_service)))
                   ).pack(side="left")

        # Dossiers
        ttk.Label(cadre, text=T("Dossiers synchronisés"), font=("TkDefaultFont", 11, "bold")).pack(
            anchor="w", pady=(8, 2))
        cases = {}
        for ident in DOSSIERS_XDG:
            ligne = ttk.Frame(cadre)
            ligne.pack(fill="x")
            v = tk.BooleanVar(value=config.reglages_dossiers.get(ident, "auto") not in ("non", "false", "False"))
            cases[ident] = v
            ttk.Checkbutton(ligne, text=T(NOMS_DOSSIERS[ident]), variable=v,
                            command=lambda: sauver_reglages()).pack(side="left")
            chemin = config.dossiers.get(ident) or resoudre_dossiers({ident: "auto"}).get(ident)
            if chemin:
                ttk.Button(ligne, text="↗", width=3, command=lambda c=chemin: ouvrir(c)).pack(side="right")
                ttk.Label(ligne, text=str(chemin), style="Gris.TLabel").pack(side="right", padx=6)

        # Options
        ttk.Label(cadre, text=T("Options"), font=("TkDefaultFont", 11, "bold")).pack(anchor="w", pady=(12, 2))
        v_auto = tk.BooleanVar(value=demarrage_auto_actif())
        ttk.Checkbutton(cadre, text=T("Démarrer avec l'ordinateur"), variable=v_auto,
                        command=lambda: regler_demarrage_auto(v_auto.get())).pack(anchor="w")
        v_pp = tk.BooleanVar(value=config.sync_presse_papier and bool(config.phrase_wifi))
        ttk.Checkbutton(cadre, text=T("Presse-papier partagé (chiffré)"), variable=v_pp,
                        command=lambda: sauver_reglages()).pack(anchor="w")
        ligne_langue = ttk.Frame(cadre)
        ligne_langue.pack(anchor="w", pady=4)
        ttk.Label(ligne_langue, text=T("Langue")).pack(side="left")
        noms = {"": T("Celle du système"), **langue.disponibles()}
        v_langue = tk.StringVar(value=noms.get(config.langue, noms[""]))
        choix = ttk.Combobox(ligne_langue, values=list(noms.values()), textvariable=v_langue, state="readonly",
                             width=18)
        choix.pack(side="left", padx=8)

        def changer_langue(*_):
            code = next(k for k, v in noms.items() if v == v_langue.get())
            c = Config.charger()
            c.langue = code
            sauver(c)
            arreter_service()
            langue.choisir(code)
            ecran_etat()
        choix.bind("<<ComboboxSelected>>", changer_langue)

        def sauver_reglages():
            c = Config.charger()
            for i in DOSSIERS_XDG:
                avant = c.reglages_dossiers.get(i, "auto")
                personnalise = avant not in ("auto", "non", "false", "False")
                c.reglages_dossiers[i] = (avant if personnalise else "auto") if cases[i].get() else "non"
            if v_pp.get() and not c.phrase_wifi:
                v_pp.set(False)
                l_detail.config(text=T("Le presse-papier demande la phrase secrète : relie de nouveau l'ordinateur."))
            c.sync_presse_papier = v_pp.get()
            sauver(c)
            arreter_service()  # relit la configuration
            racine.after(800, demarrer_service)

        # Journal
        ttk.Label(cadre, text=T("Activité"), font=("TkDefaultFont", 11, "bold")).pack(anchor="w", pady=(12, 2))
        journal = tk.Text(cadre, height=7, wrap="word", relief="flat", background=racine.cget("background"))
        journal.pack(fill="both", expand=True)

        bas = ttk.Frame(cadre)
        bas.pack(fill="x", pady=(8, 0))

        def oublier():
            if not getattr(oublier, "ok", False):
                oublier.ok = True
                b_oublier.config(text=T("Confirmer : oublier ce serveur ?"))
                racine.after(4000, lambda: (setattr(oublier, "ok", False), b_oublier.config(
                    text=T("Oublier ce serveur"))))
                return
            arreter_service()
            regler_demarrage_auto(False)
            FICHIER_CONFIG.unlink(missing_ok=True)
            ecran_relier()
        b_oublier = ttk.Button(bas, text=T("Oublier ce serveur"), command=oublier)
        b_oublier.pack(side="right")
        ttk.Label(bas, text=f"{config.nom_appareil} → {config.serveur}", style="Gris.TLabel").pack(side="left")

        def rafraichir():
            if not l_etat.winfo_exists():
                return
            try:
                s = json.loads(FICHIER_STATUT.read_text())
            except (OSError, ValueError):
                s = {}
            e = s.get("etat", "")
            if not service_actif():
                l_etat.config(text=T("Arrêté"))
            elif e == "a_jour":
                l_etat.config(text=T("✔ À jour"))
                quand = time.strftime("%H:%M", time.localtime(s.get("derniere", time.time())))
                mode = {"maison": T("à la maison"), "distance": T("à distance"), "direct": T("direct")}.get(
                    s.get("connexion", ""), "")
                l_detail.config(text=T(f"Dernière synchro : {quand} ({mode})"))
            elif e == "hors_ligne":
                l_etat.config(text=T("Serveur injoignable"))
                l_detail.config(text=s.get("erreur", ""))
            elif e == "synchronisation":
                l_etat.config(text=T("Synchronisation…"))
            journal.config(state="normal")
            journal.delete("1.0", "end")
            journal.insert("1.0", "\n".join(reversed(s.get("journal", []))))
            journal.config(state="disabled")
            racine.after(2000, rafraichir)
        rafraichir()

    if FICHIER_CONFIG.exists():
        try:
            ecran_etat()
        except (SystemExit, KeyError, ValueError):
            ecran_relier()
    else:
        ecran_relier()
    racine.mainloop()


def fenetre_espaces(racine, apres_changement):
    """Fenêtre « Partage et coffres » (Windows, macOS) : dossiers partagés, fichiers à la demande,
    coffres chiffrés et liens de partage."""
    import threading
    import tkinter as tk
    from tkinter import filedialog, messagebox, simpledialog, ttk

    from . import coffre, espaces
    from .principal import creer_api

    f = tk.Toplevel(racine)
    f.title(T("Partage et coffres"))
    f.geometry("600x800")
    cadre = ttk.Frame(f, padding=16)
    cadre.pack(fill="both", expand=True)
    config = Config.charger()

    def api():
        a = creer_api(config, 30)
        a.choisir()
        return a

    def en_fond(travail, fini):
        resultat = {}

        def tache():
            try:
                resultat["r"] = travail()
            except BaseException as e:  # noqa: BLE001
                resultat["e"] = str(e) or e.__class__.__name__
        t = threading.Thread(target=tache, daemon=True)
        t.start()

        def attendre():
            if t.is_alive():
                f.after(150, attendre)
            elif f.winfo_exists():
                fini(resultat.get("r"), resultat.get("e"))
        f.after(150, attendre)

    def titre(texte):
        ttk.Label(cadre, text=T(texte), font=("TkDefaultFont", 11, "bold")).pack(anchor="w", pady=(10, 2))

    def enregistrer():
        sauver(config)
        apres_changement()

    # Dossiers partagés
    titre("Dossiers partagés")
    v_partages = tk.BooleanVar(value=config.sync_partages)

    def changer_partages():
        config.sync_partages = v_partages.get()
        enregistrer()
    ttk.Checkbutton(cadre, text=T("Synchroniser les dossiers partagés") + f"  ({config.dossier_partages})",
                    variable=v_partages, command=changer_partages).pack(anchor="w")
    liste_partages = espaces.partages(None, rafraichir=False)
    for p in liste_partages:
        ligne = ttk.Frame(cadre)
        ligne.pack(fill="x")
        ttk.Label(ligne, text="👪 " + p["nom"] + "  (" + ", ".join(p.get("membres", [])) + ")").pack(side="left")
        ttk.Button(ligne, text="↗", width=3,
                   command=lambda n=p["nom"]: ouvrir(config.dossier_partages / espaces.nom_sur(n))).pack(side="right")

    # Fichiers à la demande
    titre("Fichiers à la demande")
    ttk.Label(cadre, style="Gris.TLabel", wraplength=510, text=T(
        "Les fichiers restent sur le serveur : un petit fichier « .enligne » les remplace. "
        "Double-clic dessus pour le télécharger et l'ouvrir.")).pack(anchor="w")
    demande = {}
    choix = [(i, T(NOMS_DOSSIERS[i])) for i in DOSSIERS_XDG if i in config.dossiers]
    choix += [(p["id"], p["nom"]) for p in liste_partages] if config.sync_partages else []
    lignes = ttk.Frame(cadre)
    lignes.pack(fill="x")
    for n, (ident, nom) in enumerate(choix):
        v = tk.BooleanVar(value=ident in config.a_la_demande)
        demande[ident] = v

        def changer(i=ident):
            config.a_la_demande = sorted(k for k, var in demande.items() if var.get())
            enregistrer()
        ttk.Checkbutton(lignes, text=nom, variable=v, command=changer).grid(row=n // 3, column=n % 3, sticky="w", padx=(0, 14))

    def liberer():
        chemin = filedialog.askdirectory(parent=f, title=T("Dossier à libérer")) or ""
        if chemin:
            en_fond(lambda: espaces.liberer(config, api(), Path(chemin)),
                    lambda n, e: messagebox.showinfo("SyncMaison", e or T(f"{n} fichier(s) libéré(s)."), parent=f))
    ttk.Button(cadre, text=T("Libérer de l'espace…"), command=liberer).pack(anchor="w", pady=4)

    # Chiffrement complet
    titre("Chiffrement complet")
    ttk.Label(cadre, style="Gris.TLabel", wraplength=510, text=T(
        "Tes fichiers sont chiffrés sur tes appareils avant d'être envoyés. Le serveur et le disque de stockage "
        "ne voient que du charabia. Seuls tes appareils approuvés peuvent les lire.")).pack(anchor="w")
    boite_chiffre = ttk.Frame(cadre)
    boite_chiffre.pack(fill="x")

    def rapport(r):
        return "\n".join(f"{d} : {x['copies']} " + T("copié(s)") +
                         (f", {x['restants']} " + T("à reprendre") if x["restants"] else "") +
                         (f" ({x['erreur']})" if x.get("erreur") else "") for d, x in r.items())

    def charger_chiffrement():
        def fini(e, erreur):
            for w in boite_chiffre.winfo_children():
                w.destroy()

            def ligne(texte, *boutons):
                lg = ttk.Frame(boite_chiffre)
                lg.pack(fill="x", pady=1)
                ttk.Label(lg, text=texte, wraplength=330).pack(side="left")
                for t, cmd in reversed(boutons):
                    ttk.Button(lg, text=t, command=cmd).pack(side="right")
            if erreur:
                return ligne(erreur)
            if e["ancien"]:
                return ligne(T("Le serveur doit être mis à jour (version 1.19 ou plus)"))
            if not e["actif"]:
                ligne("🔓 " + T("Désactivé"), (T("Activer…"), activer_chiffre))
            elif e["refuse"]:
                ligne("⛔ " + T("Accès refusé à cet ordinateur"), (T("Clé de secours…"), secours_chiffre))
            elif not e["a_cle"]:
                ligne("⏳ " + T(f"En attente d'approbation. Code à vérifier : {e['code']}"),
                      (T("Clé de secours…"), secours_chiffre))
            else:
                ligne("🔐 " + T("Activé : cet ordinateur a la clé"), (T("Effacer l'ancien…"), effacer_clair),
                      (T("Désactiver…"), desactiver_chiffre))
                ligne(T("Clé de secours perdue ou jamais notée ?"), (T("Nouvelle clé de secours…"), nouvelle_secours))
            for dm in e["demandes"]:
                ligne(T(f"« {dm['appareil']} » demande l'accès. Code : {dm['code']}"),
                      (T("Refuser"), lambda d=dm: repondre(d, False)), (T("Approuver"), lambda d=dm: repondre(d, True)))
        en_fond(lambda: espaces.resume_chiffrement(config, api()), fini)

    def repondre(dm, accepter):
        if accepter and not messagebox.askyesno("SyncMaison", T(
                f"Le code affiché sur « {dm['appareil']} » est-il bien {dm['code']} ?"), parent=f):
            return
        en_fond(lambda: espaces.repondre_demande(config, api(), dm, accepter),
                lambda _r, e: messagebox.showerror("SyncMaison", e, parent=f) if e else charger_chiffrement())

    def activer_chiffre():
        if not messagebox.askyesno("SyncMaison", T(
                "Chiffrer tous tes fichiers ? Ils sont recopiés chiffrés sur le serveur (ça peut être long). "
                "Les copies non chiffrées restent jusqu'à « Effacer l'ancien ». Tu recevras une clé de secours "
                "à noter sur papier.\n\nL'édition dans le navigateur et l'app iPhone ne pourront plus ouvrir ces "
                "fichiers. Le tri des photos se fait sur le téléphone."), parent=f):
            return

        def fini(r, e):
            if e:
                return messagebox.showerror("SyncMaison", e, parent=f)
            apres_changement()
            charger_chiffrement()
            secours, rap, probleme = r
            detail = rapport(rap) + ("\n" + T("Erreur : {}").replace("{}", probleme) if probleme else "")
            if secours:
                from .profil import afficher_secours
                montrer_cle(afficher_secours(secours), detail)
            else:
                messagebox.showinfo("SyncMaison", detail, parent=f)
        en_fond(lambda: espaces.activer_chiffrement(config, api()), fini)

    def nouvelle_secours():
        def fini(sec, e):
            if e:
                return messagebox.showerror("SyncMaison", e, parent=f)
            from .profil import afficher_secours
            montrer_cle(afficher_secours(sec), T("L'ancienne clé de secours ne marche plus."))
        en_fond(lambda: espaces.nouvelle_secours(api()), fini)

    def montrer_cle(texte, detail):
        d = tk.Toplevel(f)
        d.title(T("Clé de secours"))
        ttk.Label(d, wraplength=480, padding=12, text=T(
            "Si tous tes appareils sont perdus, c'est le SEUL moyen de relire tes fichiers. "
            "Écris-la sur papier et range-la en lieu sûr. Elle ne sera plus jamais affichée.") +
            "\n\n" + detail).pack()
        t = tk.Text(d, width=40, height=4, font=("Courier", 14), wrap="word")
        t.insert("1.0", texte)
        t.config(state="disabled")
        t.pack(padx=12)
        ttk.Button(d, text=T("Copier"), command=lambda: (d.clipboard_clear(), d.clipboard_append(texte))).pack(pady=6)
        ttk.Button(d, text=T("Je l'ai noté"), command=d.destroy).pack(pady=(0, 12))
        d.transient(f)
        d.grab_set()

    def desactiver_chiffre():
        if not messagebox.askyesno("SyncMaison", T(
                "Désactiver le chiffrement ? Tes fichiers sont recopiés non chiffrés sur le serveur."), parent=f):
            return
        en_fond(lambda: espaces.desactiver_chiffrement(config, api()),
                lambda r, e: (messagebox.showinfo("SyncMaison", e or rapport(r), parent=f), apres_changement(),
                              charger_chiffrement()))

    def effacer_clair():
        if not messagebox.askyesno("SyncMaison", T(
                "Vérifie d'abord que tes fichiers s'ouvrent bien sur tes appareils. Les copies de l'ancien mode "
                "seront effacées du serveur pour de bon. Rien n'est effacé si un seul fichier n'a pas encore sa "
                "nouvelle copie. Continuer ?"), parent=f):
            return
        en_fond(lambda: espaces.effacer_ancien_mode(config, api()),
                lambda r, e: messagebox.showinfo("SyncMaison", e or "\n".join(
                    f"{k} : {n} " + T("fichier(s) effacés") for k, n in r.items()), parent=f))

    def secours_chiffre():
        texte = simpledialog.askstring(T("Clé de secours"), T("Ta clé de secours :"), show="•", parent=f)
        if not texte:
            return
        en_fond(lambda: espaces.secours_chiffrement(api(), texte),
                lambda _r, e: messagebox.showerror("SyncMaison", e, parent=f) if e else (
                    apres_changement(), charger_chiffrement()))

    charger_chiffrement()

    # Coffres
    titre("Coffres chiffrés")
    ttk.Label(cadre, style="Gris.TLabel", wraplength=510, text=T(
        "Chiffrés sur tes appareils avant l'envoi : ni le serveur ni le NAS ne peuvent les lire. "
        "Sans la phrase NI le code de secours, personne ne peut les ouvrir.")).pack(anchor="w")
    boite_coffres = ttk.Frame(cadre)
    boite_coffres.pack(fill="x")

    def charger_coffres():
        def travail():
            return [(i, coffre.nom_coffre(i, o, coffre.lire_cle(i)) if coffre.lire_cle(i) else None)
                    for i, o in espaces.coffres_du_serveur(api()).items()]

        def fini(liste, erreur):
            for w in boite_coffres.winfo_children():
                w.destroy()
            if erreur:
                ttk.Label(boite_coffres, text=erreur, style="Gris.TLabel").pack(anchor="w")
            for ident, nom in liste or []:
                ligne = ttk.Frame(boite_coffres)
                ligne.pack(fill="x", pady=1)
                ouvert = nom is not None and ident in config.coffres
                ttk.Label(ligne, text=("🔓 " + nom) if ouvert else ("🔒 " + T("Coffre verrouillé"))).pack(side="left")
                if ouvert:
                    ttk.Button(ligne, text="↗", width=3, command=lambda i=ident: ouvrir(config.coffres[i])).pack(side="right")
                    ttk.Button(ligne, text=T("Verrouiller"), command=lambda i=ident: verrouiller(i)).pack(side="right")
                else:
                    ttk.Button(ligne, text=T("Ouvrir…"), command=lambda i=ident: ouvrir_coffre(i)).pack(side="right")
            ttk.Button(boite_coffres, text=T("Créer un coffre…"), command=creer).pack(anchor="w", pady=4)
        en_fond(travail, fini)

    def montrer_code(code):
        d = tk.Toplevel(f)
        d.title(T("Code de secours"))
        ttk.Label(d, wraplength=420, padding=12, text=T(
            "Si tu oublies la phrase, ce code est le SEUL moyen d'ouvrir le coffre. "
            "Écris-le sur papier et range-le en lieu sûr. Il ne sera plus affiché.")).pack()
        e = ttk.Entry(d, width=44, font=("Courier", 14))
        e.insert(0, code)
        e.config(state="readonly")
        e.pack(padx=12)
        ttk.Button(d, text=T("Copier"), command=lambda: (d.clipboard_clear(), d.clipboard_append(code))).pack(pady=6)
        ttk.Button(d, text=T("Je l'ai noté"), command=d.destroy).pack(pady=(0, 12))
        d.transient(f)
        d.grab_set()

    def creer():
        nom = simpledialog.askstring(T("Nouveau coffre"), T("Nom du coffre (ex. Papiers importants) :"), parent=f)
        if not nom:
            return
        p1 = simpledialog.askstring(T("Nouveau coffre"), T("Phrase du coffre (10 caractères ou plus) :"), show="•", parent=f)
        if not p1:
            return
        if simpledialog.askstring(T("Nouveau coffre"), T("Encore une fois :"), show="•", parent=f) != p1:
            return messagebox.showerror("SyncMaison", T("Les deux phrases sont différentes."), parent=f)

        def fini(r, e):
            if e:
                return messagebox.showerror("SyncMaison", e, parent=f)
            enregistrer()
            montrer_code(r[1])
            charger_coffres()
        en_fond(lambda: espaces.creer_coffre(config, api(), nom.strip(), p1), fini)

    def ouvrir_coffre(ident):
        texte = simpledialog.askstring(T("Ouvrir le coffre"), T("Phrase du coffre, ou code de secours :"), show="•", parent=f)
        if not texte:
            return
        secours = bool(re.fullmatch(r"[A-Za-z2-7]{4}(-[A-Za-z2-7]{4}){7}", texte.strip()))

        def fini(nom, e):
            if e:
                return messagebox.showerror("SyncMaison", e, parent=f)
            enregistrer()
            charger_coffres()
        en_fond(lambda: espaces.ouvrir_coffre(config, api(), ident, phrase=None if secours else texte,
                                              secours=texte if secours else None), fini)

    def verrouiller(ident):
        espaces.verrouiller_coffre(config, ident)
        apres_changement()
        charger_coffres()

    # Liens
    titre("Liens de partage")
    boite_liens = ttk.Frame(cadre)
    boite_liens.pack(fill="x")

    def charger_liens():
        def fini(liste, erreur):
            for w in boite_liens.winfo_children():
                w.destroy()
            for lien in liste or []:
                ligne = ttk.Frame(boite_liens)
                ligne.pack(fill="x")
                nom = T("🔐 Fichier d'un coffre") if lien["chiffre"] else (lien["chemin"] or lien["dossier"])
                fin = time.strftime("%Y-%m-%d", time.localtime(lien["expire"]))
                ttk.Label(ligne, text=f"{'🔒 ' if lien['mot_de_passe'] else ''}{nom}  ({fin})").pack(side="left")
                ttk.Button(ligne, text=T("Désactiver"), command=lambda i=lien["id"]: en_fond(
                    lambda: api().retirer_lien(i), lambda *_: charger_liens())).pack(side="right")
            bas = ttk.Frame(boite_liens)
            bas.pack(anchor="w", pady=4)
            ttk.Button(bas, text=T("Créer un lien…"), command=creer_lien).pack(side="left")
            ttk.Button(bas, text=T("Modifier à plusieurs…"), command=editer).pack(side="left", padx=8)
        en_fond(lambda: api().liens(), fini)

    def editer():
        chemin = filedialog.askopenfilename(parent=f, title=T("Fichier texte à modifier à plusieurs"))
        if chemin:
            en_fond(lambda: espaces.editer(config, api(), Path(chemin)),
                    lambda _u, e: messagebox.showerror("SyncMaison", e, parent=f) if e else None)

    def creer_lien():
        chemin = filedialog.askopenfilename(parent=f, title=T("Fichier à partager"))
        if not chemin:
            return
        jours = simpledialog.askinteger(T("Lien de partage"), T("Valable combien de jours ?"), initialvalue=7,
                                        minvalue=1, maxvalue=365, parent=f)
        if not jours:
            return
        mdp = simpledialog.askstring(T("Lien de partage"), T("Mot de passe (laisser vide pour aucun) :"), show="•",
                                     parent=f)

        def fini(lien, e):
            if e:
                return messagebox.showerror("SyncMaison", e, parent=f)
            f.clipboard_clear()
            f.clipboard_append(lien["url"])
            messagebox.showinfo("SyncMaison", T("Lien copié : colle-le dans un courriel ou un message.") + "\n\n" +
                                lien["url"], parent=f)
            charger_liens()
        en_fond(lambda: espaces.creer_lien(config, api(), Path(chemin), jours, mdp or None), fini)

    charger_coffres()
    charger_liens()


def fenetre_plus(racine, apres_changement):
    """Fenêtre « Apps, Wi-Fi et plus » (Windows, macOS) : mises à jour, apps de tes autres appareils, Wi-Fi,
    contacts et agendas, Internet mobile (Windows)."""
    import threading
    import tkinter as tk
    from tkinter import messagebox, ttk

    from . import autres
    from .principal import creer_api

    f = tk.Toplevel(racine)
    f.title(T("Apps, Wi-Fi et plus"))
    f.geometry("600x760")
    cadre = ttk.Frame(f, padding=16)
    cadre.pack(fill="both", expand=True)
    config = Config.charger()

    def en_fond(travail, fini):
        resultat = {}

        def tache():
            try:
                resultat["r"] = travail()
            except BaseException as e:  # noqa: BLE001
                resultat["e"] = str(e) or e.__class__.__name__
        t = threading.Thread(target=tache, daemon=True)
        t.start()

        def attendre():
            if t.is_alive():
                f.after(150, attendre)
            elif f.winfo_exists():
                fini(resultat.get("r"), resultat.get("e"))
        f.after(150, attendre)

    def titre(texte):
        ttk.Label(cadre, text=T(texte), font=("TkDefaultFont", 11, "bold")).pack(anchor="w", pady=(12, 2))

    def gris(texte):
        ttk.Label(cadre, text=texte, style="Gris.TLabel", wraplength=550).pack(anchor="w")

    def option(nom, texte):
        v = tk.BooleanVar(value=getattr(config, nom))

        def changer():
            setattr(config, nom, v.get())
            sauver(config)
            apres_changement()
        ttk.Checkbutton(cadre, text=texte, variable=v, command=changer).pack(anchor="w")

    # -- mises à jour -------------------------------------------------------------------------
    titre("Mises à jour")
    ligne_maj = ttk.Frame(cadre)
    ligne_maj.pack(fill="x")
    l_maj = ttk.Label(ligne_maj, text=T(f"Version {__version__} installée"))
    l_maj.pack(side="left")
    b_maj = ttk.Button(ligne_maj, text=T("Vérifier"))
    b_maj.pack(side="right")
    info_maj: dict = {}

    def verifier():
        b_maj.state(["disabled"])
        l_maj.config(text=T("Recherche…"))

        def fini(info, e):
            b_maj.state(["!disabled"])
            if e:
                return l_maj.config(text=T("Vérification impossible : ") + e)
            if not info:
                return l_maj.config(text=T(f"Version {__version__} : à jour"))
            info_maj.update(info)
            l_maj.config(text=T(f"La version {info['version']} est prête."))
            b_maj.config(text=T("Installer"), command=installer)
        en_fond(autres.verifier_maj, fini)

    def installer():
        b_maj.state(["disabled"])
        l_maj.config(text=T("Téléchargement…"))

        def progres(x):
            f.after(0, lambda: l_maj.config(text=T("Téléchargement…") + f" {int(x * 100)} %"))

        def fini(chemin, e):
            if e:
                b_maj.state(["!disabled"])
                return l_maj.config(text=T("Mise à jour impossible : ") + e)
            arreter_service()
            autres.relancer(chemin)
            racine.after(300, racine.destroy)
        en_fond(lambda: autres.installer_maj(info_maj, progres), fini)
    b_maj.config(command=verifier)
    gris(T("La nouvelle version vient de GitHub (vérifiée avant d'être installée), puis l'app se relance."))

    # -- apps -------------------------------------------------------------------------------------
    titre("Apps de tes autres appareils")
    gris(T("Une app installée sur un autre appareil (PC, téléphone, tablette) est proposée ici si elle existe pour "
           "cet ordinateur. Rien ne s'installe sans toi.") + " " +
         (T("L'installation passe par winget (App Installer).") if SYSTEME == "windows"
          else T("L'installation passe par Homebrew (sinon, la page de l'app s'ouvre).")))
    option("sync_apps", T("Proposer les apps de mes autres appareils"))
    boite_apps = ttk.Frame(cadre)
    boite_apps.pack(fill="x")

    def charger_apps():
        for w in boite_apps.winfo_children():
            w.destroy()
        sa = autres.SyncAppsAutres(None, config.nom_appareil, config.donnees / "apps.json")
        for p in sa.etat["en_attente"]:
            lg = ttk.Frame(boite_apps)
            lg.pack(fill="x", pady=1)
            ttk.Label(lg, text=f"{p['nom']}  ({T('de')} {p['appareil']})").pack(side="left")
            ttk.Button(lg, text=T("Installer"), command=lambda c=p["cle"]: installer_app(c)).pack(side="right")
            ttk.Button(lg, text=T("Non"), command=lambda c=p["cle"]: (sa.refuser(c), charger_apps())).pack(side="right")
        if not sa.etat["en_attente"]:
            ttk.Label(boite_apps, text=T("Aucune app à proposer pour l'instant."), style="Gris.TLabel").pack(anchor="w")

    def installer_app(cle):
        try:
            autres.installer_app(cle)
        except Exception as e:
            messagebox.showerror("SyncMaison", str(e), parent=f)
    charger_apps()

    # -- Wi-Fi ------------------------------------------------------------------------------------
    titre("Réseaux Wi-Fi")
    gris(T("Les réseaux de tes autres appareils sont ajoutés ici (mots de passe chiffrés avec ta phrase secrète).") +
         " " + (T("Les réseaux de ce PC sont aussi envoyés aux autres.") if SYSTEME == "windows"
                else T("Le Mac reçoit seulement : il ne peut pas lire ses mots de passe sans ton mot de passe "
                       "administrateur.")))
    if config.phrase_wifi:
        option("sync_wifi", T("Synchroniser les réseaux Wi-Fi"))
    else:
        gris(T("Il faut la phrase secrète : relie de nouveau l'ordinateur en l'entrant."))

    # -- contacts -------------------------------------------------------------------------------
    titre("Contacts et agendas")
    if SYSTEME == "mac":
        gris(T("Installe le profil SyncMaison : tes contacts et agendas arrivent dans Contacts et Calendrier."))

        def profil():
            en_fond(lambda: autres.installer_profil_mac(creer_api(config, 30)),
                    lambda _r, e: messagebox.showinfo("SyncMaison", e or T(
                        "Ouvre Réglages Système › Général › Gestion des appareils (ou Profils), puis installe "
                        "« SyncMaison »."), parent=f))
        ttk.Button(cadre, text=T("Installer le profil"), command=profil).pack(anchor="w", pady=4)
    else:
        gris(T("Windows n'a pas d'app de contacts compatible : utilise Thunderbird (gratuit). Dans Thunderbird : "
               "Carnet d'adresses › Nouveau carnet CardDAV, puis Agenda › Nouvel agenda › Sur le réseau. "
               "Entre ces informations :"))
        infos = autres.infos_thunderbird(config)
        for cle_info, texte in (("adresse", T("Adresse")), ("utilisateur", T("Nom d'utilisateur")),
                                ("mot_de_passe", T("Mot de passe"))):
            lg = ttk.Frame(cadre)
            lg.pack(fill="x", pady=1)
            valeur = infos[cle_info]
            montre = valeur if cle_info != "mot_de_passe" else "•" * 12
            ttk.Label(lg, text=f"{texte} : {montre}").pack(side="left")
            ttk.Button(lg, text=T("Copier"), command=lambda v=valeur: (f.clipboard_clear(), f.clipboard_append(v))
                       ).pack(side="right")

    # -- Internet mobile ----------------------------------------------------------------------
    titre("Internet mobile")
    if SYSTEME == "windows":
        gris(T("Demande à ton téléphone (par Bluetooth) d'allumer son point d'accès. Il faut le téléphone jumelé à ce "
               "PC et « Partager la connexion de cet appareil » activé dans SyncMaison sur le téléphone."))
        l_net = ttk.Label(cadre, text="", wraplength=550)
        lg = ttk.Frame(cadre)
        lg.pack(anchor="w", pady=4)

        def partage(commande):
            if not config.phrase_wifi:
                return l_net.config(text=T("Il faut la phrase secrète : relie de nouveau l'ordinateur en l'entrant."))
            l_net.config(text=T("Recherche du téléphone…"))
            en_fond(lambda: autres.internet_mobile_windows(config.phrase_wifi, commande),
                    lambda r, e: l_net.config(text=e or r))
        ttk.Button(lg, text=T("Allumer le point d'accès du téléphone"), command=lambda: partage("ALLUMER")).pack(side="left")
        ttk.Button(lg, text=T("Éteindre"), command=lambda: partage("ETEINDRE")).pack(side="left", padx=8)
        l_net.pack(anchor="w")
    else:
        gris(T("Sur le Mac, Python n'a pas accès au Bluetooth classique : utilise le partage de connexion du "
               "téléphone directement (ou la tuile « Internet mobile » sur la tablette)."))
