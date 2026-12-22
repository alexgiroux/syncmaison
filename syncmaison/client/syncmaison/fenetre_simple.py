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
    racine.geometry("600x720")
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
        l_code = ttk.Label(cadre, text=T("Code ou lien de jumelage (Console Pi ou page « Serveur ») :"))
        l_code.pack(anchor="w")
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
        l_trouve = ttk.Label(cadre, text=T("Recherche du serveur à la maison…"), style="Gris.TLabel")
        l_trouve.pack(anchor="w", before=l_code, pady=(0, 8))

        def chercher():
            from .api import decouvrir
            res = decouvrir(3.0)

            def montrer():
                if not l_trouve.winfo_exists():
                    return
                if res:
                    t = res[0]
                    if not e_serveur.get().strip():
                        e_serveur.insert(0, t["serveur"])
                        lien_info.update(empreinte=t["empreinte"], locale=t["locale"])
                    l_trouve.config(text=T("✓ Serveur trouvé : ") + (t["nom"] or t["locale"]) + ". "
                                    + T("Il ne reste qu'à entrer le code de jumelage."), foreground="#1a7f44")
                else:
                    l_trouve.config(text=T("Serveur pas trouvé automatiquement") + " : "
                                    + T("Entre son adresse ci-dessous, ou colle le lien du code QR."))
            racine.after(0, montrer)
        threading.Thread(target=chercher, daemon=True).start()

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

    # -- accueil en grandes tuiles (1.20) --------------------------------------------------------
    VERT, ORANGE, BLEU, FOND_TUILE, LIGNE = "#1a7f44", "#b45309", "#1d5bc7", "#ffffff", "#dde2e8"

    def relancer_service():
        arreter_service()  # relit la configuration
        racine.after(800, demarrer_service)

    def ecran_etat():
        vider()
        config = Config.charger()
        demarrer_service()
        haut = ttk.Frame(cadre)
        haut.pack(fill="x")
        ttk.Label(haut, text="🏠 SyncMaison", style="Titre.TLabel").pack(side="left")
        ttk.Label(haut, text=f"{config.nom_appareil} · v{__version__}", style="Gris.TLabel").pack(side="right")

        # Bandeau d'état (vert = tout va bien)
        bandeau = tk.Frame(cadre, background=VERT, padx=16, pady=12)
        bandeau.pack(fill="x", pady=(12, 4))
        l_etat = tk.Label(bandeau, text="…", font=("TkDefaultFont", 14, "bold"), fg="white", bg=VERT, anchor="w")
        l_etat.pack(fill="x")
        l_detail = tk.Label(bandeau, text="", fg="white", bg=VERT, anchor="w", justify="left", wraplength=480)
        l_detail.pack(fill="x")

        def maintenant():
            (DOSSIER_DONNEES / "maintenant").parent.mkdir(parents=True, exist_ok=True)
            (DOSSIER_DONNEES / "maintenant").touch()
            demarrer_service()
            l_etat.config(text=T("Synchronisation…"))
        b_maintenant = tk.Button(bandeau, text=T("Synchroniser maintenant"), command=maintenant, fg="white", bg=VERT,
                                 activebackground="#156a39", activeforeground="white", relief="solid", bd=1,
                                 padx=12, pady=3, cursor="hand2", highlightthickness=0)
        b_maintenant.pack(anchor="w", pady=(8, 0))
        ttk.Label(cadre, text=T("Clique sur une tuile pour voir ou changer ce qui se passe."),
                  style="Gris.TLabel").pack(anchor="w", pady=(10, 6))

        actifs = sum(1 for i in DOSSIERS_XDG if config.reglages_dossiers.get(i, "auto") not in ("non", "false", "False"))
        tuiles = [
            ("dossiers", "📁", T("Mes dossiers"), T("Ce qui est copié sur ton serveur"), T(f"✓ {actifs} activé(s)")),
            ("apps", "🧩", T("Applications"), T("Celles de tes autres appareils"), ""),
            ("reseau", "📶", T("Wi-Fi et Internet"), T("Réseaux et Internet mobile"),
             ("✓ " + T("Activé")) if config.sync_wifi and config.phrase_wifi else ""),
            ("copier", "📋", T("Copier-coller"), T("Entre tes appareils"),
             ("✓ " + T("Activé")) if config.sync_presse_papier and config.phrase_wifi else ""),
            ("contacts", "👤", T("Contacts et agendas"), T("Les mêmes partout"), ""),
            ("securite", "🔒", T("Sécurité"), T("Chiffrement et coffres"), ""),
            ("partager", "🔗", T("Partager"), T("Liens et édition à plusieurs"), ""),
            ("plus", "⚙️", T("Plus"), T("Mises à jour, langue, activité"), ""),
        ]
        grille = tk.Frame(cadre, bg=racine.cget("background"))
        grille.pack(fill="both", expand=True)
        for n in range(3):
            grille.columnconfigure(n, weight=1, uniform="tuile")
        for n, (ident, icone, titre, detail, badge) in enumerate(tuiles):
            t = tk.Frame(grille, bg=FOND_TUILE, highlightbackground=LIGNE, highlightthickness=1, padx=12, pady=10,
                         cursor="hand2")
            t.grid(row=n // 3, column=n % 3, sticky="nsew", padx=4, pady=4)
            for texte, police, couleur in ((icone, ("TkDefaultFont", 20), "#1c2430"),
                                           (titre, ("TkDefaultFont", 11, "bold"), "#1c2430"),
                                           (detail, ("TkDefaultFont", 9), "#5b6573"),
                                           (badge, ("TkDefaultFont", 9, "bold"), VERT)):
                if texte:
                    tk.Label(t, text=texte, font=police, fg=couleur, bg=FOND_TUILE, anchor="w", justify="left",
                             wraplength=150, cursor="hand2").pack(fill="x")
            for w in [t, *t.winfo_children()]:
                w.bind("<Button-1>", lambda _e, i=ident: ecran_section(i))

        def rafraichir():
            if not l_etat.winfo_exists():
                return
            try:
                s = json.loads(FICHIER_STATUT.read_text())
            except (OSError, ValueError):
                s = {}
            e = s.get("etat", "")
            couleur = VERT
            if not service_actif():
                l_etat.config(text=T("Arrêté"))
                l_detail.config(text=T("Clique « Synchroniser maintenant » pour le relancer."))
                couleur = BLEU
            elif e == "a_jour":
                l_etat.config(text=T("✓ Tout est à jour"))
                quand = time.strftime("%H:%M", time.localtime(s.get("derniere", time.time())))
                mode = {"maison": T("à la maison"), "distance": T("à distance"), "direct": T("direct")}.get(
                    s.get("connexion", ""), "")
                l_detail.config(text=T(f"Dernière synchro : {quand} ({mode})"))
            elif e == "hors_ligne":
                l_etat.config(text=T("Serveur injoignable"))
                l_detail.config(text=T("Tes fichiers seront envoyés dès le retour de la connexion."))
                couleur = ORANGE
            elif e == "synchronisation":
                l_etat.config(text=T("Synchronisation…"))
                l_detail.config(text="")
            for w in (bandeau, l_etat, l_detail, b_maintenant):
                w.config(bg=couleur)
            b_maintenant.config(activebackground=couleur)
            racine.after(2000, rafraichir)
        rafraichir()

    # -- une tuile ouverte -------------------------------------------------------------------------
    def zone_defilante():
        """Cadre avec barre de défilement (les sections longues dépassent la fenêtre)."""
        fond = racine.cget("background")
        boite = ttk.Frame(cadre)
        boite.pack(fill="both", expand=True)
        toile = tk.Canvas(boite, highlightthickness=0, background=fond)
        barre = ttk.Scrollbar(boite, orient="vertical", command=toile.yview)
        dedans = ttk.Frame(toile)
        fenetre_id = toile.create_window((0, 0), window=dedans, anchor="nw")
        dedans.bind("<Configure>", lambda _e: toile.configure(scrollregion=toile.bbox("all")))
        toile.bind("<Configure>", lambda e: toile.itemconfigure(fenetre_id, width=e.width))
        toile.configure(yscrollcommand=barre.set)
        toile.pack(side="left", fill="both", expand=True)
        barre.pack(side="right", fill="y")

        def molette(e):
            if toile.winfo_exists():
                pas = -1 * (e.delta // 120 if SYSTEME == "windows" else e.delta) if e.delta else (1 if e.num == 5 else -1)
                toile.yview_scroll(pas, "units")
        for evenement in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            toile.bind_all(evenement, molette)
        return dedans

    def section_restaurer(zone, config):
        """« Remettre comme avant » : un dossier comme il était à une date (serveur 1.20)."""
        from tkinter import messagebox
        from .espaces import moments_restaurer, texte_essai
        from .principal import creer_api
        ttk.Label(zone, text=T("Remettre comme avant"), font=("TkDefaultFont", 11, "bold")).pack(anchor="w", pady=(12, 2))
        ttk.Label(zone, style="Gris.TLabel", wraplength=480, text=T(
            "Un virus ou une fausse manœuvre a abîmé tes fichiers ? Remets un dossier comme il était. Rien n'est "
            "effacé : la version d'aujourd'hui reste gardée sur le NAS.")).pack(anchor="w")
        ligne = ttk.Frame(zone)
        ligne.pack(anchor="w", pady=4)
        noms = {T(NOMS_DOSSIERS[i]): i for i in DOSSIERS_XDG}
        v_dossier = tk.StringVar(value=T("Documents"))
        ttk.Combobox(ligne, values=list(noms), textvariable=v_dossier, state="readonly", width=16).pack(side="left")
        moments = dict(moments_restaurer())
        v_moment = tk.StringVar(value=list(moments)[2])
        ttk.Combobox(ligne, values=list(moments), textvariable=v_moment, state="readonly", width=22).pack(
            side="left", padx=8)
        v_retirer = tk.BooleanVar(value=False)
        ttk.Checkbutton(zone, text=T("Retirer aussi les fichiers créés depuis (gardés 1 an dans « Fichiers supprimés »)"),
                        variable=v_retirer).pack(anchor="w")
        l_r = ttk.Label(zone, text="", style="Gris.TLabel", wraplength=480)

        def en_fond(travail, fini):
            res = {}

            def tache():
                try:
                    api = creer_api(config, 30)
                    api.choisir()
                    res["r"] = travail(api)
                except Exception as e:  # noqa: BLE001
                    res["e"] = str(e) or e.__class__.__name__
            t = threading.Thread(target=tache, daemon=True)
            t.start()

            def attendre():
                if t.is_alive():
                    racine.after(200, attendre)
                elif l_r.winfo_exists():
                    fini(res.get("r"), res.get("e"))
            racine.after(200, attendre)

        def continuer():
            dossier, retirer = noms[v_dossier.get()], v_retirer.get()
            quand = time.time() - moments[v_moment.get()]
            l_r.config(text=T("Vérification…"))

            def fini(essai, e):
                l_r.config(text="")
                if e:
                    return messagebox.showerror("SyncMaison", e, parent=racine)
                if not essai.get("a_remettre") and not (retirer and essai.get("nouveaux")):
                    return messagebox.showinfo("SyncMaison", T(
                        "Rien à changer : ce dossier est déjà comme il était à ce moment-là."), parent=racine)
                if not messagebox.askokcancel(T("Remettre comme avant"), f"{v_dossier.get()} : {v_moment.get().lower()}\n\n"
                                              + texte_essai(essai, retirer), parent=racine):
                    return
                l_r.config(text=T("Remise en état en cours…"))
                en_fond(lambda api: api.restaurer(dossier, quand, retirer), lambda bilan, e2: (
                    l_r.config(text=e2 or T(f"C'est fait : {bilan.get('remis', 0)} fichier(s) remis comme avant. "
                                            "Tes appareils les reçoivent à la prochaine synchro."))))
            en_fond(lambda api: api.restauration_essai(dossier, quand), fini)
        ttk.Button(zone, text=T("Continuer…"), command=continuer).pack(anchor="w", pady=4)
        l_r.pack(anchor="w")

    def ecran_section(ident):
        vider()
        config = Config.charger()
        noms = {"dossiers": T("Mes dossiers"), "apps": T("Applications"), "reseau": T("Wi-Fi et Internet"),
                "copier": T("Copier-coller"), "contacts": T("Contacts et agendas"), "securite": T("Sécurité"),
                "partager": T("Partager"), "plus": T("Plus")}
        haut = ttk.Frame(cadre)
        haut.pack(fill="x")
        ttk.Button(haut, text="‹ " + T("Retour"), command=ecran_etat).pack(side="left")
        ttk.Label(haut, text=noms[ident], style="Titre.TLabel").pack(side="left", padx=12)
        zone = zone_defilante()

        def titre(texte):
            ttk.Label(zone, text=texte, font=("TkDefaultFont", 11, "bold")).pack(anchor="w", pady=(12, 2))

        if ident == "dossiers":
            titre(T("Dossiers synchronisés"))
            cases = {}

            def sauver_dossiers():
                c = Config.charger()
                for i in DOSSIERS_XDG:
                    avant = c.reglages_dossiers.get(i, "auto")
                    personnalise = avant not in ("auto", "non", "false", "False")
                    c.reglages_dossiers[i] = (avant if personnalise else "auto") if cases[i].get() else "non"
                sauver(c)
                relancer_service()
            for i in DOSSIERS_XDG:
                ligne = ttk.Frame(zone)
                ligne.pack(fill="x")
                v = tk.BooleanVar(value=config.reglages_dossiers.get(i, "auto") not in ("non", "false", "False"))
                cases[i] = v
                ttk.Checkbutton(ligne, text=T(NOMS_DOSSIERS[i]), variable=v, command=sauver_dossiers).pack(side="left")
                chemin = config.dossiers.get(i) or resoudre_dossiers({i: "auto"}).get(i)
                if chemin:
                    ttk.Button(ligne, text="↗", width=3, command=lambda c=chemin: ouvrir(c)).pack(side="right")
                    ttk.Label(ligne, text=str(chemin), style="Gris.TLabel").pack(side="right", padx=6)
            fenetre_espaces(racine, relancer_service, parties={"partages", "demande"}, dans=zone)
            section_restaurer(zone, config)
        elif ident == "copier":
            titre(T("Presse-papier partagé"))
            ttk.Label(zone, style="Gris.TLabel", wraplength=480, text=T(
                "Copie un texte ici, colle-le sur ton téléphone ou ton autre ordinateur. Chiffré avec ta phrase "
                "secrète.")).pack(anchor="w")
            v_pp = tk.BooleanVar(value=config.sync_presse_papier and bool(config.phrase_wifi))
            l_pp = ttk.Label(zone, text="", style="Gris.TLabel", wraplength=480)

            def changer_pp():
                c = Config.charger()
                if v_pp.get() and not c.phrase_wifi:
                    v_pp.set(False)
                    l_pp.config(text=T("Le presse-papier demande la phrase secrète : relie de nouveau l'ordinateur."))
                c.sync_presse_papier = v_pp.get()
                sauver(c)
                relancer_service()
            ttk.Checkbutton(zone, text=T("Presse-papier partagé (chiffré)"), variable=v_pp,
                            command=changer_pp).pack(anchor="w", pady=4)
            l_pp.pack(anchor="w")
        elif ident == "apps":
            fenetre_plus(racine, relancer_service, parties={"apps"}, dans=zone)
        elif ident == "reseau":
            fenetre_plus(racine, relancer_service, parties={"wifi", "internet"}, dans=zone)
        elif ident == "contacts":
            fenetre_plus(racine, relancer_service, parties={"contacts"}, dans=zone)
        elif ident == "securite":
            fenetre_espaces(racine, relancer_service, parties={"chiffrement", "coffres"}, dans=zone)
        elif ident == "partager":
            fenetre_espaces(racine, relancer_service, parties={"liens"}, dans=zone)
        else:
            fenetre_plus(racine, relancer_service, parties={"maj"}, dans=zone)
            titre(T("Options"))
            v_auto = tk.BooleanVar(value=demarrage_auto_actif())
            ttk.Checkbutton(zone, text=T("Démarrer avec l'ordinateur"), variable=v_auto,
                            command=lambda: regler_demarrage_auto(v_auto.get())).pack(anchor="w")
            ligne_langue = ttk.Frame(zone)
            ligne_langue.pack(anchor="w", pady=4)
            ttk.Label(ligne_langue, text=T("Langue")).pack(side="left")
            noms_l = {"": T("Celle du système"), **langue.disponibles()}
            v_langue = tk.StringVar(value=noms_l.get(config.langue, noms_l[""]))
            choix = ttk.Combobox(ligne_langue, values=list(noms_l.values()), textvariable=v_langue,
                                 state="readonly", width=18)
            choix.pack(side="left", padx=8)

            def changer_langue(*_):
                code = next(k for k, v in noms_l.items() if v == v_langue.get())
                c = Config.charger()
                c.langue = code
                sauver(c)
                arreter_service()
                langue.choisir(code)
                ecran_section("plus")
            choix.bind("<<ComboboxSelected>>", changer_langue)

            titre(T("Activité"))
            journal = tk.Text(zone, height=8, wrap="word", relief="flat", background=racine.cget("background"))
            journal.pack(fill="x")
            try:
                lignes = json.loads(FICHIER_STATUT.read_text()).get("journal", [])
            except (OSError, ValueError):
                lignes = []
            journal.insert("1.0", "\n".join(reversed(lignes)) or T("Rien pour l'instant"))
            journal.config(state="disabled")

            titre(T("Connexion"))
            ttk.Label(zone, text=f"{config.nom_appareil} → {config.serveur}", style="Gris.TLabel").pack(anchor="w")

            def oublier():
                if not getattr(oublier, "ok", False):
                    oublier.ok = True
                    b_oublier.config(text=T("Confirmer : oublier ce serveur ?"))
                    racine.after(4000, lambda: b_oublier.winfo_exists() and (
                        setattr(oublier, "ok", False), b_oublier.config(text=T("Oublier ce serveur"))))
                    return
                arreter_service()
                regler_demarrage_auto(False)
                FICHIER_CONFIG.unlink(missing_ok=True)
                ecran_relier()
            b_oublier = ttk.Button(zone, text=T("Oublier ce serveur"), command=oublier)
            b_oublier.pack(anchor="w", pady=6)

    if FICHIER_CONFIG.exists():
        try:
            ecran_etat()
        except (SystemExit, KeyError, ValueError):
            ecran_relier()
    else:
        ecran_relier()
    racine.mainloop()


def fenetre_espaces(racine, apres_changement, parties=None, dans=None):
    """Fenêtre « Partage et coffres » (Windows, macOS) : dossiers partagés, fichiers à la demande,
    coffres chiffrés et liens de partage."""
    import threading
    import tkinter as tk
    from tkinter import filedialog, messagebox, simpledialog, ttk

    from . import coffre, espaces
    from .principal import creer_api

    if dans is None:
        f = tk.Toplevel(racine)
        f.title(T("Partage et coffres"))
        f.geometry("600x800")
        fond = ttk.Frame(f, padding=16)
        fond.pack(fill="both", expand=True)
    else:  # 1.20 : dans la page d'une tuile
        f = fond = dans
    cadre = fond

    def voit(nom):
        return parties is None or nom in parties

    def partie(nom):
        """Les éléments créés ensuite vont dans cette partie (cachée si elle n'est pas demandée)."""
        nonlocal cadre
        cadre = ttk.Frame(fond)
        if voit(nom):
            cadre.pack(fill="x")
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

    partie("partages")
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

    partie("demande")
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

    partie("chiffrement")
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

    if voit("chiffrement"):
        charger_chiffrement()

    partie("coffres")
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

    partie("liens")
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

    if voit("coffres"):
        charger_coffres()
    if voit("liens"):
        charger_liens()


def fenetre_plus(racine, apres_changement, parties=None, dans=None):
    """Fenêtre « Apps, Wi-Fi et plus » (Windows, macOS) : mises à jour, apps de tes autres appareils, Wi-Fi,
    contacts et agendas, Internet mobile (Windows)."""
    import threading
    import tkinter as tk
    from tkinter import messagebox, ttk

    from . import autres
    from .principal import creer_api

    if dans is None:
        f = tk.Toplevel(racine)
        f.title(T("Apps, Wi-Fi et plus"))
        f.geometry("600x760")
        fond = ttk.Frame(f, padding=16)
        fond.pack(fill="both", expand=True)
    else:  # 1.20 : dans la page d'une tuile
        f = fond = dans
    cadre = fond

    def voit(nom):
        return parties is None or nom in parties

    def partie(nom):
        """Les éléments créés ensuite vont dans cette partie (cachée si elle n'est pas demandée)."""
        nonlocal cadre
        cadre = ttk.Frame(fond)
        if voit(nom):
            cadre.pack(fill="x")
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

    partie("maj")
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

    partie("apps")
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
    if voit("apps"):
        charger_apps()

    partie("wifi")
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

    partie("contacts")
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

    partie("internet")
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
