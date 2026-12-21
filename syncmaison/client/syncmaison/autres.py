"""Fonctions de Windows et du Mac qui existent déjà sous Linux (client 1.19).

- Mises à jour : la nouvelle version de l'app (SyncMaison-Windows.exe ou SyncMaison-macOS-….zip) est prise
  dans la dernière version publiée sur GitHub, vérifiée (SHA-256), puis remplace l'ancienne et se relance.
- Wi-Fi : les réseaux de tes autres appareils (chiffrés avec ta phrase secrète) sont ajoutés ici ; Windows
  envoie aussi les siens. Le Mac ne peut pas lire ses mots de passe sans demander le mot de passe
  administrateur à chaque réseau : il reçoit seulement.
- Apps : celles de tes autres appareils sont proposées (winget sous Windows, Homebrew sur le Mac), grâce au
  tableau equivalents-apps.json. Rien ne s'installe sans ton accord.
- Contacts et agendas : profil Apple sur le Mac ; adresses à copier dans Thunderbird sous Windows.
- Internet mobile (Windows) : même signal Bluetooth que sous Linux, vers le téléphone.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import __version__
from .apps import equivalent_de
from .langue import T
from .plateforme import SYSTEME

log = logging.getLogger("syncmaison.autres")
DEPOT = "alexgiroux/syncmaison"
SANS_FENETRE = 0x08000000  # CREATE_NO_WINDOW (Windows)
RE_WINGET = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-_+]{1,99}$")
RE_BREW = re.compile(r"^[a-z0-9][a-z0-9@.\-_+]{0,99}$")


def _lancer(cmd: list[str], timeout=120) -> subprocess.CompletedProcess:
    options = {"creationflags": SANS_FENETRE} if SYSTEME == "windows" else {}
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **options)


# =====================================================================================================
# Mises à jour depuis GitHub
# =====================================================================================================
def comparer(a: str, b: str) -> int:
    def t(v):
        return tuple(int(x) for x in re.findall(r"\d+", v)[:3])
    return (t(a) > t(b)) - (t(a) < t(b))


def nom_paquet() -> str:
    if SYSTEME == "windows":
        return "SyncMaison-Windows.exe"
    return "SyncMaison-macOS-AppleSilicon.zip" if platform.machine() == "arm64" else "SyncMaison-macOS-Intel.zip"


def verifier_maj(session=None) -> dict | None:
    """{"version", "url", "sommes"} si une version plus récente de l'app est publiée, sinon None."""
    import requests
    s = session or requests.Session()
    r = s.get(f"https://api.github.com/repos/{DEPOT}/releases/latest", timeout=20,
              headers={"Accept": "application/vnd.github+json", "User-Agent": "SyncMaison"})
    r.raise_for_status()
    fichiers = {a["name"]: a["browser_download_url"] for a in r.json().get("assets", [])}
    if "versions.json" not in fichiers or nom_paquet() not in fichiers:
        return None  # version publiée sans l'app de ce système (ou trop ancienne pour la mise à jour)
    v = s.get(fichiers["versions.json"], timeout=20, headers={"User-Agent": "SyncMaison"})
    v.raise_for_status()
    version = str(v.json().get("pc", ""))
    if not version or comparer(version, __version__) <= 0:
        return None
    return {"version": version, "url": fichiers[nom_paquet()], "sommes": fichiers.get("SHA256SUMS-applis.txt", "")}


def _telecharger(session, url: str, destination: Path, progres=None):
    with session.get(url, stream=True, timeout=60, headers={"User-Agent": "SyncMaison"}) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length") or 0)
        fait = 0
        with open(destination, "wb") as f:
            for bloc in r.iter_content(1024 * 1024):
                f.write(bloc)
                fait += len(bloc)
                if progres and total:
                    progres(fait / total)


def installer_maj(info: dict, progres=None, session=None) -> Path:
    """Télécharge, vérifie et met la nouvelle app à la place de l'ancienne. Rend le chemin à relancer."""
    import requests
    if not getattr(sys, "frozen", False):
        raise RuntimeError(T("SyncMaison tourne depuis Python : mets à jour le dossier du code à la main."))
    s = session or requests.Session()
    tmp = Path(tempfile.mkdtemp(prefix="syncmaison-maj-"))
    paquet = tmp / nom_paquet()
    _telecharger(s, info["url"], paquet, progres)
    if not info.get("sommes"):
        raise RuntimeError(T("Empreintes introuvables : mise à jour annulée par sécurité."))
    sommes = s.get(info["sommes"], timeout=20, headers={"User-Agent": "SyncMaison"}).text
    attendu = next((l.split()[0] for l in sommes.splitlines() if l.strip().endswith(nom_paquet())), "")
    h = hashlib.sha256()
    with open(paquet, "rb") as f:
        for bloc in iter(lambda: f.read(1024 * 1024), b""):
            h.update(bloc)
    if not attendu or h.hexdigest() != attendu.lower():
        raise RuntimeError(T("Le fichier téléchargé est abîmé ou modifié : mise à jour annulée."))
    if SYSTEME == "windows":
        exe = Path(sys.executable)
        ancien = exe.with_name(exe.stem + ".ancien.exe")
        ancien.unlink(missing_ok=True)
        os.replace(exe, ancien)  # Windows permet de renommer une app qui tourne
        try:
            shutil.move(str(paquet), str(exe))
        except OSError:
            os.replace(ancien, exe)
            raise
        return exe
    # Mac : …/SyncMaison.app/Contents/MacOS/SyncMaison
    appli = Path(sys.executable).resolve().parents[2]
    r = _lancer(["ditto", "-x", "-k", str(paquet), str(tmp / "nouveau")])
    nouveau = tmp / "nouveau" / "SyncMaison.app"
    if r.returncode != 0 or not nouveau.is_dir():
        raise RuntimeError(T("Zip de la mise à jour illisible."))
    ancien = appli.with_name("SyncMaison.ancien.app")
    shutil.rmtree(ancien, ignore_errors=True)
    os.replace(appli, ancien)
    try:
        shutil.move(str(nouveau), str(appli))
    except OSError:
        os.replace(ancien, appli)
        raise
    return appli


def relancer(chemin: Path):
    if SYSTEME == "windows":
        subprocess.Popen([str(chemin)], creationflags=0x00000008 | 0x00000200)
    else:
        subprocess.Popen(["open", "-n", str(chemin)])


def nettoyer_ancienne_version():
    """Au démarrage : efface la copie gardée pendant la dernière mise à jour."""
    if not getattr(sys, "frozen", False):
        return
    try:
        if SYSTEME == "windows":
            exe = Path(sys.executable)
            exe.with_name(exe.stem + ".ancien.exe").unlink(missing_ok=True)
        elif SYSTEME == "mac":
            shutil.rmtree(Path(sys.executable).resolve().parents[2].with_name("SyncMaison.ancien.app"),
                          ignore_errors=True)
    except OSError:
        pass


# =====================================================================================================
# Wi-Fi
# =====================================================================================================
def _xml_texte(xml: str, balise: str) -> str:
    m = re.search(rf"<{balise}>([^<]*)</{balise}>", xml)
    if not m:
        return ""
    import html
    return html.unescape(m.group(1))


def wifi_locaux() -> dict[str, dict]:
    """{ssid: {"ssid", "securite", "mdp"}} pour les réseaux enregistrés (Windows ; le Mac ne lit pas les siens)."""
    if SYSTEME != "windows":
        return {}
    reseaux = {}
    with tempfile.TemporaryDirectory(prefix="syncmaison-wifi-") as tmp:
        _lancer(["netsh", "wlan", "export", "profile", "key=clear", f"folder={tmp}"], timeout=60)
        for f in Path(tmp).glob("*.xml"):
            try:
                xml = f.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            ssid = _xml_texte(xml, "name")
            auth = _xml_texte(xml, "authentication").upper()
            securite = {"WPA2PSK": "wpa-psk", "WPAPSK": "wpa-psk", "WPA3SAE": "sae", "OPEN": ""}.get(auth)
            mdp = _xml_texte(xml, "keyMaterial")
            if not ssid or securite is None or (securite and not mdp):
                continue  # entreprise, ou mot de passe illisible sans droits d'administrateur
            reseaux[ssid] = {"ssid": ssid, "securite": securite, "mdp": mdp}
    return reseaux


def profil_wifi_windows(reseau: dict) -> str:
    from xml.sax.saxutils import escape
    ssid = escape(reseau["ssid"])
    if reseau.get("securite"):
        auth = "WPA3SAE" if reseau["securite"] == "sae" else "WPA2PSK"
        secu = (f"<authEncryption><authentication>{auth}</authentication><encryption>AES</encryption>"
                f"<useOneX>false</useOneX></authEncryption><sharedKey><keyType>passPhrase</keyType>"
                f"<protected>false</protected><keyMaterial>{escape(reseau['mdp'])}</keyMaterial></sharedKey>")
    else:
        secu = ("<authEncryption><authentication>open</authentication><encryption>none</encryption>"
                "<useOneX>false</useOneX></authEncryption>")
    return ('<?xml version="1.0"?>\n<WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">'
            f"<name>{ssid}</name><SSIDConfig><SSID><name>{ssid}</name></SSID></SSIDConfig>"
            "<connectionType>ESS</connectionType><connectionMode>auto</connectionMode>"
            f"<MSM><security>{secu}</security></MSM></WLANProfile>")


def interface_wifi_mac() -> str:
    r = _lancer(["networksetup", "-listallhardwareports"])
    m = re.search(r"Hardware Port: (?:Wi-Fi|AirPort)\s*\nDevice: (\S+)", r.stdout)
    return m.group(1) if m else "en0"


def wifi_ajouter(reseau: dict, existe: bool = False):
    """Ajoute (ou met à jour) un réseau Wi-Fi reçu de tes autres appareils."""
    if SYSTEME == "windows":
        with tempfile.TemporaryDirectory(prefix="syncmaison-wifi-") as tmp:
            f = Path(tmp) / "reseau.xml"
            f.write_text(profil_wifi_windows(reseau), encoding="utf-8")
            r = _lancer(["netsh", "wlan", "add", "profile", f"filename={f}", "user=current"])
        if r.returncode != 0:
            raise RuntimeError((r.stdout + r.stderr).strip() or "netsh")
        return
    if SYSTEME == "mac":
        secu = {"sae": "WPA3", "wpa-psk": "WPA2", "": "OPEN"}.get(reseau.get("securite", ""), "WPA2")
        cmd = ["networksetup", "-addpreferredwirelessnetworkatindex", interface_wifi_mac(), reseau["ssid"], "0", secu]
        if secu != "OPEN":
            cmd.append(reseau["mdp"])
        r = _lancer(cmd)
        if r.returncode != 0 or "Error" in r.stdout:
            raise RuntimeError((r.stdout + r.stderr).strip() or "networksetup")
        return
    raise RuntimeError("système non géré")


def wifi_connecter(ssid: str, mdp: str, securite: str = "wpa-psk"):
    """Se connecter tout de suite (point d'accès du téléphone)."""
    if SYSTEME == "windows":
        wifi_ajouter({"ssid": ssid, "mdp": mdp, "securite": securite})
        fin = time.time() + 60
        while time.time() < fin:
            if _lancer(["netsh", "wlan", "connect", f"name={ssid}"]).returncode == 0:
                return
            time.sleep(4)
        raise RuntimeError(T(f"Le réseau « {ssid} » du téléphone n'est pas apparu."))
    r = _lancer(["networksetup", "-setairportnetwork", interface_wifi_mac(), ssid, mdp], timeout=90)
    if r.returncode != 0 or r.stdout.strip():
        raise RuntimeError(r.stdout.strip() or r.stderr.strip())


# =====================================================================================================
# Apps (winget / Homebrew)
# =====================================================================================================
def source_ici() -> str:
    return "winget" if SYSTEME == "windows" else "brew"


def brew() -> str | None:
    return shutil.which("brew") or next((p for p in ("/opt/homebrew/bin/brew", "/usr/local/bin/brew")
                                         if Path(p).exists()), None)


def inventaire_apps() -> set[str]:
    if SYSTEME == "windows":
        if not shutil.which("winget"):
            return set()
        with tempfile.TemporaryDirectory(prefix="syncmaison-apps-") as tmp:
            f = Path(tmp) / "apps.json"
            try:
                _lancer(["winget", "export", "-o", str(f), "--accept-source-agreements", "--disable-interactivity"],
                        timeout=300)
                d = json.loads(f.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError, subprocess.TimeoutExpired):
                return set()
        return {"winget:" + p["PackageIdentifier"] for s in d.get("Sources", []) for p in s.get("Packages", [])
                if p.get("PackageIdentifier")}
    b = brew()
    if not b:
        return set()
    try:
        return {"brew:" + n for n in _lancer([b, "list", "--cask", "-1"]).stdout.split()}
    except (OSError, subprocess.TimeoutExpired):
        return set()


def cle_ici(cle: str) -> str | None:
    """La même app pour ce système (« winget:… » ou « brew:… »), ou None."""
    source, _, nom = cle.partition(":")
    ici = source_ici()
    if source == ici:
        return cle
    e = equivalent_de(cle)
    return f"{ici}:{e[ici]}" if e and e.get(ici) else None


def nom_app(cle: str) -> str:
    e = equivalent_de(cle)
    return e["nom"] if e else cle.partition(":")[2]


def installer_app(cle: str):
    """Ouvre l'installation dans une fenêtre visible (winget ou Terminal), pour voir et confirmer."""
    source, _, nom = cle.partition(":")
    if source == "winget" and RE_WINGET.match(nom):
        if not shutil.which("winget"):
            raise RuntimeError(T("winget manque : installe « App Installer » depuis le Microsoft Store."))
        subprocess.Popen(["winget", "install", "--id", nom, "-e", "--accept-package-agreements",
                          "--accept-source-agreements"], creationflags=0x00000010)  # nouvelle console
        return
    if source == "brew" and RE_BREW.match(nom):
        if not brew():
            import webbrowser
            webbrowser.open(f"https://formulae.brew.sh/cask/{nom}")
            return
        script = f'tell application "Terminal" to do script "{brew()} install --cask {nom}"'
        subprocess.Popen(["osascript", "-e", script, "-e", 'tell application "Terminal" to activate'])
        return
    raise RuntimeError(T("App inconnue."))


class SyncAppsAutres:
    """Comme SyncApps (Linux), sans fenêtre de question : la fenêtre de SyncMaison montre la liste."""

    def __init__(self, api, appareil: str, fichier: Path):
        self.api, self.appareil, self.fichier = api, appareil, fichier
        self.etat = {"inventaire": None, "curseur": 0, "refusees": [], "en_attente": []}
        self.recharger()

    def recharger(self):
        if self.fichier.exists():
            try:
                self.etat.update(json.loads(self.fichier.read_text()))
            except ValueError:
                pass

    def _sauver(self):
        self.fichier.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.fichier.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.etat, indent=1))
        os.replace(tmp, self.fichier)

    def synchroniser(self, inventaire: set[str] | None = None) -> int:
        """Rend le nombre de nouvelles apps proposées."""
        self.recharger()
        if inventaire is None and self.etat["inventaire"] is not None and time.time() - self.etat.get("quand", 0) < 1800:
            actuel = set(self.etat["inventaire"])  # winget est lent : la liste est relue au plus 2 fois par heure
        else:
            actuel = inventaire_apps() if inventaire is None else inventaire
            self.etat["quand"] = time.time()
        if self.etat["inventaire"] is not None:
            nouvelles = sorted(actuel - set(self.etat["inventaire"]))
            if nouvelles:
                self.api.annoncer_apps([{"source": c.partition(":")[0], "nom": c.partition(":")[2]} for c in nouvelles])
        self.etat["inventaire"] = sorted(actuel)
        attente = {p["cle"] for p in self.etat["en_attente"]}
        n = 0
        for ev in self.api.evenements_apps(self.etat["curseur"]):
            self.etat["curseur"] = ev["id"]
            if ev["appareil"] == self.appareil:
                continue
            cle = cle_ici(f"{ev['source']}:{ev['nom']}")
            if not cle or cle in actuel or cle in self.etat["refusees"] or cle in attente:
                continue
            self.etat["en_attente"].append({"cle": cle, "nom": nom_app(cle), "appareil": ev["appareil"]})
            attente.add(cle)
            n += 1
        self.etat["en_attente"] = [p for p in self.etat["en_attente"] if p["cle"] not in actuel]
        self._sauver()
        return n

    def refuser(self, cle: str):
        self.recharger()
        if cle not in self.etat["refusees"]:
            self.etat["refusees"].append(cle)
        self.etat["en_attente"] = [p for p in self.etat["en_attente"] if p["cle"] != cle]
        self._sauver()


# =====================================================================================================
# Contacts et agendas
# =====================================================================================================
def installer_profil_mac(api) -> Path:
    """Télécharge le profil Apple (contacts, agendas, certificat) et l'ouvre dans Réglages Système."""
    r = api.session.post(api._url("profil-apple"), timeout=30)
    r.raise_for_status()
    p = api.session.get(api.serveur + r.json()["url"], timeout=30)
    p.raise_for_status()
    f = Path(tempfile.mkdtemp(prefix="syncmaison-")) / "SyncMaison.mobileconfig"
    f.write_bytes(p.content)
    subprocess.Popen(["open", str(f)])
    return f


def infos_thunderbird(config) -> dict:
    """Ce qu'il faut entrer dans Thunderbird (Windows) : adresse, nom d'utilisateur, mot de passe."""
    return {"adresse": config.serveur.rstrip("/") + "/dav/", "utilisateur": config.nom_appareil,
            "mot_de_passe": config.jeton}


# =====================================================================================================
# Internet mobile (Windows) : Bluetooth RFCOMM vers le téléphone
# =====================================================================================================
def telephones_jumeles_windows() -> dict[str, str]:
    """{mac: nom} des appareils Bluetooth jumelés (registre de Windows, lecture seule)."""
    import winreg
    sortie = {}
    try:
        cle = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\BTHPORT\Parameters\Devices")
    except OSError:
        return sortie
    i = 0
    while True:
        try:
            sous = winreg.EnumKey(cle, i)
        except OSError:
            break
        i += 1
        if not re.fullmatch(r"[0-9a-fA-F]{12}", sous):
            continue
        mac = ":".join(sous[j:j + 2] for j in range(0, 12, 2)).upper()
        try:
            with winreg.OpenKey(cle, sous) as k:
                nom = winreg.QueryValueEx(k, "Name")[0]
                nom = nom.rstrip(b"\x00").decode("utf-8", "replace") if isinstance(nom, bytes) else str(nom)
        except OSError:
            nom = mac
        sortie[mac] = nom
    return sortie


def _essayer_canal(mac: str, canal: int, delai: float = 6):
    import socket
    from . import partage
    s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
    s.settimeout(delai)
    try:
        s.connect((mac, canal))
        s.settimeout(4)
        entete = partage._lire_ligne(s)
    except OSError:
        s.close()
        return None
    except partage.ErreurPartage:
        s.close()
        return None
    if not entete.startswith(partage.ENTETE + " "):
        s.close()
        return None
    return s, entete


def internet_mobile_windows(phrase: str, commande: str = "ALLUMER", fichier_etat: Path | None = None) -> str:
    """Windows ne donne pas la requête SDP à Python : on essaie les canaux RFCOMM du téléphone (le bon est retenu)."""
    import socket
    from . import partage
    if not hasattr(socket, "AF_BLUETOOTH"):
        raise partage.ErreurPartage(T("Ce Python n'a pas le Bluetooth."))
    fichier_etat = fichier_etat or (Path(os.environ.get("LOCALAPPDATA", Path.home())) / "SyncMaison" / "partage.json")
    try:
        etat = json.loads(fichier_etat.read_text())
    except (OSError, ValueError):
        etat = {}
    jumeles = telephones_jumeles_windows()
    ordre = sorted(jumeles, key=lambda m: m != etat.get("mac"))
    for mac in ordre:
        canaux = [etat["canal"]] if mac == etat.get("mac") and etat.get("canal") else []
        canaux += [c for c in range(1, 31) if c not in canaux]
        for canal in canaux:
            r = _essayer_canal(mac, canal)
            if r is None:
                continue
            s, entete = r
            try:
                hasard = entete[len(partage.ENTETE) + 1:].strip()
                cle = partage.deriver(phrase)
                s.sendall(f"{commande} {partage.signer(cle, hasard, commande)}\n".encode())
                ligne = partage._lire_ligne(s)
            finally:
                s.close()
            fichier_etat.parent.mkdir(parents=True, exist_ok=True)
            fichier_etat.write_text(json.dumps({"mac": mac, "canal": canal}))
            if ligne.startswith("ERREUR"):
                raise partage.ErreurPartage(ligne[7:].strip())
            nom = jumeles[mac]
            return (T(f"Signal envoyé : « {nom} » allume son point d'accès.") if commande == "ALLUMER"
                    else T(f"Signal envoyé : « {nom} » éteint son point d'accès."))
    raise partage.ErreurPartage(T("Aucun téléphone avec le partage SyncMaison trouvé. Vérifie que le Bluetooth est "
                                  "allumé des deux côtés, que le téléphone est jumelé à ce PC et que « Partager la "
                                  "connexion de cet appareil » est activé dans SyncMaison sur le téléphone."))
