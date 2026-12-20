"""Dossiers partagés, coffres chiffrés, fichiers à la demande, liens et édition (client 1.17).

Utilisé par le service (quels dossiers synchroniser), la ligne de commande et les fenêtres.
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import webbrowser
from pathlib import Path

from .config import DOSSIER_DONNEES, Config, sauver
from .langue import T

log = logging.getLogger("syncmaison.espaces")
FICHIER_PARTAGES = DOSSIER_DONNEES / "partages.json"  # dernière liste reçue (si le serveur ne répond pas)


def nom_sur(nom: str) -> str:
    """Nom de dossier sans caractère interdit sous Windows."""
    return re.sub(r'[\\/:*?"<>|\x00]', "-", nom).strip(" .") or "Dossier"


def partages(api, rafraichir=True) -> list[dict]:
    if rafraichir:
        try:
            liste = api.partages()
            FICHIER_PARTAGES.parent.mkdir(parents=True, exist_ok=True)
            FICHIER_PARTAGES.write_text(json.dumps(liste))
            return liste
        except Exception as e:
            log.debug("Dossiers partagés : %s", e)
    try:
        return json.loads(FICHIER_PARTAGES.read_text())
    except (OSError, ValueError):
        return []


def dossiers_complets(config: Config, api, rafraichir=True) -> tuple[dict[str, Path], dict]:
    """Tous les dossiers à synchroniser : les dossiers normaux, les partages et les coffres ouverts ici.
    Rend (dossiers, apis propres aux coffres)."""
    from . import coffre
    dossiers = dict(config.dossiers)
    apis = {}
    if config.sync_partages:
        for p in partages(api, rafraichir):
            dossiers[p["id"]] = config.dossier_partages / nom_sur(p["nom"])
    for ident, chemin in config.coffres.items():
        k = coffre.lire_cle(ident)
        if k is None:
            log.info("Coffre %s verrouillé sur cet appareil : pas synchronisé.", chemin.name)
            continue
        dossiers[ident] = chemin
        apis[ident] = coffre.ApiCoffre(api, coffre.CleCoffre(k), DOSSIER_DONNEES / "coffres-tmp")
    # Dossier d'un partage ou d'un coffre : créé la première fois seulement. S'il disparaît plus tard
    # (supprimé, disque débranché), la synchro l'ignore au lieu d'annoncer « tout supprimé ».
    nouveaux = [i for i, c in dossiers.items() if i.startswith(("partage-", "coffre-")) and not c.exists()]
    if nouveaux:
        from . import fichiers
        etat = fichiers.Etat(config.donnees / "fichiers.db")
        for ident in nouveaux:
            if etat.curseur(ident) == 0 and not etat.fichiers(ident):
                dossiers[ident].mkdir(parents=True, exist_ok=True)
    return dossiers, apis


def trouver(config: Config, api, chemin: Path):
    """Pour un fichier local : (SyncDossier, chemin relatif). Accepte aussi une marque « .enligne »."""
    from . import fichiers
    from .plateforme import depuis_local
    chemin = Path(os.path.abspath(chemin))
    if chemin.name.endswith(fichiers.EXT_EN_LIGNE):
        chemin = chemin.with_name(chemin.name[:-len(fichiers.EXT_EN_LIGNE)])
    dossiers, apis = dossiers_complets(config, api, rafraichir=False)
    for ident, racine in sorted(dossiers.items(), key=lambda x: -len(str(x[1]))):
        try:
            rel = chemin.relative_to(Path(os.path.abspath(racine)))
        except ValueError:
            continue
        sd = fichiers.SyncDossier(apis.get(ident, api), fichiers.Etat(config.donnees / "fichiers.db"), ident,
                                  racine, config.nom_appareil, dossiers, ident in config.a_la_demande)
        return sd, depuis_local(rel.as_posix())
    raise SystemExit(T("Ce fichier n'est pas dans un dossier synchronisé par SyncMaison."))


def ouvrir_fichier(chemin: Path):
    if sys.platform == "win32":
        os.startfile(str(chemin))  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(chemin)])
    else:
        subprocess.Popen(["xdg-open", str(chemin)])


# --------------------------------------------------------------------------
# Coffres
# --------------------------------------------------------------------------
def creer_coffre(config: Config, api, nom: str, phrase: str, dossier: Path | None = None) -> tuple[str, str]:
    """Crée le coffre et l'ouvre sur cet appareil. Rend (identifiant, code de secours à noter !)."""
    from . import coffre
    ident, objet, k, secours = coffre.creer_coffre(nom, phrase)
    api.ecrire_objet("coffres", ident, 0, objet)
    coffre.garder_cle(ident, k)
    config.coffres[ident] = dossier or (Path.home() / "Coffres" / nom_sur(nom))
    config.coffres[ident].mkdir(parents=True, exist_ok=True)
    sauver(config)
    return ident, secours


def coffres_du_serveur(api) -> dict[str, bytes]:
    return {cle: o["contenu"] for cle, o in api.objets("coffres").items()}


def ouvrir_coffre(config: Config, api, ident: str, phrase: str | None = None, secours: str | None = None,
                  dossier: Path | None = None) -> str:
    """Ouvre un coffre existant sur cet appareil (phrase ou code de secours). Rend son nom."""
    from . import coffre
    objet = coffres_du_serveur(api).get(ident)
    if objet is None:
        raise SystemExit(T("Coffre inconnu sur le serveur."))
    k = coffre.ouvrir_coffre(ident, objet, phrase, secours)
    nom = coffre.nom_coffre(ident, objet, k)
    coffre.garder_cle(ident, k)
    config.coffres[ident] = dossier or config.coffres.get(ident) or (Path.home() / "Coffres" / nom_sur(nom))
    config.coffres[ident].mkdir(parents=True, exist_ok=True)
    sauver(config)
    return nom


def verrouiller_coffre(config: Config, ident: str):
    """Oublie la clé sur cet appareil. Les fichiers déjà ici restent ; la synchro s'arrête."""
    from . import coffre
    coffre.oublier_cle(ident)


def changer_phrase(api, ident: str, k: bytes, nouvelle: str):
    from . import coffre
    o = api.objets("coffres")[ident]
    api.ecrire_objet("coffres", ident, o["version"], coffre.changer_phrase(ident, o["contenu"], k, nouvelle))


# --------------------------------------------------------------------------
# Liens et édition
# --------------------------------------------------------------------------
def creer_lien(config: Config, api, chemin: Path, jours=7, mot_de_passe=None, maximum=0) -> dict:
    chemin = Path(os.path.abspath(chemin))
    sd, rel = trouver(config, api, chemin)
    entier = chemin.is_dir()
    if hasattr(sd.api, "cle"):
        if entier:
            raise SystemExit(T("Dans un coffre, on partage un fichier à la fois."))
        return sd.api.creer_lien(sd.dossier, rel, jours=jours, mot_de_passe=mot_de_passe, maximum=maximum)
    return api.creer_lien(sd.dossier, "" if rel == "." else rel, entier, jours, mot_de_passe, maximum)


def editer(config: Config, api, chemin: Path):
    """Ouvre le fichier texte dans l'éditeur à plusieurs (navigateur)."""
    from urllib.parse import quote
    sd, rel = trouver(config, api, chemin)
    if sd.dossier.startswith("coffre-"):
        raise SystemExit(T("Un fichier de coffre est chiffré : il s'ouvre seulement sur tes appareils."))
    api.choisir()
    url = api.session_web()
    jeton = url.split("#w=", 1)[1]
    url = url.split("/app#", 1)[0] + "/app/editeur.html#w=" + jeton + "&d=" + quote(sd.dossier) + "&c=" + quote(rel)
    webbrowser.open(url)
    return url


def rapatrier(config: Config, api, marque: Path, ouvrir=True) -> Path:
    api.choisir()
    sd, rel = trouver(config, api, marque)
    p = sd.rapatrier(rel)
    if ouvrir:
        ouvrir_fichier(p)
    return p


def liberer(config: Config, api, chemin: Path) -> int:
    """Libère un fichier (ou tous les fichiers d'un dossier) : il reste sur le serveur."""
    sd, rel = trouver(config, api, chemin)
    from .fichiers import ignore
    n = 0
    p = Path(os.path.abspath(chemin))
    cibles = [p] if p.is_file() else [f for f in p.rglob("*") if f.is_file() and not ignore(f.name)]
    for f in cibles:
        _sd, r = trouver(config, api, f)
        if sd.liberer(r):
            n += 1
    return n


# --------------------------------------------------------------------------
# Ouvrir les fichiers « .enligne » d'un double-clic (Linux, Windows)
# --------------------------------------------------------------------------
def associer_en_ligne(commande: list[str]):
    """Linux : type MIME + lanceur ; Windows : extension .enligne dans le registre de l'utilisateur."""
    if sys.platform == "win32":
        import winreg
        cmd = " ".join(f'"{c}"' for c in commande) + ' ouvrir "%1"'
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\.enligne") as k:
            winreg.SetValue(k, "", winreg.REG_SZ, "SyncMaison.EnLigne")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\SyncMaison.EnLigne") as k:
            winreg.SetValue(k, "", winreg.REG_SZ, "Fichier SyncMaison (sur le serveur)")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\SyncMaison.EnLigne\shell\open\command") as k:
            winreg.SetValue(k, "", winreg.REG_SZ, cmd)
        return
    if sys.platform == "darwin":
        return
    partage = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    (partage / "mime" / "packages").mkdir(parents=True, exist_ok=True)
    (partage / "mime" / "packages" / "syncmaison-enligne.xml").write_text(
        '<?xml version="1.0"?>\n<mime-info xmlns="http://www.freedesktop.org/standards/shared-mime-info">\n'
        '  <mime-type type="application/x-syncmaison-enligne">\n'
        '    <comment>Fichier SyncMaison (sur le serveur)</comment>\n'
        '    <icon name="folder-remote"/>\n    <glob pattern="*.enligne"/>\n  </mime-type>\n</mime-info>\n')
    (partage / "applications").mkdir(parents=True, exist_ok=True)
    (partage / "applications" / "syncmaison-enligne.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=SyncMaison (télécharger et ouvrir)\n"
        "Exec=" + " ".join(commande) + " ouvrir %f\nMimeType=application/x-syncmaison-enligne;\n"
        "NoDisplay=true\nIcon=folder-remote\n")
    for cmd in (["update-mime-database", str(partage / "mime")],
                ["update-desktop-database", str(partage / "applications")],
                ["xdg-mime", "default", "syncmaison-enligne.desktop", "application/x-syncmaison-enligne"]):
        try:
            subprocess.run(cmd, capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            pass
    # Clic droit dans Fichiers (Nautilus) : Scripts › …
    scripts = partage / "nautilus" / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    for nom, action in (("SyncMaison - Libérer de l'espace", "liberer"), ("SyncMaison - Lien de partage", "lien"),
                        ("SyncMaison - Modifier à plusieurs", "editer"),
                        ("SyncMaison - Garder sur cet appareil", "ouvrir-sans-lancer")):
        f = scripts / nom
        f.write_text("#!/bin/sh\n# Créé par SyncMaison\nIFS='\n'\nfor f in $NAUTILUS_SCRIPT_SELECTED_FILE_PATHS; do\n"
                     f"  {' '.join(commande)} {action} --notifier \"$f\"\ndone\n")
        f.chmod(0o755)
