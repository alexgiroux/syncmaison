#!/usr/bin/env python3
"""Console Pi : interface web pour gérer le Raspberry Pi 5 de la maison.

Plex, Radicale (contacts et calendriers), Obsidian (CouchDB), tinyMediaManager
et les autres conteneurs Docker, plus SyncMaison (appareils, jetons, codes de
jumelage, réglages).

Aucune dépendance en dehors de Python 3.11+. Tourne en root (il faut piloter
systemd et Docker), mais n'accepte que le réseau de la maison et Tailscale,
et demande un mot de passe.

Commandes :
  piadmin.py demarrer        lance la console
  piadmin.py mot-de-passe    choisit (ou change) le mot de passe
"""
from __future__ import annotations

import argparse
import base64
import struct
import configparser
import getpass
import hashlib
import hmac
import http.client
import importlib.util
import ipaddress
import json
import os
import re
import secrets
import shlex
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
import tomllib
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = "1.12.2"
CONFIG_DEFAUT = "/etc/piadmin/config.toml"
ICI = Path(__file__).resolve().parent

SERVICES_DEFAUT = ["plexmediaserver", "radicale", "syncmaison-serveur", "docker", "caddy",
                   "fail2ban", "tailscaled", "glances", "ssh", "smbd", "cron"]
RESEAUX_DEFAUT = ["127.0.0.0/8", "::1/128", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
                  "100.64.0.0/10", "fd7a:115c:a1e0::/48", "fe80::/10"]
PLEX_PREFS = "/var/lib/plexmediaserver/Library/Application Support/Plex Media Server/Preferences.xml"
FICHIERS_PAGE = {"/icone.svg": "image/svg+xml", "/app.js": "text/javascript; charset=utf-8",
                 "/style.css": "text/css; charset=utf-8"}
NOM_VALIDE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")
# Nom d'appareil SyncMaison : lettres (accents permis), chiffres, espaces, . _ - ' (40 au plus)
NOM_APPAREIL = re.compile(r"^[^\W_](?:[\w .'-]{0,38}[^\W_.])?$")


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------
def _lire_toml(chemin: str) -> dict:
    try:
        with open(chemin, "rb") as f:
            return tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def _ip_locale_devinee() -> str:
    """Adresse de ce Pi sur le réseau de la maison (aucun paquet n'est envoyé)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def _domaine_devine(sm: dict) -> str:
    """Domaine : celui de SyncMaison, sinon le bloc « console.… » du Caddyfile."""
    if sm.get("domaine"):
        return sm["domaine"]
    try:
        for ligne in Path("/etc/caddy/Caddyfile").read_text().splitlines():
            m = re.match(r"\s*console\.([\w.-]+)\s*\{", ligne)
            if m:
                return m.group(1)
    except OSError:
        pass
    return ""


class Config:
    def __init__(self, chemin: str | None):
        d = {}
        if chemin and Path(chemin).exists():
            with open(chemin, "rb") as f:
                d = tomllib.load(f)
        self.chemin = chemin
        # Par défaut, seul Caddy (sur le Pi) parle à la console : il fournit le HTTPS.
        self.adresse = d.get("adresse", "127.0.0.1")
        self.proxys = set(d.get("proxys", ["127.0.0.1", "::1"]))
        self.port = int(d.get("port", 8780))
        self.certificat = d.get("certificat", "")
        self.cle = d.get("cle", "")
        sm = _lire_toml(d.get("syncmaison_config", "/etc/syncmaison/serveur.toml"))
        self.domaine = d.get("domaine") or _domaine_devine(sm)
        self.ip_locale = d.get("ip_locale") or _ip_locale_devinee()
        self.motdepasse = Path(d.get("motdepasse", "/etc/piadmin/motdepasse.json"))
        # Double authentification (code à 6 chiffres d'une app comme Aegis ou Google Authenticator)
        self.totp = Path(d.get("totp", "/etc/piadmin/totp.json"))
        self.services = list(d.get("services", SERVICES_DEFAUT))
        self.reseaux = [ipaddress.ip_network(r) for r in d.get("reseaux_autorises", RESEAUX_DEFAUT)]
        self.disques = list(d.get("disques", ["/"] + ([sm["point_de_montage"]] if sm.get("point_de_montage") else [])))
        self.docker = d.get("docker", "/var/run/docker.sock")
        self.plex_url = d.get("plex_url", "http://127.0.0.1:32400")
        self.plex_preferences = d.get("plex_preferences", PLEX_PREFS)
        self.radicale_config = d.get("radicale_config", "/etc/radicale/config")
        self.radicale_url = d.get("radicale_url", f"https://{self.domaine}/")  # adresse publique (Caddy)
        self.couchdb_conteneur = d.get("couchdb_conteneur", "obsidian-couchdb")
        self.couchdb_url = d.get("couchdb_url", "http://127.0.0.1:5984")
        self.couchdb_public = d.get("couchdb_public", f"https://notes.{self.domaine}")  # pour le plugin Obsidian
        self.syncmaison_config = d.get("syncmaison_config", "/etc/syncmaison/serveur.toml")
        self.syncmaison_code = d.get("syncmaison_code", "/opt/syncmaison/syncmaison_serveur.py")
        self.syncmaison_service = d.get("syncmaison_service", "syncmaison-serveur")
        # Dossiers du NAS où chercher les mises à jour (piadmin*.zip, syncmaison*.zip).
        # Le 1er est dans Documents : sur un PC, c'est ~/Documents/Mises à jour Pi.
        stockage = sm.get("stockage", "/srv/syncmaison/synchronisation/principal")
        self.mises_a_jour = [Path(p) for p in d.get("mises_a_jour", [
            f"{stockage}/fichiers/documents/Mises à jour Pi", f"{stockage}/fichiers/telechargements"])]
        # Chiffrement complet : Documents est illisible pour le Pi ; le dossier partagé « Mises à jour Pi »
        # (jamais chiffré) sert alors. Toujours cherché, même avec une liste écrite dans config.toml.
        racine = Path(sm.get("racine") or Path(stockage).parent)
        partage_maj = racine / "Dossiers partagés" / "Mises à jour Pi"
        if partage_maj not in self.mises_a_jour:
            self.mises_a_jour.append(partage_maj)
        # Explorateur de fichiers : suppression permise seulement dans ces dossiers.
        self.zones_suppression = [Path(p) for p in d.get("zones_suppression", [
            "/home", "/tmp", "/var/tmp", "/var/log", "/mnt", "/media", "/srv",
            "/opt/piadmin.ancien", "/opt/syncmaison.ancien"])]
        self.dossier_console = Path(d.get("dossier_console", str(ICI)))
        self.dossier_syncmaison = Path(d.get("dossier_syncmaison", "/opt/syncmaison"))
        # Liens vers les interfaces des conteneurs : {"nom": "http://…"} (sinon, deviné par les ports)
        self.liens = dict(d.get("liens", {}))


# --------------------------------------------------------------------------
# Mot de passe et sessions
# --------------------------------------------------------------------------
ITERATIONS = 310_000


def hacher_mdp(mdp: str, sel: bytes | None = None) -> dict:
    sel = sel or secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac("sha256", mdp.encode(), sel, ITERATIONS)
    return {"sel": sel.hex(), "hash": h.hex(), "iterations": ITERATIONS}


def verifier_mdp(fichier: Path, mdp: str) -> bool:
    try:
        d = json.loads(fichier.read_text())
    except (OSError, ValueError):
        return False
    h = hashlib.pbkdf2_hmac("sha256", mdp.encode(), bytes.fromhex(d["sel"]), int(d["iterations"]))
    return hmac.compare_digest(h.hex(), d["hash"])


def ecrire_mdp(fichier: Path, mdp: str):
    fichier.parent.mkdir(parents=True, exist_ok=True)
    tmp = fichier.with_suffix(".tmp")
    tmp.write_text(json.dumps(hacher_mdp(mdp)))
    os.chmod(tmp, 0o600)
    os.replace(tmp, fichier)


def totp_code(secret: str, compteur: int) -> str:
    cle = base64.b32decode(secret.upper() + "=" * (-len(secret) % 8))
    h = hmac.new(cle, struct.pack(">Q", compteur), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    return f"{(struct.unpack('>I', h[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


class DoubleAuth:
    """Codes TOTP (RFC 6238) : 30 secondes, une marge d'un pas, un code ne sert qu'une fois."""

    def __init__(self, fichier: Path):
        self.fichier, self.verrou, self.dernier = fichier, threading.Lock(), -1

    def active(self) -> bool:
        return self.fichier.exists()

    def verifier(self, code: str, maintenant: float | None = None) -> bool:
        code = "".join(c for c in str(code) if c.isdigit())
        if len(code) != 6:
            return False
        secret = json.loads(self.fichier.read_text())["secret"]
        pas = int((maintenant or time.time()) // 30)
        with self.verrou:
            for p in (pas - 1, pas, pas + 1):
                if p > self.dernier and hmac.compare_digest(totp_code(secret, p), code):
                    self.dernier = p
                    return True
        return False


def creer_totp(fichier: Path, domaine: str) -> tuple[str, str]:
    secret = base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
    fichier.parent.mkdir(parents=True, exist_ok=True)
    tmp = fichier.with_suffix(".tmp")
    tmp.write_text(json.dumps({"secret": secret}))
    os.chmod(tmp, 0o600)
    os.replace(tmp, fichier)
    uri = f"otpauth://totp/Console%20Pi:{urllib.parse.quote(domaine)}?secret={secret}&issuer=Console%20Pi"
    return secret, uri


class Sessions:
    DUREE = 12 * 3600

    def __init__(self):
        self.verrou = threading.Lock()
        self.sessions: dict[str, dict] = {}
        self.echecs: dict[str, list[float]] = {}

    def creer(self) -> tuple[str, str]:
        sid, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        with self.verrou:
            self.sessions[sid] = {"expire": time.time() + self.DUREE, "csrf": csrf}
        return sid, csrf

    def lire(self, sid: str | None) -> dict | None:
        if not sid:
            return None
        with self.verrou:
            s = self.sessions.get(sid)
            if s and s["expire"] > time.time():
                return s
            self.sessions.pop(sid, None)
        return None

    def fermer(self, sid: str):
        with self.verrou:
            self.sessions.pop(sid, None)

    def bloque(self, ip: str) -> bool:
        with self.verrou:
            maintenant = time.time()
            for cle in list(self.echecs):
                self.echecs[cle] = [x for x in self.echecs[cle] if maintenant - x < 900]
                if not self.echecs[cle]:
                    del self.echecs[cle]
            # 5 essais ratés par adresse, et 30 au total (attaque venant de plusieurs adresses)
            total = sum(len(t) for t in self.echecs.values())
            return len(self.echecs.get(ip, [])) >= 5 or total >= 30

    def echec(self, ip: str):
        with self.verrou:
            self.echecs.setdefault(ip, []).append(time.time())


# --------------------------------------------------------------------------
# Outils
# --------------------------------------------------------------------------
def lancer(cmd: list[str], entree: str | None = None, delai: float = 30) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, input=entree, capture_output=True, text=True, timeout=delai)
        return r.returncode, (r.stdout + r.stderr).strip()
    except FileNotFoundError:
        return 127, f"commande introuvable : {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "trop long, abandonné"


class Erreur(Exception):
    def __init__(self, message: str, statut: int = 400):
        super().__init__(message)
        self.statut = statut


# --------------------------------------------------------------------------
# Système
# --------------------------------------------------------------------------
_cpu_precedent: list | None = None
_cpu_verrou = threading.Lock()


def _lire_cpu() -> tuple[int, int]:
    champs = [int(x) for x in Path("/proc/stat").read_text().splitlines()[0].split()[1:]]
    inactif = champs[3] + (champs[4] if len(champs) > 4 else 0)  # idle + iowait
    return sum(champs[:8]), inactif


def utilisation_cpu() -> float | None:
    """Vrai pourcentage d'utilisation du processeur (0 à 100), depuis la dernière mesure."""
    global _cpu_precedent
    try:
        with _cpu_verrou:
            if _cpu_precedent is None or time.time() - _cpu_precedent[2] > 60:
                t1, i1 = _lire_cpu()
                time.sleep(0.5)
            else:
                t1, i1 = _cpu_precedent[0], _cpu_precedent[1]
            t2, i2 = _lire_cpu()
            if t2 - t1 <= 0:  # appels trop rapprochés : on remesure
                time.sleep(0.5)
                t2, i2 = _lire_cpu()
            _cpu_precedent = [t2, i2, time.time()]
            return round(100 * (1 - (i2 - i1) / (t2 - t1)), 1) if t2 > t1 else None
    except (OSError, ValueError, IndexError):
        return None


_reseau_precedent: dict = {}
_IGNORER_INTERFACES = ("lo", "docker", "veth", "br-", "virbr", "tailscale", "dummy")


def _lire_reseau() -> dict[str, tuple[int, int]]:
    compteurs = {}
    for ligne in Path("/proc/net/dev").read_text().splitlines()[2:]:
        nom, _, reste = ligne.partition(":")
        nom, champs = nom.strip(), reste.split()
        if nom.startswith(_IGNORER_INTERFACES) or len(champs) < 9:
            continue
        compteurs[nom] = (int(champs[0]), int(champs[8]))  # octets reçus, envoyés
    return compteurs


def utilisation_reseau() -> dict | None:
    """Débit actuel (octets/s) des cartes réseau du Pi (Ethernet, Wi-Fi), et totaux depuis le démarrage."""
    try:
        maintenant, actuel = time.time(), _lire_reseau()
    except OSError:
        return None
    precedent = _reseau_precedent.get("mesure")
    if not precedent or maintenant - precedent[0] > 60 or maintenant - precedent[0] < 0.2:
        time.sleep(0.5)
        precedent = (maintenant, actuel)
        maintenant, actuel = time.time(), _lire_reseau()
    _reseau_precedent["mesure"] = (maintenant, actuel)
    duree = maintenant - precedent[0]
    recu = sum(max(0, v[0] - precedent[1].get(k, v)[0]) for k, v in actuel.items())
    envoye = sum(max(0, v[1] - precedent[1].get(k, v)[1]) for k, v in actuel.items())
    actives = [k for k, v in actuel.items() if v[0] or v[1]]
    return {"recu": recu / duree, "envoye": envoye / duree, "interfaces": actives,
            "total_recu": sum(v[0] for v in actuel.values()), "total_envoye": sum(v[1] for v in actuel.values())}


def infos_systeme(config: Config) -> dict:
    def lire(p, defaut=""):
        try:
            return Path(p).read_text().strip()
        except OSError:
            return defaut

    mem = {}
    for ligne in lire("/proc/meminfo").splitlines():
        cle, _, val = ligne.partition(":")
        mem[cle] = int(val.split()[0]) * 1024 if val.split() else 0
    temp = lire("/sys/class/thermal/thermal_zone0/temp")
    disques = []
    for p in config.disques:
        try:
            u = shutil.disk_usage(p)
            disques.append({"chemin": p, "total": u.total, "utilise": u.used, "libre": u.free,
                            "monte": p == "/" or os.path.ismount(p)})
        except OSError:
            disques.append({"chemin": p, "monte": False})
    charge = os.getloadavg()
    return {
        "nom": socket.gethostname(),
        "modele": lire("/proc/device-tree/model").rstrip("\x00"),
        "depuis": float(lire("/proc/uptime", "0").split()[0]),
        "charge": charge,
        "cpu": utilisation_cpu(),
        "reseau": utilisation_reseau(),
        "coeurs": os.cpu_count(),
        "temperature": int(temp) / 1000 if temp.isdigit() else None,
        "memoire": {"total": mem.get("MemTotal", 0), "disponible": mem.get("MemAvailable", 0)},
        "disques": disques,
        "version": VERSION,
    }


# --------------------------------------------------------------------------
# Services systemd
# --------------------------------------------------------------------------
def etat_service(nom: str) -> dict | None:
    code, sortie = lancer(["systemctl", "show", nom, "--no-pager", "-p", "LoadState", "-p", "ActiveState",
                           "-p", "SubState", "-p", "UnitFileState", "-p", "Description",
                           "-p", "ActiveEnterTimestamp"])
    if code != 0:
        return None
    d = dict(l.split("=", 1) for l in sortie.splitlines() if "=" in l)
    if d.get("LoadState") != "loaded":
        return None
    return {"nom": nom, "description": d.get("Description", ""), "actif": d.get("ActiveState"),
            "sous_etat": d.get("SubState"), "demarrage_auto": d.get("UnitFileState"),
            "depuis": d.get("ActiveEnterTimestamp", "")}


PAQUETS_SERVICES = {"radicale": "radicale", "plexmediaserver": "plexmediaserver", "caddy": "caddy",
                    "docker": "docker-ce", "fail2ban": "fail2ban", "tailscaled": "tailscale",
                    "glances": "glances", "ssh": "openssh-server", "smbd": "samba", "cron": "cron"}


def versions_paquets(paquets: list[str]) -> dict:
    """{paquet: {"installee", "candidate", "maj"}} d'après dpkg et la dernière vérification apt."""
    res = {}
    code, sortie = lancer(["dpkg-query", "-W", "-f", "${Package}\t${Version}\t${db:Status-Status}\n", *paquets])
    for l in sortie.splitlines():
        champs = l.split("\t")
        if len(champs) == 3 and champs[2] == "installed":
            res[champs[0]] = {"installee": champs[1], "candidate": champs[1], "maj": False}
    if res:
        code, sortie = lancer(["apt-cache", "policy", *res], delai=60)
        courant = None
        for l in sortie.splitlines():
            if l and not l.startswith(" ") and l.endswith(":"):
                courant = l[:-1]
            elif courant in res and l.strip().startswith(("Candidate:", "Candidat :", "Candidat:")):
                cand = l.split(":", 1)[1].strip()
                if cand and cand != "(none)":
                    res[courant]["candidate"] = cand
                    res[courant]["maj"] = cand != res[courant]["installee"] and \
                        lancer(["dpkg", "--compare-versions", cand, "gt", res[courant]["installee"]])[0] == 0
    return res


def services(config: Config) -> list:
    liste = [e for e in (etat_service(n) for n in config.services) if e]
    paquets = versions_paquets([PAQUETS_SERVICES[s["nom"]] for s in liste if s["nom"] in PAQUETS_SERVICES])
    for s in liste:
        v = paquets.get(PAQUETS_SERVICES.get(s["nom"], ""))
        if v:
            s.update({"paquet": PAQUETS_SERVICES[s["nom"]], "version": v["installee"],
                      "nouvelle_version": v["candidate"] if v["maj"] else None})
    return liste


def action_service(config: Config, nom: str, action: str) -> str:
    if nom not in config.services:
        raise Erreur("service inconnu", 404)
    if action not in ("start", "stop", "restart"):
        raise Erreur("action inconnue")
    code, sortie = lancer(["systemctl", action, nom], delai=90)
    if code != 0:
        raise Erreur(sortie or f"échec de systemctl {action}", 500)
    return "ok"


def journal_service(config: Config, nom: str) -> str:
    if nom not in config.services:
        raise Erreur("service inconnu", 404)
    return lancer(["journalctl", "-u", nom, "-n", "120", "--no-pager", "-o", "short-iso"])[1]


# --------------------------------------------------------------------------
# Docker (par son socket, sans le client docker)
# --------------------------------------------------------------------------
class ConnexionUnix(http.client.HTTPConnection):
    def __init__(self, chemin: str, delai: float = 30):
        super().__init__("localhost", timeout=delai)
        self.chemin = chemin

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.chemin)


def docker(config: Config, methode: str, chemin: str, delai: float = 30, corps=None) -> tuple[int, bytes]:
    c = ConnexionUnix(config.docker, delai)
    try:
        if corps is not None:
            c.request(methode, chemin, body=json.dumps(corps), headers={"Content-Type": "application/json"})
        else:
            c.request(methode, chemin, headers={"Content-Length": "0"} if methode in ("POST", "DELETE") else {})
        r = c.getresponse()
        return r.status, r.read()
    except OSError as e:
        raise Erreur(f"Docker ne répond pas ({e})", 503)
    finally:
        c.close()


def conteneurs(config: Config) -> list:
    statut, corps = docker(config, "GET", "/containers/json?all=1")
    if statut != 200:
        raise Erreur(f"Docker : {statut}", 502)
    liste = []
    for c in json.loads(corps):
        nom = c["Names"][0].lstrip("/") if c.get("Names") else c["Id"][:12]
        vus, ports = set(), []
        for p in sorted(c.get("Ports", []), key=lambda p: (p.get("PublicPort") or 0, ":" in p.get("IP", ""))):
            if p.get("PublicPort") and (p["PublicPort"], p.get("PrivatePort")) not in vus:  # IPv4 et IPv6 : une fois
                vus.add((p["PublicPort"], p.get("PrivatePort")))
                ports.append((p["PublicPort"], p.get("PrivatePort"), p.get("IP", "")))
        lien = config.liens.get(nom)
        publics = [p for p in ports if not p[2].startswith("127.") and p[2] != "::1"]
        if not lien and publics:
            port = publics[0][0]
            lien = f"{'https' if publics[0][1] in (443, 8443) else 'http'}://{config.ip_locale}:{port}"
        liste.append({
            "id": c["Id"][:12], "nom": nom, "image": c.get("Image", ""), "etat": c.get("State", ""),
            "statut": c.get("Status", ""), "lien": lien,
            "ports": [f"{p[0]}→{p[1]}" + (" (Pi seulement)" if p[2].startswith("127.") else "") for p in ports],
            "projet": c.get("Labels", {}).get("com.docker.compose.project", ""),
            "dossier_compose": c.get("Labels", {}).get("com.docker.compose.project.working_dir", ""),
            "fichiers_compose": c.get("Labels", {}).get("com.docker.compose.project.config_files", ""),
            "image_id": c.get("ImageID", ""),
        })
    return sorted(liste, key=lambda c: (c["projet"] or c["nom"], c["nom"]))


JOURNAUX_TACHES = Path("/var/log/piadmin")

# ---------------------------------------------------------------- versions des images et nouveautés
_images: dict[str, dict] = {}          # id d'image -> infos (une image ne change jamais)
_distant: dict[str, tuple] = {}        # référence (ex. couchdb:3) -> (quand, empreinte distante | None, erreur)
_distant_verrou = threading.Lock()
DUREE_CACHE_DISTANT = 6 * 3600


def infos_image(config: Config, image_id: str) -> dict:
    if image_id in _images:
        return _images[image_id]
    statut, corps = docker(config, "GET", f"/images/{urllib.parse.quote(image_id, safe=':')}/json")
    if statut != 200:
        return {}
    i = json.loads(corps)
    cfg = i.get("Config") or {}
    etiquettes = cfg.get("Labels") or {}
    version = etiquettes.get("org.opencontainers.image.version") or etiquettes.get("version")
    if not version:
        for v in cfg.get("Env") or []:
            k, _, val = v.partition("=")
            if k.endswith("_VERSION") and k not in ("GPG_VERSION", "GOSU_VERSION", "PYTHON_VERSION", "NODE_VERSION",
                                                     "JAVA_VERSION", "PHP_VERSION", "NGINX_VERSION") and val:
                version = val
                break
    infos = {"version": version, "digests": [d.split("@", 1)[1] for d in i.get("RepoDigests") or [] if "@" in d],
             "cree": i.get("Created", "")[:10]}
    _images[image_id] = infos
    return infos


def reference_image(config: Config, nom: str) -> str:
    statut, corps = docker(config, "GET", f"/containers/{urllib.parse.quote(nom)}/json")
    return (json.loads(corps).get("Config") or {}).get("Image", "") if statut == 200 else ""


def verifier_distant(config: Config, ref: str, forcer: bool = False) -> tuple:
    with _distant_verrou:
        c = _distant.get(ref)
        if c and not forcer and time.time() - c[0] < DUREE_CACHE_DISTANT:
            return c
    # Docker demande lui-même au registre (Docker Hub, ghcr.io…) l'empreinte de la version publiée.
    try:
        statut, corps = docker(config, "GET", f"/distribution/{urllib.parse.quote(ref, safe=':/@')}/json", delai=30)
        if statut == 200:
            res = (time.time(), json.loads(corps)["Descriptor"]["digest"], "")
        else:
            res = (time.time(), None, json.loads(corps or b"{}").get("message", f"registre : {statut}"))
    except (Erreur, KeyError, ValueError) as e:
        res = (time.time(), None, str(e))
    with _distant_verrou:
        _distant[ref] = res
    return res


_verif_en_cours = threading.Event()


def _verifier_en_arriere_plan(config: Config):
    if _verif_en_cours.is_set():
        return
    _verif_en_cours.set()

    def tache():
        try:
            versions_conteneurs(config, attendre=True)
        except Exception:
            pass
        finally:
            _verif_en_cours.clear()
    threading.Thread(target=tache, daemon=True).start()


def versions_conteneurs(config: Config, forcer: bool = False, attendre: bool = False) -> dict:
    """Pour chaque conteneur : version installée et s'il existe une image plus récente.
    Sans « attendre », on répond tout de suite avec ce qu'on sait, et on vérifie en arrière-plan."""
    liste = conteneurs(config)
    refs = {c["nom"]: reference_image(config, c["nom"]) for c in liste}
    a_verifier = {r for r in refs.values() if r and "@" not in r}
    if forcer or attendre:
        with ThreadPoolExecutor(max_workers=4) as ex:
            distants = dict(zip(a_verifier, ex.map(lambda r: verifier_distant(config, r, forcer), a_verifier)))
    else:
        with _distant_verrou:
            distants = {r: _distant[r] for r in a_verifier if r in _distant}
        if len(distants) < len(a_verifier) or any(time.time() - d[0] > DUREE_CACHE_DISTANT for d in distants.values()):
            _verifier_en_arriere_plan(config)
    resultat = {}
    for c in liste:
        img = infos_image(config, c["image_id"]) if c["image_id"] else {}
        ref = refs.get(c["nom"], "")
        tag = ref.rsplit(":", 1)[1] if ":" in ref.rsplit("/", 1)[-1] else "latest"
        d = distants.get(ref)
        if not ref or "@" in ref:
            maj, note = None, "version épinglée"
        elif not d:
            maj, note = None, "vérification en cours"
        elif d[1] is None:
            maj, note = None, d[2] or "registre injoignable"
        elif not img.get("digests"):
            maj, note = None, "image construite sur le Pi"
        else:
            maj, note = d[1] not in img["digests"], ""
        resultat[c["nom"]] = {"version": img.get("version") or tag, "tag": tag, "ref": ref, "maj": maj,
                              "note": note, "verifie": d[0] if d else None, "cree": img.get("cree", "")}
    return resultat


def _verification_periodique(config: Config):
    time.sleep(60)
    while True:
        try:
            versions_conteneurs(config, attendre=True)
        except Exception as e:
            print(f"piadmin: vérification des images : {e}", file=sys.stderr, flush=True)
        time.sleep(DUREE_CACHE_DISTANT)


# ---------------------------------------------------------------- recréer un conteneur sans docker compose
def _sans_valeurs_image(cfg: dict, image_cfg: dict) -> dict:
    """Garde seulement les réglages propres au conteneur, pas ceux qui venaient de l'ancienne image."""
    cfg = dict(cfg)
    env_image = set(image_cfg.get("Env") or [])
    cfg["Env"] = [e for e in cfg.get("Env") or [] if e not in env_image]
    lab_image = image_cfg.get("Labels") or {}
    cfg["Labels"] = {k: v for k, v in (cfg.get("Labels") or {}).items() if lab_image.get(k) != v}
    for cle in ("Cmd", "Entrypoint", "WorkingDir", "User", "ExposedPorts", "Volumes", "Healthcheck", "StopSignal"):
        if cfg.get(cle) == image_cfg.get(cle):
            cfg.pop(cle, None)
    cfg.pop("Image", None)
    cfg.pop("Hostname", None)
    return cfg


def recreer_conteneur(config: Config, nom: str) -> int:
    """Télécharge la nouvelle image et recrée le conteneur avec les mêmes réglages (remis en état si échec)."""
    def dire(t):
        print(t, flush=True)

    def api(methode, chemin, corps=None, delai=120, ok=(200, 201, 204, 304)):
        statut, brut = docker(config, methode, chemin, delai=delai, corps=corps)
        if statut not in ok:
            raise Erreur(f"{methode} {chemin} : {statut} {brut[:300].decode(errors='replace')}")
        return json.loads(brut) if brut.strip().startswith(b"{") else brut

    dire(f"== Début : {time.strftime('%c')}")
    ancien = api("GET", f"/containers/{urllib.parse.quote(nom)}/json")
    ref = ancien["Config"]["Image"]
    depot, _, tag = ref.rpartition(":") if ":" in ref.rsplit("/", 1)[-1] else (ref, "", "latest")
    dire(f"Téléchargement de {depot}:{tag}…")
    # Réponse en flux : une ligne JSON par étape du téléchargement.
    statut, brut = docker(config, "POST", f"/images/create?fromImage={urllib.parse.quote(depot, safe='/')}"
                          f"&tag={urllib.parse.quote(tag)}", delai=3600)
    lignes = brut.decode(errors="replace").splitlines()
    for ligne in lignes[-2:]:
        dire("  " + ligne[:200])
    if statut != 200 or any('"error"' in l for l in lignes):
        raise Erreur("le téléchargement de la nouvelle image a échoué (rien n'a été changé)")
    nouvelle = api("GET", f"/images/{urllib.parse.quote(ref, safe=':/')}/json")
    if nouvelle["Id"] == ancien["Image"]:
        dire("== Déjà à jour : rien de nouveau.")
        return 0
    vieille_image = api("GET", f"/images/{ancien['Image']}/json")
    cfg = _sans_valeurs_image(ancien["Config"], vieille_image.get("Config") or {})
    cfg["Image"] = ref
    cfg["HostConfig"] = ancien["HostConfig"]
    reseaux = ancien.get("NetworkSettings", {}).get("Networks") or {}
    garder = ("Aliases", "IPAMConfig", "Links", "MacAddress", "DriverOpts")
    points = {n: {k: v for k, v in r.items() if k in garder and v} for n, r in reseaux.items()}
    premier = next(iter(points), None)
    if premier:
        cfg["NetworkingConfig"] = {"EndpointsConfig": {premier: points[premier]}}
    etait_en_marche = ancien["State"]["Running"]
    nom_secours = f"{nom}-ancien-{int(time.time())}"
    dire("Arrêt de l'ancien conteneur (gardé de côté au cas où)…")
    api("POST", f"/containers/{ancien['Id']}/stop?t=30", delai=90)
    api("POST", f"/containers/{ancien['Id']}/rename?name={nom_secours}")
    nouveau_id = None
    try:
        dire("Création du nouveau conteneur avec les mêmes réglages…")
        nouveau_id = api("POST", f"/containers/create?name={urllib.parse.quote(nom)}", cfg)["Id"]
        for n, r in points.items():
            if n != premier:
                api("POST", f"/networks/{urllib.parse.quote(n)}/connect", {"Container": nouveau_id, "EndpointConfig": r})
        if etait_en_marche:
            api("POST", f"/containers/{nouveau_id}/start")
            time.sleep(15)
            etat = api("GET", f"/containers/{nouveau_id}/json")["State"]
            if not etat.get("Running") or etat.get("Restarting") or (etat.get("Health") or {}).get("Status") == "unhealthy":
                raise Erreur("le nouveau conteneur ne reste pas en marche")
    except Erreur as e:
        dire(f"⚠ {e} : je remets l'ancien.")
        if nouveau_id:
            docker(config, "DELETE", f"/containers/{nouveau_id}?force=1")
        api("POST", f"/containers/{ancien['Id']}/rename?name={urllib.parse.quote(nom)}")
        if etait_en_marche:
            api("POST", f"/containers/{ancien['Id']}/start")
        dire("== ÉCHEC : l'ancienne version tourne de nouveau.")
        return 1
    docker(config, "DELETE", f"/containers/{ancien['Id']}")  # les volumes et données restent
    docker(config, "POST", "/images/prune?filters=" + urllib.parse.quote(json.dumps({"dangling": ["true"]})), delai=300)
    dire("== Mis à jour et redémarré.")
    dire(f"== Fin : {time.strftime('%c')}")
    return 0


def maj_conteneur_seul(config: Config, nom: str) -> dict:
    c = next((x for x in conteneurs(config) if x["nom"] == nom), None)
    if not c:
        raise Erreur("conteneur inconnu", 404)
    if c["projet"]:
        return maj_projet_docker(config, c["projet"])
    slug = _slug(nom)
    if tache_etat(nom)["en_cours"]:
        raise Erreur("une mise à jour est déjà en cours", 409)
    JOURNAUX_TACHES.mkdir(parents=True, exist_ok=True)
    journal = JOURNAUX_TACHES / f"docker-{slug}.log"
    script = (f"exec >{shlex.quote(str(journal))} 2>&1; /usr/bin/python3 {shlex.quote(str(ICI / 'piadmin.py'))} "
              f"--config {shlex.quote(config.chemin or CONFIG_DEFAUT)} recreer {shlex.quote(nom)}")
    lancer(["systemctl", "reset-failed", f"piadmin-docker-{slug}"])
    code, sortie = lancer(["systemd-run", "--unit", f"piadmin-docker-{slug}", "--collect", "/bin/bash", "-c", script])
    if code != 0:
        raise Erreur(f"impossible de lancer la mise à jour : {sortie}", 500)
    return {"lance": True}


def _slug(nom: str) -> str:
    return re.sub(r"[^a-z0-9-]", "-", nom.lower())[:40] or "x"


def tache_etat(nom: str) -> dict:
    slug = _slug(nom)
    en_cours = lancer(["systemctl", "is-active", "--quiet", f"piadmin-docker-{slug}"])[0] == 0
    try:
        f = JOURNAUX_TACHES / f"docker-{slug}.log"
        journal, date = f.read_text(errors="replace")[-5000:], f.stat().st_mtime
    except OSError:
        journal, date = "", None
    return {"nom": nom, "en_cours": en_cours, "journal": journal, "date": date}


def maj_projet_docker(config: Config, projet: str) -> dict:
    """Télécharge les nouvelles images d'un groupe docker compose et recrée ses conteneurs."""
    membres = [c for c in conteneurs(config) if c["projet"] == projet and projet]
    if not membres:
        raise Erreur("groupe inconnu", 404)
    dossier = membres[0]["dossier_compose"]
    fichiers = [f for f in membres[0]["fichiers_compose"].split(",") if f]
    if not dossier or not fichiers or not all(Path(f).is_file() for f in fichiers):
        raise Erreur("ce conteneur n'a pas été créé avec docker compose (ou son fichier a bougé) : "
                     "la console ne sait pas le recréer", 409)
    slug = _slug(projet)
    if tache_etat(projet)["en_cours"]:
        raise Erreur("une mise à jour de ce groupe est déjà en cours", 409)
    JOURNAUX_TACHES.mkdir(parents=True, exist_ok=True)
    journal = JOURNAUX_TACHES / f"docker-{slug}.log"
    compose = "docker compose -p " + shlex.quote(projet) + "".join(" -f " + shlex.quote(f) for f in fichiers)
    avant = " ".join(f"$(docker inspect -f '{{{{.Image}}}}' {shlex.quote(c['nom'])} 2>/dev/null)" for c in membres)
    script = (f"exec >{shlex.quote(str(journal))} 2>&1; cd {shlex.quote(dossier)} || exit 1; "
              f"echo \"== Début : $(date)\"; AVANT=\"{avant}\"; "
              f"{compose} pull && {compose} up -d || {{ echo '== ÉCHEC'; exit 1; }}; "
              f"APRES=\"{avant}\"; "
              "if [ \"$AVANT\" = \"$APRES\" ]; then echo '== Déjà à jour : rien de nouveau.'; "
              "else echo '== Mis à jour et redémarré.'; docker image prune -f >/dev/null; fi; "
              "echo \"== Fin : $(date)\"")
    lancer(["systemctl", "reset-failed", f"piadmin-docker-{slug}"])
    code, sortie = lancer(["systemd-run", "--unit", f"piadmin-docker-{slug}", "--collect", "/bin/bash", "-c", script])
    if code != 0:
        raise Erreur(f"impossible de lancer la mise à jour : {sortie}", 500)
    return {"lance": True}


def _id_conteneur(config: Config, ident: str) -> str:
    for c in conteneurs(config):
        if ident in (c["id"], c["nom"]):
            return c["id"]
    raise Erreur("conteneur inconnu", 404)


def action_conteneur(config: Config, ident: str, action: str) -> str:
    if action not in ("start", "stop", "restart"):
        raise Erreur("action inconnue")
    cid = _id_conteneur(config, ident)
    statut, corps = docker(config, "POST", f"/containers/{cid}/{action}?t=20", delai=90)
    if statut not in (204, 304):
        raise Erreur(json.loads(corps or b"{}").get("message", f"Docker : {statut}"), 502)
    return "ok"


def demultiplexer(brut: bytes) -> str:
    """Les journaux Docker (sans terminal) arrivent par trames de 8 octets d'en-tête."""
    if not brut or brut[0] not in (0, 1, 2) or brut[1:4] != b"\0\0\0":
        return brut.decode(errors="replace")
    morceaux, i = [], 0
    while i + 8 <= len(brut):
        taille = int.from_bytes(brut[i + 4:i + 8], "big")
        morceaux.append(brut[i + 8:i + 8 + taille])
        i += 8 + taille
    return b"".join(morceaux).decode(errors="replace")


def journal_conteneur(config: Config, ident: str) -> str:
    cid = _id_conteneur(config, ident)
    statut, corps = docker(config, "GET", f"/containers/{cid}/logs?stdout=1&stderr=1&tail=150&timestamps=1")
    if statut != 200:
        raise Erreur(f"Docker : {statut}", 502)
    return demultiplexer(corps)


def env_conteneur(config: Config, nom: str) -> dict:
    statut, corps = docker(config, "GET", f"/containers/{urllib.parse.quote(nom)}/json")
    if statut != 200:
        return {}
    return dict(v.split("=", 1) for v in (json.loads(corps).get("Config", {}).get("Env") or []) if "=" in v)


# --------------------------------------------------------------------------
# Plex
# --------------------------------------------------------------------------
def jeton_plex(config: Config) -> str:
    try:
        return ET.parse(config.plex_preferences).getroot().get("PlexOnlineToken", "")
    except (OSError, ET.ParseError):
        return ""


def plex_requete(config: Config, chemin: str, jeton: str) -> dict:
    u = urllib.parse.urlparse(config.plex_url)
    c = http.client.HTTPConnection(u.hostname, u.port or 32400, timeout=15)
    try:
        c.request("GET", chemin, headers={"Accept": "application/json", "X-Plex-Token": jeton})
        r = c.getresponse()
        corps = r.read()
        if r.status != 200:
            raise Erreur(f"Plex répond {r.status}", 502)
        return json.loads(corps or b"{}").get("MediaContainer", {})
    except OSError as e:
        raise Erreur(f"Plex ne répond pas ({e})", 503)
    finally:
        c.close()


def plex(config: Config) -> dict:
    jeton = jeton_plex(config)
    serveur = plex_requete(config, "/", jeton)
    sections = plex_requete(config, "/library/sections", jeton).get("Directory", [])
    try:
        sessions = plex_requete(config, "/status/sessions", jeton).get("Metadata", [])
    except Erreur:
        sessions = []
    return {
        "nom": serveur.get("friendlyName", ""), "version": serveur.get("version", ""),
        "lien": f"http://{config.ip_locale}:32400/web",
        "bibliotheques": [{"cle": s.get("key"), "titre": s.get("title"), "type": s.get("type"),
                           "en_cours": bool(s.get("refreshing"))} for s in sections],
        "lectures": [{"titre": " – ".join(x for x in (m.get("grandparentTitle"), m.get("title")) if x),
                      "utilisateur": (m.get("User") or {}).get("title", ""),
                      "appareil": (m.get("Player") or {}).get("title", ""),
                      "etat": (m.get("Player") or {}).get("state", "")} for m in sessions],
    }


def plex_actualiser(config: Config, cle: str) -> str:
    if cle != "all" and not cle.isdigit():
        raise Erreur("bibliothèque inconnue")
    chemin = "/library/sections/all/refresh" if cle == "all" else f"/library/sections/{cle}/refresh"
    plex_requete(config, chemin, jeton_plex(config))
    return "ok"


# --------------------------------------------------------------------------
# Radicale (contacts et calendriers)
# --------------------------------------------------------------------------
def config_radicale(config: Config) -> dict:
    cp = configparser.ConfigParser(interpolation=None)
    try:
        cp.read(config.radicale_config)
    except configparser.Error:
        pass
    g = lambda s, o, d: cp.get(s, o, fallback=d).strip()  # noqa: E731
    return {
        "auth": g("auth", "type", "none"),
        "fichier": g("auth", "htpasswd_filename", "/etc/radicale/users"),
        "chiffrement": g("auth", "htpasswd_encryption", "autodetect"),
        "stockage": g("storage", "filesystem_folder", "/var/lib/radicale/collections"),
        "hotes": g("server", "hosts", "localhost:5232"),
        "ssl": g("server", "ssl", "False").lower() in ("true", "1", "yes", "on"),
    }


def utilisateurs_radicale(rc: dict) -> list[str]:
    try:
        return [l.split(":", 1)[0] for l in Path(rc["fichier"]).read_text().splitlines()
                if ":" in l and not l.startswith("#")]
    except OSError:
        return []


def collections_radicale(rc: dict) -> list:
    racine = Path(rc["stockage"]) / "collection-root"
    liste = []
    if not racine.is_dir():
        return liste
    for util in sorted(p for p in racine.iterdir() if p.is_dir()):
        for col in sorted(p for p in util.iterdir() if p.is_dir()):
            try:
                props = json.loads((col / ".Radicale.props").read_text())
            except (OSError, ValueError):
                props = {}
            tag = props.get("tag", "")
            if tag not in ("VCALENDAR", "VADDRESSBOOK"):
                continue
            nb = sum(1 for f in col.iterdir() if f.is_file() and not f.name.startswith("."))
            liste.append({"utilisateur": util.name, "id": col.name,
                          "type": "calendrier" if tag == "VCALENDAR" else "contacts",
                          "nom": props.get("D:displayname") or col.name,
                          "couleur": props.get("ICAL:calendar-color", ""), "elements": nb})
    return liste


def radicale(config: Config) -> dict:
    rc = config_radicale(config)
    port = rc["hotes"].split(",")[0].rsplit(":", 1)[-1]
    return {
        "auth": rc["auth"], "chiffrement": rc["chiffrement"],
        "utilisateurs": utilisateurs_radicale(rc) if rc["auth"] == "htpasswd" else [],
        "collections": collections_radicale(rc),
        "lien": f"{'https' if rc['ssl'] else 'http'}://{config.ip_locale}:{port}/",
        "adresse_publique": config.radicale_url,
    }


def contacts_syncmaison(config: Config) -> dict:
    """Carnets et agendas du serveur CardDAV/CalDAV de SyncMaison (lecture seule, sans rien créer)."""
    sm = module_syncmaison(config)
    c = sm.Config(config.syncmaison_config)
    schema = "https" if c.certificat else "http"
    noms = sm.noms_utilisateurs(c) if _multi(sm) else [getattr(c, "utilisateur_principal", "principal")]
    utilisateurs = []
    for u in noms:
        cu = sm.config_utilisateur(c, u) if _multi(sm) else c
        racine = cu.stockage / getattr(sm, "DAV_DOSSIER", "Contacts et calendriers")
        cols = []
        try:
            dossiers = sorted(d for d in racine.iterdir() if d.is_dir())
        except OSError:
            dossiers = []
        for d in dossiers:
            try:
                brut = (d / ".collection.json").read_bytes()
                if brut.startswith(b"SMR1") and hasattr(sm, "cle_repos"):  # chiffré au repos (serveur 1.19)
                    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
                    brut = AESGCM(sm.cle_repos(cu, u)).decrypt(brut[4:16], brut[16:], b"SMR1")
                infos = json.loads(brut)
            except Exception:
                continue
            agenda = infos.get("type") == "agenda"
            try:
                n = sum(1 for f in d.iterdir() if f.suffix.lower() in (".ics", ".vcf"))
            except OSError:
                n = 0
            cols.append({"nom": infos.get("nom") or d.name, "type": "calendrier" if agenda else "contacts",
                         "couleur": infos.get("couleur", ""), "elements": n})
        utilisateurs.append({"nom": u, "collections": cols})
    rad = etat_service("radicale")
    return {"adresse": f"{schema}://{config.domaine or config.ip_locale}:{c.port}/dav/", "utilisateurs": utilisateurs,
            "radicale": rad}


def radicale_mdp(config: Config, nom: str, mdp: str) -> str:
    rc = config_radicale(config)
    if rc["auth"] != "htpasswd":
        raise Erreur(f"Radicale n'utilise pas de fichier de mots de passe (auth = {rc['auth']})")
    if not NOM_VALIDE.match(nom):
        raise Erreur("nom invalide (lettres, chiffres, . _ - seulement)")
    if len(mdp) < 8 or "\n" in mdp:
        raise Erreur("mot de passe trop court (8 caractères minimum)")
    fichier = Path(rc["fichier"])
    options = {"bcrypt": "-B", "md5": "-m", "plain": "-p", "sha256": "-2", "sha512": "-5"}.get(
        rc["chiffrement"], "-B")
    cmd = ["htpasswd", "-i", options]
    if not fichier.exists():
        cmd.append("-c")
    st = fichier.stat() if fichier.exists() else None
    code, sortie = lancer(cmd + [str(fichier), nom], entree=mdp + "\n")
    if code != 0:
        raise Erreur(sortie or "htpasswd a échoué", 500)
    if st:  # htpasswd réécrit le fichier : on lui remet son propriétaire et ses droits
        os.chown(fichier, st.st_uid, st.st_gid)
        os.chmod(fichier, st.st_mode & 0o777)
    return "ok"


def radicale_supprimer(config: Config, nom: str) -> str:
    rc = config_radicale(config)
    if nom not in utilisateurs_radicale(rc):
        raise Erreur("utilisateur inconnu", 404)
    fichier = Path(rc["fichier"])
    st = fichier.stat()
    code, sortie = lancer(["htpasswd", "-D", str(fichier), nom])
    if code != 0:
        raise Erreur(sortie or "htpasswd a échoué", 500)
    os.chown(fichier, st.st_uid, st.st_gid)
    os.chmod(fichier, st.st_mode & 0o777)
    return "ok"


# --------------------------------------------------------------------------
# Obsidian (CouchDB du plugin Self-hosted LiveSync)
# --------------------------------------------------------------------------
def couchdb_requete(config: Config, methode: str, chemin: str, corps: dict | None = None):
    env = env_conteneur(config, config.couchdb_conteneur)
    u = urllib.parse.urlparse(config.couchdb_url)
    c = http.client.HTTPConnection(u.hostname, u.port or 5984, timeout=20)
    entetes = {"Accept": "application/json", "Content-Type": "application/json"}
    if env.get("COUCHDB_USER"):
        auth = f"{env['COUCHDB_USER']}:{env.get('COUCHDB_PASSWORD', '')}".encode()
        entetes["Authorization"] = "Basic " + base64.b64encode(auth).decode()
    try:
        c.request(methode, chemin, body=json.dumps(corps) if corps is not None else None, headers=entetes)
        r = c.getresponse()
        donnees = json.loads(r.read() or b"{}")
        if r.status >= 400:
            raise Erreur(f"CouchDB : {donnees.get('reason') or r.status}", 502)
        return donnees
    except OSError as e:
        raise Erreur(f"CouchDB ne répond pas ({e})", 503)
    finally:
        c.close()


def obsidian(config: Config) -> dict:
    accueil = couchdb_requete(config, "GET", "/")
    bases = []
    for nom in couchdb_requete(config, "GET", "/_all_dbs"):
        if nom.startswith("_"):
            continue
        i = couchdb_requete(config, "GET", "/" + urllib.parse.quote(nom, safe=""))
        bases.append({"nom": nom, "documents": i.get("doc_count", 0),
                      "taille": (i.get("sizes") or {}).get("file", 0),
                      "donnees": (i.get("sizes") or {}).get("active", 0),
                      "compactage": bool(i.get("compact_running"))})
    env = env_conteneur(config, config.couchdb_conteneur)
    return {"version": accueil.get("version", ""), "bases": bases,
            "utilisateur": env.get("COUCHDB_USER", ""),
            "adresse_publique": config.couchdb_public}


def obsidian_compacter(config: Config, base: str) -> str:
    if base.startswith("_") or base not in couchdb_requete(config, "GET", "/_all_dbs"):
        raise Erreur("base inconnue", 404)
    couchdb_requete(config, "POST", "/" + urllib.parse.quote(base, safe="") + "/_compact", {})
    return "ok"


# --------------------------------------------------------------------------
# Code QR (pour relier un appareil en le scannant) : petit encodeur sans dépendance
# Mode octets, correction M, versions 1 à 10 (jusqu'à 213 caractères).
# --------------------------------------------------------------------------
_QR_BLOCS_M = {  # version : (codes de correction par bloc, [(nb de blocs, octets de données par bloc), …])
    1: (10, [(1, 16)]), 2: (16, [(1, 28)]), 3: (26, [(1, 44)]), 4: (18, [(2, 32)]), 5: (24, [(2, 43)]),
    6: (16, [(4, 27)]), 7: (18, [(4, 31)]), 8: (22, [(2, 38), (2, 39)]), 9: (22, [(3, 36), (2, 37)]),
    10: (26, [(4, 43), (1, 44)])}
_QR_ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38],
             8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50]}
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _rs_reste(donnees: list[int], n: int) -> list[int]:
    gen = [1]
    for i in range(n):
        nouveau = [0] * (len(gen) + 1)
        for j, g in enumerate(gen):
            nouveau[j] ^= g
            nouveau[j + 1] ^= _GF_EXP[_GF_LOG[g] + i] if g else 0
        gen = nouveau
    reste = list(donnees) + [0] * n
    for i in range(len(donnees)):
        f = reste[i]
        if f:
            for j in range(1, len(gen)):
                if gen[j]:
                    reste[i + j] ^= _GF_EXP[_GF_LOG[gen[j]] + _GF_LOG[f]]
    return reste[len(donnees):]


def _bch(valeur: int, poly: int, decalage: int) -> int:
    r = valeur << decalage
    longueur = poly.bit_length()
    while r.bit_length() >= longueur:
        r ^= poly << (r.bit_length() - longueur)
    return (valeur << decalage) | r


def qr_matrice(texte: str, masque: int | None = None) -> list[list[bool]]:
    octets = texte.encode("utf-8")
    for version in range(1, 11):
        ec, groupes = _QR_BLOCS_M[version]
        capacite = sum(n * d for n, d in groupes)
        bits_long = 8 if version < 10 else 16
        if 4 + bits_long + 8 * len(octets) <= capacite * 8:
            break
    else:
        raise ValueError("texte trop long pour le code QR")
    # Données : mode octets (0100), longueur, octets, fin, remplissage
    bits = [0, 1, 0, 0] + [(len(octets) >> i) & 1 for i in range(bits_long - 1, -1, -1)]
    for o in octets:
        bits += [(o >> i) & 1 for i in range(7, -1, -1)]
    bits += [0] * min(4, capacite * 8 - len(bits))
    bits += [0] * (-len(bits) % 8)
    donnees = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    i = 0
    while len(donnees) < capacite:
        donnees.append((0xEC, 0x11)[i % 2])
        i += 1
    blocs, pos = [], 0
    for n, d in groupes:
        for _ in range(n):
            blocs.append(donnees[pos:pos + d])
            pos += d
    corrections = [_rs_reste(b, ec) for b in blocs]
    final = []
    for i in range(max(len(b) for b in blocs)):
        final += [b[i] for b in blocs if i < len(b)]
    for i in range(ec):
        final += [c[i] for c in corrections]
    flux = [(o >> i) & 1 for o in final for i in range(7, -1, -1)] + [0] * (7 if 2 <= version <= 6 else 0)

    taille = 17 + 4 * version
    m = [[False] * taille for _ in range(taille)]
    reserve = [[False] * taille for _ in range(taille)]

    def poser(r, c, v):
        m[r][c] = bool(v)
        reserve[r][c] = True

    for (r0, c0) in ((0, 0), (0, taille - 7), (taille - 7, 0)):  # repères de position
        for r in range(-1, 8):
            for c in range(-1, 8):
                rr, cc = r0 + r, c0 + c
                if 0 <= rr < taille and 0 <= cc < taille:
                    dedans = 0 <= r <= 6 and 0 <= c <= 6
                    poser(rr, cc, dedans and (r in (0, 6) or c in (0, 6) or (2 <= r <= 4 and 2 <= c <= 4)))
    al = _QR_ALIGN[version]
    for r in al:
        for c in al:
            if reserve[r][c]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    poser(r + dr, c + dc, max(abs(dr), abs(dc)) != 1)
    for i in range(8, taille - 8):  # lignes de synchronisation
        poser(6, i, i % 2 == 0)
        poser(i, 6, i % 2 == 0)
    poser(taille - 8, 8, 1)  # module sombre
    for i in range(9):  # zones du format (remplies plus bas)
        if not reserve[8][i]:
            reserve[8][i] = True
        if not reserve[i][8]:
            reserve[i][8] = True
    for i in range(8):
        reserve[8][taille - 1 - i] = True
        reserve[taille - 1 - i][8] = True
    if version >= 7:
        info = _bch(version, 0x1F25, 12)
        for i in range(18):
            b = (info >> i) & 1
            poser(taille - 11 + i % 3, i // 3, b)
            poser(i // 3, taille - 11 + i % 3, b)

    # Placement en zigzag
    k = 0
    c = taille - 1
    vers_haut = True
    while c > 0:
        if c == 6:
            c -= 1
        lignes = range(taille - 1, -1, -1) if vers_haut else range(taille)
        for r in lignes:
            for cc in (c, c - 1):
                if not reserve[r][cc]:
                    m[r][cc] = bool(flux[k]) if k < len(flux) else False
                    k += 1
        vers_haut = not vers_haut
        c -= 2

    masques = [lambda r, c: (r + c) % 2 == 0, lambda r, c: r % 2 == 0, lambda r, c: c % 3 == 0,
               lambda r, c: (r + c) % 3 == 0, lambda r, c: (r // 2 + c // 3) % 2 == 0,
               lambda r, c: (r * c) % 2 + (r * c) % 3 == 0, lambda r, c: ((r * c) % 2 + (r * c) % 3) % 2 == 0,
               lambda r, c: ((r + c) % 2 + (r * c) % 3) % 2 == 0]

    def avec_masque(n):
        g = [ligne[:] for ligne in m]
        for r in range(taille):
            for cc in range(taille):
                if not reserve[r][cc] and masques[n](r, cc):
                    g[r][cc] = not g[r][cc]
        fmt = _bch((0b00 << 3) | n, 0x537, 10) ^ 0x5412  # correction M = 00
        b = [(fmt >> i) & 1 for i in range(15)]
        for i in range(6):
            g[i][8] = b[i]
        g[7][8], g[8][8], g[8][7] = b[6], b[7], b[8]
        for i in range(9, 15):
            g[8][14 - i] = b[i]
        for i in range(8):
            g[8][taille - 1 - i] = b[i]
        for i in range(8, 15):
            g[taille - 15 + i][8] = b[i]
        return [[bool(x) for x in ligne] for ligne in g]

    def penalite(g):
        p = 0
        for lignes in (g, [list(x) for x in zip(*g)]):
            for ligne in lignes:
                serie, prec = 0, None
                for v in ligne:
                    if v == prec:
                        serie += 1
                    else:
                        if serie >= 5:
                            p += serie - 2
                        serie, prec = 1, v
                if serie >= 5:
                    p += serie - 2
                s = "".join("1" if v else "0" for v in ligne)
                p += 40 * (s.count("10111010000") + s.count("00001011101"))
        for r in range(taille - 1):
            for cc in range(taille - 1):
                if g[r][cc] == g[r + 1][cc] == g[r][cc + 1] == g[r + 1][cc + 1]:
                    p += 3
        sombres = sum(map(sum, g))
        p += 10 * (abs(sombres * 20 - taille * taille * 10) // (taille * taille))
        return p

    if masque is not None:
        return avec_masque(masque)
    return min((avec_masque(n) for n in range(8)), key=penalite)


def qr_svg(texte: str, module: int = 6) -> str:
    g = qr_matrice(texte)
    n, marge = len(g), 4
    chemins = "".join(f"M{c + marge},{r + marge}h1v1h-1z" for r in range(n) for c in range(n) if g[r][c])
    cote = n + 2 * marge
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {cote} {cote}" width="{cote * module}" '
            f'height="{cote * module}" shape-rendering="crispEdges"><rect width="100%" height="100%" fill="#fff"/>'
            f'<path d="{chemins}" fill="#000"/></svg>')


# --------------------------------------------------------------------------
# SyncMaison
# --------------------------------------------------------------------------
_module_sm = None
_module_sm_date = None


def module_syncmaison(config: Config):
    """Réutilise le code du serveur SyncMaison installé (mêmes fichiers, même format).
    Rechargé quand le fichier change (mise à jour de SyncMaison)."""
    global _module_sm, _module_sm_date
    try:
        date = Path(config.syncmaison_code).stat().st_mtime
    except OSError:
        date = None
    if _module_sm is None or date != _module_sm_date:
        _module_sm_date = date
        spec = importlib.util.spec_from_file_location("syncmaison_serveur", config.syncmaison_code)
        if spec is None or not Path(config.syncmaison_code).exists():
            raise Erreur("SyncMaison n'est pas installé sur ce Pi", 503)
        _module_sm = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_module_sm)
    return _module_sm


def _activite_syncmaison(base: Path) -> tuple[dict, dict]:
    if not base.exists():
        return {}, {}
    db = sqlite3.connect(f"file:{base}?mode=ro", uri=True, timeout=5)
    try:
        activite = {n: q for n, q in db.execute("SELECT appareil, quand FROM activite")}
        dossiers = {d: {"fichiers": n, "octets": o} for d, n, o in db.execute(
            "SELECT dossier, COUNT(*), COALESCE(SUM(taille),0) FROM fichiers WHERE supprime=0 GROUP BY dossier")}
        return activite, dossiers
    except sqlite3.Error:
        return {}, {}
    finally:
        db.close()


def _multi(sm) -> bool:
    return hasattr(sm, "noms_utilisateurs")  # serveur SyncMaison 1.13 ou plus


def syncmaison(config: Config) -> dict:
    sm = module_syncmaison(config)
    c = sm.Config(config.syncmaison_config)
    activite, dossiers = _activite_syncmaison(c.base)
    codes = sm.lire_appareils(sm.fichier_codes(c))
    schema = "https" if c.certificat else "http"
    noms = sorted(set(sm.lire_appareils(c.appareils).values()))
    appareils = [{"nom": n, "vu": activite.get(n)} for n in noms]
    utilisateurs, demenager = [], None
    if _multi(sm):
        liste = sm.lire_utilisateurs(c)
        for u in sm.noms_utilisateurs(c):
            cu = sm.config_utilisateur(c, u)
            act, dos = (activite, dossiers) if u == c.utilisateur_principal else _activite_syncmaison(cu.base)
            leurs = [a for a in appareils if sm.utilisateur_de(c, a["nom"], liste) == u]
            for a in leurs:
                a["utilisateur"] = u
                a["vu"] = act.get(a["nom"], a["vu"])
            utilisateurs.append({"nom": u, "dossier": str(cu.stockage), "principal": u == c.utilisateur_principal,
                                 "appareils": len(leurs), "octets": sum(v["octets"] for v in dos.values()),
                                 "fichiers": sum(v["fichiers"] for v in dos.values())})
        if c.stockage != c.racine / c.utilisateur_principal:
            demenager = {"de": str(c.stockage), "vers": str(c.racine / c.utilisateur_principal)}
    return {
        "appareils": appareils,
        "utilisateurs": utilisateurs,
        "racine": str(c.racine) if _multi(sm) else None,
        "partages": _partages(sm, c),
        "partages_possibles": _partages_possibles(sm),
        "demenager": demenager,
        "codes": [{"nom": v["nom"], "expire": v["expire"], "utilisateur": v.get("utilisateur")}
                  for v in codes.values() if v["expire"] > time.time()],
        "dossiers": dossiers,
        "reglages": {"tri": c.tri, "jours_versions": c.jours_versions},
        "stockage": str(c.stockage),
        "adresse_publique": f"{schema}://{config.domaine or config.ip_locale}:{c.port}",
        "adresse_locale": config.ip_locale,
        "port": c.port,
        "version": version_syncmaison(config),
    }


def syncmaison_ajouter(config: Config, nom: str, type_: str, utilisateur: str = "") -> dict:
    sm = module_syncmaison(config)
    c = sm.Config(config.syncmaison_config)
    nom = nom.strip()
    if not NOM_APPAREIL.match(nom):
        raise Erreur("nom invalide (lettres, chiffres, espaces, . _ - seulement)")
    extra = (utilisateur,) if utilisateur and _multi(sm) else ()
    try:
        if type_ == "android" or _codes_partout(sm):
            return _reponse_code(config, c, sm.creer_code(c, nom, *extra), sm)
        return {"jeton": sm.ajouter_appareil(c, nom, *extra)}  # ancien serveur : clé à copier
    except SystemExit as e:
        raise Erreur(str(e), 409)


def _codes_partout(sm) -> bool:
    """Serveur SyncMaison 1.14+ : un code de jumelage marche aussi pour un PC et pour une nouvelle clé."""
    import inspect
    return "remplacer" in inspect.signature(sm.creer_code).parameters


def _reponse_code(config: Config, c, code: str, sm) -> dict:
    schema = "https" if c.certificat else "http"
    lien = f"{schema}://{config.domaine or config.ip_locale}:{c.port}/relier#" + urllib.parse.urlencode({"c": code, "l": config.ip_locale})
    return {"code": code, "minutes": sm.DUREE_CODE // 60, "lien": lien, "qr": qr_svg(lien)}


def syncmaison_ajouter_utilisateur(config: Config, nom: str) -> dict:
    sm = module_syncmaison(config)
    if not _multi(sm):
        raise Erreur("mets d'abord le serveur SyncMaison à jour (1.13 ou plus)", 409)
    c = sm.Config(config.syncmaison_config)
    try:
        return {"dossier": str(sm.ajouter_utilisateur(c, nom.strip()))}
    except SystemExit as e:
        raise Erreur(str(e), 409)
    except OSError as e:
        raise Erreur(f"impossible de créer le dossier : {e}", 500)


def syncmaison_demenager(config: Config) -> dict:
    """Met le dossier du propriétaire dans le dossier des utilisateurs (renommage sur le NAS)."""
    sm = module_syncmaison(config)
    if not _multi(sm):
        raise Erreur("mets d'abord le serveur SyncMaison à jour (1.13 ou plus)", 409)
    c = sm.Config(config.syncmaison_config)
    lancer(["systemctl", "stop", config.syncmaison_service], delai=60)
    try:
        lignes = sm.demenager_principal(c, config.syncmaison_config,
                                        Path(config.chemin or CONFIG_DEFAUT), service=False)
    except SystemExit as e:
        raise Erreur(str(e), 409)
    finally:
        lancer(["systemctl", "start", config.syncmaison_service], delai=60)
    # La console cherche maintenant les mises à jour dans le nouveau dossier (sans redémarrer).
    ancien, nouveau = str(c.stockage), str(c.racine / c.utilisateur_principal)
    config.mises_a_jour = [Path(str(d).replace(ancien, nouveau, 1)) if str(d).startswith(ancien) else d
                           for d in config.mises_a_jour]
    return {"lignes": lignes, "dossier": nouveau}


def _partages_possibles(sm) -> bool:
    return hasattr(sm, "creer_partage")  # serveur SyncMaison 1.18 ou plus


def _partages(sm, c) -> list:
    if not _partages_possibles(sm):
        return []
    racine = c.racine / sm.DOSSIER_PARTAGES
    return [{"id": i, "nom": p.get("nom", i), "membres": p.get("membres", []), "dossier": str(racine / p.get("nom", i))}
            for i, p in sorted(sm.lire_partages(c).items(), key=lambda x: x[1].get("nom", "").lower())]


def _membres(d) -> list:
    m = d.get("membres")
    if not isinstance(m, list) or not all(isinstance(x, str) for x in m):
        raise Erreur("membres invalides")
    return m


def syncmaison_partage(config: Config, action: str, d: dict) -> dict:
    """Dossiers partagés entre utilisateurs : creer / membres / retirer."""
    sm = module_syncmaison(config)
    if not _partages_possibles(sm):
        raise Erreur("mets d'abord le serveur SyncMaison à jour (1.18 ou plus)", 409)
    c = sm.Config(config.syncmaison_config)
    try:
        if action == "creer":
            ident = sm.creer_partage(c, str(d.get("nom", "")).strip(), _membres(d))
        elif action == "membres":
            ident = str(d.get("id", ""))
            sm.regler_membres(c, ident, _membres(d))
        elif action == "retirer":
            ident = str(d.get("id", ""))
            if not sm.retirer_partage(c, ident):
                raise Erreur("dossier partagé inconnu", 404)
        else:
            raise Erreur("introuvable", 404)
    except (ValueError, SystemExit) as e:
        raise Erreur(str(e), 409)
    except OSError as e:
        raise Erreur(f"impossible de créer le dossier : {e}", 500)
    return {"id": ident, "partages": _partages(sm, c)}


# Chiffrement du NAS (gocryptfs) : lancé dans une unité systemd à part (copie longue).
UNITE_CHIFFREMENT = "piadmin-chiffrement"
JOURNAL_CHIFFREMENT = Path("/var/log/piadmin-chiffrement.log")


def _script_chiffrement(config: Config) -> Path:
    return config.dossier_syncmaison / "chiffrer-nas.sh"


def chiffrement_etat(config: Config) -> dict:
    script = _script_chiffrement(config)
    if not script.exists():
        return {"disponible": False}
    code, sortie = lancer(["/bin/bash", str(script), "--etat"], delai=30)
    etat = sortie.strip().splitlines()[-1] if code == 0 and sortie.strip() else "inconnu"
    en_cours = lancer(["systemctl", "is-active", UNITE_CHIFFREMENT])[1].strip() in ("active", "activating")
    journal = ""
    try:
        journal = JOURNAL_CHIFFREMENT.read_text(errors="replace")[-6000:]
    except OSError:
        pass
    maitre = Path(config.syncmaison_config).parent / "nas-cle-maitre.txt"
    cle = None
    if not en_cours and maitre.exists():
        try:
            cle = maitre.read_text().strip()
        except OSError:
            pass
    ancien = None
    try:
        sm = module_syncmaison(config)
        c = sm.Config(config.syncmaison_config)
        if _multi(sm):
            a = c.racine.with_name(c.racine.name + ".avant-chiffrement")
            ancien = str(a) if a.exists() else None
    except Exception:  # noqa: BLE001 - l'état reste utile sans SyncMaison
        pass
    return {"disponible": True, "etat": etat, "en_cours": en_cours, "journal": journal,
            "cle_maitre": cle, "ancien": ancien}


def chiffrement_lancer(config: Config) -> dict:
    script = _script_chiffrement(config)
    if not script.exists():
        raise Erreur("mets d'abord le serveur SyncMaison à jour (1.18 ou plus)", 409)
    e = chiffrement_etat(config)
    if e["en_cours"]:
        raise Erreur("le chiffrement est déjà en cours", 409)
    if e["etat"] != "non-chiffre":
        raise Erreur("le dossier est déjà chiffré", 409)
    lancer(["systemctl", "reset-failed", UNITE_CHIFFREMENT])
    code, sortie = lancer(["systemd-run", "--unit", UNITE_CHIFFREMENT, "--collect", "/bin/bash", "-c",
                           f"umask 077; exec >{JOURNAL_CHIFFREMENT} 2>&1; "
                           f"/bin/bash {shlex.quote(str(script))} --oui; echo \"== Fin (code $?)\""])
    if code != 0:
        raise Erreur(f"impossible de lancer le chiffrement : {sortie}", 500)
    return {"lance": True}


def chiffrement_cle_notee(config: Config) -> dict:
    """La clé maîtresse est notée : on efface la copie gardée sur le Pi."""
    maitre = Path(config.syncmaison_config).parent / "nas-cle-maitre.txt"
    try:
        maitre.unlink()
    except FileNotFoundError:
        pass
    return {"efface": True}


def syncmaison_retirer(config: Config, nom: str, remplacer: bool = False) -> dict:
    """Retire un appareil (son jeton ne marche plus), ou lui donne un nouveau jeton."""
    sm = module_syncmaison(config)
    c = sm.Config(config.syncmaison_config)
    appareils = sm.lire_appareils(c.appareils)
    restants = {h: n for h, n in appareils.items() if n != nom}
    if len(restants) == len(appareils):
        raise Erreur("appareil inconnu", 404)
    if remplacer and _codes_partout(sm):  # code à usage unique : la nouvelle clé va directement dans l'app
        try:
            return _reponse_code(config, c, sm.creer_code(c, nom, remplacer=True), sm)
        except SystemExit as e:
            raise Erreur(str(e), 409)
    resultat = {}
    if remplacer:
        jeton = secrets.token_urlsafe(32)
        restants[sm.hacher_jeton(jeton)] = nom
        resultat["jeton"] = jeton
    sm._ecrire_secret(c.appareils, restants)
    return resultat


def syncmaison_renommer(config: Config, nom: str, nouveau: str) -> dict:
    """Change le nom d'un appareil sur le Pi. Sa clé ne change pas : l'appareil continue sans rien faire.
    (L'app garde son propre nom, ex. le dossier « Appareil photo … », pour ne rien déplacer.)"""
    sm = module_syncmaison(config)
    c = sm.Config(config.syncmaison_config)
    nouveau = nouveau.strip()
    if not NOM_APPAREIL.match(nouveau):
        raise Erreur("nom invalide (lettres, chiffres, espaces, . _ - seulement)")
    appareils = sm.lire_appareils(c.appareils)
    if nom not in appareils.values():
        raise Erreur("appareil inconnu", 404)
    if nouveau == nom:
        return {}
    codes = sm.lire_appareils(sm.fichier_codes(c))
    if nouveau in appareils.values() or any(v.get("nom") == nouveau for v in codes.values()):
        raise Erreur(f"le nom « {nouveau} » est déjà pris", 409)
    if _multi(sm):  # d'abord l'utilisateur, pour que l'appareil reste au bon utilisateur
        utilisateurs = sm.lire_utilisateurs(c)
        if any(nom in u.get("appareils", []) for u in utilisateurs.values()):
            for u in utilisateurs.values():
                u["appareils"] = [nouveau if a == nom else a for a in u.get("appareils", [])]
            sm._ecrire_secret(sm.fichier_utilisateurs(c), utilisateurs)
    sm._ecrire_secret(c.appareils, {h: (nouveau if n == nom else n) for h, n in appareils.items()})
    return {"nom": nouveau}


def syncmaison_annuler_code(config: Config, nom: str) -> dict:
    sm = module_syncmaison(config)
    c = sm.Config(config.syncmaison_config)
    chemin = sm.fichier_codes(c)
    codes = sm.lire_appareils(chemin)
    sm._ecrire_secret(chemin, {h: v for h, v in codes.items() if v["nom"] != nom})
    return {}


def modifier_toml(texte: str, cle: str, valeur: str) -> str:
    """Change « cle = … » au premier niveau d'un fichier TOML, ou l'ajoute avant la première section."""
    lignes = texte.splitlines()
    motif = re.compile(rf"^\s*{re.escape(cle)}\s*=")
    fin = len(lignes)
    for i, l in enumerate(lignes):
        if l.lstrip().startswith("["):
            fin = i
            break
        if motif.match(l):
            lignes[i] = f"{cle} = {valeur}"
            return "\n".join(lignes) + "\n"
    lignes.insert(fin, f"{cle} = {valeur}")
    return "\n".join(lignes) + "\n"


def syncmaison_reglages(config: Config, reglages: dict) -> dict:
    chemin = Path(config.syncmaison_config)
    texte = chemin.read_text() if chemin.exists() else ""
    if "tri" in reglages:
        texte = modifier_toml(texte, "tri", "true" if reglages["tri"] else "false")
    if "jours_versions" in reglages:
        jours = int(reglages["jours_versions"])
        if not 1 <= jours <= 3650:
            raise Erreur("entre 1 et 3650 jours")
        texte = modifier_toml(texte, "jours_versions", str(jours))
    tomllib.loads(texte)  # on n'écrit jamais un fichier cassé
    st = chemin.stat() if chemin.exists() else None
    tmp = chemin.with_suffix(".tmp")
    tmp.write_text(texte)
    if st:
        os.chown(tmp, st.st_uid, st.st_gid)
        os.chmod(tmp, st.st_mode & 0o777)
    os.replace(tmp, chemin)
    code, sortie = lancer(["systemctl", "restart", config.syncmaison_service], delai=60)
    return {"redemarre": code == 0, "message": "" if code == 0 else sortie}


# --------------------------------------------------------------------------
# Mises à jour du Pi (apt) et redémarrage
# --------------------------------------------------------------------------
JOURNAL_APT = Path("/var/log/piadmin-apt.log")
UNITE_APT = "piadmin-apt"


def apt_en_cours() -> bool:
    return lancer(["systemctl", "is-active", "--quiet", UNITE_APT])[0] == 0


def apt_liste() -> list[dict]:
    code, sortie = lancer(["apt", "list", "--upgradable"], delai=60)
    paquets = []
    for l in sortie.splitlines():
        m = re.match(r"^([^/\s]+)/\S+\s+(\S+)\s+\S+.*?\[(?:upgradable from|pouvant être mis à jour depuis)\s*:\s*([^\]]+)\]", l)
        if m:
            paquets.append({"nom": m.group(1), "nouvelle": m.group(2), "actuelle": m.group(3).strip()})
    return paquets


def systeme_maj(config: Config, verifier: bool = False) -> dict:
    message = ""
    if verifier and not apt_en_cours():
        code, sortie = lancer(["apt-get", "update", "-q"], delai=300)
        if code != 0:
            message = sortie[-800:]
    try:
        journal = JOURNAL_APT.read_text(errors="replace")[-6000:]
        fin = JOURNAL_APT.stat().st_mtime
    except OSError:
        journal, fin = "", None
    try:
        verifie = Path("/var/lib/apt/periodic/update-success-stamp").stat().st_mtime
    except OSError:
        try:
            verifie = Path("/var/lib/apt/lists").stat().st_mtime
        except OSError:
            verifie = None
    return {"paquets": apt_liste(), "en_cours": apt_en_cours(), "journal": journal, "journal_date": fin,
            "verifie": verifie, "redemarrage_requis": Path("/run/reboot-required").exists()
            or Path("/var/run/reboot-required").exists(), "message": message}


def systeme_installer(paquets: list | None = None) -> dict:
    if apt_en_cours():
        raise Erreur("une mise à jour est déjà en cours", 409)
    if paquets:
        permis = set(PAQUETS_SERVICES.values())
        if not all(isinstance(x, str) and x in permis for x in paquets):
            raise Erreur("paquet inconnu")
    # Unité systemd à part : la mise à jour continue même si la console redémarre,
    # et elle échappe aux protections de la console (/usr en lecture seule).
    script = (f"exec >{JOURNAL_APT} 2>&1; echo \"== Début : $(date)\"; "
              "apt-get update -q && apt-get -y -q -o Dpkg::Options::=--force-confdef "
              "-o Dpkg::Options::=--force-confold "
              + (("install --only-upgrade " + " ".join(paquets)) if paquets else "full-upgrade && apt-get -y -q autoremove")
              + "; "
              "echo \"== Fin : $(date) (code $?)\"")
    lancer(["systemctl", "reset-failed", UNITE_APT])
    code, sortie = lancer(["systemd-run", "--unit", UNITE_APT, "--collect",
                           "--setenv=DEBIAN_FRONTEND=noninteractive", "/bin/bash", "-c", script])
    if code != 0:
        raise Erreur(f"impossible de lancer la mise à jour : {sortie}", 500)
    return {"lance": True}


def redemarrer_pi() -> dict:
    if apt_en_cours():
        raise Erreur("attends la fin de la mise à jour avant de redémarrer", 409)
    lancer(["systemd-run", "--no-block", "--collect", "/bin/bash", "-c", "sleep 3; systemctl reboot"])
    return {"redemarre": True}


def nettoyage_rapide(config: Config) -> dict:
    avant = shutil.disk_usage("/").free
    resultats = []
    code, _ = lancer(["apt-get", "clean"], delai=120)
    resultats.append("Cache des paquets vidé" if code == 0 else "Cache des paquets : échec")
    code, sortie = lancer(["journalctl", "--vacuum-time=30d"], delai=120)
    resultats.append("Journaux de plus de 30 jours effacés" if code == 0 else "Journaux : échec")
    try:
        filtre = urllib.parse.quote(json.dumps({"dangling": ["true"]}))
        statut, corps = docker(config, "POST", f"/images/prune?filters={filtre}", delai=300)
        if statut == 200:
            resultats.append(f"Images Docker inutilisées : {json.loads(corps).get('SpaceReclaimed', 0) // 1048576} Mo libérés")
    except Erreur:
        pass
    return {"resultats": resultats, "libere": max(0, shutil.disk_usage("/").free - avant)}


# --------------------------------------------------------------------------
# Mémoire par application
# --------------------------------------------------------------------------
def _groupe_processus(pid: str, conteneurs_par_id: dict) -> str | None:
    try:
        cg = Path(f"/proc/{pid}/cgroup").read_text()
    except OSError:
        return "?"
    m = re.search(r"docker[-/]([0-9a-f]{12,64})", cg)
    if m:
        return "🐳 " + conteneurs_par_id.get(m.group(1)[:12], m.group(1)[:12])
    m = re.search(r"/([^/]+)\.service", cg)
    if m:
        return m.group(1)
    if "user@" in cg or "session-" in cg:
        u = re.search(r"user-(\d+)\.slice", cg)
        return f"Session de l'utilisateur {u.group(1)}" if u else "Sessions"
    return None  # pas de service connu : on prendra le nom du programme


def memoire_apps(config: Config) -> dict:
    try:
        par_id = {c["id"]: c["nom"] for c in conteneurs(config)}
    except Erreur:
        par_id = {}
    groupes: dict[str, dict] = {}
    for pid in (p for p in os.listdir("/proc") if p.isdigit()):
        try:
            texte = Path(f"/proc/{pid}/smaps_rollup").read_text()
            pss = int(re.search(r"^Pss:\s+(\d+)", texte, re.M).group(1)) * 1024
            swap = int((re.search(r"^Swap:\s+(\d+)", texte, re.M) or [0, 0])[1]) * 1024
            nom = Path(f"/proc/{pid}/comm").read_text().strip()
        except (OSError, AttributeError, ValueError):
            continue
        if pss == 0:
            continue
        g = groupes.setdefault(_groupe_processus(pid, par_id) or nom, {"octets": 0, "swap": 0, "processus": {}})
        g["octets"] += pss
        g["swap"] += swap
        g["processus"][nom] = g["processus"].get(nom, 0) + pss
    liste = sorted(({"nom": n, "octets": g["octets"], "swap": g["swap"],
                     "processus": sorted(g["processus"].items(), key=lambda x: -x[1])[:4]}
                    for n, g in groupes.items()), key=lambda x: -x["octets"])
    mem = {}
    for ligne in Path("/proc/meminfo").read_text().splitlines():
        cle, _, val = ligne.partition(":")
        mem[cle] = int(val.split()[0]) * 1024 if val.split() else 0
    return {"apps": liste[:40], "total": mem.get("MemTotal", 0), "disponible": mem.get("MemAvailable", 0),
            "cache": mem.get("Cached", 0) + mem.get("Buffers", 0),
            "swap_total": mem.get("SwapTotal", 0), "swap_libre": mem.get("SwapFree", 0)}


# --------------------------------------------------------------------------
# Explorateur de fichiers
# --------------------------------------------------------------------------
def _chemin(chemin: str) -> Path:
    if not chemin.startswith("/") or "\0" in chemin:
        raise Erreur("chemin invalide")
    p = Path(os.path.normpath(chemin))
    # Le dossier parent est résolu (liens symboliques), le nom final non : on supprime un lien, pas sa cible.
    return p if p == Path("/") else Path(os.path.realpath(p.parent)) / p.name


def _zones_protegees(config: Config) -> list[Path]:
    protegees = []
    try:
        sm = module_syncmaison(config).Config(config.syncmaison_config)
        protegees += [sm.stockage / "fichiers", sm.stockage / ".tmp", sm.base.parent]
    except Exception:
        pass
    try:
        protegees.append(Path(config_radicale(config)["stockage"]))
    except Exception:
        pass
    return [Path(os.path.realpath(p)) for p in protegees]


def raison_refus(config: Config, p: Path) -> str | None:
    """Pourquoi on ne peut pas supprimer p (None = permis)."""
    for zp in _zones_protegees(config):
        if p == zp or zp in p.parents or p in zp.parents:
            return "géré par SyncMaison ou Radicale (efface-le depuis un PC ou l'app)"
    for z in config.zones_suppression:
        z = Path(os.path.realpath(z))
        if z in p.parents:
            if os.path.ismount(p):
                return "c'est un disque monté"
            if p.parent == Path("/home"):
                return "dossier personnel d'un compte"
            return None
    return "dossier du système"


def lister_dossier(config: Config, chemin: str) -> dict:
    p = _chemin(chemin)
    if not p.is_dir():
        raise Erreur("dossier introuvable", 404)
    entrees = []
    try:
        with os.scandir(p) as it:
            for e in it:
                try:
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                cible = p / e.name
                entrees.append({
                    "nom": e.name, "dossier": e.is_dir(follow_symlinks=False), "lien": e.is_symlink(),
                    "taille": st.st_size if not e.is_dir(follow_symlinks=False) else None,
                    "date": st.st_mtime, "refus": raison_refus(config, cible)})
                if len(entrees) >= 3000:
                    break
    except PermissionError:
        raise Erreur("accès refusé", 403)
    entrees.sort(key=lambda x: (not x["dossier"], x["nom"].lower()))
    try:
        u = shutil.disk_usage(p)
        disque = {"total": u.total, "libre": u.free}
    except OSError:
        disque = None
    return {"chemin": str(p), "parent": str(p.parent) if p != Path("/") else None, "entrees": entrees,
            "disque": disque, "zones": [str(z) for z in config.zones_suppression]}


def tailles_dossier(chemin: str) -> dict:
    p = _chemin(chemin)
    code, sortie = lancer(["du", "-x", "-b", "-s", "--", *[str(p / n) for n in os.listdir(p)
                                                            if (p / n).is_dir() and not (p / n).is_symlink()]],
                          delai=90) if p.is_dir() else (1, "")
    tailles = {}
    for l in sortie.splitlines():
        t, _, chem = l.partition("\t")
        if t.isdigit():
            tailles[Path(chem).name] = int(t)
    return {"tailles": tailles, "complet": code != 124}


def supprimer_fichiers(config: Config, chemins: list) -> dict:
    if not isinstance(chemins, list) or not chemins or len(chemins) > 500:
        raise Erreur("rien à supprimer")
    cibles = []
    for c in chemins:
        p = _chemin(str(c))
        refus = raison_refus(config, p)
        if refus:
            raise Erreur(f"« {p} » ne peut pas être supprimé : {refus}", 403)
        if not os.path.lexists(p):
            raise Erreur(f"« {p} » n'existe plus", 404)
        cibles.append(p)
    libere, erreurs = 0, []
    for p in cibles:
        try:
            if p.is_dir() and not p.is_symlink():
                libere += int((lancer(["du", "-x", "-b", "-s", "--", str(p)], delai=60)[1].split() or ["0"])[0] or 0)
                shutil.rmtree(p)
            else:
                libere += p.lstat().st_size
                p.unlink()
        except (OSError, ValueError) as e:
            erreurs.append(f"{p} : {e}")
    return {"supprimes": len(cibles) - len(erreurs), "libere": libere, "erreurs": erreurs}


# --------------------------------------------------------------------------
# Mises à jour (zips déposés dans un dossier du NAS)
# --------------------------------------------------------------------------
FICHIERS_CONSOLE = {"piadmin.py": 0o755, "page.html": 0o644, "app.js": 0o644, "style.css": 0o644, "icone.svg": 0o644,
                    "piadmin.service": 0o644}
UNITE_CONSOLE = Path("/etc/systemd/system/piadmin.service")
TEXTE_UNITE = "[Unit]\nDescription=Console Pi (interface web d'administration)\nAfter=network-online.target docker.service\nWants=network-online.target\n\n[Service]\nExecStart=/usr/bin/python3 /opt/piadmin/piadmin.py demarrer\nRestart=on-failure\nRestartSec=10\n# Il pilote systemd, Docker et apt, donc il tourne en root, avec quelques garde-fous.\n# (Ni ProtectHome ni PrivateTmp : l'explorateur de fichiers fait le ménage dans /home et /tmp.)\nNoNewPrivileges=yes\nProtectSystem=true\n\n[Install]\nWantedBy=multi-user.target\n"  # = piadmin.service (vérifié par les tests)



def version_tuple(v: str | None) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:3]) or (0,)


def _membre(z: zipfile.ZipFile, fin: str) -> str | None:
    """Trouve « …/fin » dans le zip (le dossier du haut peut avoir n'importe quel nom)."""
    for n in z.namelist():
        if (n == fin or n.endswith("/" + fin)) and ".." not in n.split("/") and not n.startswith("/"):
            return n
    return None


def lire_zip(chemin: Path) -> dict | None:
    try:
        with zipfile.ZipFile(chemin) as z:
            info = {"fichier": str(chemin), "nom": chemin.name, "taille": chemin.stat().st_size,
                    "date": chemin.stat().st_mtime}
            m = _membre(z, "piadmin/piadmin.py")
            if m:
                v = re.search(r'^VERSION = "([^"]+)"', z.read(m).decode(errors="replace"), re.M)
                return {**info, "type": "console", "version": v.group(1) if v else None} if v else None
            m = _membre(z, "serveur/syncmaison_serveur.py")
            if m:
                racine = m[: -len("serveur/syncmaison_serveur.py")]
                v = pc = android = None
                vs = re.search(r'^VERSION = "([^"]+)"', z.read(m).decode(errors="replace"), re.M)
                if racine + "client/syncmaison/__init__.py" in z.namelist():
                    t = z.read(racine + "client/syncmaison/__init__.py").decode(errors="replace")
                    pc = (re.search(r'__version__ = "([^"]+)"', t) or [None, None])[1]
                v = vs.group(1) if vs else pc
                if racine + "android/AndroidManifest.xml" in z.namelist():
                    t = z.read(racine + "android/AndroidManifest.xml").decode(errors="replace")
                    android = (re.search(r'versionName="([^"]+)"', t) or [None, None])[1]
                return {**info, "type": "syncmaison", "version": v, "pc": pc, "android": android,
                        "apk": racine + "android/SyncMaison.apk" in z.namelist()}
    except (OSError, zipfile.BadZipFile, KeyError):
        return None
    return None


def _preparer_dossier(d: Path):
    """Crée le dossier « Mises à jour Pi » sur le NAS, au nom du propriétaire du dossier parent."""
    if d.exists() or not d.parent.is_dir():
        return
    try:
        d.mkdir()
        st = d.parent.stat()
        os.chown(d, st.st_uid, st.st_gid)
    except OSError:
        pass


def zips_disponibles(config: Config) -> list[dict]:
    trouves = []
    for d in config.mises_a_jour:
        _preparer_dossier(d)
        try:
            fichiers = [f for f in d.iterdir() if f.is_file() and f.suffix.lower() == ".zip"
                        and f.name.lower().startswith(("piadmin", "syncmaison"))]
        except OSError:
            continue
        for f in fichiers:
            info = lire_zip(f)
            if info and info["version"]:
                trouves.append(info)
    return trouves


def version_syncmaison(config: Config) -> str | None:
    # Depuis SyncMaison 1.8.0, le serveur porte sa version (VERSION = "…").
    try:
        v = re.search(r'^VERSION = "([^"]+)"', (config.dossier_syncmaison / "syncmaison_serveur.py").read_text(), re.M)
        if v:
            return v.group(1)
    except OSError:
        pass
    try:
        return (config.dossier_syncmaison / "VERSION").read_text().strip() or None
    except OSError:
        return None


def mises_a_jour(config: Config) -> dict:
    zips = zips_disponibles(config)

    def meilleur(type_):
        c = [z for z in zips if z["type"] == type_]
        return max(c, key=lambda z: (version_tuple(z["version"]), z["date"])) if c else None

    console, sm = meilleur("console"), meilleur("syncmaison")
    v_sm = version_syncmaison(config)
    return {
        "dossiers": [{"chemin": str(d), "existe": d.is_dir()} for d in config.mises_a_jour],
        "console": {"installee": VERSION, "zip": console,
                    "nouvelle": bool(console and version_tuple(console["version"]) > version_tuple(VERSION))},
        "syncmaison": {"installee": v_sm, "zip": sm,
                       "nouvelle": bool(sm and (v_sm is None or version_tuple(sm["version"]) > version_tuple(v_sm)))},
    }


def _ecrire(dest: Path, contenu: bytes, mode: int):
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".nouveau")
    tmp.write_bytes(contenu)
    os.chmod(tmp, mode)
    os.replace(tmp, dest)


def _choisir_zip(config: Config, type_: str, fichier: str) -> Path:
    # On n'installe qu'un zip trouvé dans les dossiers de mises à jour, jamais un chemin quelconque.
    for z in zips_disponibles(config):
        if z["type"] == type_ and z["fichier"] == fichier:
            return Path(fichier)
    raise Erreur("mise à jour introuvable (le fichier a peut-être changé)", 404)


def mettre_unite_a_jour_cmd(dest: Path) -> str:
    """Commande shell qui installe le nouveau piadmin.service s'il a changé."""
    return (f"if [ -f '{dest}/piadmin.service' ] && ! cmp -s '{dest}/piadmin.service' '{UNITE_CONSOLE}'; then "
            f"cp '{dest}/piadmin.service' '{UNITE_CONSOLE}'; systemctl daemon-reload; fi;")


def reparer_unite():
    """Après une mise à jour par une ancienne console, installe la bonne unité systemd (une seule fois)."""
    if not os.environ.get("INVOCATION_ID") or not UNITE_CONSOLE.exists():
        return
    try:
        if UNITE_CONSOLE.read_text() == TEXTE_UNITE:
            return
        UNITE_CONSOLE.write_text(TEXTE_UNITE)
    except OSError:
        return
    print("piadmin: unité systemd mise à jour, redémarrage", flush=True)
    lancer(["systemd-run", "--no-block", "--collect", "/bin/bash", "-c",
            "sleep 2; systemctl daemon-reload; systemctl restart piadmin"])


def installer_console(config: Config, fichier: str) -> dict:
    chemin = _choisir_zip(config, "console", fichier)
    with zipfile.ZipFile(chemin) as z:
        nouveaux = {}
        for nom in FICHIERS_CONSOLE:
            m = _membre(z, "piadmin/" + nom)
            if not m:
                if nom == "piadmin.service":
                    continue
                raise Erreur(f"le zip n'a pas {nom}")
            nouveaux[nom] = z.read(m)
        # Traductions de la page (langues/en.json, es.json…)
        haut = _membre(z, "piadmin/piadmin.py")[: -len("piadmin.py")]
        for n in z.namelist():
            if re.fullmatch(re.escape(haut) + r"langues/[a-z]{2}\.json", n):
                nouveaux[n[len(haut):]] = z.read(n)
    try:
        compile(nouveaux["piadmin.py"], "piadmin.py", "exec")
    except SyntaxError as e:
        raise Erreur(f"piadmin.py abîmé dans le zip ({e})")
    dest = config.dossier_console
    secours = dest.with_name(dest.name + ".ancien")
    shutil.rmtree(secours, ignore_errors=True)
    shutil.copytree(dest, secours, ignore=shutil.ignore_patterns("__pycache__"))
    for nom, contenu in nouveaux.items():
        if nom.startswith("langues/"):
            (dest / "langues").mkdir(exist_ok=True)
        _ecrire(dest / nom, contenu, FICHIERS_CONSOLE.get(nom, 0o644))
    # Redémarrage par une tâche à part (sinon on s'arrêterait soi-même en plein milieu) ;
    # si la nouvelle version ne démarre pas, l'ancienne est remise automatiquement.
    script = (f"sleep 2; {mettre_unite_a_jour_cmd(dest)} systemctl restart piadmin; sleep 8; "
              f"if ! systemctl is-active --quiet piadmin; then cp -a '{secours}/.' '{dest}/'; "
              f"systemctl restart piadmin; fi")
    code, sortie = lancer(["systemd-run", "--no-block", "--collect", "--unit", f"piadmin-maj-{int(time.time())}",
                           "/bin/bash", "-c", script])
    if code != 0:
        raise Erreur(f"fichiers copiés, mais redémarrage impossible : {sortie}", 500)
    return {"redemarre": True}


def installer_syncmaison(config: Config, fichier: str) -> dict:
    global _module_sm
    chemin = _choisir_zip(config, "syncmaison", fichier)
    infos = lire_zip(chemin)
    dest = config.dossier_syncmaison
    with zipfile.ZipFile(chemin) as z:
        m = _membre(z, "serveur/syncmaison_serveur.py")
        racine = m[: -len("serveur/syncmaison_serveur.py")] + "serveur/"
        nouveaux = {}
        for n in z.namelist():
            if not n.startswith(racine) or n.endswith("/") or ".." in n.split("/"):
                continue
            rel = n[len(racine):]
            if rel in ("syncmaison_serveur.py", "tri.py", "qr.py", "langue.sh", "chiffrer-nas.sh") or (
                    rel.split("/")[0] in ("donnees", "web", "langues") and rel.count("/") == 1):
                nouveaux[rel] = z.read(n)
    if "syncmaison_serveur.py" not in nouveaux:
        raise Erreur("le zip n'a pas le serveur")
    for nom in ("syncmaison_serveur.py", "tri.py", "qr.py"):
        if nom in nouveaux:
            try:
                compile(nouveaux[nom], nom, "exec")
            except SyntaxError as e:
                raise Erreur(f"{nom} abîmé dans le zip ({e})")
    secours = dest.with_name(dest.name + ".ancien")
    shutil.rmtree(secours, ignore_errors=True)
    shutil.copytree(dest, secours, ignore=shutil.ignore_patterns("__pycache__"))
    for rel, contenu in nouveaux.items():
        _ecrire(dest / rel, contenu, 0o755 if rel in ("syncmaison_serveur.py", "chiffrer-nas.sh") else 0o644)
    _ecrire(dest / "VERSION", (infos["version"] + "\n").encode(), 0o644)
    _module_sm = None  # recharger le code mis à jour
    lancer(["systemctl", "restart", config.syncmaison_service], delai=60)
    time.sleep(5)
    if lancer(["systemctl", "is-active", config.syncmaison_service])[0] != 0:
        journal = lancer(["journalctl", "-u", config.syncmaison_service, "-n", "15", "--no-pager"])[1]
        shutil.rmtree(dest, ignore_errors=True)
        shutil.copytree(secours, dest)
        lancer(["systemctl", "restart", config.syncmaison_service], delai=60)
        raise Erreur("la nouvelle version ne démarre pas, l'ancienne a été remise.\n" + journal[-1500:], 500)
    return {"version": infos["version"]}


# --------------------------------------------------------------------------
# Serveur HTTP
# --------------------------------------------------------------------------
class Gestionnaire(BaseHTTPRequestHandler):
    config: Config = None
    sessions: Sessions = None
    double_auth: DoubleAuth = None
    server_version = "ConsolePi"
    sys_version = ""

    def log_message(self, format, *args):
        pass

    def _ip(self) -> str:
        pair = self.client_address[0].removeprefix("::ffff:")
        transmis = self.headers.get("X-Forwarded-For", "")
        if pair in self.config.proxys and transmis:
            # Derrière Caddy : la vraie adresse est la dernière ajoutée par Caddy.
            return transmis.split(",")[-1].strip().removeprefix("::ffff:")
        return pair

    def _https(self) -> bool:
        if isinstance(self.connection, ssl.SSLSocket):
            return True
        pair = self.client_address[0].removeprefix("::ffff:")
        return pair in self.config.proxys and self.headers.get("X-Forwarded-Proto") == "https"

    def _autorise(self) -> bool:
        try:
            ip = ipaddress.ip_address(self._ip())
        except ValueError:
            return False
        return any(ip in r for r in self.config.reseaux)

    def _envoyer(self, statut, corps: bytes, type_="application/json; charset=utf-8", entetes=None):
        self.send_response(statut)
        self.send_header("Content-Type", type_)
        self.send_header("Content-Length", str(len(corps)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                         "frame-ancestors 'none'; form-action 'self'")
        for k, v in (entetes or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(corps)

    def _json(self, statut, donnees, entetes=None):
        self._envoyer(statut, json.dumps(donnees, ensure_ascii=False).encode(), entetes=entetes)

    def _cookie(self) -> str | None:
        for morceau in self.headers.get("Cookie", "").split(";"):
            k, _, v = morceau.strip().partition("=")
            if k == "piadmin":
                return v
        return None

    def _params(self) -> dict:
        return {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items()}

    def _corps(self) -> dict:
        longueur = int(self.headers.get("Content-Length") or 0)
        if longueur > 65536:
            raise Erreur("trop gros")
        try:
            d = json.loads(self.rfile.read(longueur) or b"{}")
        except ValueError:
            raise Erreur("requête invalide")
        if not isinstance(d, dict):
            raise Erreur("requête invalide")
        return d

    def do_GET(self):
        self._traiter("GET")

    def do_POST(self):
        self._traiter("POST")

    def _traiter(self, methode):
        if not self._autorise():
            print(f"piadmin: refus de {self._ip()} (hors du réseau de la maison)", flush=True)
            return self._json(HTTPStatus.FORBIDDEN, {"erreur": "accès réservé au réseau de la maison"})
        chemin = urllib.parse.urlparse(self.path).path
        try:
            if methode == "GET" and chemin in ("/", "/index.html"):
                return self._envoyer(200, (ICI / "page.html").read_bytes(), "text/html; charset=utf-8")
            if methode == "GET" and chemin in FICHIERS_PAGE:
                return self._envoyer(200, (ICI / chemin[1:]).read_bytes(), FICHIERS_PAGE[chemin])
            m = re.fullmatch(r"/langues/([a-z]{2})\.json", chemin)
            if methode == "GET" and m:
                f = ICI / "langues" / f"{m.group(1)}.json"
                if f.is_file():
                    return self._envoyer(200, f.read_bytes(), "application/json; charset=utf-8")
                return self._json(HTTPStatus.NOT_FOUND, {"erreur": "langue inconnue"})
            if chemin == "/api/connexion" and methode == "POST":
                return self._connexion()
            if chemin == "/api/infos-connexion":
                return self._json(200, {"double_auth": self.double_auth.active()})
            sid = self._cookie()
            session = self.sessions.lire(sid)
            if session is None:
                return self._json(HTTPStatus.UNAUTHORIZED, {"erreur": "connexion requise"})
            if methode == "POST":
                # Protection CSRF : jeton de session dans un en-tête (un autre site ne peut pas l'ajouter).
                if not hmac.compare_digest(self.headers.get("X-CSRF", ""), session["csrf"]):
                    return self._json(HTTPStatus.FORBIDDEN, {"erreur": "requête refusée (CSRF)"})
            if chemin == "/api/deconnexion" and methode == "POST":
                self.sessions.fermer(sid)
                return self._json(200, {}, {"Set-Cookie": "piadmin=; Max-Age=0; Path=/; HttpOnly; SameSite=Strict"})
            if chemin == "/api/session":
                return self._json(200, {"csrf": session["csrf"]})
            return self._json(200, self._api(methode, chemin))
        except Erreur as e:
            return self._json(e.statut, {"erreur": str(e)})
        except Exception as e:  # on garde la console vivante quoi qu'il arrive
            print(f"piadmin: erreur {type(e).__name__}: {e}", file=sys.stderr, flush=True)
            return self._json(500, {"erreur": f"{type(e).__name__} : {e}"})

    def _connexion(self):
        ip = self._ip()
        if self.sessions.bloque(ip):
            return self._json(HTTPStatus.TOO_MANY_REQUESTS, {"erreur": "trop d'essais, attends 15 minutes"})
        corps = self._corps()
        mdp = str(corps.get("motdepasse", ""))
        bon = verifier_mdp(self.config.motdepasse, mdp)
        if bon and self.double_auth.active() and not self.double_auth.verifier(str(corps.get("code", ""))):
            bon = False
        if not bon:
            self.sessions.echec(ip)
            # Ligne lue par fail2ban (voir fail2ban/piadmin.conf)
            print(f"piadmin: échec de connexion de {ip}", flush=True)
            time.sleep(1)
            return self._json(HTTPStatus.UNAUTHORIZED, {"erreur": "mot de passe ou code incorrect" if self.double_auth.active() else "mot de passe incorrect"})
        sid, csrf = self.sessions.creer()
        secure = "; Secure" if self._https() else ""
        print(f"piadmin: connexion réussie de {ip}", flush=True)
        return self._json(200, {"csrf": csrf}, {
            "Set-Cookie": f"piadmin={sid}; Path=/; HttpOnly; SameSite=Strict; Max-Age={Sessions.DUREE}{secure}"})

    def _api(self, methode, chemin):
        c = self.config
        p = [urllib.parse.unquote(x) for x in chemin.strip("/").split("/")][1:]  # sans « api »
        if methode == "GET":
            routes = {
                ("systeme",): lambda: infos_systeme(c),
                ("services",): lambda: services(c),
                ("docker",): lambda: conteneurs(c),
                ("plex",): lambda: plex(c),
                ("radicale",): lambda: radicale(c),
                ("contacts",): lambda: contacts_syncmaison(c),
                ("obsidian",): lambda: obsidian(c),
                ("syncmaison",): lambda: syncmaison(c),
                ("syncmaison", "chiffrement"): lambda: chiffrement_etat(c),
                ("mises-a-jour",): lambda: mises_a_jour(c),
                ("pi",): lambda: systeme_maj(c),
                ("memoire",): lambda: memoire_apps(c),
            }
            if tuple(p) in routes:
                return routes[tuple(p)]()
            if p == ["fichiers"]:
                return lister_dossier(c, self._params().get("chemin", "/"))
            if p == ["fichiers", "tailles"]:
                return tailles_dossier(self._params().get("chemin", "/"))
            if len(p) == 3 and p[0] == "services" and p[2] == "journal":
                return {"texte": journal_service(c, p[1])}
            if p == ["docker-maj"]:
                return tache_etat(self._params().get("projet", ""))
            if p == ["docker-versions"]:
                return versions_conteneurs(c)
            if len(p) == 3 and p[0] == "docker" and p[2] == "journal":
                return {"texte": journal_conteneur(c, p[1])}
            raise Erreur("introuvable", 404)

        d = self._corps()
        nom = str(d.get("nom", ""))
        if len(p) == 3 and p[0] == "services":
            print(f"piadmin: {self._ip()} : service {p[1]} {p[2]}", flush=True)
            return {"resultat": action_service(c, p[1], p[2])}
        if p == ["docker-maj"]:
            if d.get("conteneur"):
                print(f"piadmin: {self._ip()} : mise à jour Docker du conteneur {d.get('conteneur')}", flush=True)
                return maj_conteneur_seul(c, str(d["conteneur"]))
            print(f"piadmin: {self._ip()} : mise à jour Docker du groupe {d.get('projet')}", flush=True)
            return maj_projet_docker(c, str(d.get("projet", "")))
        if p == ["docker-versions"]:
            return versions_conteneurs(c, forcer=True)
        if len(p) == 3 and p[0] == "docker":
            print(f"piadmin: {self._ip()} : conteneur {p[1]} {p[2]}", flush=True)
            return {"resultat": action_conteneur(c, p[1], p[2])}
        if p == ["plex", "actualiser"]:
            return {"resultat": plex_actualiser(c, str(d.get("cle", "all")))}
        if p == ["radicale", "motdepasse"]:
            print(f"piadmin: {self._ip()} : mot de passe Radicale de {nom}", flush=True)
            return {"resultat": radicale_mdp(c, nom, str(d.get("motdepasse", "")))}
        if p == ["radicale", "supprimer"]:
            print(f"piadmin: {self._ip()} : utilisateur Radicale {nom} supprimé", flush=True)
            return {"resultat": radicale_supprimer(c, nom)}
        if p == ["obsidian", "compacter"]:
            return {"resultat": obsidian_compacter(c, str(d.get("base", "")))}
        if p == ["syncmaison", "ajouter"]:
            r = syncmaison_ajouter(c, nom, str(d.get("type", "pc")), str(d.get("utilisateur", "")))
            print(f"piadmin: {self._ip()} : appareil SyncMaison {nom} ajouté", flush=True)
            return r
        if p == ["syncmaison", "ajouter-utilisateur"]:
            r = syncmaison_ajouter_utilisateur(c, nom)
            print(f"piadmin: {self._ip()} : utilisateur SyncMaison {nom} créé", flush=True)
            return r
        if p == ["syncmaison", "demenager"]:
            print(f"piadmin: {self._ip()} : dossier SyncMaison déplacé dans le dossier des utilisateurs", flush=True)
            return syncmaison_demenager(c)
        if p == ["syncmaison", "retirer"]:
            r = syncmaison_retirer(c, nom)
            print(f"piadmin: {self._ip()} : appareil SyncMaison {nom} retiré", flush=True)
            return r
        if p == ["syncmaison", "nouveau-jeton"]:
            print(f"piadmin: {self._ip()} : nouveau jeton SyncMaison pour {nom}", flush=True)
            return syncmaison_retirer(c, nom, remplacer=True)
        if p == ["syncmaison", "renommer"]:
            r = syncmaison_renommer(c, nom, str(d.get("nouveau", "")))
            print(f"piadmin: {self._ip()} : appareil SyncMaison {nom} renommé {d.get('nouveau')}", flush=True)
            return r
        if p[:2] == ["syncmaison", "partage"] and len(p) == 3:
            print(f"piadmin: {self._ip()} : dossier partagé SyncMaison ({p[2]}) {d.get('nom') or d.get('id')}", flush=True)
            return syncmaison_partage(c, p[2], d)
        if p == ["syncmaison", "chiffrer-nas"]:
            print(f"piadmin: {self._ip()} : chiffrement du NAS lancé", flush=True)
            return chiffrement_lancer(c)
        if p == ["syncmaison", "cle-notee"]:
            print(f"piadmin: {self._ip()} : clé maîtresse du NAS notée (copie effacée)", flush=True)
            return chiffrement_cle_notee(c)
        if p == ["syncmaison", "annuler-code"]:
            return syncmaison_annuler_code(c, nom)
        if p == ["pi", "verifier"]:
            return systeme_maj(c, verifier=True)
        if p == ["pi", "installer"]:
            print(f"piadmin: {self._ip()} : mise à jour du Pi lancée", flush=True)
            return systeme_installer(d.get("paquets"))
        if p == ["pi", "redemarrer"]:
            print(f"piadmin: {self._ip()} : redémarrage du Pi", flush=True)
            return redemarrer_pi()
        if p == ["pi", "nettoyer"]:
            print(f"piadmin: {self._ip()} : nettoyage rapide", flush=True)
            return nettoyage_rapide(c)
        if p == ["fichiers", "supprimer"]:
            r = supprimer_fichiers(c, d.get("chemins"))
            print(f"piadmin: {self._ip()} : supprimé {d.get('chemins')} ({r['libere']} octets)", flush=True)
            return r
        if p == ["mises-a-jour", "installer"]:
            type_, fichier = str(d.get("type", "")), str(d.get("fichier", ""))
            print(f"piadmin: {self._ip()} : mise à jour {type_} depuis {fichier}", flush=True)
            if type_ == "console":
                return installer_console(c, fichier)
            if type_ == "syncmaison":
                return installer_syncmaison(c, fichier)
            raise Erreur("type inconnu")
        if p == ["syncmaison", "reglages"]:
            return syncmaison_reglages(c, d)
        raise Erreur("introuvable", 404)


class ServeurDouble(ThreadingHTTPServer):
    address_family = socket.AF_INET6
    daemon_threads = True

    def server_bind(self):
        try:  # accepter IPv4 et IPv6 sur le même port
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        except OSError:
            pass
        super().server_bind()


def creer_serveur(config: Config) -> ThreadingHTTPServer:
    Gestionnaire.config = config
    Gestionnaire.sessions = Sessions()
    Gestionnaire.double_auth = DoubleAuth(config.totp)
    if config.adresse in ("0.0.0.0", "::", ""):
        serveur = ServeurDouble(("::", config.port), Gestionnaire)
    else:
        serveur = ThreadingHTTPServer((config.adresse, config.port), Gestionnaire)
    if config.certificat:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(config.certificat, config.cle)
        serveur.socket = ctx.wrap_socket(serveur.socket, server_side=True)
    return serveur


def main(argv=None):
    ap = argparse.ArgumentParser(description="Console Pi (interface web d'administration)")
    ap.add_argument("--config", default=CONFIG_DEFAUT)
    sous = ap.add_subparsers(dest="commande", required=True)
    sous.add_parser("demarrer")
    sous.add_parser("mot-de-passe")
    sous.add_parser("version")
    sous.add_parser("double-auth", help="active (ou remplace) le code à 6 chiffres")
    rec = sous.add_parser("recreer", help="met à jour un conteneur créé sans docker compose")
    rec.add_argument("nom")
    args = ap.parse_args(argv)
    config = Config(args.config)
    if args.commande == "recreer":
        try:
            sys.exit(recreer_conteneur(config, args.nom))
        except Erreur as e:
            print(f"== ÉCHEC : {e}", flush=True)
            sys.exit(1)
    if args.commande == "version":
        print(VERSION)
    elif args.commande == "double-auth":
        secret, uri = creer_totp(config.totp, config.domaine)
        groupes = " ".join(secret[i:i + 4] for i in range(0, len(secret), 4))
        print("Double authentification activée.\n\n"
              "Dans ton app de codes (Aegis, Google Authenticator, Proton Pass…), ajoute un compte\n"
              "« avec une clé » (saisie manuelle) :\n\n"
              f"    Nom : Console Pi\n    Clé : {groupes}\n    Type : basé sur le temps (TOTP)\n\n"
              f"Ou ce lien : {uri}\n\nRedémarre ensuite : sudo systemctl restart piadmin")
        while True:
            m1 = getpass.getpass("Nouveau mot de passe de la console (10 caractères ou plus) : ")
            if len(m1) < 10:
                print("Trop court.")
                continue
            if getpass.getpass("Encore une fois : ") == m1:
                break
            print("Les deux ne correspondent pas.")
        ecrire_mdp(config.motdepasse, m1)
        print(f"Mot de passe enregistré dans {config.motdepasse}.")
    else:
        if not config.motdepasse.exists():
            raise SystemExit("Pas de mot de passe : lance d'abord « sudo piadmin mot-de-passe ».")
        ouvert = any(r.prefixlen == 0 for r in config.reseaux)
        if ouvert and not config.totp.exists():
            raise SystemExit("La console est ouverte sur Internet : active d'abord la double "
                             "authentification avec « sudo piadmin double-auth ».")
        reparer_unite()
        serveur = creer_serveur(config)
        threading.Thread(target=_verification_periodique, args=(config,), daemon=True).start()
        schema = "https" if config.certificat else "http"
        print(f"Console Pi {VERSION} sur {schema}://{config.ip_locale}:{config.port}", flush=True)
        serveur.serve_forever()


if __name__ == "__main__":
    main()
