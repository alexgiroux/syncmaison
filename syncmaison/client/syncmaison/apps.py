"""Propagation des applications entre les PC.

- Chaque PC repère les apps qu'on vient d'installer (apt, Snap, Flatpak ;
  la logithèque d'Ubuntu passe par Snap ou apt) et les annonce au serveur.
- Les autres PC affichent une fenêtre : « Installer ces apps ici aussi ? ».
- Rien n'est installé sans ton accord. « Non » est retenu pour ne plus redemander.
"""
from __future__ import annotations
from .langue import T

import glob
import gzip
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .api import Api

log = logging.getLogger("syncmaison.apps")

ASSISTANT_INSTALLATION = "/usr/local/lib/syncmaison/installer-apps"
# Paquets techniques qu'on ne propose jamais (bibliothèques, noyau, bases Snap...).
EXCLUS = re.compile(
    r"^(apt(-app)?:(lib.*|linux-.*|.*-dev|.*-dbg|.*-common|.*-data))$"
    r"|^(snap:(core\d*|snapd|bare|gnome-\d.*|gtk-common-themes|kf\d.*|mesa-.*|snapd-desktop-integration|firmware-updater))$"
    r"|^(flatpak:(org\.freedesktop\..*|org\.gnome\.Platform.*|org\.kde\.Platform.*|.*\.BaseApp.*))$")


def _lancer(cmd: list[str]) -> str:
    if not shutil.which(cmd[0]):
        return ""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=120).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def paquets_avec_icone() -> set[str]:
    """Paquets apt installés qui mettent une icône dans le menu des applications."""
    fichiers = []
    for dossier in ("/usr/share/applications", "/usr/local/share/applications"):
        for f in glob.glob(f"{dossier}/*.desktop"):
            try:
                texte = Path(f).read_text(errors="ignore")
            except OSError:
                continue
            if re.search(r"^NoDisplay\s*=\s*true", texte, re.M | re.I):
                continue
            fichiers.append(f)
    paquets = set()
    if fichiers:
        for ligne in _lancer(["dpkg-query", "-S", *fichiers]).splitlines():
            noms, _, _ = ligne.partition(": ")
            paquets.update(n.strip().split(":")[0] for n in noms.split(","))
    return paquets


_CATALOGUE: set[str] | None = None


def catalogue_applications() -> set[str]:
    """Paquets des dépôts Ubuntu qui sont de vraies applications (catalogue AppStream)."""
    global _CATALOGUE
    if _CATALOGUE is not None:
        return _CATALOGUE
    paquets = set()
    chemins = (glob.glob("/var/lib/apt/lists/*dep11_Components-*.yml.gz")
               + glob.glob("/var/lib/swcatalog/yaml/*.yml.gz") + glob.glob("/var/lib/app-info/yaml/*.yml.gz"))
    for chemin in set(os.path.realpath(c) for c in chemins):
        try:
            with gzip.open(chemin, "rt", errors="ignore") as f:
                type_, paquet = None, None
                for ligne in f:
                    if ligne.startswith("---"):
                        if type_ in ("desktop-application", "console-application-gui") and paquet:
                            paquets.add(paquet)
                        type_, paquet = None, None
                    elif ligne.startswith("Type: "):
                        type_ = ligne[6:].strip()
                    elif ligne.startswith("Package: "):
                        paquet = ligne[9:].strip()
                if type_ == "desktop-application" and paquet:
                    paquets.add(paquet)
        except OSError:
            continue
    _CATALOGUE = paquets
    return paquets


SOURCES_PC = ("apt", "apt-app", "snap", "flatpak")
_EQUIVALENTS: list[dict] | None = None


def equivalents() -> list[dict]:
    """Même app sur Android, Ubuntu (Flatpak, Snap, apt), Windows (winget) et Mac (Homebrew)."""
    global _EQUIVALENTS
    if _EQUIVALENTS is None:
        try:
            _EQUIVALENTS = json.loads((Path(__file__).resolve().parent / "equivalents-apps.json").read_text())
        except (OSError, ValueError):
            _EQUIVALENTS = []
    return _EQUIVALENTS


def equivalent_de(cle: str) -> dict | None:
    """L'entrée du tableau des équivalents qui contient cette app (« android:… », « flatpak:… »…)."""
    source, _, nom = cle.partition(":")
    for e in equivalents():
        if (source == "android" and e.get("android") == nom) or cle in e.get("pc", []) \
                or (source in ("winget", "brew") and e.get(source) == nom):
            return e
    return None


def outils_disponibles() -> set[str]:
    return {s for s, outil in (("flatpak", "flatpak"), ("snap", "snap"), ("apt-app", "apt-get"))
            if shutil.which(outil)}


def cle_pour_ce_pc(cle: str, outils: set[str] | None = None) -> str | None:
    """Une app d'un autre type d'appareil (téléphone Android…) : la même app pour Ubuntu, ou None."""
    source = cle.partition(":")[0]
    if source in SOURCES_PC:
        return cle
    e = equivalent_de(cle)
    if not e:
        return None
    outils = outils_disponibles() if outils is None else outils
    for c in e.get("pc", []):
        if c.partition(":")[0] in outils:
            return c
    return None


def est_application(cle: str) -> bool:
    """Garde les vraies applications. Les anciens paquets « apt » (sans vérification
    d'icône) ne passent que s'ils sont dans le catalogue d'applications d'Ubuntu."""
    if EXCLUS.match(cle):
        return False
    source, _, nom = cle.partition(":")
    if source not in SOURCES_PC:
        return False  # app Android, Windows ou Mac : passe d'abord par cle_pour_ce_pc
    if source == "apt":
        return nom in catalogue_applications()
    return True


def inventaire() -> set[str]:
    """Les applications installées sous la forme « source:nom ».

    « apt-app » = paquet Ubuntu qui a une icône dans le menu (pas les bibliothèques,
    pilotes ou outils en ligne de commande)."""
    apps = set()
    avec_icone = paquets_avec_icone()
    for nom in _lancer(["apt-mark", "showmanual"]).split():
        if nom in avec_icone:
            apps.add(f"apt-app:{nom}")
    lignes = _lancer(["snap", "list"]).splitlines()[1:]
    for ligne in lignes:
        champs = ligne.split()
        if champs and not any(n in champs[-1] for n in ("base", "core", "snapd")):
            apps.add(f"snap:{champs[0]}")
    for nom in _lancer(["flatpak", "list", "--app", "--columns=application"]).split():
        apps.add(f"flatpak:{nom}")
    return {a for a in apps if not EXCLUS.match(a)}


def demander(propositions: list[dict]) -> tuple[list[dict], list[dict]] | None:
    """Demande quelles apps installer. Retourne (acceptées, refusées) ou None (« Plus tard »).

    Utilise la fenêtre GNOME de SyncMaison ; si elle ne peut pas s'ouvrir, zenity."""
    try:
        r = subprocess.run([sys.executable, "-m", "syncmaison.fenetre", "--question-apps"],
                           input=json.dumps(propositions), capture_output=True, text=True,
                           env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parent.parent)})
        if r.returncode == 0:
            choisis = set(json.loads(r.stdout)["acceptees"])
            return ([p for p in propositions if p["nom"] in choisis],
                    [p for p in propositions if p["nom"] not in choisis])
        if r.returncode == 1:
            return None
        log.warning("Fenêtre GNOME indisponible (%s), on passe par zenity.", r.stderr.strip()[-200:])
    except (OSError, ValueError) as e:
        log.warning("Fenêtre GNOME indisponible (%s), on passe par zenity.", e)
    return demander_zenity(propositions)


def demander_zenity(propositions: list[dict]) -> tuple[list[dict], list[dict]] | None:
    """Fenêtre à cases à cocher. Retourne (acceptées, refusées) ou None si fermée."""
    if not shutil.which("zenity"):
        log.warning("zenity absent : impossible d'afficher la question.")
        return None
    cmd = ["zenity", "--list", "--checklist", "--width=560", "--height=420",
           "--title=SyncMaison : nouvelles applications",
           "--text=Ces applications ont été installées sur tes autres ordinateurs.\n"
           "Coche celles à installer ici. Celles non cochées ne seront plus proposées.",
           "--column=Installer", "--column=Application", "--column=Type", "--column=Vue sur",
           "--separator=\n", "--print-column=2", "--ok-label=Installer", "--cancel-label=Plus tard"]
    for p in propositions:
        cmd += ["TRUE", p["nom"], p["source"], p["appareil"]]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        return None  # « Plus tard » ou fenêtre fermée : on redemandera
    choisis = set(r.stdout.split())
    acceptees = [p for p in propositions if p["nom"] in choisis]
    refusees = [p for p in propositions if p["nom"] not in choisis]
    return acceptees, refusees


def installer_detail(apps: list[dict], api=None, depots_ok: bool = False) -> tuple[bool, str]:
    """Installe avec les droits administrateur (Ubuntu demande ton mot de passe).

    Les apps hors Ubuntu sont installées depuis la source partagée par l'autre PC
    (dépôt tiers ou .deb). Un dépôt n'est ajouté que si depots_ok (tu as confirmé).
    Retourne (réussi, explication en cas d'échec)."""
    if not Path(ASSISTANT_INSTALLATION).exists():
        return False, T(f"{ASSISTANT_INSTALLATION} est absent : relance ./installer-pc.sh.")
    import tempfile
    from . import sources
    erreurs = []
    if api is not None:
        plans = sources.planifier(api, apps)
    else:
        plans = [dict(a, plan="normal") for a in apps]
    if not depots_ok:
        for p in plans:
            if p["plan"] == "depot":
                erreurs.append(T(f"« {p['nom']} » demande d'ajouter le dépôt {p['url']} : "
                               "ouvre SyncMaison et clique sur « Installer » pour le confirmer."))
        plans = [p for p in plans if p["plan"] != "depot"]
    with tempfile.TemporaryDirectory(prefix="syncmaison-") as tmp:
        args, err = sources.preparer(api, plans, Path(tmp)) if api is not None else (
            [f"{'apt' if p['source'] == 'apt-app' else p['source']}:{p['nom']}" for p in plans], [])
        erreurs += err
        if args:
            try:
                r = subprocess.run(["pkexec", ASSISTANT_INSTALLATION, *args], capture_output=True, text=True)
            except OSError as e:
                return False, T(f"pkexec introuvable : {e}")
            if r.returncode == 126:
                return False, T("La demande de mot de passe a été annulée.")
            if r.returncode == 127 and not r.stdout.strip():
                return False, T("Ubuntu a refusé l'autorisation (mot de passe incorrect ou pas de fenêtre de mot de passe).")
            if r.returncode != 0:
                sortie = (r.stdout + "\n" + r.stderr).strip().splitlines()
                erreurs.append("\n".join(l for l in sortie[-8:] if l.strip()) or T(f"code d'erreur {r.returncode}"))
    if erreurs:
        log.error("Installation incomplète : %s", " | ".join(erreurs))
        return False, "\n\n".join(erreurs)
    return True, ""


def installer(apps: list[dict], api=None) -> bool:
    return installer_detail(apps, api)[0]


def _paquet_installe(nom: str) -> bool:
    return "install ok installed" in _lancer(["dpkg-query", "-W", "-f=${Status}", nom])


def notifier(titre: str, texte: str):
    if shutil.which("notify-send"):
        subprocess.run(["notify-send", "-a", "SyncMaison", titre, texte], check=False)


class SyncApps:
    def __init__(self, api: Api, appareil: str, fichier_etat: Path):
        self.api, self.appareil, self.fichier = api, appareil, fichier_etat
        self.outils: set[str] | None = None  # None = ceux installés sur ce PC
        self.etat = {"inventaire": None, "curseur": 0, "refusees": [], "en_attente": [], "derniere_question": 0}
        if fichier_etat.exists():
            self.etat.update(json.loads(fichier_etat.read_text()))

    def _sauver(self):
        self.fichier.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.fichier.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.etat, indent=1))
        os.replace(tmp, self.fichier)

    @staticmethod
    def _installee(cle: str, actuel: set[str]) -> bool:
        e = equivalent_de(cle)
        if e and any(c in actuel for c in e.get("pc", []) if c != cle):
            return True  # la même app est déjà là, par un autre moyen (ex. Snap au lieu de Flatpak)
        source, _, nom = cle.partition(":")
        if source in ("apt", "apt-app"):
            return f"apt:{nom}" in actuel or f"apt-app:{nom}" in actuel or _paquet_installe(nom)
        if cle in actuel:
            return True
        if source == "snap" and shutil.which("snap"):
            return subprocess.run(["snap", "list", nom], capture_output=True).returncode == 0
        if source == "flatpak" and shutil.which("flatpak"):
            return subprocess.run(["flatpak", "info", nom], capture_output=True).returncode == 0
        return False

    def recharger(self):
        """La fenêtre de l'application peut aussi modifier ce fichier : on le relit."""
        if self.fichier.exists():
            try:
                self.etat.update(json.loads(self.fichier.read_text()))
            except ValueError:
                pass

    def synchroniser(self, inventaire_actuel: set[str] | None = None, demander_fn=None, installer_fn=installer,
                     publier_sources: bool | None = None):
        if publier_sources is None:
            publier_sources = inventaire_actuel is None  # pas pendant les tests
        demander_fn = demander_fn or demander
        self.recharger()
        actuel = inventaire() if inventaire_actuel is None else inventaire_actuel

        # 1. Annoncer ce qu'on a installé depuis la dernière fois.
        if self.etat["inventaire"] is None:
            # Premier lancement : on mémorise sans rien annoncer (pas d'avalanche de questions).
            self.etat["inventaire"] = sorted(actuel)
            self._sauver()
        connues = set(self.etat["inventaire"])
        # Anciennes versions : « apt:nom » au lieu de « apt-app:nom ».
        connues |= {"apt-app:" + c[4:] for c in connues if c.startswith("apt:")}
        nouvelles = actuel - connues
        if nouvelles:
            self.api.annoncer_apps([{"source": a.split(":", 1)[0], "nom": a.split(":", 1)[1]} for a in sorted(nouvelles)])
            log.info("Apps annoncées : %s", ", ".join(sorted(nouvelles)))
        self.etat["inventaire"] = sorted(actuel)

        # 1 b. Partager la source des apps qui ne viennent pas d'Ubuntu (dépôt tiers ou .deb),
        # pour que les autres PC puissent les installer aussi.
        if publier_sources:
            from . import sources
            deja = self.etat.setdefault("sources_publiees", {})
            from . import __version__
            if self.etat.get("version_sources") != __version__:
                # Nouvelle version de SyncMaison : on republie tout une fois (les .deb déjà
                # sur le serveur ne sont pas renvoyés), pour profiter des corrections
                # (ex. clé d'un dépôt qui manquait).
                deja.clear()
                self.etat["version_sources"] = __version__
            for cle in sorted(actuel):
                if cle.startswith("apt-app:"):
                    try:
                        sources.publier(self.api, cle[8:], deja)
                    except Exception as e:
                        log.warning("Source de %s non partagée : %s", cle[8:], e)
            self._sauver()

        # 2. Recueillir ce que les autres PC ont installé.
        for ev in self.api.evenements_apps(self.etat["curseur"]):
            self.etat["curseur"] = ev["id"]
            cle = cle_pour_ce_pc(f"{ev['source']}:{ev['nom']}", self.outils)
            if cle is None:
                continue  # app d'un téléphone sans équivalent pour Ubuntu
            ev = dict(ev, source=cle.partition(":")[0], nom=cle.partition(":")[2])
            if (ev["appareil"] == self.appareil or cle in actuel or cle in self.etat["refusees"]
                    or not est_application(cle) or self._installee(cle, actuel)):
                continue
            if cle not in [f"{p['source']}:{p['nom']}" for p in self.etat["en_attente"]]:
                self.etat["en_attente"].append({"source": ev["source"], "nom": ev["nom"], "appareil": ev["appareil"]})
        self.etat["en_attente"] = [p for p in self.etat["en_attente"]
                                   if est_application(f"{p['source']}:{p['nom']}")
                                   and not self._installee(f"{p['source']}:{p['nom']}", actuel)]
        self._sauver()

        # 3. Poser la question (au plus une fois par heure si on a répondu « Plus tard »).
        if self.etat["en_attente"] and time.time() - self.etat["derniere_question"] > 3600:
            self.etat["derniere_question"] = time.time()
            self._sauver()
            reponse = demander_fn(self.etat["en_attente"])
            if reponse is None:
                return
            acceptees, refusees = reponse
            self.etat["refusees"] += [f"{p['source']}:{p['nom']}" for p in refusees]
            self.etat["en_attente"] = []
            self._sauver()
            if acceptees:
                if installer_fn(acceptees, self.api) if installer_fn is installer else installer_fn(acceptees):
                    notifier(T("Applications installées"), ", ".join(p["nom"] for p in acceptees))
                else:
                    notifier(T("Installation incomplète"), T("Certaines apps n'ont pas pu être installées."))
                    # On les repropose plus tard.
                    self.etat["en_attente"] = acceptees
                    self._sauver()
