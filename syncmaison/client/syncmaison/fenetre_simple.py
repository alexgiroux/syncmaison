"""Fenêtre de SyncMaison pour Windows et macOS (Tkinter, inclus avec Python).

Sous Linux, c'est la fenêtre GTK/GNOME (fenetre.py). Ici : relier l'ordinateur au serveur,
voir l'état, synchroniser maintenant, choisir les dossiers, la langue et le démarrage automatique.
La synchro elle-même tourne dans un processus à part (« syncmaison service »), même fenêtre fermée.
"""
from __future__ import annotations

import json
import os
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
