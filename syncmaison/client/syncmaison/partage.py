"""« Internet du téléphone » : demande au téléphone, par Bluetooth, d'allumer son
partage de connexion, puis connecte ce PC à son point d'accès Wi-Fi.

Même petit protocole que l'app Android (Partage.java) :
  téléphone : SYNCMAISON-PARTAGE 1 <hasard>
  PC        : ALLUMER|ETEINDRE|INFO <signature HMAC avec la clé de la phrase secrète>
  téléphone : OK <jeton Fernet {"ssid","mdp","securite","actif","message"}>  ou  ERREUR <texte>

Le canal Bluetooth (RFCOMM) du téléphone est trouvé avec une petite requête SDP
faite à la main (pas besoin de paquet en plus).
"""
from __future__ import annotations
from .langue import T

import base64
import hashlib
import hmac
import json
import logging
import os
import socket
import struct
import subprocess
import time
import uuid
from pathlib import Path

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

log = logging.getLogger("syncmaison.partage")

SERVICE = uuid.UUID("5e1f0c2a-7b3d-4c8e-9a61-3d2b8f4e7a10")
ENTETE = "SYNCMAISON-PARTAGE 1"
FICHIER_ETAT = Path.home() / ".local/state/syncmaison/partage.json"


class ErreurPartage(Exception):
    pass


# -- clé -------------------------------------------------------------------------
def deriver(phrase: str) -> bytes:
    """Même clé que le Wi-Fi (PBKDF2-SHA256, sel « syncmaison-wifi-v1 », 600 000 tours)."""
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=b"syncmaison-wifi-v1", iterations=600_000)
    return kdf.derive(phrase.encode())


def signer(cle32: bytes, hasard: str, commande: str) -> str:
    k = hmac.new(cle32, b"syncmaison-partage-v1", hashlib.sha256).digest()
    return hmac.new(k, f"{hasard} {commande}".encode(), hashlib.sha256).hexdigest()


# -- protocole -------------------------------------------------------------------
def _lire_ligne(s: socket.socket) -> str:
    b = bytearray()
    while True:
        c = s.recv(1)
        if not c:
            raise ErreurPartage(T("Le téléphone a coupé la connexion."))
        if c == b"\n":
            return b.decode("utf-8", "replace").strip()
        b += c
        if len(b) > 8192:
            raise ErreurPartage(T("Réponse trop longue."))


def demander(s: socket.socket, cle32: bytes, commande: str, envoye: list | None = None) -> dict:
    entete = _lire_ligne(s)
    if not entete.startswith(ENTETE + " "):
        raise ErreurPartage(T("Ce n'est pas SyncMaison au bout du fil."))
    hasard = entete[len(ENTETE) + 1:].strip()
    s.sendall(f"{commande} {signer(cle32, hasard, commande)}\n".encode())
    if envoye is not None:
        envoye.append(True)
    r = _lire_ligne(s)
    if r.startswith("OK "):
        f = Fernet(base64.urlsafe_b64encode(cle32))
        return json.loads(f.decrypt(r[3:].strip().encode()))
    raise ErreurPartage(r[7:] if r.startswith("ERREUR ") else T("Réponse inattendue du téléphone."))


# -- SDP : trouver le canal RFCOMM du service ---------------------------------------
def _element(d: bytes, i: int):
    """Lit un « data element » SDP ; rend (type, valeur, position suivante)."""
    h = d[i]
    typ, taille = h >> 3, h & 7
    i += 1
    if typ == 0:
        return 0, None, i
    if taille <= 4 and typ in (1, 2, 3, 5):
        n = (1, 2, 4, 8, 16)[taille]
    else:
        n = {5: 1, 6: 2, 7: 4}.get(taille)
        if n is None:
            raise ValueError(T("SDP : taille inconnue"))
        n, i = int.from_bytes(d[i:i + n], "big"), i + n
    brut = d[i:i + n]
    if typ in (6, 7):
        l, j = [], 0
        while j < len(brut):
            t, v, j = _element(brut, j)
            l.append((t, v))
        return typ, l, i + n
    if typ in (1, 3, 5):
        return typ, int.from_bytes(brut, "big"), i + n
    return typ, brut, i + n


def _canal_dans(elements) -> int | None:
    """Cherche [UUID RFCOMM (0x0003), canal] n'importe où dans l'arbre."""
    if not isinstance(elements, list):
        return None
    if len(elements) >= 2 and elements[0] == (3, 3) and elements[1][0] == 1:
        return elements[1][1]
    for t, v in elements:
        c = _canal_dans(v) if t in (6, 7) else None
        if c:
            return c
    return None


def requete_sdp(service: uuid.UUID, suite: bytes = b"\x00", transaction: int = 1) -> bytes:
    motif = b"\x35\x11\x1c" + service.bytes
    attributs = b"\x35\x03\x09\x00\x04"  # ProtocolDescriptorList
    params = motif + b"\xff\xff" + attributs + suite
    return struct.pack(">BHH", 0x06, transaction, len(params)) + params


def canal_de_reponses(listes: bytes) -> int | None:
    if not listes:
        return None
    _, v, _ = _element(listes, 0)
    return _canal_dans(v)


def canal_rfcomm(mac: str, service: uuid.UUID = SERVICE, delai: float = 8) -> int | None:
    s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP)
    s.settimeout(delai)
    try:
        s.connect((mac, 1))
        listes, suite, t = b"", b"\x00", 1
        while True:
            s.send(requete_sdp(service, suite, t))
            r = s.recv(4096)
            if len(r) < 7 or r[0] != 0x07:
                return None
            n = struct.unpack(">H", r[5:7])[0]
            listes += r[7:7 + n]
            fin = r[7 + n:]
            if not fin or fin[0] == 0:
                break
            suite, t = fin[:1 + fin[0]], t + 1
        return canal_de_reponses(listes)
    finally:
        s.close()


def ouvrir_rfcomm(mac: str, canal: int, delai: float = 15) -> socket.socket:
    s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
    try:  # chiffré (le téléphone l'exige de toute façon)
        s.setsockopt(274, 4, struct.pack("BB", 2, 0))  # SOL_BLUETOOTH, BT_SECURITY, BT_SECURITY_MEDIUM
    except OSError:
        pass
    s.settimeout(delai)
    s.connect((mac, canal))
    return s


# -- trouver le téléphone -------------------------------------------------------------
def _etat() -> dict:
    try:
        return json.loads(FICHIER_ETAT.read_text())
    except (OSError, ValueError):
        return {}


def _sauver_etat(e: dict):
    FICHIER_ETAT.parent.mkdir(parents=True, exist_ok=True)
    FICHIER_ETAT.write_text(json.dumps(e, ensure_ascii=False))


def trouver_telephone(jumeles: dict[str, dict] | None = None) -> tuple[str, str, int]:
    """(mac, nom, canal) du téléphone qui a SyncMaison avec le partage activé."""
    from .bluetooth import appareils_jumeles
    e = _etat()
    if jumeles is None:
        jumeles = appareils_jumeles()
    ordre = sorted(jumeles.values(), key=lambda a: (a["mac"] != e.get("mac"), a.get("icone") != "phone"))
    for a in ordre:
        if a["mac"] != e.get("mac") and a.get("icone") not in ("phone", "computer", ""):
            continue  # casques, souris... : inutile de leur demander
        try:
            c = canal_rfcomm(a["mac"])
        except OSError:
            continue
        if c:
            _sauver_etat({**e, "mac": a["mac"], "nom": a["nom"]})
            return a["mac"], a["nom"], c
    raise ErreurPartage(T("Aucun téléphone avec le partage SyncMaison trouvé. Vérifie que le Bluetooth est "
                        "allumé des deux côtés, que le téléphone est jumelé à ce PC et que « Partager la "
                        "connexion de cet appareil » est activé dans SyncMaison sur le téléphone."))


# -- Wi-Fi ------------------------------------------------------------------------
def _nmcli(*args, timeout=60):
    return subprocess.run(["nmcli", *args], capture_output=True, text=True, timeout=timeout,
                          env={**os.environ, "LC_ALL": "C"})


def connecter_wifi(ssid: str, mdp: str, securite: str = "wpa-psk", attente: int = 60) -> None:
    """Se connecte au point d'accès dès qu'il apparaît (jusqu'à « attente » secondes)."""
    _nmcli("radio", "wifi", "on")
    nom = f"Téléphone - {ssid}"
    existe = _nmcli("-t", "-f", "NAME", "connection", "show").stdout.splitlines()
    mgmt = {"sae": "sae", "": "none"}.get(securite, "wpa-psk")
    if nom in existe:
        _nmcli("connection", "delete", "id", nom)
    args = ["connection", "add", "type", "wifi", "con-name", nom, "ssid", ssid,
            "connection.autoconnect-priority", "-10"]
    if mgmt != "none":
        args += ["wifi-sec.key-mgmt", mgmt, "wifi-sec.psk", mdp]
    r = _nmcli(*args)
    if r.returncode != 0:
        raise ErreurPartage(T("NetworkManager refuse le réseau du téléphone : ") + r.stderr.strip())
    fin = time.time() + attente
    derniere = ""
    while time.time() < fin:
        _nmcli("device", "wifi", "rescan", timeout=20)
        time.sleep(3)
        r = _nmcli("connection", "up", "id", nom, timeout=45)
        if r.returncode == 0:
            return
        derniere = (r.stderr or r.stdout).strip()
    raise ErreurPartage(T(f"Le réseau « {ssid} » du téléphone n'est pas apparu. {derniere}"))


# -- tout le parcours -----------------------------------------------------------------
def signal_seul() -> bool:
    """Par défaut, seulement le signal au téléphone (sa routine allume le point d'accès) ; ce PC ne s'y
    connecte pas. « syncmaison partage connecter-auto oui » pour qu'il s'y connecte aussi."""
    return not _etat().get("connecter_auto", False)


def regler_connexion_auto(oui: bool):
    _sauver_etat({**_etat(), "connecter_auto": oui})


def executer(phrase: str, commande: str = "ALLUMER", afficher=print) -> str:
    if not phrase:
        raise ErreurPartage(T("Pas de phrase secrète sur ce PC."))
    if not hasattr(socket, "AF_BLUETOOTH"):
        raise ErreurPartage(T("Ce Python n'a pas le Bluetooth."))
    afficher(T("Recherche du téléphone…"))
    mac, nom, canal = trouver_telephone()
    cle = deriver(phrase)
    afficher(T(f"Demande à « {nom} »…"))
    seul = signal_seul()
    s = ouvrir_rfcomm(mac, canal)
    envoye: list = []
    try:
        r = demander(s, cle, commande, envoye)
    except (ErreurPartage, OSError):
        if not (seul and envoye):
            raise
        r = {}  # le téléphone a reçu le signal ; la réponse s'est perdue (Bluetooth coupé un instant)
    finally:
        s.close()
    if seul and commande in ("ALLUMER", "ETEINDRE"):
        allume = commande == "ALLUMER"
        _sauver_etat({**_etat(), "mac": mac, "nom": nom, "actif": allume})
        return (T(f"Signal envoyé : « {nom} » allume son point d'accès.") if allume
                else T(f"Signal envoyé : « {nom} » éteint son point d'accès."))
    if commande == "ETEINDRE":
        e = _etat()
        if e.get("ssid"):
            _nmcli("connection", "down", "id", f"Téléphone - {e['ssid']}")
        _sauver_etat({**e, "mac": mac, "nom": nom, "actif": False})
        return r.get("message") or T(f"Le partage de « {nom} » est arrêté.")
    if commande == "INFO":
        return T(f"{nom} : point d'accès « {r.get('ssid')} »")
    if not r.get("actif"):
        afficher(r.get("message") or T("Allume le partage sur le téléphone."))
    afficher(T(f"Connexion à « {r['ssid']} »…"))
    connecter_wifi(r["ssid"], r.get("mdp", ""), r.get("securite", "wpa-psk"), attente=90 if not r.get("actif") else 60)
    _sauver_etat({"mac": mac, "nom": nom, "ssid": r["ssid"], "actif": True})
    return T(f"Connecté à Internet par « {nom} ».")


def notifier(titre: str, texte: str):
    try:
        subprocess.run(["notify-send", "-a", "SyncMaison", "-i", "io.github.syncmaison.SyncMaison", titre, texte],
                       timeout=5)
    except Exception:
        pass


def main(commande: str, phrase: str) -> int:
    try:
        m = executer(phrase, commande)
        print(m)
        notifier(T("Internet mobile"), m)
        return 0
    except (ErreurPartage, OSError, subprocess.TimeoutExpired) as e:
        m = str(e) or e.__class__.__name__
        if isinstance(e, OSError) and not isinstance(e, ErreurPartage):
            m = f"Bluetooth : {m}"
        print(m)
        notifier(T("Internet mobile"), m)
        return 1
