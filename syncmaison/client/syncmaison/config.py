"""Configuration du client SyncMaison (~/.config/syncmaison/config.toml)."""
from __future__ import annotations

import os
import platform
import subprocess
import sys
try:
    import tomllib
except ModuleNotFoundError:  # Ubuntu 22.04 (Python 3.10) : paquet python3-tomli
    import tomli as tomllib
from dataclasses import dataclass, field
from pathlib import Path

SYSTEME = "windows" if sys.platform == "win32" else "mac" if sys.platform == "darwin" else "linux"
if SYSTEME == "windows":
    DOSSIER_CONFIG = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "SyncMaison"
    DOSSIER_DONNEES = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "SyncMaison"
elif SYSTEME == "mac":
    DOSSIER_CONFIG = DOSSIER_DONNEES = Path.home() / "Library" / "Application Support" / "SyncMaison"
else:
    DOSSIER_CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "syncmaison"
    DOSSIER_DONNEES = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "syncmaison"
FICHIER_CONFIG = DOSSIER_CONFIG / "config.toml"
FICHIER_CA = DOSSIER_CONFIG / "serveur-ca.pem"  # certificat racine maison du serveur (tls = "auto")


def nom_ordinateur() -> str:
    return (platform.node() or "ordinateur").split(".")[0]

# Identifiant sur le serveur -> nom XDG du dossier personnel.
DOSSIERS_XDG = {
    "bureau": "DESKTOP",
    "documents": "DOCUMENTS",
    "musique": "MUSIC",
    "images": "PICTURES",
    "videos": "VIDEOS",
    "telechargements": "DOWNLOAD",
}


# Dossiers connus de Windows (SHGetKnownFolderPath) et de macOS.
_DOSSIERS_WINDOWS = {"DESKTOP": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
                     "DOCUMENTS": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
                     "MUSIC": "4BD8D571-6D19-48D3-BE97-422220080E43",
                     "PICTURES": "33E28130-4E1E-4676-835A-98395C3BC3BB",
                     "VIDEOS": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
                     "DOWNLOAD": "374DE290-123F-4565-9164-39C4925E467B"}
_DOSSIERS_MAC = {"DESKTOP": "Desktop", "DOCUMENTS": "Documents", "MUSIC": "Music", "PICTURES": "Pictures",
                 "VIDEOS": "Movies", "DOWNLOAD": "Downloads"}


def _dossier_windows(nom_xdg: str) -> Path | None:
    try:
        import ctypes
        import uuid
        guid = uuid.UUID(_DOSSIERS_WINDOWS[nom_xdg]).bytes_le
        chemin = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.c_char_p(guid), 0, None, ctypes.byref(chemin)) != 0:
            return None
        p = Path(chemin.value)
        ctypes.windll.ole32.CoTaskMemFree(chemin)
        return p
    except Exception:
        return None


def dossier_xdg(nom_xdg: str) -> Path | None:
    """Trouve le vrai dossier (ex. ~/Bureau en français, ~/Desktop en anglais, OneDrive\\Documents…)."""
    if SYSTEME == "windows":
        return _dossier_windows(nom_xdg) or Path.home() / _DOSSIERS_MAC[nom_xdg].replace("Movies", "Videos")
    if SYSTEME == "mac":
        return Path.home() / _DOSSIERS_MAC[nom_xdg]
    try:
        sortie = subprocess.run(["xdg-user-dir", nom_xdg], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    p = Path(sortie)
    # xdg-user-dir renvoie le dossier personnel quand le dossier n'est pas défini : on l'ignore.
    if not sortie or p == Path.home():
        return None
    return p


ADRESSE_LOCALE_DEFAUT = ""  # ex. 192.168.1.10 : le Pi sur le réseau de la maison (vide = adresse publique seulement)


@dataclass
class Config:
    serveur: str
    jeton: str
    nom_appareil: str
    adresse_locale: str = ADRESSE_LOCALE_DEFAUT
    reglages_dossiers: dict[str, str] = field(default_factory=dict)
    dossiers: dict[str, Path] = field(default_factory=dict)
    phrase_wifi: str = ""
    intervalle_fichiers: int = 30
    intervalle_reste: int = 300
    sync_apps: bool = True
    sync_parametres: bool = True
    sync_wifi: bool = True
    sync_bluetooth: bool = True
    sync_presse_papier: bool = True
    sync_contacts: bool = True
    touches_f_locales: bool = True
    parametres_exclus: list[str] = field(default_factory=list)
    donnees: Path = DOSSIER_DONNEES
    langue: str = ""  # "" = langue du système, sinon "fr", "en", "es"…
    empreinte: str = ""  # empreinte du certificat racine maison du serveur (vide = certificat public)
    sync_partages: bool = True  # dossiers partagés avec la famille (créés sur le serveur)
    dossier_partages: Path = field(default_factory=lambda: Path.home() / "Dossiers partagés")
    a_la_demande: list[str] = field(default_factory=list)  # dossiers dont les fichiers restent sur le serveur
    coffres: dict[str, Path] = field(default_factory=dict)  # coffre chiffré -> dossier sur cet appareil

    @property
    def ca(self) -> str:
        return str(FICHIER_CA) if self.empreinte and FICHIER_CA.exists() else ""

    @classmethod
    def charger(cls, chemin: Path = FICHIER_CONFIG) -> "Config":
        if not chemin.exists():
            raise SystemExit(f"Pas de configuration : {chemin}. Lance d'abord « syncmaison configurer ».")
        with open(chemin, "rb") as f:
            d = tomllib.load(f)
        reglages = {i: str(d.get("dossiers", {}).get(i, "auto")) for i in DOSSIERS_XDG}
        return cls(
            serveur=d["serveur"].rstrip("/"),
            jeton=d["jeton"],
            nom_appareil=d.get("nom_appareil", nom_ordinateur()),
            adresse_locale=d.get("adresse_locale", ADRESSE_LOCALE_DEFAUT),
            reglages_dossiers=reglages,
            dossiers=resoudre_dossiers(reglages),
            phrase_wifi=d.get("phrase_wifi", ""),
            intervalle_fichiers=int(d.get("intervalle_fichiers", 30)),
            intervalle_reste=int(d.get("intervalle_reste", 300)),
            sync_apps=bool(d.get("sync_apps", True)),
            sync_parametres=bool(d.get("sync_parametres", True)),
            sync_wifi=bool(d.get("sync_wifi", True)),
            sync_bluetooth=bool(d.get("sync_bluetooth", True)),
            sync_presse_papier=bool(d.get("sync_presse_papier", True)),
            sync_contacts=bool(d.get("sync_contacts", True)),
            touches_f_locales=bool(d.get("touches_f_locales", True)),
            parametres_exclus=list(d.get("parametres_exclus", [])),
            donnees=Path(os.path.expanduser(d.get("donnees", str(DOSSIER_DONNEES)))),
            langue=str(d.get("langue", "")),
            empreinte=str(d.get("empreinte", "")),
            sync_partages=bool(d.get("sync_partages", True)),
            dossier_partages=Path(os.path.expanduser(d.get("dossier_partages", str(Path.home() / "Dossiers partagés")))),
            a_la_demande=[str(x) for x in d.get("a_la_demande", [])],
            coffres={str(k): Path(os.path.expanduser(str(v))) for k, v in d.get("coffres", {}).items()},
        )


def langue_enregistree(chemin: Path = FICHIER_CONFIG) -> str:
    """Langue choisie dans la configuration, lue avant tout le reste (sans erreur si absente)."""
    try:
        with open(chemin, "rb") as f:
            return str(tomllib.load(f).get("langue", ""))
    except (OSError, tomllib.TOMLDecodeError):
        return ""


def resoudre_dossiers(reglages: dict[str, str]) -> dict[str, Path]:
    """{"documents": "auto"} -> {"documents": Path("~/Documents")}, sans les dossiers à « non »."""
    dossiers = {}
    for ident, nom_xdg in DOSSIERS_XDG.items():
        valeur = reglages.get(ident, "auto")
        if valeur in ("non", "False", "false"):
            continue
        p = dossier_xdg(nom_xdg) if valeur == "auto" else Path(os.path.expanduser(valeur))
        if p is not None:
            dossiers[ident] = p
    return dossiers


def _q(s: str) -> str:
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _b(v: bool) -> str:
    return "true" if v else "false"


def enregistrer_ca(c: Config, pem: str):
    """Garde le certificat racine maison reçu au jumelage : seules les connexions signées par lui passent."""
    if not pem:
        return
    import hashlib
    import ssl
    FICHIER_CA.parent.mkdir(parents=True, exist_ok=True)
    FICHIER_CA.write_text(pem)
    c.empreinte = hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()


def sauver(c: Config, chemin: Path = FICHIER_CONFIG):
    """Écrit la configuration (utilisé par l'assistant et par la fenêtre)."""
    reglages = {i: c.reglages_dossiers.get(i, "auto") for i in DOSSIERS_XDG}
    texte = f"""# Configuration de SyncMaison (modifiable aussi depuis l'application)
serveur = {_q(c.serveur)}
# Adresse du Pi sur le réseau de la maison (utilisée en priorité quand tu es chez toi)
adresse_locale = {_q(c.adresse_locale)}
jeton = {_q(c.jeton)}
nom_appareil = {_q(c.nom_appareil)}
# Phrase secrète pour chiffrer les mots de passe Wi-Fi.
# Elle doit être IDENTIQUE sur tous tes PC. Le serveur ne la connaît jamais.
phrase_wifi = {_q(c.phrase_wifi)}

intervalle_fichiers = {c.intervalle_fichiers}   # secondes entre deux synchros des dossiers
intervalle_reste = {c.intervalle_reste}     # secondes entre deux synchros apps / paramètres / Wi-Fi

sync_apps = {_b(c.sync_apps)}
sync_parametres = {_b(c.sync_parametres)}
sync_wifi = {_b(c.sync_wifi)}
sync_bluetooth = {_b(c.sync_bluetooth)}
sync_presse_papier = {_b(c.sync_presse_papier)}
# Contacts et calendriers du Pi dans GNOME (Agenda, Contacts, Evolution) via les comptes en ligne.
sync_contacts = {_b(c.sync_contacts)}

# Langue de l'application : "" = celle du système, ou "fr", "en", "es"…
langue = {_q(c.langue)}

# Empreinte du certificat maison du serveur (reçue au jumelage ; vide = certificat public).
empreinte = {_q(c.empreinte)}

# Raccourcis avec F1 à F12 : propres à chaque PC (true) ou synchronisés (false).
touches_f_locales = {_b(c.touches_f_locales)}

# Paramètres GNOME à ne pas synchroniser (en plus de la liste par défaut).
parametres_exclus = [{", ".join(_q(x) for x in c.parametres_exclus)}]

# Dossiers partagés avec d'autres utilisateurs du serveur (ex. « Famille »).
sync_partages = {_b(c.sync_partages)}
dossier_partages = {_q(c.dossier_partages)}
# Fichiers « à la demande » : ces dossiers ne téléchargent un fichier que quand tu l'ouvres.
a_la_demande = [{", ".join(_q(x) for x in c.a_la_demande)}]

[dossiers]
# "auto" = le dossier normal d'Ubuntu, "non" = pas synchronisé, ou un chemin.
""" + "".join(f"{i} = {_q(v)}\n" for i, v in reglages.items()) + """
[coffres]
# Coffres chiffrés ouverts sur cet appareil -> leur dossier. La clé est dans le trousseau du système.
""" + "".join(f"{_q(i)} = {_q(v)}\n" for i, v in c.coffres.items())
    chemin.parent.mkdir(parents=True, exist_ok=True)
    tmp = chemin.with_suffix(".tmp")
    tmp.write_text(texte)
    os.chmod(tmp, 0o600)
    os.replace(tmp, chemin)
