#!/usr/bin/env python3
"""Serveur SyncMaison : tourne sur le Raspberry Pi 5.

Il garde les fichiers synchronisés (et leurs anciennes versions) sur le NAS,
et une petite base SQLite (sur la carte du Pi) qui sait quelle version de
chaque fichier est la plus récente.

Aucune dépendance en dehors de Python 3.11+.

Commandes :
  syncmaison_serveur.py demarrer             lance le serveur
  syncmaison_serveur.py ajouter-appareil NOM crée un jeton pour un PC
  syncmaison_serveur.py appareils            liste les PC autorisés
  syncmaison_serveur.py ajouter-utilisateur NOM  nouvel utilisateur (dossier synchronisation/NOM)
  syncmaison_serveur.py utilisateurs         liste les utilisateurs et leurs appareils
  syncmaison_serveur.py demenager            met le dossier du propriétaire dans synchronisation/
"""
from __future__ import annotations

import argparse
import getpass
import socket
import base64
import copy
import hashlib
import html
import ipaddress
import json
import os
import secrets
import shutil
import ssl
import sqlite3
import sys
import threading
import time
import tomllib
import re
import zipfile
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs, unquote, urlparse

# --------------------------------------------------------------------------
# Système : Linux (Raspberry Pi…), Windows ou macOS
# --------------------------------------------------------------------------
_NOM_UTILISATEUR = re.compile(r"^[^\W_][\w-]{0,31}$")
SYSTEME = "windows" if sys.platform == "win32" else "mac" if sys.platform == "darwin" else "linux"
if not hasattr(os, "chown"):  # Windows : pas de propriétaire Unix à recopier
    os.chown = lambda *a, **k: None


def dossier_systeme() -> Path:
    """Où le serveur garde sa configuration, ses clés d'appareils, sa base et son certificat."""
    if os.environ.get("SYNCMAISON_DOSSIER"):
        return Path(os.environ["SYNCMAISON_DOSSIER"])
    if SYSTEME == "windows":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "SyncMaison" / "Serveur"
    if SYSTEME == "mac":
        return Path.home() / "Library" / "Application Support" / "SyncMaison" / "Serveur"
    return Path("/etc/syncmaison")


def nom_session() -> str:
    """Nom de la session (« alex ») utilisable comme nom d'utilisateur SyncMaison."""
    try:
        nom = re.sub(r"[^\w-]", "", getpass.getuser().lower())[:32]
    except Exception:
        nom = ""
    return nom if _NOM_UTILISATEUR.match(nom or "-") else "principal"


def stockage_defaut() -> Path:
    if SYSTEME == "linux":
        return Path("/srv/syncmaison/synchronisation/principal")
    return Path.home() / "SyncMaison" / "synchronisation" / nom_session()


CONFIG_DEFAUT = os.environ.get("SYNCMAISON_CONFIG") or str(dossier_systeme() / "serveur.toml")
SUPPRIMES = "Fichiers supprimés"
NOMS_DOSSIERS = {"bureau": "Bureau", "documents": "Documents", "musique": "Musique", "images": "Images",
                 "videos": "Vidéos", "telechargements": "Téléchargements", "paquets": "Paquets"}
DOSSIERS = ("bureau", "documents", "musique", "images", "videos", "telechargements",
            "paquets")  # « paquets » : fichiers .deb partagés entre les PC
ESPACES_OBJETS = ("parametres", "wifi", "apps-inventaire", "apps-sources", "presse-papier", "coffres", "profil")
# Chiffrement complet d'un utilisateur (1.19) : objets « profil » = clé de secours (cle), demandes d'accès
# des nouveaux appareils (demande-<id>) et clé donnée par un appareil déjà approuvé (acces-<id>).
RE_OBJET_PROFIL = re.compile(r"^(cle|demande-[a-z2-7]{26}|acces-[a-z2-7]{26})$")
# Nom d'un fichier chiffré sur le serveur : « ab/abcdef… » (HMAC du vrai chemin en base32).
RE_NOM_CHIFFRE = re.compile(r"^[a-z2-7]{2}/[a-z2-7]{32}$")


def ident_appareil(nom: str) -> str:
    """Identifiant d'un appareil dans les objets « profil » (26 caractères base32)."""
    return base64.b32encode(hashlib.sha256(nom.encode()).digest()).decode().lower()[:26]
# Coffre chiffré de bout en bout : « coffre-<identifiant au hasard> ». Le serveur ne voit ni les noms
# ni le contenu ; la clé du coffre (objet « coffres/<id> ») est elle-même chiffrée par la phrase du coffre.
RE_COFFRE = re.compile(r"^coffre-[a-z0-9]{8,32}$")
RE_PARTAGE = re.compile(r"^partage-[a-z0-9][a-z0-9-]{0,39}$")
DOSSIER_PARTAGES = "Dossiers partagés"
TAILLE_BLOC = 1024 * 1024
VERSION = "1.21.0"  # version du serveur (lue aussi par la Console Pi)


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------


class Config:
    def __init__(self, chemin: str | None):
        donnees = {}
        if chemin and Path(chemin).exists():
            with open(chemin, "rb") as f:
                donnees = tomllib.load(f)
        self.adresse = donnees.get("adresse", "0.0.0.0")
        self.port = int(donnees.get("port", 8770))
        # Dossier sur le NAS (partage SMB monté) où vont les fichiers.
        self.stockage = Path(donnees.get("stockage", stockage_defaut()))
        # Base de données : sur le disque local du Pi, jamais sur le partage SMB.
        self.base = Path(donnees.get("base", "/var/lib/syncmaison/etat.db" if SYSTEME == "linux"
                                     else dossier_systeme() / "etat.db"))
        self.appareils = Path(donnees.get("appareils", dossier_systeme() / "appareils.json"))
        # Combien de jours on garde les anciennes versions (la « sauvegarde »).
        self.jours_versions = int(donnees.get("jours_versions", 60))
        # Fichiers supprimés : gardés dans « Fichiers supprimés » sur le NAS pendant ce nombre de jours.
        self.jours_supprimes = int(donnees.get("jours_supprimes", 365))
        # Si rempli, le serveur refuse de démarrer quand le NAS n'est pas monté
        # (sinon il remplirait la carte SD du Pi par erreur).
        self.point_de_montage = donnees.get("point_de_montage", "")
        # HTTPS : chemins du certificat et de sa clé (ex. Let's Encrypt).
        # Obligatoire si le port est ouvert sur Internet.
        self.certificat = donnees.get("certificat", "")
        self.cle = donnees.get("cle", "")
        # tls = "auto" : le serveur crée son propre certificat (sans domaine ni Internet).
        # Les appareils le reconnaissent par son empreinte, reçue au jumelage.
        self.tls = donnees.get("tls", "" if SYSTEME == "linux" else "auto")
        self.ca: Path | None = None  # certificat racine maison (tls = "auto")
        # Tri automatique : vidéos -> Vidéos, photos avec GPS -> Images/Pays/Région.
        self.tri = bool(donnees.get("tri", True))
        # Plusieurs utilisateurs : chacun a son dossier dans « racine » (ex. synchronisation/marie).
        # Le propriétaire du serveur garde « stockage » ci-dessus (et tous les anciens appareils).
        # Sans réglage : le dossier parent de « stockage » s'il s'appelle « synchronisation »,
        # sinon « synchronisation » à côté ; le propriétaire prend le nom de son dossier.
        if "racine" in donnees:
            self.racine = Path(donnees["racine"])
        elif self.stockage.parent.name == "synchronisation":
            self.racine = self.stockage.parent
        else:
            self.racine = self.stockage.parent / "synchronisation"
        nom = self.stockage.name if self.stockage.parent == self.racine else ""
        self.utilisateur_principal = donnees.get(
            "utilisateur_principal", nom if _NOM_UTILISATEUR.match(nom) else "principal")
        self.service = donnees.get("service", "syncmaison-serveur")


def hacher_jeton(jeton: str) -> str:
    return hashlib.sha256(jeton.encode()).hexdigest()


def lire_appareils(chemin: Path) -> dict:
    if not chemin.exists():
        return {}
    return json.loads(chemin.read_text())


def _ecrire_secret(chemin: Path, donnees: dict):
    """Écrit un fichier JSON privé en gardant son propriétaire (l'utilisateur du service)."""
    chemin.parent.mkdir(parents=True, exist_ok=True)
    tmp = chemin.with_suffix(".tmp")
    tmp.write_text(json.dumps(donnees, indent=2))
    os.chmod(tmp, 0o600)
    ref = chemin if chemin.exists() else chemin.parent / "appareils.json"
    if ref.exists():
        st = ref.stat()
        try:
            os.chown(tmp, st.st_uid, st.st_gid)
        except PermissionError:
            pass
    os.replace(tmp, chemin)


# --------------------------------------------------------------------------
# Mises à jour : zips « syncmaison*.zip » déposés sur le NAS
# --------------------------------------------------------------------------
def version_tuple(v: str | None) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:3]) or (0,)


def _membre(z: zipfile.ZipFile, fin: str) -> str | None:
    """« …/fin » dans le zip (le dossier du haut peut avoir n'importe quel nom)."""
    for n in z.namelist():
        if (n == fin or n.endswith("/" + fin)) and ".." not in n.split("/") and not n.startswith("/"):
            return n
    return None


def lire_zip_maj(chemin: Path) -> dict | None:
    try:
        with zipfile.ZipFile(chemin) as z:
            m = _membre(z, "client/syncmaison/__init__.py")
            if not m:
                return None
            racine = m[: -len("client/syncmaison/__init__.py")]
            pc = (re.search(r'__version__ = "([^"]+)"', z.read(m).decode(errors="replace")) or [None, None])[1]
            android = code = apk = None
            if racine + "android/AndroidManifest.xml" in z.namelist():
                t = z.read(racine + "android/AndroidManifest.xml").decode(errors="replace")
                android = (re.search(r'versionName="([^"]+)"', t) or [None, None])[1]
                c = re.search(r'versionCode="(\d+)"', t)
                code = int(c.group(1)) if c else None
            if racine + "android/SyncMaison.apk" in z.namelist():
                apk = racine + "android/SyncMaison.apk"
            return {"fichier": chemin, "date": chemin.stat().st_mtime, "pc": pc, "android": android,
                    "code_android": code, "apk": apk}
    except (OSError, zipfile.BadZipFile, KeyError):
        return None


PARTAGE_MAJ = "Mises à jour Pi"  # dossier partagé (jamais chiffré) pour les mises à jour quand tout est chiffré


def dossiers_maj(config: "Config") -> list[Path]:
    f = config.stockage / "fichiers"
    return [f / "documents" / "Mises à jour Pi", f / "telechargements", config.racine / DOSSIER_PARTAGES / PARTAGE_MAJ]


def assurer_partage_maj(config: "Config", utilisateur: str):
    """Chiffrement complet du propriétaire du serveur : Documents est chiffré, le Pi ne peut plus y lire les
    zips de mise à jour. Un dossier partagé « Mises à jour Pi » (pour lui seul) les remplace."""
    if utilisateur != config.utilisateur_principal:
        return
    try:
        if not any(p["nom"].lower() == PARTAGE_MAJ.lower() for p in lire_partages(config).values()):
            creer_partage(config, PARTAGE_MAJ, [utilisateur])
            print(f"Dossier partagé « {PARTAGE_MAJ} » créé pour les mises à jour", flush=True)
    except Exception as e:
        print(f"Dossier « {PARTAGE_MAJ} » : {e}", file=sys.stderr, flush=True)


def meilleure_maj(config: "Config") -> dict | None:
    trouves = []
    for d in dossiers_maj(config):
        try:
            zips = [x for x in d.iterdir() if x.is_file() and x.suffix.lower() == ".zip"
                    and x.name.lower().startswith("syncmaison")]
        except OSError:
            continue
        for x in zips:
            info = lire_zip_maj(x)
            if info and info["pc"]:
                trouves.append(info)
    return max(trouves, key=lambda i: (version_tuple(i["pc"]), i["date"])) if trouves else None


# --------------------------------------------------------------------------
# Codes de jumelage (pour le téléphone et la tablette : plus simple qu'un long jeton)
# --------------------------------------------------------------------------
ALPHABET_CODE = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # sans 0/O ni 1/I/L
DUREE_CODE = 15 * 60


def fichier_codes(config: Config) -> Path:
    return config.appareils.with_name("codes.json")


def creer_code(config: Config, nom: str, utilisateur: str | None = None, remplacer: bool = False) -> str:
    """Code court, valide 15 minutes et une seule fois. Il marche pour un PC comme pour Android :
    la clé (jeton) va directement dans l'app, personne n'a à la voir ni à la copier.
    remplacer=True : nouvelle clé pour un appareil existant (l'ancienne cesse de marcher à l'usage du code)."""
    existe = nom in lire_appareils(config.appareils).values()
    if remplacer:
        if not existe:
            raise SystemExit(f"L'appareil « {nom} » n'existe pas.")
        utilisateur = utilisateur_de(config, nom)
    elif existe:
        raise SystemExit(f"L'appareil « {nom} » existe déjà.")
    utilisateur = verifier_utilisateur(config, utilisateur)
    code = "".join(secrets.choice(ALPHABET_CODE) for _ in range(8))
    codes = {h: c for h, c in lire_appareils(fichier_codes(config)).items()
             if c["expire"] > time.time() and c["nom"] != nom}  # un seul code en attente par appareil
    codes[hacher_jeton(code)] = {"nom": nom, "expire": time.time() + DUREE_CODE, "utilisateur": utilisateur,
                                 "remplacer": remplacer}
    _ecrire_secret(fichier_codes(config), codes)
    return f"{code[:4]}-{code[4:]}"


class Appairage:
    """Échange un code de jumelage contre un jeton (une seule fois, 15 minutes)."""

    def __init__(self, config: Config):
        self.config, self.verrou, self.echecs = config, threading.Lock(), []

    def utiliser(self, code: str) -> tuple[int, dict]:
        code = "".join(ch for ch in code.upper() if ch.isalnum())
        with self.verrou:
            maintenant = time.time()
            self.echecs = [t for t in self.echecs if maintenant - t < 600]
            if len(self.echecs) >= 10:
                return HTTPStatus.TOO_MANY_REQUESTS, {"erreur": "trop d'essais, attends 10 minutes"}
            chemin = fichier_codes(self.config)
            codes = lire_appareils(chemin)
            entree = codes.pop(hacher_jeton(code), None)
            if entree is None or entree["expire"] < maintenant:
                self.echecs.append(maintenant)
                return HTTPStatus.FORBIDDEN, {"erreur": "code invalide ou expiré"}
            try:
                _ecrire_secret(chemin, codes)
                if entree.get("remplacer"):
                    jeton = remplacer_jeton(self.config, entree["nom"])
                else:
                    jeton = ajouter_appareil(self.config, entree["nom"], entree.get("utilisateur"))
            except SystemExit as e:
                return HTTPStatus.CONFLICT, {"erreur": str(e)}
            except OSError as e:
                return HTTPStatus.INTERNAL_SERVER_ERROR, {
                    "erreur": f"le Pi ne peut pas enregistrer l'appareil ({e.strerror} : {e.filename})"}
            return HTTPStatus.OK, {"jeton": jeton, "appareil": entree["nom"],
                                   "utilisateur": utilisateur_de(self.config, entree["nom"])}


def retirer_appareil(config: Config, nom: str) -> bool:
    """L'appareil ne peut plus se connecter (ses fichiers restent sur le serveur)."""
    appareils = lire_appareils(config.appareils)
    restants = {h: n for h, n in appareils.items() if n != nom}
    if len(restants) == len(appareils):
        return False
    _ecrire_secret(config.appareils, restants)
    utilisateurs = lire_utilisateurs(config)
    for u in utilisateurs.values():
        if nom in u.get("appareils", []):
            u["appareils"].remove(nom)
    if utilisateurs:
        _ecrire_secret(fichier_utilisateurs(config), utilisateurs)
    return True


def remplacer_jeton(config: Config, nom: str) -> str:
    appareils = lire_appareils(config.appareils)
    restants = {h: n for h, n in appareils.items() if n != nom}
    if len(restants) == len(appareils):
        raise SystemExit(f"L'appareil « {nom} » n'existe plus.")
    jeton = secrets.token_urlsafe(32)
    restants[hacher_jeton(jeton)] = nom
    _ecrire_secret(config.appareils, restants)
    return jeton


def ajouter_appareil(config: Config, nom: str, utilisateur: str | None = None) -> str:
    appareils = lire_appareils(config.appareils)
    if nom in appareils.values():
        raise SystemExit(f"L'appareil « {nom} » existe déjà.")
    utilisateur = verifier_utilisateur(config, utilisateur)
    # D'abord l'utilisateur (sinon, une seconde, l'appareil serait vu comme celui du propriétaire).
    utilisateurs = lire_utilisateurs(config)
    for nom_u, u in utilisateurs.items():
        u["appareils"] = [a for a in u.get("appareils", []) if a != nom]
        if nom_u == utilisateur:
            u["appareils"].append(nom)
    _ecrire_secret(fichier_utilisateurs(config), utilisateurs)
    jeton = secrets.token_urlsafe(32)
    appareils[hacher_jeton(jeton)] = nom
    _ecrire_secret(config.appareils, appareils)
    return jeton


# --------------------------------------------------------------------------
# Utilisateurs : un dossier chacun dans « racine », séparés en tout
# (fichiers, versions, fichiers supprimés, contacts, calendriers, presse-papier, Wi-Fi, apps).
# appareils.json ne change pas de forme (la Console Pi le lit) : on note seulement
# dans utilisateurs.json quels appareils appartiennent à qui. Un appareil qui n'y est
# pas appartient au propriétaire (utilisateur_principal).
# --------------------------------------------------------------------------
def fichier_utilisateurs(config: Config) -> Path:
    return config.appareils.with_name("utilisateurs.json")


def lire_utilisateurs(config: Config) -> dict:
    """{nom: {"appareils": [...], "cree": horodatage}} (sans le propriétaire, sauf s'il a des notes)."""
    return lire_appareils(fichier_utilisateurs(config))


def noms_utilisateurs(config: Config) -> list[str]:
    autres = sorted(n for n in lire_utilisateurs(config) if n != config.utilisateur_principal)
    return [config.utilisateur_principal] + autres


def verifier_utilisateur(config: Config, nom: str | None) -> str:
    if not nom or nom == config.utilisateur_principal:
        return config.utilisateur_principal
    if nom not in lire_utilisateurs(config):
        raise SystemExit(f"L'utilisateur « {nom} » n'existe pas. Crée-le d'abord : "
                         f"syncmaison-serveur ajouter-utilisateur {nom}")
    return nom


def utilisateur_de(config: Config, appareil: str, utilisateurs: dict | None = None) -> str:
    if utilisateurs is None:
        utilisateurs = lire_utilisateurs(config)
    for nom, u in utilisateurs.items():
        if appareil in u.get("appareils", []):
            return nom
    return config.utilisateur_principal


def config_utilisateur(config: Config, nom: str) -> Config:
    """La même configuration, mais avec le dossier et la base de cet utilisateur."""
    if nom == config.utilisateur_principal:
        return config
    c = copy.copy(config)
    c.stockage = config.racine / nom
    c.base = config.base.parent / "utilisateurs" / f"{nom}.db"
    return c


def _meme_proprietaire(chemin: Path, modele: Path):
    try:
        st = modele.stat()
        os.chown(chemin, st.st_uid, st.st_gid)
    except OSError:
        pass


def ajouter_utilisateur(config: Config, nom: str) -> Path:
    if not _NOM_UTILISATEUR.match(nom or ""):
        raise SystemExit("Nom invalide : lettres, chiffres et « - » seulement (32 au plus), sans espace.")
    utilisateurs = lire_utilisateurs(config)
    if nom == config.utilisateur_principal or nom in utilisateurs:
        raise SystemExit(f"L'utilisateur « {nom} » existe déjà.")
    if config.racine == config.stockage or config.racine in config.stockage.parents and \
            config.stockage.parent != config.racine:
        raise SystemExit(f"Le dossier « racine » ({config.racine}) ne peut pas contenir le dossier du propriétaire "
                         "ailleurs qu'à son premier niveau.")
    dossier = config.racine / nom
    if dossier.exists() and any(dossier.iterdir()):
        raise SystemExit(f"Le dossier {dossier} existe déjà et n'est pas vide : je n'y touche pas.")
    nouveau_racine = not config.racine.exists()
    dossier.mkdir(parents=True, exist_ok=True)
    if nouveau_racine:
        _meme_proprietaire(config.racine, config.stockage)
    _meme_proprietaire(dossier, config.stockage)
    utilisateurs[nom] = {"appareils": [], "cree": time.time()}
    _ecrire_secret(fichier_utilisateurs(config), utilisateurs)
    return dossier


# --------------------------------------------------------------------------
# Dossiers partagés entre utilisateurs (« Famille »…) : synchronisation/Dossiers partagés/<Nom>/
# --------------------------------------------------------------------------
def fichier_partages(config: Config) -> Path:
    return config.appareils.with_name("partages.json")


def lire_partages(config: Config) -> dict:
    """{identifiant: {"nom": "Famille", "membres": [...], "cree": t}}"""
    return lire_appareils(fichier_partages(config))


def identifiant_partage(nom: str) -> str:
    import unicodedata
    simple = unicodedata.normalize("NFKD", nom).encode("ascii", "ignore").decode().lower()
    simple = re.sub(r"[^a-z0-9]+", "-", simple).strip("-")[:40] or secrets.token_hex(4)
    return "partage-" + simple


def nom_partage_valide(nom: str) -> bool:
    return bool(nom) and len(nom) <= 60 and not any(c in nom for c in '/\\:*?"<>|\x00') and \
        nom.strip() == nom and nom not in (".", "..") and not nom.startswith(".")


def creer_partage(config: Config, nom: str, membres: list[str]) -> str:
    if not nom_partage_valide(nom):
        raise ValueError("Nom invalide (pas de / \\ : * ? \" < > |, 60 caractères au plus).")
    tous = noms_utilisateurs(config)
    inconnus = [m for m in membres if m not in tous]
    if inconnus:
        raise ValueError("Utilisateur inconnu : " + ", ".join(inconnus))
    partages = lire_partages(config)
    ident = identifiant_partage(nom)
    if ident in partages or any(p["nom"].lower() == nom.lower() for p in partages.values()):
        raise ValueError(f"Le dossier partagé « {nom} » existe déjà.")
    dossier = config.racine / DOSSIER_PARTAGES / nom
    dossier.mkdir(parents=True, exist_ok=True)
    _meme_proprietaire(config.racine / DOSSIER_PARTAGES, config.stockage)
    _meme_proprietaire(dossier, config.stockage)
    partages[ident] = {"nom": nom, "membres": sorted(set(membres)), "cree": time.time()}
    _ecrire_secret(fichier_partages(config), partages)
    return ident


def regler_membres(config: Config, ident: str, membres: list[str]):
    partages = lire_partages(config)
    if ident not in partages:
        raise ValueError("Dossier partagé inconnu.")
    tous = noms_utilisateurs(config)
    inconnus = [m for m in membres if m not in tous]
    if inconnus:
        raise ValueError("Utilisateur inconnu : " + ", ".join(inconnus))
    partages[ident]["membres"] = sorted(set(membres))
    _ecrire_secret(fichier_partages(config), partages)


def retirer_partage(config: Config, ident: str) -> bool:
    """Retire le partage de la liste. Les fichiers restent sur le NAS (rien n'est effacé)."""
    partages = lire_partages(config)
    if ident not in partages:
        return False
    del partages[ident]
    _ecrire_secret(fichier_partages(config), partages)
    return True


def lien_nom_partage(config: Config, ident: str) -> str:
    return lire_partages(config).get(ident, {}).get("nom", ident)


def partages_de(config: Config, utilisateur: str) -> dict:
    return {i: p for i, p in lire_partages(config).items() if utilisateur in p.get("membres", [])}


class Espaces:
    """Un Depot (fichiers, objets) et un DepotDav (contacts, calendriers) par utilisateur,
    créés à la première connexion de l'un de ses appareils."""

    def __init__(self, config: Config, boucles: bool = False):
        self.config, self.boucles = config, boucles
        self.verrou = threading.Lock()
        self.espaces: dict[str, tuple] = {}
        self.principal = self.pour_utilisateur(config.utilisateur_principal)

    def pour_utilisateur(self, nom: str) -> tuple:
        with self.verrou:
            if nom not in self.espaces:
                c = config_utilisateur(self.config, nom)
                if nom != self.config.utilisateur_principal and not c.stockage.exists():
                    raise FileNotFoundError(f"dossier de l'utilisateur {nom} absent : {c.stockage}")
                depot = Depot(c)
                self.espaces[nom] = (depot, DepotDav(c, depot.chiffre, nom))
                if self.boucles:
                    demarrer_boucles(depot)
            return self.espaces[nom]

    def pour_appareil(self, appareil: str) -> tuple:
        return self.pour_utilisateur(utilisateur_de(self.config, appareil))

    def pour_partage(self, ident: str):
        """Le Depot d'un dossier partagé (None s'il n'existe pas)."""
        p = lire_partages(self.config).get(ident)
        if p is None:
            return None
        with self.verrou:
            cle = "#" + ident
            if cle not in self.espaces:
                c = copy.copy(self.config)
                c.stockage = self.config.racine / DOSSIER_PARTAGES / p["nom"]
                c.base = self.config.base.parent / "partages" / f"{ident}.db"
                c.stockage.mkdir(parents=True, exist_ok=True)
                self.espaces[cle] = (DepotPartage(c), None)
            return self.espaces[cle][0]


# --------------------------------------------------------------------------
# Base de données et stockage
# --------------------------------------------------------------------------
SCHEMA = """
CREATE TABLE IF NOT EXISTS fichiers (
    dossier TEXT NOT NULL,
    chemin TEXT NOT NULL,
    version INTEGER NOT NULL,
    hash TEXT,
    taille INTEGER,
    mtime REAL,
    supprime INTEGER NOT NULL DEFAULT 0,
    appareil TEXT,
    PRIMARY KEY (dossier, chemin)
);
CREATE INDEX IF NOT EXISTS fichiers_version ON fichiers(dossier, version);
CREATE TABLE IF NOT EXISTS compteurs (nom TEXT PRIMARY KEY, valeur INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS objets (
    espace TEXT NOT NULL,
    cle TEXT NOT NULL,
    version INTEGER NOT NULL,
    contenu BLOB,
    appareil TEXT,
    quand REAL,
    PRIMARY KEY (espace, cle)
);
CREATE TABLE IF NOT EXISTS apps_evenements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    appareil TEXT NOT NULL,
    source TEXT NOT NULL,
    nom TEXT NOT NULL,
    quand REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS activite (appareil TEXT PRIMARY KEY, quand REAL);
CREATE TABLE IF NOT EXISTS supprimes (chemin TEXT PRIMARY KEY, quand REAL NOT NULL);
CREATE TABLE IF NOT EXISTS reglages (cle TEXT PRIMARY KEY, valeur TEXT);
CREATE TABLE IF NOT EXISTS historique (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dossier TEXT NOT NULL,
    chemin TEXT NOT NULL,
    quand REAL NOT NULL,
    avant_hash TEXT,
    avant_mtime REAL,
    avant_meta TEXT,
    archive TEXT
);
CREATE INDEX IF NOT EXISTS historique_quand ON historique(dossier, quand);
"""


# Windows refuse certains caractères dans les noms (« : », « ? »…) qui sont permis sur Linux,
# macOS et Android. On les remplace sur le disque par des caractères Unicode privés (même méthode
# que WSL et Cygwin) : le nom reste le vrai dans la base et sur les autres appareils.
_INTERDITS_WIN = {c: chr(0xF000 + ord(c)) for c in '<>:"|?*'}
_RESERVES_WIN = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def depuis_disque(chemin: str) -> str:
    """Inverse de sur_disque (noms Windows interdits remplacés par U+F000+code)."""
    return "".join(chr(ord(c) - 0xF000) if 0xF000 <= ord(c) < 0xF080 else c for c in chemin)


def sur_disque(chemin: str) -> str:
    if SYSTEME != "windows":
        return chemin
    parties = []
    for p in chemin.split("/"):
        p = "".join(_INTERDITS_WIN.get(c, c) for c in p)
        if p and p[-1] in ". ":
            p = p[:-1] + chr(0xF000 + ord(p[-1]))
        if p.split(".")[0].upper() in _RESERVES_WIN:
            p = chr(0xF000 + ord(p[0])) + p[1:]
        parties.append(p)
    return "/".join(parties)


class CheminInvalide(ValueError):
    pass


def nettoyer_chemin(chemin: str) -> str:
    """Refuse les chemins absolus ou qui sortent du dossier (« .. »)."""
    if not chemin or "\x00" in chemin or "\\" in chemin:
        raise CheminInvalide(chemin)
    p = PurePosixPath(chemin)
    if p.is_absolute() or any(part in ("..", ".", "") for part in p.parts):
        raise CheminInvalide(chemin)
    if p.parts[0].startswith(".syncmaison"):
        raise CheminInvalide(chemin)
    return str(p)


class _Empreintes:
    """Calcule l'empreinte complète et celle de chaque bloc de 1 Mio pendant l'écriture."""

    def __init__(self, f):
        self.f, self.total, self.bloc, self.reste, self.blocs = f, hashlib.sha256(), hashlib.sha256(), TAILLE_BLOC, []

    def ecrire(self, donnees: bytes):
        if self.f is not None:
            self.f.write(donnees)
        self.total.update(donnees)
        while donnees:
            morceau, donnees = donnees[:self.reste], donnees[self.reste:]
            self.bloc.update(morceau)
            self.reste -= len(morceau)
            if self.reste == 0:
                self.blocs.append(self.bloc.hexdigest()[:32])
                self.bloc, self.reste = hashlib.sha256(), TAILLE_BLOC

    def fin(self) -> tuple[str, list]:
        if self.reste != TAILLE_BLOC:
            self.blocs.append(self.bloc.hexdigest()[:32])
        return self.total.hexdigest(), self.blocs


def _lire_exact(flux, n: int) -> bytes:
    morceaux = []
    while n > 0:
        m = flux.read(n)
        if not m:
            raise ConnectionError("envoi interrompu")
        morceaux.append(m)
        n -= len(m)
    return b"".join(morceaux)


def _vider(flux, n: int):
    while n > 0:
        m = flux.read(min(n, TAILLE_BLOC))
        if not m:
            return
        n -= len(m)


class _CorpsLimite:
    """Corps de la requête : on ne lit jamais plus que Content-Length, et on sait ce qui reste."""

    def __init__(self, f, longueur: int):
        self.f, self.reste = f, longueur

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0 or n > self.reste:
            n = self.reste
        if n <= 0:
            return b""
        d = self.f.read(n)
        self.reste -= len(d)
        return d

    def vider(self):
        while self.reste > 0:
            if not self.read(min(TAILLE_BLOC, self.reste)):
                break

    def __getattr__(self, nom):
        return getattr(self.f, nom)


class Depot:
    """Toute la logique : fichiers, versions, objets (paramètres, Wi-Fi), apps."""

    DOSSIERS_FIXES = DOSSIERS

    def __init__(self, config: Config):
        self.config = config
        self._dossiers_internes()
        self.verrou = threading.Lock()
        self.objets_changes = threading.Condition()  # réveille les appareils qui attendent le presse-papier
        config.base.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(config.base, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        colonnes = {r[1] for r in self.db.execute("PRAGMA table_info(fichiers)")}
        if "lien" not in colonnes:  # 1.7 : déplacements faits par le tri
            self.db.execute("ALTER TABLE fichiers ADD COLUMN lien TEXT")
        if "meta" not in colonnes:  # 1.18 : nom chiffré des fichiers de coffre (illisible pour le serveur)
            self.db.execute("ALTER TABLE fichiers ADD COLUMN meta TEXT")
        if "blocs" not in colonnes:  # 1.18 : empreintes par bloc de 1 Mio (synchro par morceaux)
            self.db.execute("ALTER TABLE fichiers ADD COLUMN blocs TEXT")
        for d in self.DOSSIERS_FIXES:
            self.racine_dossier(d).mkdir(parents=True, exist_ok=True)
        for d in (self.d_versions, self.d_supprimes, self.d_tmp):
            d.mkdir(parents=True, exist_ok=True)
        if self.reglage("historique_importe") is None:  # 1.20 : reprend les versions et supprimés déjà gardés
            try:
                self._importer_historique()
            except (OSError, sqlite3.Error, ValueError) as e:
                print(f"Historique ancien non repris : {e}", file=sys.stderr)
            self.regler("historique_importe", "oui")

    def _dossiers_internes(self):
        self.d_versions = self.config.stockage / "versions"
        self.d_supprimes = self.config.stockage / SUPPRIMES
        self.d_tmp = self.config.stockage / ".tmp"

    def racine_dossier(self, dossier: str) -> Path:
        return self.config.stockage / "fichiers" / dossier

    def dossier_valide(self, dossier: str) -> bool:
        """Les dossiers fixes, plus les coffres chiffrés créés par l'utilisateur."""
        if dossier in self.DOSSIERS_FIXES:
            return True
        return bool(RE_COFFRE.match(dossier)) and self.db.execute(
            "SELECT 1 FROM objets WHERE espace='coffres' AND cle=?", (dossier,)).fetchone() is not None

    # -- utilitaires --------------------------------------------------------
    def _incrementer(self, nom: str) -> int:
        self.db.execute(
            "INSERT INTO compteurs(nom, valeur) VALUES(?, 1) "
            "ON CONFLICT(nom) DO UPDATE SET valeur = valeur + 1", (nom,))
        return self.db.execute("SELECT valeur FROM compteurs WHERE nom=?", (nom,)).fetchone()[0]

    def _compteur(self, nom: str) -> int:
        r = self.db.execute("SELECT valeur FROM compteurs WHERE nom=?", (nom,)).fetchone()
        return r[0] if r else 0

    def chemin_reel(self, dossier: str, chemin: str) -> Path:
        return self.racine_dossier(dossier) / sur_disque(chemin)

    def chiffre(self) -> bool:
        """Chiffrement complet de cet utilisateur activé : le serveur n'accepte plus de fichier en clair."""
        return self.reglage("chiffrement", "non") == "oui"

    def purger_mode(self, dossier: str, garder_chiffres: bool) -> int:
        """Efface POUR DE BON les fichiers de l'autre mode (en clair après l'activation du chiffrement,
        chiffrés après sa désactivation), avec leurs anciennes versions et leurs fichiers supprimés.
        Appelé par l'app seulement quand tout a été recopié dans le nouveau mode."""
        if dossier not in self.DOSSIERS_FIXES:
            raise ValueError("dossier inconnu")
        def est_chiffre(rel: str) -> bool:
            return bool(re.match(r"^[a-z2-7]{2}/[a-z2-7]{32}(\.|$| \()", rel))
        n = 0
        with self.verrou:
            lignes = self.db.execute("SELECT chemin, meta FROM fichiers WHERE dossier=?", (dossier,)).fetchall()
            for r in lignes:
                chiffre = bool(r["meta"])
                if chiffre == garder_chiffres:
                    continue
                reel = self.chemin_reel(dossier, r["chemin"])
                if reel.is_file():
                    reel.unlink()
                self.db.execute("DELETE FROM fichiers WHERE dossier=? AND chemin=?", (dossier, r["chemin"]))
                self._nettoyer_dossiers_vides(dossier, r["chemin"])
                n += 1
            for racine in (self.d_versions / dossier, self.d_supprimes / NOMS_DOSSIERS.get(dossier, dossier)):
                if not racine.is_dir():
                    continue
                for dirpath, _dirs, noms in os.walk(racine):
                    for nom in noms:
                        p = Path(dirpath) / nom
                        rel = p.relative_to(racine).as_posix()
                        if est_chiffre(rel) != garder_chiffres:
                            p.unlink()
                for dirpath, dirs, noms in os.walk(racine, topdown=False):
                    if dirpath != str(racine) and not os.listdir(dirpath):
                        os.rmdir(dirpath)
            prefixe = NOMS_DOSSIERS.get(dossier, dossier) + "/"
            for r in self.db.execute("SELECT chemin FROM supprimes").fetchall():
                if r["chemin"].startswith(prefixe) and est_chiffre(r["chemin"][len(prefixe):]) != garder_chiffres:
                    self.db.execute("DELETE FROM supprimes WHERE chemin=?", (r["chemin"],))
        return n

    def reglage(self, cle: str, defaut: str | None = None) -> str | None:
        r = self.db.execute("SELECT valeur FROM reglages WHERE cle=?", (cle,)).fetchone()
        return r[0] if r else defaut

    def regler(self, cle: str, valeur: str):
        with self.verrou:
            self.db.execute("INSERT OR REPLACE INTO reglages VALUES(?,?)", (cle, valeur))

    def noter_activite(self, appareil: str):
        self.db.execute(
            "INSERT INTO activite(appareil, quand) VALUES(?, ?) "
            "ON CONFLICT(appareil) DO UPDATE SET quand=excluded.quand", (appareil, time.time()))

    def _archiver(self, dossier: str, chemin: str) -> Path | None:
        """Déplace la version actuelle d'un fichier dans « versions/ » (la sauvegarde)."""
        reel = self.chemin_reel(dossier, chemin)
        if not reel.exists():
            return None
        horodatage = time.strftime("%Y%m%d-%H%M%S")
        dest = self.d_versions / dossier / f"{sur_disque(chemin)}.{horodatage}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        n = 1
        while dest.exists():
            dest = dest.with_name(f"{PurePosixPath(sur_disque(chemin)).name}.{horodatage}-{n}")
            n += 1
        shutil.move(str(reel), str(dest))
        return dest

    def _mettre_aux_supprimes(self, dossier: str, chemin: str) -> Path | None:
        """Range le fichier supprimé dans « Fichiers supprimés/<Dossier>/<même chemin> » (gardé 1 an)."""
        reel = self.chemin_reel(dossier, chemin)
        if not reel.exists():
            return None
        racine = self.d_supprimes
        dest = racine / NOMS_DOSSIERS.get(dossier, dossier) / sur_disque(chemin)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():  # déjà un fichier supprimé avec ce nom : on ajoute la date
            pp = PurePosixPath(sur_disque(chemin))
            date = time.strftime("%Y-%m-%d %Hh%M")
            dest = dest.with_name(f"{pp.stem} (supprimé le {date}){pp.suffix}")
            n = 2
            while dest.exists():
                dest = dest.with_name(f"{pp.stem} (supprimé le {date}, {n}){pp.suffix}")
                n += 1
        shutil.move(str(reel), str(dest))
        self.db.execute("INSERT OR REPLACE INTO supprimes(chemin, quand) VALUES(?, ?)",
                        (str(dest.relative_to(racine)), time.time()))
        return dest

    # -- historique : remettre un dossier comme il était à une date (1.20) ----------------------
    def _noter(self, dossier: str, chemin: str, actuel: dict | None, archive: Path | None, quand: float | None = None):
        """Note ce qu'il y avait AVANT un changement (verrou déjà pris). archive = copie gardée de l'ancien
        contenu ; rien (None) si le fichier n'existait pas avant."""
        vivant = actuel is not None and not actuel["supprime"]
        rel = None
        if vivant and archive is not None:
            try:
                rel = archive.relative_to(self.config.stockage).as_posix()
            except ValueError:
                rel = str(archive)
        if vivant and rel is None:
            return  # l'ancien contenu n'a pas pu être gardé : rien de sûr à remettre
        self.db.execute(
            "INSERT INTO historique(dossier, chemin, quand, avant_hash, avant_mtime, avant_meta, archive) "
            "VALUES(?,?,?,?,?,?,?)",
            (dossier, chemin, quand or time.time(), actuel["hash"] if vivant else None,
             actuel["mtime"] if vivant else None, actuel.get("meta") if vivant else None, rel))

    def _importer_historique(self):
        """Première fois : les anciennes versions (versions/<dossier>/<chemin>.AAAAMMJJ-HHMMSS) et les fichiers
        supprimés déjà gardés deviennent de l'historique. Les fichiers chiffrés sont laissés de côté (leur nom
        chiffré n'a pas été gardé)."""
        chiffre = re.compile(r"^[a-z2-7]{2}/[a-z2-7]{32}")
        lignes = []
        for dossier in self.DOSSIERS_FIXES:
            racine = self.d_versions / dossier
            if not racine.is_dir():
                continue
            for dirpath, _dirs, noms in os.walk(racine):
                for nom in noms:
                    m = re.match(r"^(.*)\.(\d{8}-\d{6})(-\d+)?$", nom)
                    if not m:
                        continue
                    p = Path(dirpath) / nom
                    rel = (p.parent / m.group(1)).relative_to(racine).as_posix()
                    if chiffre.match(rel):
                        continue
                    try:
                        quand = time.mktime(time.strptime(m.group(2), "%Y%m%d-%H%M%S"))
                    except ValueError:
                        continue
                    lignes.append((dossier, depuis_disque(rel), quand, None, p.stat().st_mtime,
                                   None, p.relative_to(self.config.stockage).as_posix()))
        noms_inverses = {v: k for k, v in NOMS_DOSSIERS.items()}
        for r in self.db.execute("SELECT chemin, quand FROM supprimes").fetchall():
            premier, _, reste = r["chemin"].partition("/")
            dossier = noms_inverses.get(premier, premier)
            if dossier not in self.DOSSIERS_FIXES or not reste or chiffre.match(reste):
                continue
            pp = PurePosixPath(reste)
            original = re.sub(r" \(supprimé le [^)]*\)$", "", pp.stem) + pp.suffix
            p = self.d_supprimes / r["chemin"]
            if not p.is_file():
                continue
            lignes.append((dossier, depuis_disque(str(pp.with_name(original))), r["quand"], None, p.stat().st_mtime,
                           None, p.relative_to(self.config.stockage).as_posix()))
        with self.verrou:
            self.db.executemany(
                "INSERT INTO historique(dossier, chemin, quand, avant_hash, avant_mtime, avant_meta, archive) "
                "VALUES(?,?,?,?,?,?,?)", lignes)

    def plan_restauration(self, dossier: str, quand: float) -> list[dict]:
        """Pour chaque fichier changé après « quand » : ce qu'il était à ce moment-là."""
        lignes = self.db.execute(
            "SELECT * FROM historique WHERE dossier=? AND quand>? ORDER BY quand, id", (dossier, quand)).fetchall()
        premiers: dict[str, sqlite3.Row] = {}
        for r in lignes:
            premiers.setdefault(r["chemin"], r)
        plan = []
        for chemin, r in sorted(premiers.items()):
            actuel = self.entree(dossier, chemin)
            vivant = actuel is not None and not actuel["supprime"]
            if r["archive"] is None:  # créé après la date
                if vivant:
                    plan.append({"chemin": chemin, "action": "nouveau", "actuel": actuel})
                continue
            if vivant and r["avant_hash"] and actuel["hash"] == r["avant_hash"] \
                    and actuel.get("meta") == r["avant_meta"]:
                continue  # déjà pareil
            archive = self.config.stockage / r["archive"]
            plan.append({"chemin": chemin, "action": "remettre" if archive.is_file() else "perdu",
                         "actuel": actuel, "archive": archive, "hash": r["avant_hash"],
                         "mtime": r["avant_mtime"], "meta": r["avant_meta"]})
        return plan

    def restaurer(self, dossier: str, quand: float, retirer_nouveaux: bool = False, essai: bool = False,
                  progres=None) -> dict:
        """Remet le dossier comme il était à « quand ». Rien n'est perdu : chaque version actuelle va dans
        « versions » (ou « Fichiers supprimés ») avant d'être remplacée. Les fichiers créés après la date
        restent, sauf avec retirer_nouveaux (ils vont alors dans « Fichiers supprimés »)."""
        if not self.dossier_valide(dossier):
            raise ValueError("dossier inconnu")
        plan = self.plan_restauration(dossier, quand)
        bilan = {"remis": 0, "nouveaux": 0, "retires": 0, "introuvables": 0,
                 "a_remettre": sum(1 for e in plan if e["action"] == "remettre")}
        bilan["nouveaux"] = sum(1 for e in plan if e["action"] == "nouveau")
        bilan["introuvables"] = sum(1 for e in plan if e["action"] == "perdu")
        if essai:
            return bilan
        fait = 0
        for e in plan:
            fait += 1
            if progres:
                progres(fait, len(plan))
            if e["action"] == "nouveau" and retirer_nouveaux:
                statut, _ = self.supprimer_fichier(dossier, e["chemin"], e["actuel"]["version"], "restauration")
                bilan["retires"] += statut == HTTPStatus.OK
            elif e["action"] == "remettre":
                tmp = self.d_tmp / secrets.token_hex(8)
                try:
                    with open(e["archive"], "rb") as src, open(tmp, "wb") as f:
                        ecrivain = _Empreintes(f)
                        for morceau in iter(lambda: src.read(TAILLE_BLOC), b""):
                            ecrivain.ecrire(morceau)
                        empreinte, blocs = ecrivain.fin()
                        taille = f.tell()
                    if e["hash"] and empreinte != e["hash"]:
                        bilan["introuvables"] += 1
                        continue
                    with self.verrou:
                        actuel = self.entree(dossier, e["chemin"])
                        statut, _ = self._installer(tmp, dossier, e["chemin"], actuel, empreinte, blocs, taille,
                                                    e["mtime"], "restauration", e["meta"])
                    bilan["remis"] += statut == HTTPStatus.OK
                finally:
                    if tmp.exists():
                        tmp.unlink()
        return bilan

    @staticmethod
    def _entree(r: sqlite3.Row) -> dict:
        e = {
            "chemin": r["chemin"], "version": r["version"], "hash": r["hash"],
            "taille": r["taille"], "mtime": r["mtime"], "supprime": bool(r["supprime"]),
            "appareil": r["appareil"],
        }
        if "meta" in r.keys() and r["meta"]:
            e["meta"] = r["meta"]
        if "lien" in r.keys() and r["lien"]:
            # Fichier déplacé par le tri : « vers » (ancien emplacement) ou « de » (nouveau).
            e.update(json.loads(r["lien"]))
        return e

    # -- fichiers -------------------------------------------------------------
    def changements(self, dossier: str, depuis: int) -> dict:
        with self.verrou:
            seq = self._compteur("dossier:" + dossier)
            lignes = self.db.execute(
                "SELECT * FROM fichiers WHERE dossier=? AND version>? ORDER BY version",
                (dossier, depuis)).fetchall()
        return {"seq": seq, "entrees": [self._entree(r) for r in lignes]}

    def entree(self, dossier: str, chemin: str) -> dict | None:
        r = self.db.execute("SELECT * FROM fichiers WHERE dossier=? AND chemin=?",
                            (dossier, chemin)).fetchone()
        return self._entree(r) if r else None

    @staticmethod
    def _en_conflit(actuel: dict | None, base: int) -> bool:
        """Conflit si le serveur a une version vivante que le PC n'a pas vue."""
        return actuel is not None and not actuel["supprime"] and actuel["version"] != base

    def verifier_base(self, dossier: str, chemin: str, base: int) -> dict | None:
        with self.verrou:
            actuel = self.entree(dossier, chemin)
        return actuel if self._en_conflit(actuel, base) else None

    def recevoir_fichier(self, dossier, chemin, base, mtime, hash_annonce, flux, longueur, appareil, meta=None):
        """Écrit le fichier dans un fichier temporaire, puis le met en place.

        Retourne (statut, réponse)."""
        tmp = self.d_tmp / secrets.token_hex(8)
        try:
            with open(tmp, "wb") as f:
                ecrivain = _Empreintes(f)
                restant = longueur
                while restant > 0:
                    bloc = flux.read(min(TAILLE_BLOC, restant))
                    if not bloc:
                        raise ConnectionError("envoi interrompu")
                    ecrivain.ecrire(bloc)
                    restant -= len(bloc)
                empreinte, blocs = ecrivain.fin()
            if hash_annonce and hash_annonce != empreinte:
                return HTTPStatus.BAD_REQUEST, {"erreur": "empreinte différente, fichier abîmé en route"}
            with self.verrou:
                actuel = self.entree(dossier, chemin)
                if self._en_conflit(actuel, base):
                    return HTTPStatus.CONFLICT, {"erreur": "conflit", "actuel": actuel}
                return self._installer(tmp, dossier, chemin, actuel, empreinte, blocs, longueur, mtime, appareil, meta)
        finally:
            if tmp.exists():
                tmp.unlink()

    def _installer(self, tmp, dossier, chemin, actuel, empreinte, blocs, longueur, mtime, appareil, meta):
        """Met en place un fichier reçu (verrou déjà pris) : l'ancienne version va dans « versions »."""
        if actuel and not actuel["supprime"] and actuel["hash"] == empreinte and actuel.get("meta") == meta:
            return HTTPStatus.OK, actuel
        self._noter(dossier, chemin, actuel, self._archiver(dossier, chemin))
        reel = self.chemin_reel(dossier, chemin)
        reel.parent.mkdir(parents=True, exist_ok=True)
        os.replace(tmp, reel)
        if mtime:
            os.utime(reel, (mtime, mtime))
        version = self._incrementer("dossier:" + dossier)
        self.db.execute(
            "INSERT OR REPLACE INTO fichiers(dossier, chemin, version, hash, taille, mtime, supprime, appareil, "
            "meta, blocs) VALUES(?,?,?,?,?,?,0,?,?,?)",
            (dossier, chemin, version, empreinte, longueur, mtime, appareil, meta, json.dumps(blocs)))
        return HTTPStatus.OK, self.entree(dossier, chemin)

    # -- synchro par morceaux (seuls les blocs de 1 Mio qui ont changé voyagent) ---------
    def blocs(self, dossier: str, chemin: str) -> dict | None:
        with self.verrou:
            r = self.db.execute("SELECT * FROM fichiers WHERE dossier=? AND chemin=? AND supprime=0",
                                (dossier, chemin)).fetchone()
        if r is None:
            return None
        blocs = json.loads(r["blocs"]) if r["blocs"] else None
        if blocs is None:  # fichier reçu avant la 1.18 : on calcule une fois
            try:
                with open(self.chemin_reel(dossier, chemin), "rb") as f:
                    e = _Empreintes(None)
                    for morceau in iter(lambda: f.read(TAILLE_BLOC), b""):
                        e.ecrire(morceau)
                    h, blocs = e.fin()
            except OSError:
                return None
            if h != r["hash"]:
                return None
            with self.verrou:
                self.db.execute("UPDATE fichiers SET blocs=? WHERE dossier=? AND chemin=? AND version=?",
                                (json.dumps(blocs), dossier, chemin, r["version"]))
        return {"version": r["version"], "hash": r["hash"], "taille": r["taille"],
                "bloc": TAILLE_BLOC, "blocs": blocs}

    def recevoir_delta(self, dossier, chemin, base, mtime, hash_annonce, flux, longueur, appareil, meta=None):
        """Corps : 4 octets (longueur du plan, big-endian) + plan JSON + données des blocs neufs.
        Plan : {"taille": N, "plan": [["a", i] (bloc i de la version « base ») | ["n", octets]]}.
        Le fichier est reconstruit puis vérifié avec son empreinte complète."""
        if not hash_annonce:
            raise ValueError("hash obligatoire")
        if longueur < 4:
            raise ValueError("corps invalide")
        n = int.from_bytes(_lire_exact(flux, 4), "big")
        if n > min(longueur - 4, 8 * 1024 * 1024):
            raise ValueError("plan trop gros")
        plan = json.loads(_lire_exact(flux, n))
        restant = longueur - 4 - n
        with self.verrou:
            actuel = self.entree(dossier, chemin)
        if actuel is None or actuel["supprime"] or actuel["version"] != base:
            _vider(flux, restant)
            return HTTPStatus.CONFLICT, {"erreur": "conflit", "actuel": actuel}
        tmp = self.d_tmp / secrets.token_hex(8)
        try:
            with open(self.chemin_reel(dossier, chemin), "rb") as ancien, open(tmp, "wb") as f:
                e = _Empreintes(f)
                for etape in plan["plan"]:
                    if etape[0] == "a":
                        ancien.seek(int(etape[1]) * TAILLE_BLOC)
                        morceau = ancien.read(TAILLE_BLOC)
                        if not morceau:
                            raise ValueError("bloc inconnu")
                        e.ecrire(morceau)
                    elif etape[0] == "n":
                        t = int(etape[1])
                        if t < 0 or t > restant:
                            raise ValueError("plan invalide")
                        while t > 0:
                            morceau = flux.read(min(TAILLE_BLOC, t))
                            if not morceau:
                                raise ConnectionError("envoi interrompu")
                            e.ecrire(morceau)
                            t -= len(morceau)
                            restant -= len(morceau)
                    else:
                        raise ValueError("plan invalide")
                empreinte, blocs = e.fin()
                taille = f.tell()
            _vider(flux, restant)
            if empreinte != hash_annonce or taille != int(plan.get("taille", taille)):
                return HTTPStatus.BAD_REQUEST, {"erreur": "empreinte différente, envoie le fichier en entier"}
            with self.verrou:
                actuel = self.entree(dossier, chemin)
                if actuel is None or actuel["supprime"] or actuel["version"] != base:
                    return HTTPStatus.CONFLICT, {"erreur": "conflit", "actuel": actuel}
                return self._installer(tmp, dossier, chemin, actuel, empreinte, blocs, taille, mtime, appareil, meta)
        finally:
            if tmp.exists():
                tmp.unlink()

    def supprimer_fichier(self, dossier, chemin, base, appareil):
        with self.verrou:
            actuel = self.entree(dossier, chemin)
            if actuel is None or actuel["supprime"]:
                return HTTPStatus.OK, actuel or {"chemin": chemin, "supprime": True, "version": 0}
            if self._en_conflit(actuel, base):
                return HTTPStatus.CONFLICT, {"erreur": "conflit", "actuel": actuel}
            self._noter(dossier, chemin, actuel, self._mettre_aux_supprimes(dossier, chemin))
            version = self._incrementer("dossier:" + dossier)
            self.db.execute(
                "UPDATE fichiers SET version=?, supprime=1, hash=NULL, taille=0, appareil=?, lien=NULL, blocs=NULL "
                "WHERE dossier=? AND chemin=?", (version, appareil, dossier, chemin))
            self._nettoyer_dossiers_vides(dossier, chemin)
            return HTTPStatus.OK, self.entree(dossier, chemin)

    def deplacer(self, dossier: str, chemin: str, dossier_dest: str, chemin_dest: str,
                 hash_attendu: str | None = None) -> str | None:
        """Déplace un fichier sur le NAS (sans copie). Les appareils le déplacent aussi
        chez eux au lieu de tout retélécharger. Retourne le chemin final, ou None."""
        with self.verrou:
            e = self.entree(dossier, chemin)
            if e is None or e["supprime"] or (hash_attendu and e["hash"] != hash_attendu):
                return None
            source = self.chemin_reel(dossier, chemin)
            if not source.is_file():
                return None
            dest = PurePosixPath(chemin_dest)
            n = 2
            while True:
                actuel = self.entree(dossier_dest, str(dest))
                if (actuel is None or actuel["supprime"]) and not self.chemin_reel(dossier_dest, str(dest)).exists():
                    break
                dest = PurePosixPath(chemin_dest).with_name(
                    f"{PurePosixPath(chemin_dest).stem} ({n}){PurePosixPath(chemin_dest).suffix}")
                n += 1
            chemin_dest = nettoyer_chemin(str(dest))
            reel = self.chemin_reel(dossier_dest, chemin_dest)
            reel.parent.mkdir(parents=True, exist_ok=True)
            os.replace(source, reel)
            v_dest = self._incrementer("dossier:" + dossier_dest)
            self.db.execute(
                "INSERT OR REPLACE INTO fichiers(dossier, chemin, version, hash, taille, mtime, supprime, appareil, lien) "
                "VALUES(?,?,?,?,?,?,0,'tri',?)",
                (dossier_dest, chemin_dest, v_dest, e["hash"], e["taille"], e["mtime"],
                 json.dumps({"de": {"dossier": dossier, "chemin": chemin}})))
            v_src = self._incrementer("dossier:" + dossier)
            self.db.execute(
                "UPDATE fichiers SET version=?, supprime=1, hash=NULL, taille=0, appareil='tri', lien=? "
                "WHERE dossier=? AND chemin=?",
                (v_src, json.dumps({"vers": {"dossier": dossier_dest, "chemin": chemin_dest, "version": v_dest,
                                             "hash": e["hash"]}}), dossier, chemin))
            self._nettoyer_dossiers_vides(dossier, chemin)
            return chemin_dest

    def fichiers_vivants(self, dossier: str) -> list[dict]:
        lignes = self.db.execute("SELECT * FROM fichiers WHERE dossier=? AND supprime=0", (dossier,)).fetchall()
        return [self._entree(r) for r in lignes]

    def _nettoyer_dossiers_vides(self, dossier, chemin):
        racine = self.racine_dossier(dossier)
        parent = self.chemin_reel(dossier, chemin).parent
        while parent != racine and racine in parent.parents:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent

    # -- objets (paramètres GNOME, Wi-Fi chiffré, inventaires) --------------
    def lister_objets(self, espace: str) -> list:
        lignes = self.db.execute("SELECT * FROM objets WHERE espace=? ORDER BY cle", (espace,)).fetchall()
        return [{"cle": r["cle"], "version": r["version"], "appareil": r["appareil"],
                 "quand": r["quand"], "contenu": base64.b64encode(r["contenu"] or b"").decode()}
                for r in lignes]

    def ecrire_objet(self, espace, cle, base, contenu: bytes, appareil):
        with self.verrou:
            r = self.db.execute("SELECT version FROM objets WHERE espace=? AND cle=?", (espace, cle)).fetchone()
            actuelle = r["version"] if r else 0
            if actuelle != base:
                return HTTPStatus.CONFLICT, {"erreur": "conflit", "version": actuelle}
            version = self._incrementer("objets")
            self.db.execute(
                "INSERT OR REPLACE INTO objets(espace, cle, version, contenu, appareil, quand) VALUES(?,?,?,?,?,?)",
                (espace, cle, version, contenu, appareil, time.time()))
        with self.objets_changes:
            self.objets_changes.notify_all()
        return HTTPStatus.OK, {"cle": cle, "version": version}

    def lire_objet(self, espace: str, cle: str) -> dict | None:
        r = self.db.execute("SELECT * FROM objets WHERE espace=? AND cle=?", (espace, cle)).fetchone()
        if r is None:
            return None
        return {"cle": r["cle"], "version": r["version"], "appareil": r["appareil"], "quand": r["quand"],
                "contenu": base64.b64encode(r["contenu"] or b"").decode()}

    def attendre_objet(self, espace: str, cle: str, apres: int, attendre: float) -> dict | None:
        """Rend l'objet dès que sa version dépasse « apres » (ou à la fin de l'attente)."""
        fin = time.time() + max(0.0, min(attendre, 55.0))
        while True:
            with self.verrou:
                o = self.lire_objet(espace, cle)
            if (o and o["version"] > apres) or time.time() >= fin:
                return o
            with self.objets_changes:
                self.objets_changes.wait(min(5.0, max(0.1, fin - time.time())))

    # -- apps -------------------------------------------------------------
    def ajouter_evenements_apps(self, appareil, apps: list) -> list:
        ids = []
        with self.verrou:
            for a in apps:
                cur = self.db.execute(
                    "INSERT INTO apps_evenements(appareil, source, nom, quand) VALUES(?,?,?,?)",
                    (appareil, str(a["source"]), str(a["nom"]), time.time()))
                ids.append(cur.lastrowid)
        return ids

    def evenements_apps(self, depuis: int) -> list:
        lignes = self.db.execute("SELECT * FROM apps_evenements WHERE id>? ORDER BY id", (depuis,)).fetchall()
        return [dict(r) for r in lignes]

    # -- entretien -----------------------------------------------------------
    def purger_vieilles_versions(self):
        limite = time.time() - self.config.jours_versions * 86400
        racine = self.d_versions
        for dirpath, _dirs, fichiers in os.walk(racine):
            for nom in fichiers:
                p = Path(dirpath) / nom
                try:
                    if p.stat().st_ctime < limite:
                        p.unlink()
                except OSError:
                    pass
        # Fichiers supprimés : effacés pour de bon après « jours_supprimes » (365 par défaut).
        racine = self.d_supprimes
        limite = time.time() - self.config.jours_supprimes * 86400
        for r in self.db.execute("SELECT chemin FROM supprimes WHERE quand < ?", (limite,)).fetchall():
            p = racine / r["chemin"]
            try:
                p.unlink(missing_ok=True)
                d = p.parent
                while d != racine and d.is_dir() and not any(d.iterdir()):
                    d.rmdir()
                    d = d.parent
            except OSError:
                continue
            self.db.execute("DELETE FROM supprimes WHERE chemin=?", (r["chemin"],))
        garde = max(self.config.jours_versions, self.config.jours_supprimes) + 7
        self.db.execute("DELETE FROM historique WHERE quand < ?", (time.time() - garde * 86400,))
        for tmp in self.d_tmp.iterdir():
            try:
                if tmp.stat().st_mtime < time.time() - 86400:
                    tmp.unlink()
            except OSError:
                pass

    def resume(self) -> dict:
        dossiers = {}
        for d in self.DOSSIERS_FIXES:
            r = self.db.execute(
                "SELECT COUNT(*), COALESCE(SUM(taille),0) FROM fichiers WHERE dossier=? AND supprime=0",
                (d,)).fetchone()
            dossiers[d] = {"fichiers": r[0], "octets": r[1]}
        activite = {r["appareil"]: r["quand"] for r in self.db.execute("SELECT * FROM activite")}
        return {"dossiers": dossiers, "activite": activite}


class DepotPartage(Depot):
    """Dossier partagé : les fichiers sont directement dans le dossier (lisibles sur le NAS),
    l'historique dans « .syncmaison/ ». Un seul « dossier » : « partage »."""
    DOSSIERS_FIXES = ("partage",)

    def _dossiers_internes(self):
        interne = self.config.stockage / ".syncmaison"
        self.d_versions = interne / "versions"
        self.d_supprimes = interne / SUPPRIMES
        self.d_tmp = interne / "tmp"

    def racine_dossier(self, dossier: str) -> Path:
        return self.config.stockage

    def dossier_valide(self, dossier: str) -> bool:
        return dossier == "partage"


# --------------------------------------------------------------------------
# Serveur HTTP
# --------------------------------------------------------------------------
PAGE_RELIER = """<!doctype html><html lang="fr"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Relier à SyncMaison</title>
<style>body{font-family:system-ui,sans-serif;max-width:30em;margin:2em auto;padding:0 1em;color:#222}
.code{font:700 2.2em monospace;letter-spacing:.1em;text-align:center;margin:.6em 0}
a.b{display:block;text-align:center;background:#3584e4;color:#fff;padding:.9em;border-radius:2em;
text-decoration:none;font-weight:600;margin:1em 0}small{color:#666}
@media(prefers-color-scheme:dark){body{background:#1e1e1e;color:#eee}small{color:#aaa}}</style>
<h1>Relier un appareil à SyncMaison</h1>
<div id="ok" hidden><p>Code de jumelage (15 minutes, une seule fois) :</p><div class="code" id="code"></div>
<a class="b" id="ouvrir" href="#">Ouvrir dans l'app SyncMaison</a>
<p><small>Sur Android : touche le bouton, puis « Relier » dans l'app.<br>
Sur iPhone ou iPad : touche le bouton pour ouvrir l'app web SyncMaison.<br>
Sur un ordinateur (Linux, Windows, Mac) : ouvre l'app SyncMaison et entre ce code.</small></p></div>
<p id="rien" hidden>Aucun code. Crée-en un dans la Console Pi (page SyncMaison) ou sur la page « Serveur » de l'ordinateur.</p>
<script>
const p = new URLSearchParams(location.hash.slice(1));
const c = (p.get("c") || "").toUpperCase().replace(/[^A-Z0-9-]/g, "").slice(0, 9);
if (c) {
  document.getElementById("ok").hidden = false;
  document.getElementById("code").textContent = c;
  const e = (p.get("e") || "").toLowerCase().replace(/[^0-9a-f]/g, "").slice(0, 64);
  const q = new URLSearchParams({c: c, s: location.origin, l: p.get("l") || "", e: e});
  const apple = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  document.getElementById("ouvrir").href = apple ? "/app#c=" + encodeURIComponent(c) : "intent://relier?" + q +
    "#Intent;scheme=syncmaison;package=io.github.syncmaison.android;end";
  history.replaceState(null, "", location.pathname);  // le code ne reste pas dans l'historique
} else document.getElementById("rien").hidden = false;
</script></html>"""

# Traductions de la page /relier (choisies selon la langue du navigateur).
RELIER_TRADUCTIONS = {
    "en": {
        'lang="fr"': 'lang="en"',
        "Relier à SyncMaison": "Link to SyncMaison",
        "Relier un appareil à SyncMaison": "Link a device to SyncMaison",
        "Code de jumelage (15 minutes, une seule fois) :": "Pairing code (15 minutes, one time only):",
        "Ouvrir dans l'app SyncMaison": "Open in the SyncMaison app",
        "Sur Android : touche le bouton, puis « Relier » dans l'app.":
            "On Android: tap the button, then “Link” in the app.",
        "Sur iPhone ou iPad : touche le bouton pour ouvrir l'app web SyncMaison.":
            "On iPhone or iPad: tap the button to open the SyncMaison web app.",
        "Sur un ordinateur (Linux, Windows, Mac) : ouvre l'app SyncMaison et entre ce code.":
            "On a computer (Linux, Windows, Mac): open the SyncMaison app and enter this code.",
        "Aucun code. Crée-en un dans la Console Pi (page SyncMaison) ou sur la page « Serveur » de l'ordinateur.":
            "No code. Create one in the Pi Console (SyncMaison page) or on the computer's “Server” page.",
    },
    "es": {
        'lang="fr"': 'lang="es"',
        "Relier à SyncMaison": "Vincular a SyncMaison",
        "Relier un appareil à SyncMaison": "Vincular un dispositivo a SyncMaison",
        "Code de jumelage (15 minutes, une seule fois) :": "Código de vinculación (15 minutos, un solo uso):",
        "Ouvrir dans l'app SyncMaison": "Abrir en la app SyncMaison",
        "Sur Android : touche le bouton, puis « Relier » dans l'app.":
            "En Android: toca el botón y luego «Vincular» en la app.",
        "Sur iPhone ou iPad : touche le bouton pour ouvrir l'app web SyncMaison.":
            "En iPhone o iPad: toca el botón para abrir la app web SyncMaison.",
        "Sur un ordinateur (Linux, Windows, Mac) : ouvre l'app SyncMaison et entre ce code.":
            "En un ordenador (Linux, Windows, Mac): abre la app SyncMaison e introduce este código.",
        "Aucun code. Crée-en un dans la Console Pi (page SyncMaison) ou sur la page « Serveur » de l'ordinateur.":
            "No hay código. Crea uno en la Consola Pi (página SyncMaison) o en la página «Servidor» del ordenador.",
    },
}


def langue_navigateur(entete: str) -> str:
    """Première langue connue de l'en-tête Accept-Language (sinon le français)."""
    for morceau in (entete or "").split(","):
        code = morceau.split(";")[0].strip()[:2].lower()
        if code == "fr" or code in RELIER_TRADUCTIONS:
            return code
    return "fr"


DOSSIER_WEB = Path(__file__).resolve().parent / "web"
SECRET_ADMIN = secrets.token_urlsafe(32)  # change à chaque démarrage
PROFILS: dict = {}
VERROU_PROFILS = threading.Lock()
SESSIONS_WEB: dict = {}  # empreinte du jeton -> (appareil, expiration) : app web ouverte depuis un ordinateur
VERROU_SESSIONS = threading.Lock()


# --------------------------------------------------------------------------
# Liens de partage publics : /p/<jeton> (le jeton n'est gardé qu'en empreinte)
# --------------------------------------------------------------------------
def hacher_mdp(mdp: str) -> str:
    sel = secrets.token_bytes(16)
    h = hashlib.scrypt(mdp.encode(), salt=sel, n=2 ** 15, r=8, p=1, maxmem=64 * 1024 * 1024)
    return "scrypt$" + base64.b64encode(sel).decode() + "$" + base64.b64encode(h).decode()


def verifier_mdp(mdp: str, stocke: str) -> bool:
    try:
        _algo, sel, h = stocke.split("$")
        calcul = hashlib.scrypt(mdp.encode(), salt=base64.b64decode(sel), n=2 ** 15, r=8, p=1,
                                maxmem=64 * 1024 * 1024)
        return secrets.compare_digest(calcul, base64.b64decode(h))
    except (ValueError, TypeError):
        return False


class Liens:
    SCHEMA = """CREATE TABLE IF NOT EXISTS liens (
        id TEXT PRIMARY KEY, utilisateur TEXT NOT NULL, dossier TEXT NOT NULL, chemin TEXT NOT NULL,
        est_dossier INTEGER NOT NULL DEFAULT 0, expire REAL NOT NULL, mdp TEXT, max INTEGER NOT NULL DEFAULT 0,
        nb INTEGER NOT NULL DEFAULT 0, cree REAL NOT NULL, appareil TEXT, chiffre INTEGER NOT NULL DEFAULT 0)"""

    def __init__(self, chemin: Path):
        chemin.parent.mkdir(parents=True, exist_ok=True)
        self.verrou = threading.Lock()
        self.db = sqlite3.connect(chemin, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute(self.SCHEMA)
        self.tickets: dict = {}  # accès après mot de passe : ticket -> (id du lien, expiration)

    @staticmethod
    def ident(jeton: str) -> str:
        return hashlib.sha256(jeton.encode()).hexdigest()

    def creer(self, utilisateur, dossier, chemin, est_dossier, jours, mdp, maximum, appareil, chiffre) -> tuple:
        jeton = secrets.token_urlsafe(24)
        expire = time.time() + max(1, min(int(jours), 365)) * 86400
        with self.verrou:
            self.db.execute("DELETE FROM liens WHERE expire < ?", (time.time(),))
            self.db.execute(
                "INSERT INTO liens(id, utilisateur, dossier, chemin, est_dossier, expire, mdp, max, cree, appareil, "
                "chiffre) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (self.ident(jeton), utilisateur, dossier, chemin, int(est_dossier), expire,
                 hacher_mdp(mdp) if mdp else None, max(0, int(maximum or 0)), time.time(), appareil, int(chiffre)))
        return jeton, expire

    def trouver(self, jeton: str) -> dict | None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{20,64}", jeton or ""):
            return None
        r = self.db.execute("SELECT * FROM liens WHERE id=?", (self.ident(jeton),)).fetchone()
        if r is None or r["expire"] < time.time():
            return None
        return dict(r)

    def compter(self, ident: str) -> bool:
        """Compte un téléchargement ; False si le maximum est déjà atteint."""
        with self.verrou:
            r = self.db.execute("SELECT max, nb FROM liens WHERE id=?", (ident,)).fetchone()
            if r is None or (r["max"] and r["nb"] >= r["max"]):
                return False
            self.db.execute("UPDATE liens SET nb = nb + 1 WHERE id=?", (ident,))
            return True

    def de(self, utilisateur: str) -> list:
        lignes = self.db.execute("SELECT * FROM liens WHERE utilisateur=? AND expire >= ? ORDER BY cree DESC",
                                 (utilisateur, time.time())).fetchall()
        return [{"id": r["id"][:16], "dossier": r["dossier"], "chemin": r["chemin"],
                 "dossier_entier": bool(r["est_dossier"]), "expire": r["expire"], "mot_de_passe": bool(r["mdp"]),
                 "max": r["max"], "nb": r["nb"], "cree": r["cree"], "appareil": r["appareil"],
                 "chiffre": bool(r["chiffre"])} for r in lignes]

    def retirer(self, utilisateur: str, debut: str) -> bool:
        if not re.fullmatch(r"[0-9a-f]{16}", debut or ""):
            return False
        with self.verrou:
            c = self.db.execute("DELETE FROM liens WHERE utilisateur=? AND substr(id, 1, 16)=?", (utilisateur, debut))
        return c.rowcount > 0

    def ticket(self, ident: str) -> str:
        t = secrets.token_urlsafe(24)
        with self.verrou:
            for k in [k for k, v in self.tickets.items() if v[1] < time.time()]:
                del self.tickets[k]
            self.tickets[t] = (ident, time.time() + 600)
        return t

    def ticket_valide(self, t: str, ident: str) -> bool:
        v = self.tickets.get(t or "")
        return bool(v) and v[0] == ident and v[1] >= time.time()


# --------------------------------------------------------------------------
# Édition à plusieurs dans le navigateur (transformation opérationnelle, comme ot.js)
# Une opération est une liste : entier > 0 = garder, texte = insérer, entier < 0 = effacer.
# Les positions comptent en unités UTF-16 (comme JavaScript).
# --------------------------------------------------------------------------
def _u16(texte: str) -> int:
    return len(texte.encode("utf-16-le", "surrogatepass")) // 2


def ot_normaliser(op: list) -> list:
    """Forme canonique : morceaux non vides, voisins de même sorte fusionnés, insertion avant effacement."""
    sortie: list = []
    for c in op:
        if isinstance(c, bool) or not isinstance(c, (int, str)):
            raise ValueError("opération invalide")
        if c == 0 or c == "":
            continue
        if isinstance(c, str):
            if sortie and isinstance(sortie[-1], int) and sortie[-1] < 0:
                if len(sortie) >= 2 and isinstance(sortie[-2], str):
                    sortie[-2] += c
                else:
                    sortie.insert(len(sortie) - 1, c)
            elif sortie and isinstance(sortie[-1], str):
                sortie[-1] += c
            else:
                sortie.append(c)
        elif sortie and isinstance(sortie[-1], int) and (sortie[-1] > 0) == (c > 0):
            sortie[-1] += c
        else:
            sortie.append(c)
    return sortie


def ot_longueurs(op: list) -> tuple[int, int]:
    avant = apres = 0
    for c in op:
        if isinstance(c, str):
            apres += _u16(c)
        elif c > 0:
            avant += c
            apres += c
        else:
            avant -= c
    return avant, apres


def ot_appliquer(doc: bytes, op: list) -> bytes:
    """doc : texte en UTF-16-LE."""
    if ot_longueurs(op)[0] != len(doc) // 2:
        raise ValueError("opération sur un texte de longueur différente")
    sortie, i = [], 0
    for c in op:
        if isinstance(c, str):
            sortie.append(c.encode("utf-16-le", "surrogatepass"))
        elif c > 0:
            sortie.append(doc[2 * i:2 * (i + c)])
            i += c
        else:
            i -= c
    return b"".join(sortie)


def ot_transformer(a: list, b: list) -> tuple[list, list]:
    """a et b partent du même texte ; rend (a', b') tels que b' après a = a' après b."""
    if ot_longueurs(a)[0] != ot_longueurs(b)[0]:
        raise ValueError("opérations incompatibles")
    a1, b1 = [], []
    ia, ib = 0, 0
    ca = a[0] if a else None
    cb = b[0] if b else None

    def suivant(op, i):
        return (op[i + 1] if i + 1 < len(op) else None), i + 1

    while ca is not None or cb is not None:
        if isinstance(ca, str):
            a1.append(ca)
            b1.append(_u16(ca))
            ca, ia = suivant(a, ia)
            continue
        if isinstance(cb, str):
            a1.append(_u16(cb))
            b1.append(cb)
            cb, ib = suivant(b, ib)
            continue
        if ca is None or cb is None:
            raise ValueError("opérations trop courtes")
        if ca > 0 and cb > 0:  # garder / garder
            m = min(ca, cb)
            a1.append(m)
            b1.append(m)
            ca, cb = ca - m, cb - m
        elif ca < 0 and cb < 0:  # effacer / effacer : déjà fait des deux côtés
            m = min(-ca, -cb)
            ca, cb = ca + m, cb + m
        elif ca < 0 < cb:  # effacer / garder
            m = min(-ca, cb)
            a1.append(-m)
            ca, cb = ca + m, cb - m
        else:  # garder / effacer
            m = min(ca, -cb)
            b1.append(-m)
            ca, cb = ca - m, cb + m
        if ca == 0:
            ca, ia = suivant(a, ia)
        if cb == 0:
            cb, ib = suivant(b, ib)
    return ot_normaliser(a1), ot_normaliser(b1)


def ot_difference(avant: bytes, apres: bytes) -> list:
    """Opération simple qui change « avant » en « apres » (préfixe et suffixe communs gardés)."""
    n, m = len(avant) // 2, len(apres) // 2
    p = 0
    while p < min(n, m) and avant[2 * p:2 * p + 2] == apres[2 * p:2 * p + 2]:
        p += 1
    s = 0
    while s < min(n, m) - p and avant[2 * (n - 1 - s):2 * (n - s)] == apres[2 * (m - 1 - s):2 * (m - s)]:
        s += 1
    milieu = apres[2 * p:2 * (m - s)].decode("utf-16-le", "surrogatepass")
    return ot_normaliser([p, milieu, -(n - p - s), s])


TAILLE_MAX_EDITION = 2 * 1024 * 1024


class DocEdition:
    """Un texte ouvert dans le navigateur par une ou plusieurs personnes."""

    def __init__(self, cle, depot, dossier, chemin, acces):
        self.id = secrets.token_urlsafe(16)
        self.cle, self.depot, self.dossier, self.chemin, self.acces = cle, depot, dossier, chemin, acces
        self.cond = threading.Condition()
        self.historique: list = []  # [(op, client)]
        self.presences: dict = {}  # client -> {"nom", "vu", "curseur"}
        self.sale = False
        self.bouge = 0  # change quand un curseur bouge (réveille les autres)
        self.dernier_changement = 0.0
        self.message = ""
        self._charger()

    def _charger(self):
        e = self.depot.entree(self.dossier, self.chemin)
        if e is None or e["supprime"]:
            raise FileNotFoundError(self.chemin)
        brut = self.depot.chemin_reel(self.dossier, self.chemin).read_bytes()
        if len(brut) > TAILLE_MAX_EDITION or b"\x00" in brut:
            raise ValueError("ce fichier n'est pas un texte modifiable ici")
        try:
            texte = brut.decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError("ce fichier n'est pas un texte UTF-8")
        self.bom = texte.startswith("\ufeff")
        self.texte = texte.lstrip("\ufeff").encode("utf-16-le", "surrogatepass")
        self.version_fichier = e["version"]

    @property
    def rev(self) -> int:
        return len(self.historique)

    def etat(self) -> dict:
        return {"doc": self.id, "rev": self.rev, "texte": self.texte.decode("utf-16-le", "surrogatepass"),
                "chemin": self.chemin}

    def recevoir(self, client: str, rev: int, op: list) -> int:
        op = ot_normaliser(op)
        with self.cond:
            if rev < 0 or rev > self.rev:
                raise ValueError("révision inconnue")
            for autre, _c in self.historique[rev:]:
                op, _ = ot_transformer(op, autre)
            self.texte = ot_appliquer(self.texte, op)
            if len(self.texte) > 2 * TAILLE_MAX_EDITION:
                raise ValueError("texte trop long")
            self.historique.append((op, client))
            self.sale = True
            self.dernier_changement = time.time()
            self.cond.notify_all()
            return self.rev

    def attendre(self, client: str, rev: int, nom: str, curseur, delai: float) -> dict:
        fin = time.time() + max(0.0, min(delai, 25.0))
        with self.cond:
            avant = self.presences.get(client, {}).get("curseur")
            self.presences[client] = {"nom": nom[:40], "vu": time.time(), "curseur": curseur}
            if avant != curseur:
                self.bouge += 1
                self.cond.notify_all()
            depart = self.bouge
            while self.rev <= rev and self.bouge == depart and time.time() < fin:
                self.cond.wait(min(5.0, max(0.05, fin - time.time())))
            for c in [c for c, p in self.presences.items() if p["vu"] < time.time() - 60]:
                del self.presences[c]
            return {"rev": self.rev, "ops": [{"op": o, "client": c} for o, c in self.historique[rev:]],
                    "presences": [{"client": c, "nom": p["nom"], "curseur": p["curseur"]}
                                  for c, p in self.presences.items() if c != client],
                    "message": self.message, "sale": self.sale}

    def enregistrer(self, force=False) -> bool:
        """Écrit le texte dans le fichier (nouvelle version ; l'ancienne reste dans « versions »)."""
        import io
        with self.cond:
            if not self.sale or (not force and time.time() - self.dernier_changement < 2):
                return False
            texte = self.texte.decode("utf-16-le", "surrogatepass")
            rev = self.rev
        donnees = (("\ufeff" if self.bom else "") + texte).encode("utf-8", "replace")
        statut, rep = self.depot.recevoir_fichier(
            self.dossier, self.chemin, self.version_fichier, time.time(), None, io.BytesIO(donnees),
            len(donnees), appareil="éditeur web")
        with self.cond:
            if statut == HTTPStatus.CONFLICT:
                # Changé ailleurs pendant l'édition : notre texte va dans une copie, rien n'est perdu.
                p = PurePosixPath(self.chemin)
                copie = str(p.with_name(f"{p.stem} (conflit édition {time.strftime('%Y-%m-%d %H%M')}){p.suffix}"))
                self.depot.recevoir_fichier(self.dossier, copie, 0, time.time(), None, io.BytesIO(donnees),
                                            len(donnees), appareil="éditeur web")
                self.message = f"Le fichier a changé ailleurs. Votre texte est gardé dans « {copie} »."
                nouveau = self.depot.chemin_reel(self.dossier, self.chemin).read_bytes().decode("utf-8", "replace")
                nouveau16 = nouveau.lstrip("\ufeff").encode("utf-16-le", "surrogatepass")
                op = ot_difference(self.texte, nouveau16)
                self.texte = nouveau16
                self.historique.append((op, "serveur"))
                self.version_fichier = rep["actuel"]["version"] if rep.get("actuel") else self.version_fichier
                self.sale = False
                self.cond.notify_all()
                return True
            if statut == HTTPStatus.OK:
                self.version_fichier = rep["version"]
                if self.rev == rev:
                    self.sale = False
                    self.bouge += 1  # les navigateurs voient « Enregistré » tout de suite
                    self.cond.notify_all()
            return statut == HTTPStatus.OK

    def suivre_fichier(self):
        """Si le fichier change par la synchro pendant que personne n'écrit, on montre le nouveau texte."""
        e = self.depot.entree(self.dossier, self.chemin)
        if e is None or e["supprime"] or e["version"] == self.version_fichier:
            return
        with self.cond:
            if self.sale:
                return  # l'enregistrement s'occupera du conflit
            try:
                nouveau = self.depot.chemin_reel(self.dossier, self.chemin).read_bytes().decode("utf-8", "replace")
            except OSError:
                return
            nouveau16 = nouveau.lstrip("\ufeff").encode("utf-16-le", "surrogatepass")
            if nouveau16 != self.texte:
                self.historique.append((ot_difference(self.texte, nouveau16), "serveur"))
                self.texte = nouveau16
            self.version_fichier = e["version"]
            self.cond.notify_all()


class Editions:
    def __init__(self):
        self.verrou = threading.Lock()
        self.docs: dict = {}  # id -> DocEdition
        self.par_cle: dict = {}
        threading.Thread(target=self._boucle, daemon=True).start()

    def ouvrir(self, cle, depot, dossier, chemin, acces) -> DocEdition:
        with self.verrou:
            doc = self.par_cle.get(cle)
            if doc is None:
                doc = DocEdition(cle, depot, dossier, chemin, acces)
                self.docs[doc.id] = doc
                self.par_cle[cle] = doc
            return doc

    def _boucle(self):
        while True:
            time.sleep(1)
            for doc in list(self.docs.values()):
                try:
                    doc.enregistrer()
                    doc.suivre_fichier()
                except Exception as e:  # un fichier en erreur ne bloque pas les autres
                    print(f"Édition de {doc.chemin} : {e}", file=sys.stderr)
                with doc.cond:
                    vide = not any(p["vu"] > time.time() - 120 for p in doc.presences.values())
                if vide and not doc.sale:
                    with self.verrou:
                        self.docs.pop(doc.id, None)
                        if self.par_cle.get(doc.cle) is doc:
                            del self.par_cle[doc.cle]


EDITIONS: Editions | None = None


def editions() -> Editions:
    global EDITIONS
    if EDITIONS is None:
        EDITIONS = Editions()
    return EDITIONS


class Gestionnaire(BaseHTTPRequestHandler):
    depot: Depot = None  # rempli au démarrage
    config: Config = None
    server_version = "SyncMaison/1.0"
    protocol_version = "HTTP/1.1"

    echecs: dict = {}  # IP -> heures des essais de clé ratés (anti-devinette)
    verrou_echecs = threading.Lock()

    def log_message(self, format, *args):  # journal plus discret, sans le détail des requêtes
        texte = re.sub(r"/p/[A-Za-z0-9_-]+", "/p/…", format % args)
        texte = re.sub(r"([?&](t|client)=)[^& \"]+", r"\1…", texte)
        sys.stderr.write("%s %s\n" % (self.address_string(), texte))

    def end_headers(self):
        # Vie privée et sécurité sur toutes les réponses.
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def _ip(self):
        ip = ipaddress.ip_address(self.client_address[0])
        return ip.ipv4_mapped or ip if ip.version == 6 else ip

    def _a_la_maison(self) -> bool:
        """Réseau local, la machine elle-même, ou Tailscale/VPN (100.64.0.0/10)."""
        ip = self._ip()
        return ip.is_private or ip.is_loopback or ip in ipaddress.ip_network("100.64.0.0/10")

    def _trop_d_echecs(self) -> bool:
        with self.verrou_echecs:
            maintenant = time.time()
            liste = [t for t in self.echecs.get(str(self._ip()), []) if maintenant - t < 600]
            self.echecs[str(self._ip())] = liste
            return len(liste) >= 30

    def _noter_echec(self):
        with self.verrou_echecs:
            self.echecs.setdefault(str(self._ip()), []).append(time.time())
            if len(self.echecs) > 10000:  # ne grossit jamais sans fin
                self.echecs.clear()

    # -- réponses -------------------------------------------------------------
    def _json(self, statut, donnees):
        corps = json.dumps(donnees, ensure_ascii=False).encode()
        self.send_response(statut)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(corps)))
        self.end_headers()
        self.wfile.write(corps)

    def _vider_corps(self):
        """Lit ce qui reste du corps de la requête (déjà lu en partie ou non)."""
        if isinstance(self.rfile, _CorpsLimite):
            return self.rfile.vider()
        longueur = int(self.headers.get("Content-Length") or 0)
        while longueur > 0:
            bloc = self.rfile.read(min(TAILLE_BLOC, longueur))
            if not bloc:
                break
            longueur -= len(bloc)

    def _appareil(self) -> str | None:
        entete = self.headers.get("Authorization", "")
        if not entete.startswith("Bearer "):
            return None
        empreinte = hacher_jeton(entete[7:].strip())
        appareil = lire_appareils(self.config.appareils).get(empreinte)
        if appareil is None:
            s = SESSIONS_WEB.get(empreinte)
            if s and s[1] >= time.time() and s[0] in lire_appareils(self.config.appareils).values():
                return s[0]
        return appareil

    def _route(self):
        url = urlparse(self.path)
        parties = [unquote(p) for p in url.path.strip("/").split("/") if p]
        params = {k: v[0] for k, v in parse_qs(url.query).items()}
        return parties, params

    def _appareil_dav(self) -> str | None:
        """Jeton de l'appareil en « Bearer », ou en mot de passe (Basic, nom d'utilisateur au choix)."""
        entete = self.headers.get("Authorization", "")
        if entete.startswith("Basic "):
            try:
                mdp = base64.b64decode(entete[6:].strip()).decode().split(":", 1)[1]
            except (ValueError, IndexError, UnicodeDecodeError):
                return None
            return lire_appareils(self.config.appareils).get(hacher_jeton(mdp.strip()))
        return self._appareil()

    def _choisir_espace(self, appareil: str) -> bool:
        """Chaque requête travaille dans le dossier de l'utilisateur de l'appareil."""
        nom = utilisateur_de(self.config, appareil)
        try:
            self.depot, self.dav = self.espaces.pour_utilisateur(nom)
        except (OSError, sqlite3.Error) as e:
            print(f"Espace de {appareil} ({nom}) indisponible : {e}", file=sys.stderr)
            return False
        self.utilisateur = nom
        return True

    def _traiter(self, methode):
        try:
            longueur = max(0, int(self.headers.get("Content-Length") or 0))
        except ValueError:
            longueur = 0
        brut = self.rfile.f if isinstance(self.rfile, _CorpsLimite) else self.rfile
        self.rfile = _CorpsLimite(brut, longueur)
        parties, params = self._route()
        # Sans HTTPS, rien ne doit passer en clair sur Internet : seulement la maison.
        if not self.config.certificat and not self._a_la_maison():
            self._vider_corps()
            return self._json(HTTPStatus.FORBIDDEN, {"erreur": "HTTPS requis hors de la maison"})
        if self._trop_d_echecs():
            self._vider_corps()
            return self._json(HTTPStatus.TOO_MANY_REQUESTS, {"erreur": "trop d'essais, attends 10 minutes"})
        if parties[:1] == ["admin"]:
            return self._admin(methode, parties[1:])
        if parties[:1] == ["dav"] or parties[:1] == [".well-known"]:
            if parties[:1] == [".well-known"]:
                self._vider_corps()
                self.send_response(HTTPStatus.MOVED_PERMANENTLY)
                self.send_header("Location", "/dav/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            appareil = self._appareil_dav()
            if appareil is None or not self._choisir_espace(appareil):
                if self.headers.get("Authorization"):
                    self._noter_echec()
                self._vider_corps()
                self.send_response(HTTPStatus.UNAUTHORIZED)
                self.send_header("WWW-Authenticate", 'Basic realm="SyncMaison"')
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            try:
                return GestionDav(self, self.dav, "/dav/").traiter(methode, parties[1:])
            except ValueError:
                return self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"erreur": "trop gros"})
        if methode not in ("GET", "PUT", "POST", "DELETE"):
            self._vider_corps()
            return self._json(HTTPStatus.METHOD_NOT_ALLOWED, {"erreur": "méthode non permise"})
        if methode == "GET" and parties in ([], ["etat.html"]):
            # La page d'état n'est visible que depuis la maison (réseau local).
            if self._a_la_maison():
                return self._page_etat()
            return self._json(HTTPStatus.NOT_FOUND, {"erreur": "introuvable"})
        if methode == "GET" and parties == ["relier"]:
            return self._page_relier()
        if methode == "GET" and parties[:1] == ["app"]:
            return self._app_web(parties[1:])
        if methode == "GET" and len(parties) == 2 and parties[0] == "profil" and parties[1].endswith(".mobileconfig"):
            with VERROU_PROFILS:
                entree = PROFILS.pop(parties[1][:-len(".mobileconfig")], None)
            if not entree or entree[0] < time.time():
                return self._json(HTTPStatus.NOT_FOUND, {"erreur": "lien expiré, recommence depuis l'app"})
            return self._envoyer_octets(entree[1], "application/x-apple-aspen-config",
                                        {"Content-Disposition": 'attachment; filename="SyncMaison.mobileconfig"'})
        if parties[:1] == ["p"] and methode in ("GET", "POST"):
            try:
                return self._lien_public(methode, parties[1:], params)
            except (ValueError, KeyError, CheminInvalide) as e:
                return self._json(HTTPStatus.NOT_FOUND, {"erreur": str(e) or "introuvable"})
        if methode == "GET" and parties == ["ca.pem"] and self.config.ca:
            return self._envoyer_octets(self.config.ca.read_bytes(), "application/x-pem-file")
        if not parties or parties[0] != "api":
            self._vider_corps()
            return self._json(HTTPStatus.NOT_FOUND, {"erreur": "introuvable"})
        if parties == ["api", "appairage"] and methode == "POST":
            longueur = int(self.headers.get("Content-Length") or 0)
            if longueur > 1024:
                return self._json(HTTPStatus.BAD_REQUEST, {"erreur": "trop gros"})
            try:
                code = str(json.loads(self.rfile.read(longueur) or b"{}").get("code", ""))
            except (ValueError, AttributeError):
                return self._json(HTTPStatus.BAD_REQUEST, {"erreur": "requête invalide"})
            return self._json(*self.appairage.utiliser(code))
        if parties == ["api", "certificat"] and methode == "GET":
            # Public : permet à l'appareil de vérifier l'empreinte reçue avec le code de jumelage.
            ca = self.config.ca.read_text() if self.config.ca else ""
            return self._json(HTTPStatus.OK, {"ca": ca, "empreinte": empreinte_serveur(self.config)})
        appareil = self._appareil()
        if appareil is None or not self._choisir_espace(appareil):
            if self.headers.get("Authorization"):
                self._noter_echec()
            self._vider_corps()
            return self._json(HTTPStatus.UNAUTHORIZED, {"erreur": "jeton invalide"})
        self.depot.noter_activite(appareil)
        try:
            return self._api(methode, parties[1:], params, appareil)
        except CheminInvalide:
            self._vider_corps()
            return self._json(HTTPStatus.BAD_REQUEST, {"erreur": "chemin invalide"})
        except (ValueError, KeyError) as e:
            self._vider_corps()
            return self._json(HTTPStatus.BAD_REQUEST, {"erreur": str(e)})
        except (BrokenPipeError, ConnectionResetError):
            raise
        except Exception as e:  # erreur inattendue : un message clair plutôt qu'une connexion coupée
            import traceback
            traceback.print_exc()
            self.close_connection = True
            try:
                return self._json(HTTPStatus.INTERNAL_SERVER_ERROR,
                                  {"erreur": f"erreur du serveur : {e.__class__.__name__}: {e}"})
            except OSError:
                pass

    def _api_restaurer(self, methode, p, params, appareil):
        """GET /api/restaurer?dossier=&quand= : ce qui changerait. POST {dossier, quand, retirer_nouveaux} : le fait
        (en arrière-plan). GET /api/restaurer/etat : où on en est."""
        d = self.depot
        if p == ["etat"] and methode == "GET":
            return self._json(HTTPStatus.OK, getattr(d, "etat_restauration", None) or {"etat": "rien"})
        if p:
            return self._json(HTTPStatus.NOT_FOUND, {"erreur": "introuvable"})
        if methode == "GET":
            try:
                quand = float(params.get("quand", ""))
            except ValueError:
                return self._json(HTTPStatus.BAD_REQUEST, {"erreur": "date invalide"})
            dossier = params.get("dossier", "")
            if not d.dossier_valide(dossier):
                return self._json(HTTPStatus.BAD_REQUEST, {"erreur": "dossier inconnu"})
            return self._json(HTTPStatus.OK, d.restaurer(dossier, quand, essai=True))
        if methode != "POST":
            return self._json(HTTPStatus.METHOD_NOT_ALLOWED, {"erreur": "méthode non permise"})
        longueur = int(self.headers.get("Content-Length") or 0)
        if longueur > 4096:
            raise ValueError("trop gros")
        try:
            donnees = json.loads(self.rfile.read(longueur) or b"{}")
            dossier, quand = str(donnees["dossier"]), float(donnees["quand"])
        except (ValueError, KeyError, TypeError):
            return self._json(HTTPStatus.BAD_REQUEST, {"erreur": "JSON invalide"})
        if not d.dossier_valide(dossier):
            return self._json(HTTPStatus.BAD_REQUEST, {"erreur": "dossier inconnu"})
        etat = getattr(d, "etat_restauration", None)
        if etat and etat.get("etat") == "en_cours":
            return self._json(HTTPStatus.CONFLICT, {"erreur": "une remise en état est déjà en cours"})
        etat = {"etat": "en_cours", "dossier": dossier, "quand": quand, "fait": 0, "total": 0, "par": appareil}
        d.etat_restauration = etat

        def travail():
            try:
                etat["bilan"] = d.restaurer(dossier, quand, bool(donnees.get("retirer_nouveaux")),
                                            progres=lambda f, t: etat.update(fait=f, total=t))
                etat["etat"] = "fini"
            except Exception as e:  # noqa: BLE001 - rapporté à l'app
                etat.update(etat="erreur", erreur=f"{e.__class__.__name__}: {e}")
        threading.Thread(target=travail, daemon=True).start()
        return self._json(HTTPStatus.ACCEPTED, etat)

    def _api(self, methode, p, params, appareil):
        d = self.depot
        if p == ["profil-apple"] and methode == "POST":
            # Lien à usage unique (5 min) : Safari doit ouvrir le profil par une vraie adresse.
            jeton = self.headers.get("Authorization", "")[7:].strip()
            corps = self._profil_apple(appareil, jeton)
            ident = secrets.token_urlsafe(24)
            with VERROU_PROFILS:
                for k in [k for k, v in PROFILS.items() if v[0] < time.time()]:
                    del PROFILS[k]
                PROFILS[ident] = (time.time() + 300, corps)
            return self._json(HTTPStatus.OK, {"url": f"/profil/{ident}.mobileconfig"})
        if p == ["moi"] and methode == "GET":
            return self._json(HTTPStatus.OK, {"appareil": appareil, "utilisateur": self.utilisateur,
                                           "dossiers": DOSSIERS, "version": VERSION, "chiffrement": d.chiffre(),
                                           "fonctions": ["partages", "coffres", "liens", "delta", "edition",
                                                         "chiffrement", "restaurer"]})
        if p and p[0] == "chiffrement":
            return self._api_chiffrement(methode, p[1:], appareil)
        if p and p[0] == "restaurer":
            return self._api_restaurer(methode, p[1:], params, appareil)
        if p == ["partages"] and methode == "GET":
            return self._json(HTTPStatus.OK, {"partages": [
                {"id": i, "nom": v["nom"], "membres": v.get("membres", [])}
                for i, v in sorted(partages_de(self.config, self.utilisateur).items())]})
        if p and p[0] == "liens":
            return self._api_liens(methode, p[1:], appareil)
        if p and p[0] == "edition":
            return self._api_edition(methode, p[1:], params, appareil)
        if p == ["session-web"] and methode == "POST":
            # Ouvre l'app web dans le navigateur de l'ordinateur sans recopier de jeton (12 h).
            jeton = secrets.token_urlsafe(32)
            with VERROU_SESSIONS:
                for k in [k for k, v in SESSIONS_WEB.items() if v[1] < time.time()]:
                    del SESSIONS_WEB[k]
                SESSIONS_WEB[hacher_jeton(jeton)] = (appareil, time.time() + 12 * 3600)
            return self._json(HTTPStatus.OK, {"jeton": jeton, "url": "/app#w=" + jeton})

        # /api/mises-a-jour[/pc|/android]
        if p and p[0] == "mises-a-jour" and methode == "GET":
            maj = meilleure_maj(self.config)
            if len(p) == 1:
                return self._json(HTTPStatus.OK, {
                    "serveur": VERSION,
                    "pc": {"version": maj["pc"], "taille": maj["fichier"].stat().st_size} if maj else None,
                    "android": {"version": maj["android"], "code": maj["code_android"]}
                    if maj and maj["apk"] and maj["code_android"] else None})
            if maj and p[1:] == ["pc"]:
                return self._envoyer_flux(open(maj["fichier"], "rb"), "application/zip")
            if maj and maj["apk"] and p[1:] == ["android"]:
                z = zipfile.ZipFile(maj["fichier"])
                return self._envoyer_flux(z.open(maj["apk"]), "application/vnd.android.package-archive",
                                          z.getinfo(maj["apk"]).file_size, z)
            return self._json(HTTPStatus.NOT_FOUND, {"erreur": "aucune mise à jour sur le NAS"})

        # /api/dossiers/<dossier>/...
        if len(p) >= 3 and p[0] == "dossiers":
            d, dossier = self._depot_dossier(p[1])
            if dossier in DOSSIERS and d is self.depot and d.chiffre():
                # Chiffrement complet : seulement les apps qui chiffrent elles-mêmes (PC, Android, app iPhone 1.19.3).
                if self.headers.get("X-Chiffrement") != "1":
                    self._vider_corps()
                    return self._json(HTTPStatus.UPGRADE_REQUIRED, {
                        "erreur": "chiffrement actif : ces fichiers s'ouvrent seulement dans l'app SyncMaison à jour"})
                if methode == "PUT" and not self.headers.get("X-Meta"):
                    self._vider_corps()
                    return self._json(HTTPStatus.FORBIDDEN, {"erreur": "chiffrement actif : fichier en clair refusé"})
            if p[2] == "changements" and methode == "GET":
                return self._json(HTTPStatus.OK, d.changements(dossier, int(params.get("depuis", 0))))
            if p[2] == "entree" and methode == "GET":
                chemin = nettoyer_chemin(params["chemin"])
                return self._json(HTTPStatus.OK, {"entree": d.entree(dossier, chemin)})
            if p[2] == "fichier":
                chemin = nettoyer_chemin(params["chemin"])
                if methode == "GET":
                    return self._envoyer_fichier(dossier, chemin, d)
                if methode == "PUT":
                    base = int(params.get("base", 0))
                    conflit = d.verifier_base(dossier, chemin, base)
                    if conflit:  # on évite de recevoir un gros fichier pour rien
                        self._vider_corps()
                        return self._json(HTTPStatus.CONFLICT, {"erreur": "conflit", "actuel": conflit})
                    longueur = int(self.headers["Content-Length"])
                    mtime = float(params["mtime"]) if "mtime" in params else None
                    statut, rep = d.recevoir_fichier(dossier, chemin, base, mtime, params.get("hash"),
                                                     self.rfile, longueur, appareil, self._meta())
                    return self._json(statut, rep)
                if methode == "DELETE":
                    statut, rep = d.supprimer_fichier(dossier, chemin, int(params.get("base", 0)), appareil)
                    return self._json(statut, rep)
            if p[2] == "blocs" and methode == "GET":
                chemin = nettoyer_chemin(params["chemin"])
                b = d.blocs(dossier, chemin)
                return self._json(HTTPStatus.OK if b else HTTPStatus.NOT_FOUND, b or {"erreur": "fichier absent"})
            if p[2] == "delta" and methode == "PUT":
                chemin = nettoyer_chemin(params["chemin"])
                longueur = int(self.headers["Content-Length"])
                mtime = float(params["mtime"]) if "mtime" in params else None
                statut, rep = d.recevoir_delta(dossier, chemin, int(params.get("base", 0)), mtime,
                                               params.get("hash"), self.rfile, longueur, appareil, self._meta())
                return self._json(statut, rep)

        # /api/reglages : réglages de cet utilisateur gardés par le Pi (ex. tri des photos)
        if p == ["reglages"] and methode == "GET":
            return self._json(HTTPStatus.OK, {"tri": d.reglage("tri", "pays"), "tri_serveur": self.config.tri})
        if p == ["reglages"] and methode == "PUT":
            longueur = int(self.headers.get("Content-Length") or 0)
            if longueur > 4096:
                raise ValueError("trop gros")
            try:  # corps déjà lu : on répond nous-mêmes (sinon _vider_corps attendrait pour rien)
                donnees = json.loads(self.rfile.read(longueur) or b"{}")
            except ValueError:
                return self._json(HTTPStatus.BAD_REQUEST, {"erreur": "JSON invalide"})
            if not isinstance(donnees, dict) or donnees.get("tri", "pays") not in ("pays", "region", "non"):
                return self._json(HTTPStatus.BAD_REQUEST, {"erreur": "tri : pays, region ou non"})
            if "tri" in donnees:
                d.regler("tri", donnees["tri"])
            return self._json(HTTPStatus.OK, {"tri": d.reglage("tri", "pays"), "tri_serveur": self.config.tri})

        # /api/objets/<espace>[/<cle>]
        if len(p) >= 2 and p[0] == "objets" and p[1] in ESPACES_OBJETS:
            if len(p) == 2 and methode == "GET":
                return self._json(HTTPStatus.OK, {"objets": d.lister_objets(p[1])})
            if len(p) == 3 and methode == "GET":
                # ?apres=VERSION&attendre=SECONDES : attend un changement (presse-papier en direct)
                o = d.attendre_objet(p[1], p[2], int(params.get("apres", -1)), float(params.get("attendre", 0)))
                return self._json(HTTPStatus.OK, o or {"cle": p[2], "version": 0, "contenu": ""})
            if len(p) == 3 and methode == "PUT":
                longueur = int(self.headers.get("Content-Length") or 0)
                if longueur > 16 * 1024 * 1024:
                    raise ValueError("objet trop gros")
                if p[1] == "coffres" and (not RE_COFFRE.match(p[2]) or longueur > 65536):
                    raise ValueError("coffre invalide")
                if p[1] == "profil":
                    if not RE_OBJET_PROFIL.match(p[2]) or longueur > 16384:
                        raise ValueError("objet de profil invalide")
                    # Un appareil ne peut demander l'accès que pour lui-même.
                    if p[2].startswith("demande-") and p[2] != "demande-" + ident_appareil(appareil):
                        raise ValueError("demande pour un autre appareil")
                contenu = self.rfile.read(longueur)
                statut, rep = d.ecrire_objet(p[1], p[2], int(params.get("base", 0)), contenu, appareil)
                return self._json(statut, rep)

        # /api/apps/evenements
        if p == ["apps", "evenements"]:
            if methode == "GET":
                return self._json(HTTPStatus.OK, {"evenements": d.evenements_apps(int(params.get("depuis", 0)))})
            if methode == "POST":
                longueur = int(self.headers.get("Content-Length") or 0)
                apps = json.loads(self.rfile.read(longueur) or b"[]")
                return self._json(HTTPStatus.OK, {"ids": d.ajouter_evenements_apps(appareil, apps)})

        self._vider_corps()
        return self._json(HTTPStatus.NOT_FOUND, {"erreur": "introuvable"})

    def _envoyer_flux(self, f, type_, taille=None, a_fermer=None):
        try:
            if taille is None:
                taille = os.fstat(f.fileno()).st_size
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", type_)
            self.send_header("Content-Length", str(taille))
            self.end_headers()
            shutil.copyfileobj(f, self.wfile, TAILLE_BLOC)
        finally:
            f.close()
            if a_fermer is not None:
                a_fermer.close()

    # -- liens de partage ----------------------------------------------------
    def _lire_json(self, maximum=65536):
        longueur = int(self.headers.get("Content-Length") or 0)
        if longueur > maximum:
            raise ValueError("trop gros")
        try:
            donnees = json.loads(self.rfile.read(longueur) or b"{}")
        except ValueError:
            raise ValueError("JSON invalide")
        if not isinstance(donnees, dict):
            raise ValueError("JSON invalide")
        return donnees

    def _api_chiffrement(self, methode, p, appareil):
        """Chiffrement complet de cet utilisateur : état, activation, purge de l'ancien mode."""
        d = self.depot
        if p == [] and methode == "GET":
            if d.chiffre():
                assurer_partage_maj(self.config, self.utilisateur)
            return self._json(HTTPStatus.OK, {"actif": d.chiffre(),
                                           "cle": d.lire_objet("profil", "cle") is not None})
        if p == [] and methode == "PUT":
            q = self._lire_json(4096)
            actif = bool(q.get("actif"))
            if actif and d.lire_objet("profil", "cle") is None:
                raise ValueError("crée d'abord la clé de secours (objet profil/cle)")
            d.regler("chiffrement", "oui" if actif else "non")
            if actif:
                assurer_partage_maj(self.config, self.utilisateur)
            print(f"{appareil} : chiffrement complet {'activé' if actif else 'désactivé'} pour {self.utilisateur}",
                  flush=True)
            # Contacts et calendriers : chiffrés (ou non) au repos sur le stockage, sans faire attendre l'app.
            self.dav.convertir_en_fond()
            return self._json(HTTPStatus.OK, {"actif": d.chiffre()})
        if p == ["purger"] and methode == "POST":
            q = self._lire_json(4096)
            dossier = str(q.get("dossier", ""))
            if dossier not in DOSSIERS:
                raise ValueError("dossier inconnu")
            n = d.purger_mode(dossier, garder_chiffres=d.chiffre())
            print(f"{appareil} : {n} fichier(s) de l'ancien mode effacés dans {dossier}", flush=True)
            return self._json(HTTPStatus.OK, {"effaces": n})
        self._vider_corps()
        return self._json(HTTPStatus.NOT_FOUND, {"erreur": "introuvable"})

    def _api_liens(self, methode, p, appareil):
        if p == [] and methode == "GET":
            return self._json(HTTPStatus.OK, {"liens": self.liens.de(self.utilisateur)})
        if p == [] and methode == "POST":
            q = self._lire_json()
            depot, dossier = self._depot_dossier(str(q.get("dossier", "")))
            entier = bool(q.get("dossier_entier"))
            chemin = str(q.get("chemin") or "").strip("/")
            chiffre = bool(RE_COFFRE.match(str(q.get("dossier", "")))) or (dossier in DOSSIERS and depot is self.depot
                                                                            and depot.chiffre())
            if entier:
                if chiffre:
                    raise ValueError("un dossier de coffre ne se partage pas par lien (seulement un fichier)")
                if chemin:
                    nettoyer_chemin(chemin)
            else:
                chemin = nettoyer_chemin(chemin)
                e = depot.entree(dossier, chemin)
                if e is None or e["supprime"]:
                    return self._json(HTTPStatus.NOT_FOUND, {"erreur": "fichier absent"})
            mdp = q.get("mot_de_passe") or None
            if mdp is not None and (not isinstance(mdp, str) or len(mdp) > 200):
                raise ValueError("mot de passe invalide")
            jeton, expire = self.liens.creer(self.utilisateur, str(q["dossier"]), chemin, entier,
                                             int(q.get("jours") or 7), mdp, int(q.get("max") or 0), appareil, chiffre)
            return self._json(HTTPStatus.OK, {"url": "/p/" + jeton, "expire": expire, "chiffre": chiffre})
        if len(p) == 1 and methode == "DELETE":
            ok = self.liens.retirer(self.utilisateur, p[0])
            return self._json(HTTPStatus.OK if ok else HTTPStatus.NOT_FOUND, {"retire": ok})
        self._vider_corps()
        return self._json(HTTPStatus.NOT_FOUND, {"erreur": "introuvable"})

    def _lien_public(self, methode, p, params):
        """/p/<jeton>[/infos|/acces|/fichier] : sans compte, protégé par le jeton (et le mot de passe)."""
        lien = self.liens.trouver(p[0]) if p else None
        if lien is None:
            self._vider_corps()
            self._noter_echec()
            return self._json(HTTPStatus.NOT_FOUND, {"erreur": "lien expiré ou inconnu"})
        if len(p) == 1 and methode == "GET":
            entetes = {"Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; "
                       "style-src 'unsafe-inline'; connect-src 'self'; img-src data: blob:; frame-ancestors 'none'"}
            return self._envoyer_octets((DOSSIER_WEB / "lien.html").read_bytes(), "text/html; charset=utf-8", entetes)
        if len(p) == 2 and p[1] == "acces" and methode == "POST":
            q = self._lire_json(4096)
            if lien["mdp"] and not verifier_mdp(str(q.get("mot_de_passe") or ""), lien["mdp"]):
                self._noter_echec()
                return self._json(HTTPStatus.UNAUTHORIZED, {"erreur": "mot de passe incorrect", "mdp": True})
            return self._json(HTTPStatus.OK, self._infos_lien(lien, self.liens.ticket(lien["id"])))
        if len(p) == 2 and p[1] == "infos" and methode == "GET":
            if lien["mdp"]:
                return self._json(HTTPStatus.OK, {"mdp": True, "expire": lien["expire"]})
            return self._json(HTTPStatus.OK, self._infos_lien(lien, self.liens.ticket(lien["id"])))
        if len(p) == 2 and p[1] == "fichier" and methode == "GET":
            if not self.liens.ticket_valide(params.get("t", ""), lien["id"]):
                return self._json(HTTPStatus.UNAUTHORIZED, {"erreur": "accès expiré, rouvre le lien"})
            depot, dossier = self._depot_du_lien(lien)
            if lien["est_dossier"]:
                chemin = nettoyer_chemin(params.get("chemin", ""))
                if lien["chemin"] and not chemin.startswith(lien["chemin"] + "/"):
                    return self._json(HTTPStatus.NOT_FOUND, {"erreur": "fichier absent"})
            else:
                chemin = lien["chemin"]
            if "Range" not in self.headers or self.headers.get("Range", "").startswith("bytes=0-"):
                if not self.liens.compter(lien["id"]):
                    return self._json(HTTPStatus.GONE, {"erreur": "nombre de téléchargements atteint"})
            nom = "fichier.chiffre" if lien["chiffre"] else PurePosixPath(chemin).name
            return self._envoyer_fichier(dossier, chemin, depot, telecharger_nom=nom)
        self._vider_corps()
        return self._json(HTTPStatus.NOT_FOUND, {"erreur": "introuvable"})

    def _depot_du_lien(self, lien):
        if RE_PARTAGE.match(lien["dossier"]):
            p = partages_de(self.config, lien["utilisateur"])
            depot = self.espaces.pour_partage(lien["dossier"]) if lien["dossier"] in p else None
            if depot is None:
                raise ValueError("dossier partagé retiré")
            return depot, "partage"
        depot, _dav = self.espaces.pour_utilisateur(lien["utilisateur"])
        return depot, lien["dossier"]

    def _infos_lien(self, lien, ticket) -> dict:
        depot, dossier = self._depot_du_lien(lien)
        infos = {"ticket": ticket, "expire": lien["expire"], "chiffre": bool(lien["chiffre"]),
                 "dossier_entier": bool(lien["est_dossier"]), "restants": (lien["max"] - lien["nb"]) if lien["max"] else None}
        if lien["est_dossier"]:
            prefixe = lien["chemin"] + "/" if lien["chemin"] else ""
            infos["nom"] = PurePosixPath(lien["chemin"]).name if lien["chemin"] else NOMS_DOSSIERS.get(
                lien["dossier"], lien_nom_partage(self.config, lien["dossier"]))
            infos["fichiers"] = sorted(({"chemin": e["chemin"], "taille": e["taille"]}
                                        for e in depot.fichiers_vivants(dossier)
                                        if e["chemin"].startswith(prefixe)), key=lambda e: e["chemin"])[:5000]
        else:
            e = depot.entree(dossier, lien["chemin"])
            if e is None or e["supprime"]:
                raise ValueError("fichier retiré")
            infos["nom"] = "" if lien["chiffre"] else PurePosixPath(lien["chemin"]).name
            infos["taille"] = e["taille"]
        return infos

    # -- édition à plusieurs -------------------------------------------------------
    def _api_edition(self, methode, p, params, appareil):
        if p == ["ouvrir"] and methode == "POST":
            q = self._lire_json(4096)
            ident = str(q.get("dossier", ""))
            if RE_COFFRE.match(ident) or (ident in DOSSIERS and self.depot.chiffre()):
                raise ValueError("un fichier chiffré : le serveur ne peut pas l'ouvrir")
            depot, dossier = self._depot_dossier(ident)
            chemin = nettoyer_chemin(str(q.get("chemin", "")))
            espace = ("p:" + ident) if RE_PARTAGE.match(ident) else ("u:" + self.utilisateur)
            try:
                doc = editions().ouvrir((espace, dossier, chemin), depot, dossier, chemin, espace)
            except FileNotFoundError:
                return self._json(HTTPStatus.NOT_FOUND, {"erreur": "fichier absent"})
            client = secrets.token_hex(6)
            return self._json(HTTPStatus.OK, {**doc.etat(), "client": client, "utilisateur": self.utilisateur})
        if len(p) == 2:
            doc = editions().docs.get(p[0])
            if doc is None or not self._peut_editer(doc):
                self._vider_corps()
                return self._json(HTTPStatus.NOT_FOUND, {"erreur": "document fermé, rouvre-le"})
            if p[1] == "op" and methode == "POST":
                q = self._lire_json(4 * TAILLE_MAX_EDITION)
                if not isinstance(q.get("op"), list):
                    raise ValueError("opération invalide")
                rev = doc.recevoir(str(q.get("client", ""))[:20], int(q.get("rev", -1)), q["op"])
                return self._json(HTTPStatus.OK, {"rev": rev})
            if p[1] == "attendre" and methode == "GET":
                curseur = params.get("curseur")
                curseur = [int(x) for x in curseur.split(",")[:2]] if curseur and re.fullmatch(r"\d+(,\d+)?", curseur) else None
                nom = params.get("nom") or self.utilisateur
                return self._json(HTTPStatus.OK, doc.attendre(params.get("client", "")[:20], int(params.get("rev", 0)),
                                                              nom, curseur, float(params.get("attendre", 20))))
            if p[1] == "enregistrer" and methode == "POST":
                self._vider_corps()
                return self._json(HTTPStatus.OK, {"enregistre": doc.enregistrer(force=True)})
        self._vider_corps()
        return self._json(HTTPStatus.NOT_FOUND, {"erreur": "introuvable"})

    def _peut_editer(self, doc) -> bool:
        if doc.acces.startswith("p:"):
            return doc.acces[2:] in partages_de(self.config, self.utilisateur)
        return doc.acces == "u:" + self.utilisateur

    def _depot_dossier(self, ident: str):
        """(Depot, dossier) : un dossier de l'utilisateur, un de ses coffres ou un dossier partagé."""
        if RE_PARTAGE.match(ident):
            if ident not in partages_de(self.config, self.utilisateur):
                raise ValueError("dossier inconnu")
            depot = self.espaces.pour_partage(ident)
            if depot is None:
                raise ValueError("dossier inconnu")
            return depot, "partage"
        if not self.depot.dossier_valide(ident):
            raise ValueError("dossier inconnu")
        return self.depot, ident

    def _meta(self) -> str | None:
        """Nom chiffré d'un fichier de coffre (base64), opaque pour le serveur."""
        m = self.headers.get("X-Meta")
        if not m:
            return None
        if len(m) > 8192 or not re.fullmatch(r"[A-Za-z0-9_=-]+", m):
            raise ValueError("X-Meta invalide")
        return m

    def _envoyer_fichier(self, dossier, chemin, depot=None, telecharger_nom: str | None = None):
        depot = depot or self.depot
        with depot.verrou:
            entree = depot.entree(dossier, chemin)
            reel = depot.chemin_reel(dossier, chemin)
            try:
                f = open(reel, "rb") if entree and not entree["supprime"] else None
            except FileNotFoundError:
                f = None
        if f is None:
            return self._json(HTTPStatus.NOT_FOUND, {"erreur": "fichier absent"})
        with f:
            taille = os.fstat(f.fileno()).st_size
            debut, fin = 0, taille - 1
            plage = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", "").strip())
            if plage and taille:
                debut = int(plage.group(1))
                fin = min(int(plage.group(2)) if plage.group(2) else taille - 1, taille - 1)
                if debut > fin:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{taille}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.PARTIAL_CONTENT)
                self.send_header("Content-Range", f"bytes {debut}-{fin}/{taille}")
            else:
                self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(max(0, fin - debut + 1)))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("X-Version", str(entree["version"]))
            self.send_header("X-Hash", entree["hash"] or "")
            if telecharger_nom:
                from urllib.parse import quote
                self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(telecharger_nom))
            self.end_headers()
            f.seek(debut)
            restant = fin - debut + 1
            while restant > 0:
                morceau = f.read(min(TAILLE_BLOC, restant))
                if not morceau:
                    break
                self.wfile.write(morceau)
                restant -= len(morceau)

    def _page_relier(self):
        """Page ouverte en scannant le code QR de la Console Pi. Le code est après « # » :
        il n'est jamais envoyé au serveur ni gardé dans un journal. Le bouton ouvre l'app Android."""
        page = PAGE_RELIER
        for fr, trad in RELIER_TRADUCTIONS.get(langue_navigateur(self.headers.get("Accept-Language", "")), {}).items():
            page = page.replace(fr, trad)
        page = page.encode()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'")
        self.end_headers()
        self.wfile.write(page)

    def _envoyer_octets(self, corps: bytes, type_: str, entetes: dict | None = None, statut=HTTPStatus.OK):
        self.send_response(statut)
        self.send_header("Content-Type", type_)
        self.send_header("Content-Length", str(len(corps)))
        for k, v in (entetes or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(corps)

    # -- administration (seulement depuis l'ordinateur du serveur) -------------------
    def _admin(self, methode, p):
        """Page http(s)://localhost:8770/admin : relier des appareils sans Console Pi (Windows, Mac, Linux)."""
        hote = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
        if not self._ip().is_loopback or hote not in ("127.0.0.1", "localhost", "::1"):
            self._vider_corps()
            return self._json(HTTPStatus.NOT_FOUND, {"erreur": "introuvable"})
        if methode == "GET" and not p:
            page = (DOSSIER_WEB / "admin.html").read_text(encoding="utf-8").replace("@SECRET@", SECRET_ADMIN)
            return self._envoyer_octets(page.encode(), "text/html; charset=utf-8", {
                "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                                           "style-src 'unsafe-inline'; img-src 'self' data:"})
        # Une page d'un autre site ne peut pas envoyer cet en-tête (CORS) : protège contre le CSRF.
        if not secrets.compare_digest(self.headers.get("X-Admin", ""), SECRET_ADMIN):
            self._vider_corps()
            return self._json(HTTPStatus.FORBIDDEN, {"erreur": "refusé"})
        c = self.config
        if methode == "GET" and p == ["etat"]:
            utilisateurs = lire_utilisateurs(c)
            ip = adresse_principale()
            return self._json(HTTPStatus.OK, {
                "version": VERSION, "systeme": SYSTEME, "stockage": str(c.stockage),
                "adresse": f"{'https' if c.certificat else 'http'}://{ip}:{c.port}",
                "empreinte": empreinte_serveur(c),
                "utilisateurs": noms_utilisateurs(c),
                "partages": [{"id": i, "nom": v["nom"], "membres": v.get("membres", [])}
                             for i, v in sorted(lire_partages(c).items())],
                "appareils": [{"nom": n, "utilisateur": utilisateur_de(c, n, utilisateurs)}
                              for n in sorted(set(lire_appareils(c.appareils).values()))]})
        if methode != "POST":
            return self._json(HTTPStatus.METHOD_NOT_ALLOWED, {"erreur": "méthode non permise"})
        longueur = int(self.headers.get("Content-Length") or 0)
        try:
            corps = json.loads(self.rfile.read(min(longueur, 4096)) or b"{}")
            nom = str(corps.get("nom", "")).strip()
        except (ValueError, AttributeError):
            return self._json(HTTPStatus.BAD_REQUEST, {"erreur": "requête invalide"})
        try:
            if p == ["code"]:
                if not nom or len(nom) > 60 or "/" in nom:
                    raise SystemExit("Nom d'appareil invalide.")
                code = creer_code(c, nom, corps.get("utilisateur") or None, bool(corps.get("remplacer")))
                ip = adresse_principale()
                schema = "https" if c.certificat else "http"
                lien = f"{schema}://{ip}:{c.port}/relier#c={code}&l={ip}"
                if empreinte_serveur(c):
                    lien += "&e=" + empreinte_serveur(c)
                from qr import qr_svg
                return self._json(HTTPStatus.OK, {"code": code, "lien": lien, "qr": qr_svg(lien, 5)})
            if p == ["utilisateur"]:
                ajouter_utilisateur(c, nom)
                return self._json(HTTPStatus.OK, {"ok": True})
            if p == ["retirer"]:
                return self._json(HTTPStatus.OK, {"ok": retirer_appareil(c, nom)})
            membres = [str(m) for m in corps.get("membres", []) if isinstance(m, str)]
            if p == ["partage"]:
                return self._json(HTTPStatus.OK, {"id": creer_partage(c, nom, membres)})
            if p == ["partage-membres"]:
                regler_membres(c, str(corps.get("id", "")), membres)
                return self._json(HTTPStatus.OK, {"ok": True})
            if p == ["partage-retirer"]:
                return self._json(HTTPStatus.OK, {"ok": retirer_partage(c, str(corps.get("id", "")))})
        except ValueError as e:
            return self._json(HTTPStatus.CONFLICT, {"erreur": str(e)})
        except SystemExit as e:
            return self._json(HTTPStatus.CONFLICT, {"erreur": str(e)})
        return self._json(HTTPStatus.NOT_FOUND, {"erreur": "introuvable"})

    # -- app web (iPhone, iPad, tout navigateur) -------------------------------------
    def _app_web(self, p):
        fichiers = {(): ("app.html", "text/html; charset=utf-8"),
                    ("manifest.json",): ("manifest.json", "application/manifest+json"),
                    ("icone.png",): ("icone.png", "image/png"), ("icone.svg",): ("icone.svg", "image/svg+xml"),
                    ("editeur.html",): ("editeur.html", "text/html; charset=utf-8"),
                    ("ot.js",): ("ot.js", "text/javascript; charset=utf-8"),
                    ("chiffre.js",): ("chiffre.js", "text/javascript; charset=utf-8")}
        nom, type_ = fichiers.get(tuple(p), (None, None))
        if not nom or not (DOSSIER_WEB / nom).exists():
            return self._json(HTTPStatus.NOT_FOUND, {"erreur": "introuvable"})
        entetes = {}
        if nom in ("app.html", "editeur.html"):
            entetes["Content-Security-Policy"] = ("default-src 'self'; script-src 'self' 'unsafe-inline'; "
                                                  "style-src 'unsafe-inline'; img-src 'self' blob: data:; "
                                                  "media-src 'self' blob:; connect-src 'self'")
        return self._envoyer_octets((DOSSIER_WEB / nom).read_bytes(), type_, entetes)

    def _profil_apple(self, appareil: str, jeton: str) -> bytes:
        """Profil iPhone/iPad/Mac : certificat maison, contacts (CardDAV), agendas (CalDAV), icône de l'app."""
        import plistlib
        import uuid
        hote = self.headers.get("Host", "")
        m = re.fullmatch(r"(\[[0-9a-fA-F:]+\]|[A-Za-z0-9.\-]+)(?::(\d{1,5}))?", hote)
        if not m:
            raise ValueError("hôte invalide")
        nom_hote = m.group(1).strip("[]")
        port = int(m.group(2) or (443 if self.config.certificat else 80))
        ssl_ = bool(self.config.certificat)
        ident = "io.github.syncmaison." + re.sub(r"[^A-Za-z0-9]", "-", appareil)
        contenu = []

        def charge(type_, suffixe, **champs):
            contenu.append({"PayloadType": type_, "PayloadVersion": 1, "PayloadIdentifier": f"{ident}.{suffixe}",
                            "PayloadUUID": str(uuid.uuid4()), **champs})
        if self.config.ca:
            charge("com.apple.security.root", "certificat", PayloadDisplayName="Certificat SyncMaison",
                   PayloadContent=ssl.PEM_cert_to_DER_cert(self.config.ca.read_text()))
        dav = {"HostName": nom_hote, "Port": port, "PrincipalURL": "/dav/", "UseSSL": ssl_,
               "Username": appareil, "Password": jeton}
        charge("com.apple.carddav.account", "contacts", PayloadDisplayName="Contacts SyncMaison",
               CardDAVAccountDescription="SyncMaison", **{"CardDAV" + k: v for k, v in dav.items()})
        charge("com.apple.caldav.account", "agendas", PayloadDisplayName="Agendas SyncMaison",
               CalDAVAccountDescription="SyncMaison", **{"CalDAV" + k: v for k, v in dav.items()})
        schema = "https" if ssl_ else "http"
        clip = {"Label": "SyncMaison", "URL": f"{schema}://{hote}/app#j={jeton}", "IsRemovable": True,
                "FullScreen": True, "Precomposed": True}
        if (DOSSIER_WEB / "icone.png").exists():
            clip["Icon"] = (DOSSIER_WEB / "icone.png").read_bytes()
        charge("com.apple.webClip.managed", "app", PayloadDisplayName="App SyncMaison", **clip)
        return plistlib.dumps({
            "PayloadType": "Configuration", "PayloadVersion": 1, "PayloadIdentifier": ident,
            "PayloadUUID": str(uuid.uuid4()), "PayloadDisplayName": f"SyncMaison ({appareil})",
            "PayloadDescription": "Contacts, agendas et app SyncMaison. Tout reste sur ton serveur à la maison.",
            "PayloadOrganization": "SyncMaison", "PayloadRemovalDisallowed": False, "PayloadContent": contenu})

    def _page_etat(self):
        """Petite page web pour voir l'état depuis un navigateur."""
        r = self.depot.resume()
        lignes = "".join(
            f"<tr><td>{html.escape(n)}</td><td>{v['fichiers']}</td><td>{v['octets'] / 1e9:.2f} Go</td></tr>"
            for n, v in r["dossiers"].items())
        activite = "".join(
            f"<li>{html.escape(a)} : {time.strftime('%Y-%m-%d %H:%M', time.localtime(q))}</li>"
            for a, q in r["activite"].items()) or "<li>aucun appareil encore</li>"
        page = f"""<!doctype html><html lang="fr"><meta charset="utf-8">
<title>SyncMaison</title><style>body{{font-family:sans-serif;max-width:40em;margin:2em auto}}
td,th{{padding:.3em 1em;text-align:left}}</style>
<h1>SyncMaison</h1><h2>Dossiers</h2><table><tr><th>Dossier</th><th>Fichiers</th><th>Taille</th></tr>{lignes}</table>
<h2>Dernière activité des appareils</h2><ul>{activite}</ul></html>""".encode()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def do_GET(self):
        self._traiter("GET")

    def do_PUT(self):
        self._traiter("PUT")

    def do_POST(self):
        self._traiter("POST")

    def do_DELETE(self):
        self._traiter("DELETE")

    # Contacts et calendriers (CardDAV / CalDAV)
    def do_PROPFIND(self):
        self._traiter("PROPFIND")

    def do_PROPPATCH(self):
        self._traiter("PROPPATCH")

    def do_REPORT(self):
        self._traiter("REPORT")

    def do_OPTIONS(self):
        self._traiter("OPTIONS")

    def do_MKCOL(self):
        self._traiter("MKCOL")

    def do_MKCALENDAR(self):
        self._traiter("MKCALENDAR")

    def do_HEAD(self):
        self._traiter("HEAD")


# --------------------------------------------------------------------------
# Contacts et calendriers : petit serveur CardDAV / CalDAV (remplace Radicale)
# --------------------------------------------------------------------------
# Tout est rangé sur le NAS dans « Contacts et calendriers/<carnet ou agenda>/<fiche>.vcf|.ics ».
# Chaque appareil s'identifie avec son jeton (en mot de passe, n'importe quel nom d'utilisateur).
# Une fiche remplacée est gardée dans versions/, une fiche supprimée dans « Fichiers supprimés ».
import xml.etree.ElementTree as ET  # noqa: E402

DAV_DOSSIER = "Contacts et calendriers"
NS = {"d": "DAV:", "c": "urn:ietf:params:xml:ns:carddav", "a": "urn:ietf:params:xml:ns:caldav",
      "s": "http://calendarserver.org/ns/", "i": "http://apple.com/ns/ical/"}
for _p, _u in NS.items():
    ET.register_namespace({"d": "d", "c": "card", "a": "cal", "s": "cs", "i": "ical"}[_p], _u)
_NOM_SUR = re.compile(r"^[^/\\\x00]{1,200}$")


def _q(p: str, nom: str) -> str:
    return "{%s}%s" % (NS[p], nom)


MAGIQUE_REPOS = b"SMR1"  # fichier de contacts/calendrier chiffré au repos (clé gardée par le serveur)


def cle_repos(config: Config, utilisateur: str) -> bytes:
    """Clé du serveur pour chiffrer au repos (contacts, calendriers) : gardée dans le dossier système du
    serveur (/etc/syncmaison, AppData, Application Support), JAMAIS dans l'emplacement de stockage."""
    f = config.appareils.parent / "cle-repos.key"
    if not f.exists():
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(".cle-repos.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as sortie:
            sortie.write(secrets.token_bytes(32))
        try:
            os.link(tmp, f)  # ne remplace jamais une clé existante (elle chiffre déjà des fichiers)
            if config.appareils.exists():
                _meme_proprietaire(f, config.appareils)  # lancé avec sudo : le service doit pouvoir la lire
        except FileExistsError:
            pass
        finally:
            tmp.unlink(missing_ok=True)
    maitre = f.read_bytes()
    if len(maitre) != 32:
        raise RuntimeError(f"clé de chiffrement au repos invalide : {f}")
    return hmac_sha256(maitre, b"repos:" + utilisateur.encode())


def hmac_sha256(cle: bytes, donnees: bytes) -> bytes:
    import hmac
    return hmac.new(cle, donnees, hashlib.sha256).digest()


class DepotDav:
    def __init__(self, config: Config, chiffre=None, utilisateur: str = ""):
        self.config = config
        self.racine = config.stockage / DAV_DOSSIER
        self.racine.mkdir(parents=True, exist_ok=True)
        self.verrou = threading.Lock()
        self._chiffre = chiffre or (lambda: False)
        self.utilisateur = utilisateur or getattr(config, "utilisateur", "") or ""
        self._cle = None

    # -- chiffrement au repos (quand le chiffrement complet de l'utilisateur est activé) ------------
    # Les contacts et calendriers doivent rester lisibles par le serveur (CardDAV/CalDAV pour GNOME, iPhone,
    # Mac, Android) : ils ne sont pas chiffrés de bout en bout, mais le disque de stockage ne les voit
    # que chiffrés (AES-256-GCM, clé gardée hors du stockage).
    def _aes(self):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        if self._cle is None:
            self._cle = cle_repos(self.config, self.utilisateur)
        return AESGCM(self._cle)

    def _vers_disque(self, contenu: bytes) -> bytes:
        if not self._chiffre():
            return contenu
        n = secrets.token_bytes(12)
        return MAGIQUE_REPOS + n + self._aes().encrypt(n, contenu, MAGIQUE_REPOS)

    def _du_disque(self, brut: bytes) -> bytes:
        if not brut.startswith(MAGIQUE_REPOS):
            return brut
        return self._aes().decrypt(brut[4:16], brut[16:], MAGIQUE_REPOS)

    def _ecrire_fichier(self, f: Path, contenu: bytes):
        tmp = f.with_name(f".{f.name}.tmp")
        tmp.write_bytes(self._vers_disque(contenu))
        os.replace(tmp, f)

    def convertir(self) -> int:
        """Chiffre (ou déchiffre) tout ce qui est rangé : fiches, réglages des carnets, anciennes versions,
        fiches supprimées. Rend le nombre de fichiers changés. Chaque fichier est remplacé d'un coup."""
        voulu = self._chiffre()
        n, erreurs = 0, 0
        with self.verrou:
            for base in (self.racine, self.config.stockage / "versions" / DAV_DOSSIER,
                         self.config.stockage / SUPPRIMES / DAV_DOSSIER):
                if not base.exists():
                    continue
                for f in sorted(base.rglob("*")):
                    if not f.is_file() or f.name.endswith(".tmp"):
                        continue
                    try:
                        brut = f.read_bytes()
                        if brut.startswith(MAGIQUE_REPOS) == voulu:
                            continue
                        clair = self._du_disque(brut)
                        self._ecrire_fichier(f, clair)
                        n += 1
                    except Exception as e:  # un fichier en erreur (droits…) ne bloque pas les autres
                        erreurs += 1
                        if erreurs <= 5:
                            print(f"Contacts/calendriers : {f} non converti ({e})", file=sys.stderr, flush=True)
        if erreurs:
            print(f"Contacts/calendriers : {erreurs} fichier(s) non converti(s)", file=sys.stderr, flush=True)
        return n

    def convertir_en_fond(self):
        def tache():
            try:
                n = self.convertir()
                print(f"Contacts/calendriers : {n} fichier(s) convertis", flush=True)
            except Exception as e:
                print(f"Contacts/calendriers : conversion impossible ({e})", file=sys.stderr, flush=True)
        threading.Thread(target=tache, daemon=True).start()

    # -- collections -------------------------------------------------------------------
    def collections(self) -> list[str]:
        l = sorted(p.name for p in self.racine.iterdir() if (p / ".collection.json").exists())
        if not l:  # premier usage : un carnet et un agenda vides
            for col, genre, nom in (("contacts", "carnet", "Contacts"), ("agenda", "agenda", "Agenda")):
                self.creer(col, genre, nom, "#1C71D8FF" if genre == "agenda" else "")
                i = self.infos(col)
                i["defaut"] = True
                self.enregistrer_infos(col, i)
            l = ["agenda", "contacts"]
        return l

    def infos(self, col: str) -> dict | None:
        f = self.racine / col / ".collection.json"
        try:
            return json.loads(self._du_disque(f.read_bytes()))
        except (OSError, ValueError):
            return None

    def enregistrer_infos(self, col: str, infos: dict):
        d = self.racine / col
        d.mkdir(parents=True, exist_ok=True)
        self._ecrire_fichier(d / ".collection.json", json.dumps(infos, ensure_ascii=False, indent=1).encode())

    def creer(self, col: str, genre: str, nom: str = "", couleur: str = "", composants=None) -> bool:
        if not self._sur(col) or (self.racine / col).exists():
            return False
        self.enregistrer_infos(col, {"type": genre, "nom": nom or col, "couleur": couleur,
                                     "composants": composants or ["VEVENT", "VTODO"], "ctag": 1})
        return True

    def fiches(self, col: str) -> list[str]:
        d = self.racine / col
        return sorted(p.name for p in d.iterdir() if p.is_file() and not p.name.startswith("."))

    @staticmethod
    def etag(contenu: bytes) -> str:
        return '"' + hashlib.sha256(contenu).hexdigest()[:32] + '"'

    @staticmethod
    def _sur(nom: str) -> bool:
        return bool(_NOM_SUR.match(nom)) and nom not in (".", "..") and not nom.startswith(".")

    def lire(self, col: str, nom: str) -> bytes | None:
        if not self._sur(col) or not self._sur(nom):
            return None
        try:
            return self._du_disque((self.racine / col / nom).read_bytes())
        except OSError:
            return None

    def _toucher(self, col: str):
        i = self.infos(col) or {}
        i["ctag"] = int(i.get("ctag", 0)) + 1
        self.enregistrer_infos(col, i)

    def ecrire(self, col: str, nom: str, contenu: bytes, si_etag: str | None, si_aucun: bool) -> tuple[int, str]:
        """Rend (statut HTTP, nouvel etag)."""
        if not self._sur(col) or not self._sur(nom) or self.infos(col) is None:
            return 409, ""
        with self.verrou:
            f = self.racine / col / nom
            brut = f.read_bytes() if f.exists() else None
            actuel = self._du_disque(brut) if brut is not None else None
            if si_aucun and actuel is not None:
                return 412, ""
            if si_etag and (actuel is None or si_etag not in ("*", self.etag(actuel))):
                return 412, ""
            if actuel is not None:  # l'ancienne version est gardée (purgée avec les autres versions)
                v = self.config.stockage / "versions" / DAV_DOSSIER / col / f"{nom}.{time.strftime('%Y%m%d-%H%M%S')}"
                v.parent.mkdir(parents=True, exist_ok=True)
                v.write_bytes(brut)
            self._ecrire_fichier(f, contenu)
            self._toucher(col)
            return (204 if actuel is not None else 201), self.etag(contenu)

    def supprimer(self, col: str, nom: str | None, si_etag: str | None) -> int:
        if not self._sur(col) or (nom is not None and not self._sur(nom)):
            return 404
        with self.verrou:
            src = self.racine / col if nom is None else self.racine / col / nom
            if not src.exists():
                return 404
            if nom is not None and si_etag and si_etag != "*" and si_etag != self.etag(self._du_disque(src.read_bytes())):
                return 412
            dest = self.config.stockage / SUPPRIMES / DAV_DOSSIER / col
            if nom is not None:
                dest = dest / nom
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                dest = dest.with_name(f"{dest.name} (supprimé le {time.strftime('%Y-%m-%d %Hh%M%S')})")
            shutil.move(str(src), str(dest))
            if nom is not None:
                self._toucher(col)
            return 204

    # -- contacts en double --------------------------------------------------------------
    UNIQUES = {"FN", "N", "BDAY", "ANNIVERSARY", "ORG", "TITLE", "PHOTO", "GENDER", "KIND", "NICKNAME"}
    IGNORES = {"BEGIN", "END", "VERSION", "UID", "PRODID", "REV"}

    @staticmethod
    def _lignes_vcard(texte: str) -> list[str]:
        lignes = []
        for l in texte.replace("\r\n", "\n").split("\n"):
            if l[:1] in (" ", "\t") and lignes:
                lignes[-1] += l[1:]
            elif l:
                lignes.append(l)
        return lignes

    @staticmethod
    def _nom_prop(ligne: str) -> tuple[str | None, str, str]:
        """(groupe, NOM, valeur) d'une ligne « item1.TEL;TYPE=cell:514… »."""
        tete, _, valeur = ligne.partition(":")
        nom = tete.split(";", 1)[0]
        groupe = None
        if "." in nom:
            groupe, nom = nom.split(".", 1)
        return groupe, nom.upper(), valeur

    @classmethod
    def _cle_doublon(cls, nom: str, valeur: str) -> str:
        if nom == "TEL":
            chiffres = re.sub(r"\D", "", valeur)
            return "TEL:" + chiffres[-10:]
        if nom == "EMAIL":
            return "EMAIL:" + valeur.strip().lower()
        return nom + ":" + valeur.strip()

    @classmethod
    def fusionner_vcards(cls, textes: list[str]) -> str:
        """Fusionne plusieurs vCards d'une même personne ; la première (la plus complète) sert de base."""
        base = cls._lignes_vcard(textes[0])
        fin = [i for i, l in enumerate(base) if l.upper().startswith("END:VCARD")]
        corps = base[:fin[-1]] if fin else base
        presents = set()
        noms = set()
        groupes = set()
        for l in corps:
            g, n, v = cls._nom_prop(l)
            presents.add(cls._cle_doublon(n, v))
            noms.add(n)
            if g:
                groupes.add(g.lower())
        compteur = 1
        for t in textes[1:]:
            lignes = cls._lignes_vcard(t)
            renommer = {}
            par_groupe = {}
            for l in lignes:
                g, n, v = cls._nom_prop(l)
                if g:
                    par_groupe.setdefault(g, []).append((n, v, l))
            ajout = []
            for l in lignes:
                g, n, v = cls._nom_prop(l)
                if n in cls.IGNORES or n.startswith("X-ABLABEL") and g:
                    continue
                if n in cls.UNIQUES and n in noms:
                    continue
                cle = cls._cle_doublon(n, v)
                if cle in presents:
                    continue
                presents.add(cle)
                noms.add(n)
                if g:
                    if g not in renommer:
                        while f"item{compteur}" in groupes:
                            compteur += 1
                        renommer[g] = f"item{compteur}"
                        groupes.add(renommer[g])
                    l = renommer[g] + l[len(g):]
                    # l'étiquette (X-ABLabel) qui va avec ce numéro/courriel
                    for n2, _v2, l2 in par_groupe.get(g, []):
                        if n2 == "X-ABLABEL":
                            ajout.append(renommer[g] + l2[len(g):])
                ajout.append(l)
            corps.extend(ajout)
        sortie = []
        for l in corps + ["END:VCARD"]:
            b = l.encode()
            while len(b) > 75:  # lignes pliées à 75 octets sans couper un caractère
                coupe = 75
                while coupe > 0 and (b[coupe] & 0xC0) == 0x80:
                    coupe -= 1
                sortie.append(b[:coupe].decode())
                b = b" " + b[coupe:]
            sortie.append(b.decode())
        return "\r\n".join(sortie) + "\r\n"

    def fusionner_contacts(self, appliquer: bool) -> list[str]:
        """Regroupe les fiches qui ont exactement le même nom (FN) dans un carnet."""
        rapport = []
        for col in self.collections():
            if (self.infos(col) or {}).get("type") != "carnet":
                continue
            groupes: dict[str, list[tuple[str, str]]] = {}
            for nom in self.fiches(col):
                d = self.lire(col, nom)
                if d is None:
                    continue
                texte = d.decode("utf-8", "replace")
                if texte.upper().count("BEGIN:VCARD") != 1:
                    continue
                fn = ""
                for l in self._lignes_vcard(texte):
                    g, n, v = self._nom_prop(l)
                    if n == "FN":
                        fn = " ".join(v.replace("\\,", ",").split())
                if fn:
                    groupes.setdefault(fn.casefold(), []).append((nom, texte, fn))
            for fn, fiches in sorted(groupes.items()):
                if len(fiches) < 2:
                    continue
                fiches.sort(key=lambda x: -len(self._lignes_vcard(x[1])))  # la plus complète d'abord
                fusion = self.fusionner_vcards([x[1] for x in fiches])
                tels = sorted({self._nom_prop(l)[2] for l in self._lignes_vcard(fusion)
                               if self._nom_prop(l)[1] == "TEL"})
                rapport.append(f"{(self.infos(col) or {}).get('nom', col)} : « {fiches[0][2]} » — "
                               f"{len(fiches)} fiches -> 1 ({', '.join(tels) or 'sans numéro'})")
                if appliquer:
                    statut, _ = self.ecrire(col, fiches[0][0], fusion.encode(), None, False)
                    if statut in (201, 204):
                        for x in fiches[1:]:
                            self.supprimer(col, x[0], None)
        return rapport

    # -- import depuis Radicale ----------------------------------------------------------
    def importer_radicale(self, racine_radicale: Path) -> list[str]:
        """Copie les carnets et agendas de Radicale (collection-root/<utilisateur>/<collection>). Rien n'est effacé."""
        bilan = []
        # Le carnet et l'agenda vides créés au premier usage sont retirés s'ils n'ont jamais servi.
        for vide in ("contacts", "agenda"):
            if (self.infos(vide) or {}).get("defaut") and not self.fiches(vide):
                shutil.rmtree(self.racine / vide, ignore_errors=True)
        racine = racine_radicale / "collection-root" if (racine_radicale / "collection-root").exists() else racine_radicale
        for props in sorted(racine.glob("*/*/.Radicale.props")):
            src = props.parent
            try:
                p = json.loads(props.read_text())
            except (OSError, ValueError):
                continue
            tag = p.get("tag", "")
            if tag not in ("VADDRESSBOOK", "VCALENDAR"):
                continue
            genre = "carnet" if tag == "VADDRESSBOOK" else "agenda"
            col = src.name if self._sur(src.name) else hashlib.sha1(src.name.encode()).hexdigest()[:12]
            comps = [c.strip() for c in p.get("C:supported-calendar-component-set", "VEVENT,VTODO").split(",") if c.strip()]
            if self.infos(col) is None:
                self.enregistrer_infos(col, {"type": genre, "nom": p.get("D:displayname") or src.name,
                                             "couleur": p.get("ICAL:calendar-color", ""), "composants": comps,
                                             "ctag": 1, "importe_de": str(src)})
            n = 0
            for f in sorted(src.iterdir()):
                if not f.is_file() or f.name.startswith(".") or not self._sur(f.name):
                    continue
                dest = self.racine / col / f.name
                if dest.exists():
                    continue  # déjà importée (on peut relancer l'import sans doublons)
                self._ecrire_fichier(dest, f.read_bytes())
                n += 1
            self._toucher(col)
            bilan.append(f"{'Carnet' if genre == 'carnet' else 'Agenda'} « {p.get('D:displayname') or src.name} » : "
                         f"{n} fiches copiées")
        return bilan


def _dav_xml(element) -> bytes:
    return b'<?xml version="1.0" encoding="utf-8"?>' + ET.tostring(element, encoding="utf-8")


class GestionDav:
    """Traite une requête CardDAV/CalDAV pour le Gestionnaire HTTP."""

    PROPS_DEFAUT = [_q("d", "resourcetype"), _q("d", "displayname"), _q("d", "getetag"), _q("s", "getctag"),
                    _q("d", "getcontenttype")]

    def __init__(self, h, depot: DepotDav, prefixe: str):
        self.h, self.depot, self.prefixe = h, depot, prefixe

    def envoyer(self, statut: int, corps: bytes = b"", type_: str = "application/xml; charset=utf-8", entetes=None):
        self.h.send_response(statut)
        if corps or statut not in (201, 204):
            self.h.send_header("Content-Type", type_)
        self.h.send_header("Content-Length", str(len(corps)))
        self.h.send_header("DAV", "1, 3, addressbook, calendar-access")
        for k, v in (entetes or {}).items():
            self.h.send_header(k, v)
        self.h.end_headers()
        if corps and self.h.command != "HEAD":
            self.h.wfile.write(corps)

    def corps(self) -> bytes:
        n = int(self.h.headers.get("Content-Length") or 0)
        if n > 20 * 1024 * 1024:
            raise ValueError("trop gros")
        return self.h.rfile.read(n) if n else b""

    def href(self, col: str | None = None, nom: str | None = None) -> str:
        from urllib.parse import quote
        h = self.prefixe
        if col:
            h += quote(col) + "/"
        if nom:
            h += quote(nom)
        return h

    def traiter(self, methode: str, parties: list[str]):
        col = parties[0] if len(parties) >= 1 else None
        nom = parties[1] if len(parties) >= 2 else None
        if len(parties) > 2:
            return self.envoyer(404)
        if methode == "OPTIONS":
            return self.envoyer(200, entetes={"Allow": "OPTIONS, GET, HEAD, PUT, DELETE, PROPFIND, PROPPATCH, "
                                                       "REPORT, MKCOL, MKCALENDAR"})
        if methode == "PROPFIND":
            return self.propfind(col, nom)
        if methode == "REPORT":
            return self.report(col)
        if methode in ("GET", "HEAD"):
            if col is None or nom is None:
                return self.envoyer(200, b"SyncMaison : contacts et calendriers", "text/plain; charset=utf-8")
            d = self.depot.lire(col, nom)
            if d is None:
                return self.envoyer(404)
            genre = (self.depot.infos(col) or {}).get("type")
            return self.envoyer(200, d, "text/vcard; charset=utf-8" if genre == "carnet"
                                else "text/calendar; charset=utf-8", {"ETag": self.depot.etag(d)})
        if methode == "PUT":
            if col is None or nom is None:
                return self.envoyer(405)
            contenu = self.corps()
            if not contenu.lstrip().upper().startswith(b"BEGIN:"):
                return self.envoyer(400, b"Fiche vCard/iCalendar attendue", "text/plain")
            statut, etag = self.depot.ecrire(col, nom, contenu, self.h.headers.get("If-Match"),
                                             self.h.headers.get("If-None-Match") == "*")
            return self.envoyer(statut, entetes={"ETag": etag} if etag else None)
        if methode == "DELETE":
            if col is None:
                return self.envoyer(403)
            return self.envoyer(self.depot.supprimer(col, nom, self.h.headers.get("If-Match")))
        if methode in ("MKCOL", "MKCALENDAR"):
            if col is None or nom is not None:
                return self.envoyer(403)
            infos = self.lire_set(self.corps())
            genre = "agenda" if methode == "MKCALENDAR" or infos.get("agenda") else "carnet"
            ok = self.depot.creer(col, genre, infos.get("nom", ""), infos.get("couleur", ""))
            return self.envoyer(201 if ok else 405)
        if methode == "PROPPATCH":
            if col is None or self.depot.infos(col) is None:
                return self.envoyer(404)
            infos = self.lire_set(self.corps())
            i = self.depot.infos(col)
            if infos.get("nom"):
                i["nom"] = infos["nom"]
            if infos.get("couleur"):
                i["couleur"] = infos["couleur"]
            self.depot.enregistrer_infos(col, i)
            ms = ET.Element(_q("d", "multistatus"))
            r = ET.SubElement(ms, _q("d", "response"))
            ET.SubElement(r, _q("d", "href")).text = self.href(col)
            ps = ET.SubElement(r, _q("d", "propstat"))
            ET.SubElement(ps, _q("d", "prop"))
            ET.SubElement(ps, _q("d", "status")).text = "HTTP/1.1 200 OK"
            return self.envoyer(207, _dav_xml(ms))
        return self.envoyer(405)

    @staticmethod
    def lire_set(corps: bytes) -> dict:
        r = {}
        if not corps:
            return r
        try:
            x = ET.fromstring(corps)
        except ET.ParseError:
            return r
        for e in x.iter():
            if e.tag == _q("d", "displayname") and e.text:
                r["nom"] = e.text.strip()
            elif e.tag == _q("i", "calendar-color") and e.text:
                r["couleur"] = e.text.strip()
            elif e.tag == _q("a", "calendar"):
                r["agenda"] = True
        return r

    # -- PROPFIND ------------------------------------------------------------------------
    def demandees(self, corps: bytes) -> list[str] | None:
        if not corps.strip():
            return None
        try:
            x = ET.fromstring(corps)
        except ET.ParseError:
            return None
        prop = x.find(_q("d", "prop"))
        if prop is None:
            return None  # allprop / propname
        return [e.tag for e in prop]

    def propfind(self, col, nom):
        demandees = self.demandees(self.corps()) or self.PROPS_DEFAUT
        profondeur = self.h.headers.get("Depth", "1")
        ms = ET.Element(_q("d", "multistatus"))
        if col is None:
            self.reponse(ms, self.href(), self.props_racine(), demandees)
            if profondeur != "0":
                for c in self.depot.collections():
                    self.reponse(ms, self.href(c), self.props_collection(c), demandees)
        elif nom is None:
            if self.depot.infos(col) is None:
                return self.envoyer(404)
            self.reponse(ms, self.href(col), self.props_collection(col), demandees)
            if profondeur != "0":
                for f in self.depot.fiches(col):
                    d = self.depot.lire(col, f)
                    if d is not None:
                        self.reponse(ms, self.href(col, f), self.props_fiche(col, d), demandees)
        else:
            d = self.depot.lire(col, nom)
            if d is None:
                return self.envoyer(404)
            self.reponse(ms, self.href(col, nom), self.props_fiche(col, d), demandees)
        return self.envoyer(207, _dav_xml(ms))

    def reponse(self, ms, href: str, props: dict, demandees: list[str], donnees=None):
        r = ET.SubElement(ms, _q("d", "response"))
        ET.SubElement(r, _q("d", "href")).text = href
        trouvees, manquantes = [], []
        for t in demandees:
            (trouvees if t in props else manquantes).append(t)
        for liste, statut in ((trouvees, "200 OK"), (manquantes, "404 Not Found")):
            if not liste:
                continue
            ps = ET.SubElement(r, _q("d", "propstat"))
            p = ET.SubElement(ps, _q("d", "prop"))
            for t in liste:
                e = ET.SubElement(p, t)
                v = props.get(t)
                if callable(v):
                    v(e)
                elif v is not None:
                    e.text = str(v)
            ET.SubElement(ps, _q("d", "status")).text = "HTTP/1.1 " + statut

    def _href_dans(self, h):
        return lambda e: setattr(ET.SubElement(e, _q("d", "href")), "text", h)

    def _privileges(self, e):
        for p in ("read", "write", "write-properties", "write-content", "bind", "unbind", "all"):
            ET.SubElement(ET.SubElement(e, _q("d", "privilege")), _q("d", p))

    def props_racine(self) -> dict:
        h = self.href()
        return {
            _q("d", "resourcetype"): lambda e: (ET.SubElement(e, _q("d", "collection")),
                                                ET.SubElement(e, _q("d", "principal"))),
            _q("d", "displayname"): "SyncMaison",
            _q("d", "current-user-principal"): self._href_dans(h),
            _q("d", "principal-URL"): self._href_dans(h),
            _q("d", "owner"): self._href_dans(h),
            _q("c", "addressbook-home-set"): self._href_dans(h),
            _q("a", "calendar-home-set"): self._href_dans(h),
            _q("a", "calendar-user-address-set"): self._href_dans(h),
            _q("d", "current-user-privilege-set"): self._privileges,
        }

    def props_collection(self, col: str) -> dict:
        i = self.depot.infos(col) or {}
        agenda = i.get("type") == "agenda"

        def rtype(e):
            ET.SubElement(e, _q("d", "collection"))
            ET.SubElement(e, _q("a", "calendar") if agenda else _q("c", "addressbook"))

        def comps(e):
            for c in i.get("composants") or ["VEVENT", "VTODO"]:
                ET.SubElement(e, _q("a", "comp")).set("name", c)

        def rapports(e):
            for ns, nom in (("c", "addressbook-multiget"), ("c", "addressbook-query")) if not agenda else \
                    (("a", "calendar-multiget"), ("a", "calendar-query")):
                ET.SubElement(ET.SubElement(ET.SubElement(e, _q("d", "supported-report")), _q("d", "report")),
                              _q(ns, nom))

        ctag = f'"{i.get("ctag", 0)}-{len(self.depot.fiches(col))}"'
        p = {
            _q("d", "resourcetype"): rtype,
            _q("d", "displayname"): i.get("nom") or col,
            _q("s", "getctag"): ctag,
            _q("d", "sync-token"): "syncmaison:" + ctag.strip('"'),
            _q("d", "owner"): self._href_dans(self.href()),
            _q("d", "current-user-privilege-set"): self._privileges,
            _q("d", "supported-report-set"): rapports,
        }
        if agenda:
            p[_q("i", "calendar-color")] = i.get("couleur") or "#1C71D8FF"
            p[_q("a", "supported-calendar-component-set")] = comps
        return p

    def props_fiche(self, col: str, d: bytes) -> dict:
        agenda = (self.depot.infos(col) or {}).get("type") == "agenda"
        return {
            _q("d", "resourcetype"): None,
            _q("d", "getetag"): self.depot.etag(d),
            _q("d", "getcontenttype"): "text/calendar; charset=utf-8" if agenda else "text/vcard; charset=utf-8",
            _q("d", "getcontentlength"): len(d),
        }

    # -- REPORT --------------------------------------------------------------------------
    def report(self, col):
        if col is None or self.depot.infos(col) is None:
            return self.envoyer(404)
        try:
            x = ET.fromstring(self.corps())
        except ET.ParseError:
            return self.envoyer(400)
        agenda = self.depot.infos(col).get("type") == "agenda"
        prop = x.find(_q("d", "prop"))
        demandees = [e.tag for e in prop] if prop is not None else [_q("d", "getetag")]
        if x.tag in (_q("c", "addressbook-multiget"), _q("a", "calendar-multiget")):
            from urllib.parse import unquote as uq
            noms = []
            for h in x.iter(_q("d", "href")):
                chemin = uq(urlparse((h.text or "").strip()).path)
                noms.append(chemin.rstrip("/").rsplit("/", 1)[-1])
        elif x.tag == _q("d", "sync-collection"):
            noms = self.depot.fiches(col)  # synchro complète : tous les éléments, nouveau jeton
        else:  # addressbook-query / calendar-query : on renvoie tout, le client filtre
            noms = self.depot.fiches(col)
        ms = ET.Element(_q("d", "multistatus"))
        for n in noms:
            d = self.depot.lire(col, n)
            if d is None:
                r = ET.SubElement(ms, _q("d", "response"))
                ET.SubElement(r, _q("d", "href")).text = self.href(col, n)
                ET.SubElement(r, _q("d", "status")).text = "HTTP/1.1 404 Not Found"
                continue
            props = self.props_fiche(col, d)
            texte = d.decode("utf-8", "replace")
            props[_q("a", "calendar-data") if agenda else _q("c", "address-data")] = texte
            self.reponse(ms, self.href(col, n), props, demandees)
        if x.tag == _q("d", "sync-collection"):
            ET.SubElement(ms, _q("d", "sync-token")).text = self.props_collection(col)[_q("d", "sync-token")]
        return self.envoyer(207, _dav_xml(ms))


# --------------------------------------------------------------------------
# HTTPS sans domaine : certificat maison (tls = "auto")
# --------------------------------------------------------------------------
# Un certificat racine propre à ce serveur (10 ans) signe le certificat du serveur (2 ans, refait
# tout seul). Les appareils gardent l'empreinte du certificat racine, reçue au jumelage : personne
# ne peut se faire passer pour le serveur, même sur le Wi-Fi de la maison.
def adresses_locales() -> list[str]:
    ips = {"127.0.0.1"}
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # aucun paquet envoyé : choisit seulement l'interface
            ips.add(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith("169.254."))


def adresse_principale() -> str:
    autres = [ip for ip in adresses_locales() if ip != "127.0.0.1"]
    privees = [ip for ip in autres if ipaddress.ip_address(ip).is_private]
    return (privees or autres or ["127.0.0.1"])[0]


QUESTION_DECOUVERTE = b"SYNCMAISON-OU?"


def reponse_decouverte(config: Config) -> bytes:
    ip = adresse_principale()
    schema = "https" if config.certificat else "http"
    hote = ip
    if config.certificat and not empreinte_serveur(config):
        # Vrai certificat (ex. Let's Encrypt) : l'adresse publique est son nom ; l'IP sert à la maison.
        try:
            from cryptography import x509
            cert = x509.load_pem_x509_certificate(Path(config.certificat).read_bytes())
            noms = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value \
                .get_values_for_type(x509.DNSName)
            hote = next((n for n in noms if "*" not in n), ip)
        except Exception:  # noqa: BLE001 - sans le nom, on garde l'IP
            hote = ip
    return json.dumps({"syncmaison": 1, "serveur": f"{schema}://{hote}:{config.port}", "locale": ip,
                       "empreinte": empreinte_serveur(config) or "", "nom": socket.gethostname().split(".")[0],
                       "version": VERSION}).encode()


def demarrer_decouverte(config: Config):
    """Répond aux apps qui cherchent le serveur sur le réseau de la maison (UDP, port 8772 par défaut).
    La réponse ne contient rien de secret : l'adresse et l'empreinte publique du certificat."""
    port = config.port + 2

    def boucle():
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("0.0.0.0", port))
        except OSError as e:
            print(f"Découverte sur le réseau indisponible (UDP {port}) : {e}", file=sys.stderr)
            return
        while True:
            try:
                donnees, (ip, port_client) = sock.recvfrom(64)
                if donnees.strip() != QUESTION_DECOUVERTE:
                    continue
                a = ipaddress.ip_address(ip)
                if not (a.is_private or a.is_link_local or a.is_loopback):
                    continue  # seulement la maison
                sock.sendto(reponse_decouverte(config), (ip, port_client))
            except (OSError, ValueError):
                time.sleep(1)
    threading.Thread(target=boucle, daemon=True, name="decouverte").start()


def noms_locaux() -> list[str]:
    nom = socket.gethostname().split(".")[0] or "syncmaison"
    return sorted({"localhost", nom, f"{nom}.local"})


def empreinte_pem(pem: bytes) -> str:
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem.decode())).hexdigest()


def _sans_du_certificat(chemin: Path) -> set[str] | None:
    from cryptography import x509
    try:
        cert = x509.load_pem_x509_certificate(chemin.read_bytes())
        from datetime import datetime, timedelta, timezone
        if cert.not_valid_after_utc - datetime.now(timezone.utc) < timedelta(days=60):
            return None
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        return {str(v) for v in san.get_values_for_type(x509.IPAddress)} | set(san.get_values_for_type(x509.DNSName))
    except Exception:
        return None


def preparer_tls(config: Config) -> bool:
    """Prépare le certificat maison si tls = "auto". Renvoie True si HTTPS est actif."""
    if config.certificat:
        return True
    if config.tls != "auto":
        return False
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    except ImportError:
        print("HTTPS automatique impossible : installe le module « cryptography » "
              "(sudo apt install python3-cryptography). Le serveur reste en HTTP, seulement à la maison.",
              file=sys.stderr)
        return False
    from datetime import datetime, timedelta, timezone
    d = config.base.parent / "tls"
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    ca_pem, ca_cle_pem = d / "ca.pem", d / "ca.key"
    cert_pem, cle_pem = d / "serveur.pem", d / "serveur.key"
    maintenant = datetime.now(timezone.utc)

    def ecrire_cle(chemin, cle):
        chemin.write_bytes(cle.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                             serialization.NoEncryption()))
        os.chmod(chemin, 0o600)

    nouveau_ca = not (ca_pem.exists() and ca_cle_pem.exists())
    if nouveau_ca:
        cle_ca = ec.generate_private_key(ec.SECP256R1())
        nom = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"SyncMaison {socket.gethostname()[:40]}"),
                         x509.NameAttribute(NameOID.ORGANIZATION_NAME, "SyncMaison")])
        ca = (x509.CertificateBuilder().subject_name(nom).issuer_name(nom).public_key(cle_ca.public_key())
              .serial_number(x509.random_serial_number())
              .not_valid_before(maintenant - timedelta(days=1)).not_valid_after(maintenant + timedelta(days=3650))
              .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
              .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
              .add_extension(x509.SubjectKeyIdentifier.from_public_key(cle_ca.public_key()), critical=False)
              .sign(cle_ca, hashes.SHA256()))
        ecrire_cle(ca_cle_pem, cle_ca)
        ca_pem.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    ca = x509.load_pem_x509_certificate(ca_pem.read_bytes())
    cle_ca = serialization.load_pem_private_key(ca_cle_pem.read_bytes(), None)
    voulus = set(adresses_locales()) | set(noms_locaux())
    actuels = None if nouveau_ca or not cle_pem.exists() else _sans_du_certificat(cert_pem)
    if actuels is None or not voulus <= actuels:
        cle = ec.generate_private_key(ec.SECP256R1())
        noms = sorted(voulus | (actuels or set()))
        alt = [x509.DNSName(n) for n in noms if not re.fullmatch(r"[\d.]+", n)]
        alt += [x509.IPAddress(ipaddress.ip_address(n)) for n in noms if re.fullmatch(r"[\d.]+", n)]
        # 800 jours au plus : la limite d'Apple pour les certificats de serveur.
        cert = (x509.CertificateBuilder()
                .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, noms_locaux()[0])]))
                .issuer_name(ca.subject).public_key(cle.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(maintenant - timedelta(days=1)).not_valid_after(maintenant + timedelta(days=800))
                .add_extension(x509.SubjectAlternativeName(alt), critical=False)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(cle_ca.public_key()),
                               critical=False)
                .sign(cle_ca, hashes.SHA256()))
        ecrire_cle(cle_pem, cle)
        cert_pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM) + ca_pem.read_bytes())
    config.certificat, config.cle, config.ca = str(cert_pem), str(cle_pem), ca_pem
    return True


def empreinte_serveur(config: Config) -> str:
    """Empreinte SHA-256 du certificat racine maison ("" si le serveur utilise un vrai domaine)."""
    return empreinte_pem(config.ca.read_bytes()) if config.ca and config.ca.exists() else ""


class ServeurHTTP(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        erreur = sys.exc_info()[1]
        if isinstance(erreur, (ssl.SSLError, ConnectionError, TimeoutError)):
            # Connexion refusée par TLS (mauvais certificat, robot) ou coupée : une ligne suffit.
            print(f"{client_address[0]} connexion interrompue : {erreur.__class__.__name__}", file=sys.stderr)
            return
        super().handle_error(request, client_address)


def creer_serveur(config: Config, boucles: bool = False) -> ThreadingHTTPServer:
    espaces = Espaces(config, boucles)
    depot, dav = espaces.principal
    gestionnaire = type("G", (Gestionnaire,), {"depot": depot, "config": config, "appairage": Appairage(config),
                                               "dav": dav, "espaces": espaces,
                                               "liens": Liens(config.base.parent / "liens.db")})
    serveur = ServeurHTTP((config.adresse, config.port), gestionnaire)
    serveur.daemon_threads = True
    serveur.depot = depot
    serveur.espaces = espaces
    preparer_tls(config)
    if config.certificat:
        contexte = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        contexte.minimum_version = ssl.TLSVersion.TLSv1_2
        contexte.load_cert_chain(config.certificat, config.cle or None)
        # Poignée de main TLS faite dans le fil du client, pour ne pas bloquer les autres.
        serveur.socket = contexte.wrap_socket(serveur.socket, server_side=True, do_handshake_on_connect=False)
    return serveur


def demarrer_boucles(depot: Depot):
    threading.Thread(target=boucle_entretien, args=(depot,), daemon=True).start()
    if depot.config.tri:
        threading.Thread(target=boucle_tri, args=(depot,), daemon=True).start()


def boucle_entretien(depot: Depot):
    while True:
        try:
            depot.purger_vieilles_versions()
        except Exception as e:  # on ne veut jamais arrêter le serveur pour ça
            print("Entretien :", e, file=sys.stderr)
        time.sleep(6 * 3600)


def boucle_tri(depot: Depot):
    import tri  # à côté de ce fichier
    trieur = tri.Trieur(depot)
    while True:
        try:
            trieur.un_tour()
        except Exception as e:
            print("Tri :", e, file=sys.stderr)
        time.sleep(300)


def restaurer_cli(config: Config, args) -> int:
    """syncmaison-serveur restaurer DOSSIER "AAAA-MM-JJ HH:MM" [--appliquer] [--retirer-nouveaux] [-u NOM]."""
    try:
        quand = time.mktime(time.strptime(args.date.strip(), "%Y-%m-%d %H:%M"))
    except ValueError:
        print("Date invalide. Exemple : \"2026-12-20 14:30\"", file=sys.stderr)
        return 2
    if args.dossier not in DOSSIERS:
        print("Dossier inconnu. Choix : " + ", ".join(DOSSIERS), file=sys.stderr)
        return 2
    racine = hasattr(os, "geteuid") and os.geteuid() == 0
    arrete = False
    if args.appliquer and racine and SYSTEME == "linux":
        arrete = _systemctl("stop", config.service)  # personne n'envoie pendant la remise en état
    try:
        if racine:  # lancé avec sudo : fichiers créés au nom du propriétaire du stockage (comme le service)
            st = config.stockage.stat()
            os.setegid(st.st_gid)
            os.seteuid(st.st_uid)
        try:
            bilan = Depot(config).restaurer(args.dossier, quand, args.retirer_nouveaux, essai=not args.appliquer)
        finally:
            if racine:
                os.seteuid(0)
                os.setegid(0)
    finally:
        if arrete:
            _systemctl("start", config.service)
    print(f"{'Fait' if args.appliquer else 'Ce qui changerait'} ({NOMS_DOSSIERS.get(args.dossier)}, comme le {args.date}) :")
    print(f"  fichiers remis comme avant : {bilan['remis'] if args.appliquer else bilan['a_remettre']}")
    print(f"  fichiers créés après cette date : {bilan['nouveaux']}"
          + (f" (dont {bilan['retires']} mis dans « Fichiers supprimés »)" if args.appliquer and args.retirer_nouveaux
             else " (gardés)"))
    if bilan["introuvables"]:
        print(f"  ancienne copie introuvable (trop vieille) : {bilan['introuvables']}")
    if not args.appliquer:
        print("\nPour le faire : ajoute --appliquer. Les versions actuelles sont gardées dans « versions ».")
    return 0


def _proprietaire_dav(config: Config):
    """Fichiers de contacts/calendriers au même propriétaire que le stockage (l'utilisateur du service),
    même si la commande a été lancée avec sudo."""
    st = config.stockage.stat()
    for racine in (config.stockage / DAV_DOSSIER, config.stockage / "versions" / DAV_DOSSIER,
                   config.stockage / SUPPRIMES / DAV_DOSSIER):
        if not racine.exists():
            continue
        for dirpath, dirs, fichiers in os.walk(racine):
            for n in dirs + fichiers:
                try:
                    os.chown(os.path.join(dirpath, n), st.st_uid, st.st_gid)
                except OSError:
                    pass
        try:
            os.chown(racine, st.st_uid, st.st_gid)
        except OSError:
            pass


def _regler_toml(chemin: Path, cle: str, valeur, remplacer: tuple[str, str] | None = None):
    """Change une clé d'un fichier TOML sans toucher au reste (commentaires gardés).
    Si la clé existe déjà et « remplacer » = (ancien, nouveau), remplace seulement ce texte
    (la valeur peut alors tenir sur plusieurs lignes)."""
    texte = chemin.read_text() if chemin.exists() else ""
    lignes = texte.splitlines()
    motif = re.compile(rf"^\s*{re.escape(cle)}\s*=")
    trouve = [i for i, ligne in enumerate(lignes) if motif.match(ligne)]
    if trouve and remplacer:
        a, b = (json.dumps(x, ensure_ascii=False)[1:-1] for x in remplacer)
        nouveau_texte = texte.replace(a, b)
    else:
        nouvelle = f"{cle} = {json.dumps(valeur, ensure_ascii=False)}"
        if trouve:
            lignes[trouve[0]] = nouvelle
        else:  # avant la première [table], pour rester au premier niveau
            i = next((i for i, ligne in enumerate(lignes) if ligne.strip().startswith("[")), len(lignes))
            lignes.insert(i, nouvelle)
        nouveau_texte = "\n".join(lignes) + "\n"
    tomllib.loads(nouveau_texte)  # refuse d'écrire un fichier cassé
    with open(chemin, "w") as f:  # même fichier : propriétaire et droits gardés
        f.write(nouveau_texte)


def _systemctl(*args) -> bool:
    import subprocess
    try:
        return subprocess.run(["systemctl", *args], capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def demenager_principal(config: Config, chemin_config: str,
                        piadmin: Path = Path("/etc/piadmin/config.toml"), service: bool = True) -> list[str]:
    """Déplace le dossier du propriétaire dans « racine » (ex. synchronisation/marie).
    C'est un simple renommage sur le NAS : rien n'est copié ni effacé."""
    ancien = config.stockage
    nouveau = config.racine / config.utilisateur_principal
    if ancien == nouveau:
        raise SystemExit(f"Le dossier est déjà {nouveau}.")
    if not ancien.is_dir():
        raise SystemExit(f"Dossier actuel introuvable : {ancien}")
    if nouveau.exists() and (not nouveau.is_dir() or any(nouveau.iterdir())):
        raise SystemExit(f"{nouveau} existe déjà et n'est pas vide : je n'y touche pas.")
    if not config.racine.exists():
        config.racine.mkdir(parents=True)
        _meme_proprietaire(config.racine, ancien)
    if ancien.stat().st_dev != config.racine.stat().st_dev:
        raise SystemExit(f"{config.racine} n'est pas sur le même disque que {ancien} : "
                         "il faudrait tout copier, je ne le fais pas.")
    faits = []
    arrete = service and _systemctl("stop", config.service)
    if arrete:
        faits.append(f"Service {config.service} arrêté.")
    try:
        if nouveau.exists():
            nouveau.rmdir()
        os.rename(ancien, nouveau)
    except OSError as e:
        if arrete:
            _systemctl("start", config.service)
        raise SystemExit(f"Déplacement impossible ({e}). Rien n'a changé.")
    faits.append(f"Dossier déplacé : {ancien} -> {nouveau}")
    _regler_toml(Path(chemin_config), "stockage", str(nouveau))
    faits.append(f"{chemin_config} : stockage = {nouveau}")
    if piadmin.exists():
        try:
            _regler_toml(piadmin, "mises_a_jour",
                         [str(nouveau / "fichiers" / "documents" / "Mises à jour Pi"),
                          str(nouveau / "fichiers" / "telechargements")], remplacer=(str(ancien), str(nouveau)))
            faits.append(f"{piadmin} : la Console Pi cherche les mises à jour dans le nouveau dossier.")
            if service and _systemctl("restart", "piadmin"):
                faits.append("Console Pi redémarrée.")
        except (OSError, tomllib.TOMLDecodeError) as e:
            faits.append(f"ATTENTION : {piadmin} non modifié ({e}).")
    if arrete:
        faits.append(f"Service {config.service} relancé." if _systemctl("start", config.service)
                     else f"ATTENTION : relance {config.service} : sudo systemctl start {config.service}")
    return faits


# --------------------------------------------------------------------------
# Assistant d'installation (Windows, macOS, Linux sans Console Pi)
# --------------------------------------------------------------------------
def _langue() -> str:
    code = os.environ.get("SM_LANGUE") or os.environ.get("LANG", "")
    if not code and SYSTEME == "windows":
        try:
            import ctypes
            import locale
            code = locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), "")
        except Exception:
            code = ""
    if not code and SYSTEME == "mac":
        try:
            import subprocess
            code = subprocess.run(["defaults", "read", "-g", "AppleLanguages"], capture_output=True,
                                  text=True, timeout=5).stdout.split('"')[1]
        except Exception:
            code = ""
    return re.split(r"[_.:@-]", code or "fr")[0].lower()


_TRAD: dict | None = None


def _t(texte: str) -> str:
    """Traduction des messages de l'assistant (langues/<code>.tsv, le français sert de clé)."""
    global _TRAD
    if _TRAD is None:
        _TRAD = {}
        f = Path(__file__).resolve().parent / "langues" / f"{_langue()}.tsv"
        if f.exists():
            for ligne in f.read_text(encoding="utf-8").splitlines():
                if "\t" in ligne:
                    k, v = ligne.split("\t", 1)
                    _TRAD[k] = v
    return _TRAD.get(texte, texte)


def commande_serveur(chemin_config: str) -> list[str]:
    if getattr(sys, "frozen", False):  # appli construite (SyncMaison-Serveur.exe, app macOS)
        prog = [sys.executable]
    else:
        py = sys.executable
        if SYSTEME == "windows" and Path(py).with_name("pythonw.exe").exists():
            py = str(Path(py).with_name("pythonw.exe"))  # sans fenêtre noire
        prog = [py, str(Path(__file__).resolve())]
    return prog + ["--config", str(chemin_config), "demarrer"]


def regler_demarrage_auto(chemin_config: str, actif: bool = True) -> str:
    """Lance le serveur à l'ouverture de session (Windows : dossier Démarrage ; macOS : LaunchAgent)."""
    import subprocess
    cmd = commande_serveur(chemin_config)
    if SYSTEME == "windows":
        dossier = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / \
            "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
        f = dossier / "SyncMaison Serveur.vbs"
        if not actif:
            f.unlink(missing_ok=True)
            return _t("Démarrage automatique retiré.")
        ligne = " ".join('""' + c.replace('"', "") + '""' for c in cmd)
        dossier.mkdir(parents=True, exist_ok=True)
        f.write_text(f'CreateObject("WScript.Shell").Run "{ligne}", 0, False\r\n', encoding="utf-16")
        return _t("Démarrage automatique : ") + str(f)
    if SYSTEME == "mac":
        import plistlib
        f = Path.home() / "Library" / "LaunchAgents" / "io.github.syncmaison.serveur.plist"
        cible = f"gui/{os.getuid()}"
        subprocess.run(["launchctl", "bootout", cible, str(f)], capture_output=True)
        if not actif:
            f.unlink(missing_ok=True)
            return _t("Démarrage automatique retiré.")
        f.parent.mkdir(parents=True, exist_ok=True)
        journal = str(Path.home() / "Library" / "Logs" / "SyncMaison-serveur.log")
        f.write_bytes(plistlib.dumps({"Label": "io.github.syncmaison.serveur", "ProgramArguments": cmd,
                                      "RunAtLoad": True, "KeepAlive": True, "ProcessType": "Background",
                                      "StandardOutPath": journal, "StandardErrorPath": journal}))
        subprocess.run(["launchctl", "bootstrap", cible, str(f)], capture_output=True)
        return _t("Démarrage automatique : ") + str(f)
    return _t("Linux : utilise ./installer.sh, il installe le service systemd.")


def serveur_repond(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def lancer_en_arriere_plan(chemin_config: str):
    import subprocess
    options = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if SYSTEME == "windows":
        options["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000  # détaché, nouveau groupe, sans fenêtre
    else:
        options["start_new_session"] = True
    if SYSTEME == "mac" and (Path.home() / "Library/LaunchAgents/io.github.syncmaison.serveur.plist").exists():
        subprocess.run(["launchctl", "kickstart", f"gui/{os.getuid()}/io.github.syncmaison.serveur"],
                       capture_output=True)
        return
    subprocess.Popen(commande_serveur(chemin_config), **options)


def adresse_admin(config: Config) -> str:
    port = config.port + 1 if (config.certificat or config.tls == "auto") else config.port
    return f"http://127.0.0.1:{port}/admin"


def installer_assistant(chemin_config: str) -> Config:
    """Questions simples, puis tout est prêt : dossier, HTTPS maison, démarrage automatique."""
    print("\n  🏠 SyncMaison – " + _t("installation du serveur") + "\n")
    print("  " + _t("Tes fichiers resteront sur cet ordinateur (ou sur le disque que tu choisis)."))
    print("  " + _t("Aucun nuage, aucun abonnement, rien n'est envoyé ailleurs.") + "\n")
    defaut = stockage_defaut()
    rep = input("  " + _t("Dossier où garder les fichiers") + f"\n  [{defaut}] : ").strip().strip('"')
    stockage = Path(os.path.expanduser(rep)) if rep else defaut
    if stockage.parent.name != "synchronisation":
        stockage = stockage / "synchronisation" / nom_session()
    stockage.mkdir(parents=True, exist_ok=True)
    chemin = Path(chemin_config)
    chemin.parent.mkdir(parents=True, exist_ok=True)

    def lit(p) -> str:  # chaîne TOML littérale (les \ de Windows restent tels quels)
        return "'" + str(p).replace("'", "") + "'"
    chemin.write_text("# Configuration du serveur SyncMaison\n"
                      f"stockage = {lit(stockage)}\n"
                      "port = 8770\n"
                      "# HTTPS avec un certificat maison (les appareils le reconnaissent au jumelage)\n"
                      'tls = "auto"\n', encoding="utf-8")
    config = Config(str(chemin))
    preparer_tls(config)
    print("\n  ✔ " + _t("Dossier : ") + str(stockage))
    if empreinte_serveur(config):
        print("  ✔ " + _t("HTTPS prêt (certificat maison)."))
    if input("\n  " + _t("Démarrer SyncMaison avec l'ordinateur ? [O/n] ")).strip().lower() not in ("n", "non", "no"):
        print("  ✔ " + regler_demarrage_auto(str(chemin)))
    if SYSTEME == "windows":
        print("\n  " + _t("Si Windows demande l'accès au réseau : coche « Réseaux privés » et autorise."))
    if SYSTEME == "mac":
        print("\n  " + _t("Si macOS demande d'accepter les connexions entrantes : clique « Autoriser »."))
    return config


def assistant(chemin_config: str):
    """Double-clic sur l'appli : installe au besoin, démarre le serveur et ouvre la page d'administration."""
    import webbrowser
    config = Config(chemin_config) if Path(chemin_config).exists() else installer_assistant(chemin_config)
    if not serveur_repond(config.port):
        lancer_en_arriere_plan(chemin_config)
        for _ in range(40):
            if serveur_repond(config.port + 1) or serveur_repond(config.port):
                break
            time.sleep(0.25)
    url = adresse_admin(config)
    print("\n  ✔ " + _t("SyncMaison fonctionne. Page d'administration : ") + url)
    print("  " + _t("Tu peux fermer cette fenêtre, le serveur continue."))
    webbrowser.open(url)
    time.sleep(3)


def main(argv=None):
    if argv is None and len(sys.argv) == 1:  # double-clic, sans rien
        return assistant(CONFIG_DEFAUT)
    ap = argparse.ArgumentParser(description="Serveur SyncMaison (Linux, Windows, macOS)")
    ap.add_argument("--config", default=CONFIG_DEFAUT)
    sous = ap.add_subparsers(dest="commande", required=True)
    sous.add_parser("demarrer")
    sous.add_parser("installer", help="assistant : dossier, HTTPS maison, démarrage automatique")
    sous.add_parser("admin", help="démarrer au besoin et ouvrir la page d'administration")
    da = sous.add_parser("demarrage-auto", help="lancer (ou non) le serveur à l'ouverture de session")
    da.add_argument("etat", choices=["oui", "non"])
    sous.add_parser("empreinte", help="empreinte du certificat maison (à comparer au jumelage)")
    aj = sous.add_parser("ajouter-appareil")
    aj.add_argument("nom")
    aj.add_argument("--code", action="store_true", help="(par défaut) code court de 15 minutes, PC ou Android")
    aj.add_argument("--jeton", action="store_true", help="ancienne méthode : afficher la clé complète à copier")
    aj.add_argument("--utilisateur", "-u", help="à qui appartient l'appareil (sinon : le propriétaire)")
    sous.add_parser("appareils")
    au = sous.add_parser("ajouter-utilisateur", help="nouvel utilisateur, avec son propre dossier")
    au.add_argument("nom")
    sous.add_parser("utilisateurs", help="liste les utilisateurs et leurs appareils")
    pc = sous.add_parser("partage-creer", help="dossier partagé entre utilisateurs (ex. Famille)")
    pc.add_argument("nom")
    pc.add_argument("--membres", "-m", required=True, help="utilisateurs séparés par des virgules")
    sous.add_parser("partages", help="liste les dossiers partagés et leurs membres")
    pm = sous.add_parser("partage-membres", help="changer les membres d'un dossier partagé")
    pm.add_argument("nom")
    pm.add_argument("membres", help="utilisateurs séparés par des virgules")
    pr = sous.add_parser("partage-retirer", help="retirer un dossier partagé de la liste (fichiers gardés)")
    pr.add_argument("nom")
    sous.add_parser("demenager", help="mettre le dossier du propriétaire dans le dossier des utilisateurs")
    sous.add_parser("version")
    rs = sous.add_parser("restaurer", help="remettre un dossier comme il était à une date (rien n'est perdu)")
    rs.add_argument("dossier", help="bureau, documents, musique, images, videos ou telechargements")
    rs.add_argument("date", help="« AAAA-MM-JJ HH:MM » (heure du Pi)")
    rs.add_argument("--retirer-nouveaux", action="store_true",
                    help="mettre aussi dans « Fichiers supprimés » les fichiers créés après cette date")
    rs.add_argument("--appliquer", action="store_true", help="le faire (sans : montre seulement ce qui changerait)")
    rs.add_argument("--utilisateur", "-u")
    fu = sous.add_parser("fusionner-contacts", help="fusionner les contacts en double (même nom)")
    fu.add_argument("--appliquer", action="store_true", help="faire la fusion (sans : liste seulement)")
    fu.add_argument("--utilisateur", "-u")
    ir = sous.add_parser("importer-radicale", help="copier les contacts et calendriers de Radicale (rien n'est effacé)")
    ir.add_argument("dossier", nargs="?", default="/var/lib/radicale/collections",
                    help="dossier de stockage de Radicale (filesystem_folder dans sa config)")
    ir.add_argument("--utilisateur", "-u")
    args = ap.parse_args(argv)
    config = Config(args.config)

    if args.commande == "version":
        return print(VERSION)
    if args.commande == "installer":
        installer_assistant(args.config)
        return assistant(args.config)
    if args.commande == "admin":
        return assistant(args.config)
    if args.commande == "demarrage-auto":
        return print(regler_demarrage_auto(args.config, args.etat == "oui"))
    if args.commande == "empreinte":
        preparer_tls(config)
        return print(empreinte_serveur(config) or _t("Pas de certificat maison (tls n'est pas « auto »)."))
    nom_utilisateur = config.utilisateur_principal
    if getattr(args, "utilisateur", None) and args.commande != "ajouter-appareil":
        nom_utilisateur = verifier_utilisateur(config, args.utilisateur)
        config = config_utilisateur(config, nom_utilisateur)

    def dav_cli():
        return DepotDav(config, lambda: Depot(config).chiffre(), nom_utilisateur)
    if args.commande == "ajouter-utilisateur":
        dossier = ajouter_utilisateur(config, args.nom)
        print(f"Utilisateur « {args.nom} » créé. Son dossier : {dossier}\n\n"
              f"Pour son téléphone : sudo syncmaison-serveur ajouter-appareil telephone-{args.nom} "
              f"--utilisateur {args.nom}\n"
              f"Pour son PC :        sudo syncmaison-serveur ajouter-appareil pc-{args.nom} --utilisateur {args.nom}")
    elif args.commande == "utilisateurs":
        appareils = sorted(set(lire_appareils(config.appareils).values()))
        utilisateurs = lire_utilisateurs(config)
        for nom in noms_utilisateurs(config):
            leurs = [a for a in appareils if utilisateur_de(config, a, utilisateurs) == nom]
            print(f"{nom}  ({config_utilisateur(config, nom).stockage})")
            for a in leurs:
                print(f"    {a}")
            if not leurs:
                print("    (aucun appareil)")
    elif args.commande in ("partage-creer", "partages", "partage-membres", "partage-retirer"):
        def ident_de(nom):
            for i, v in lire_partages(config).items():
                if nom in (i, v["nom"]):
                    return i
            raise SystemExit(f"Dossier partagé « {nom} » inconnu.")
        membres = lambda texte: [m.strip() for m in texte.split(",") if m.strip()]  # noqa: E731
        try:
            if args.commande == "partage-creer":
                i = creer_partage(config, args.nom, membres(args.membres))
                print(f"Dossier partagé « {args.nom} » créé ({i}) : {config.racine / DOSSIER_PARTAGES / args.nom}")
            elif args.commande == "partage-membres":
                regler_membres(config, ident_de(args.nom), membres(args.membres))
                print("Membres changés.")
            elif args.commande == "partage-retirer":
                retirer_partage(config, ident_de(args.nom))
                print("Retiré de la liste. Les fichiers restent sur le NAS.")
            else:
                for i, v in sorted(lire_partages(config).items()):
                    print(f"{v['nom']}  ({i}) : {', '.join(v.get('membres', [])) or 'aucun membre'}")
        except ValueError as e:
            raise SystemExit(str(e))
    elif args.commande == "demenager":
        for ligne in demenager_principal(config, args.config):
            print(ligne)
    elif args.commande == "ajouter-appareil" and not args.jeton:
        code = creer_code(config, args.nom, args.utilisateur)
        print(f"Code de jumelage pour « {args.nom} » (valide 15 minutes, une seule fois) :\n\n    {code}\n\n"
              "Entre-le dans l'application SyncMaison (téléphone, tablette ou PC).")
    elif args.commande == "ajouter-appareil":
        jeton = ajouter_appareil(config, args.nom, args.utilisateur)
        print(f"Appareil « {args.nom} » ajouté.\nJeton (à copier sur le PC, il ne sera plus affiché) :\n{jeton}")
    elif args.commande == "restaurer":
        return restaurer_cli(config, args)
    elif args.commande == "fusionner-contacts":
        r = dav_cli().fusionner_contacts(args.appliquer)
        _proprietaire_dav(config)
        for ligne in r:
            print(ligne)
        if not r:
            print("Aucun contact en double.")
        elif args.appliquer:
            print(f"\n{len(r)} contacts fusionnés. Les anciennes fiches sont dans « Fichiers supprimés/{DAV_DOSSIER} ».")
        else:
            print(f"\n{len(r)} contacts en double. Rien n'a été changé : relance avec --appliquer pour fusionner.")
    elif args.commande == "importer-radicale":
        dav = dav_cli()
        for ligne in dav.importer_radicale(Path(args.dossier)) or ["Rien trouvé dans " + args.dossier]:
            print(ligne)
        _proprietaire_dav(config)
    elif args.commande == "appareils":
        utilisateurs = lire_utilisateurs(config)
        for nom in sorted(set(lire_appareils(config.appareils).values())):
            print(f"{nom}  ({utilisateur_de(config, nom, utilisateurs)})")
    else:
        if config.point_de_montage and not os.path.ismount(config.point_de_montage):
            raise SystemExit(f"Le partage du NAS n'est pas monté sur {config.point_de_montage}.")
        serveur = creer_serveur(config, boucles=True)
        for nom in noms_utilisateurs(config)[1:]:  # les autres utilisateurs : entretien et tri dès le départ
            try:
                serveur.espaces.pour_utilisateur(nom)
            except (OSError, sqlite3.Error) as e:
                print(f"Utilisateur {nom} : {e}", file=sys.stderr)
        schema = "https" if config.certificat else "http"
        print(f"SyncMaison écoute sur {schema}://{config.adresse}:{config.port}, stockage {config.stockage}")
        demarrer_decouverte(config)
        if config.certificat:
            # Page d'administration en HTTP simple, seulement pour cet ordinateur (127.0.0.1).
            try:
                local = ThreadingHTTPServer(("127.0.0.1", config.port + 1), serveur.RequestHandlerClass)
                local.daemon_threads = True
                threading.Thread(target=local.serve_forever, daemon=True).start()
            except OSError as e:
                print(f"Page d'administration locale indisponible : {e}", file=sys.stderr)
        serveur.serve_forever()


if __name__ == "__main__":
    main()
