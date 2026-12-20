"""Coffres chiffrés de bout en bout.

Tout est chiffré sur l'appareil avant d'être envoyé : le serveur (et le NAS) ne voient ni les noms,
ni les dossiers, ni le contenu, ni la taille exacte des fichiers.

- Clé du coffre (K, 32 octets au hasard), gardée par le serveur seulement sous forme chiffrée :
  par la phrase du coffre (scrypt N=2^17, r=8, p=1) et par un code de secours (128 bits au hasard).
- Sous-clés tirées de K par HKDF-SHA256 : « contenu », « noms », « meta ».
- Nom sur le serveur : HMAC-SHA256(noms, chemin) en base32 (« ab/abcdef… ») : rien ne transparaît.
- Méta (vrai chemin, empreinte, date, taille) : AES-256-GCM, liée au nom sur le serveur.
- Contenu : une clé au hasard par fichier (enveloppée par AES-256-GCM avec la clé « contenu » et
  liée au nom sur le serveur), puis AES-256-GCM par morceaux de 64 Kio (construction STREAM :
  numéro du morceau et drapeau « dernier » dans le nonce : ni réordonnable, ni tronquable).
  La longueur réelle est au début du texte chiffré et la fin est remplie (Padmé) pour cacher la taille.

Le même format est lu par l'app Android (Coffre.java) et la page des liens de partage (lien.html).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import struct
import unicodedata
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MAGIQUE = b"SMC1"
MORCEAU = 64 * 1024
SEL_HKDF = b"syncmaison-coffre-v1"
SCRYPT = {"n": 2 ** 17, "r": 8, "p": 1}
ENTETE = 4 + 12 + 48 + 7  # magique, nonce, clé du fichier enveloppée, préfixe des nonces


class CoffreErreur(Exception):
    pass


def b64(d: bytes) -> str:
    return base64.urlsafe_b64encode(d).decode().rstrip("=")


def deb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def hkdf(cle: bytes, info: bytes) -> bytes:
    return HKDF(hashes.SHA256(), 32, SEL_HKDF, info).derive(cle)


def padme(longueur: int) -> int:
    """Taille remplie (Padmé) : au plus ~12 % de plus, ne révèle que l'ordre de grandeur."""
    if longueur < 2:
        return longueur
    e = longueur.bit_length() - 1
    s = e.bit_length()
    masque = (1 << (e - s)) - 1
    return (longueur + masque) & ~masque


def normaliser(chemin: str) -> str:
    return unicodedata.normalize("NFC", chemin)


def _scrypt(phrase: str, sel: bytes, p: dict) -> bytes:
    return hashlib.scrypt(normaliser(phrase).encode(), salt=sel, n=p["n"], r=p["r"], p=p["p"],
                          maxmem=256 * 1024 * 1024, dklen=32)


def _envelopper(kek: bytes, k: bytes, aad: bytes) -> str:
    n = secrets.token_bytes(12)
    return b64(n + AESGCM(kek).encrypt(n, k, aad))


def _desenvelopper(kek: bytes, s: str, aad: bytes) -> bytes:
    d = deb64(s)
    return AESGCM(kek).decrypt(d[:12], d[12:], aad)


def code_secours_texte(secret: bytes) -> str:
    t = base64.b32encode(secret).decode().rstrip("=")
    return "-".join(t[i:i + 4] for i in range(0, len(t), 4))


def code_secours_octets(texte: str) -> bytes:
    t = "".join(c for c in texte.upper() if c.isalnum()).replace("0", "O").replace("1", "I").replace("8", "B")
    return base64.b32decode(t + "=" * (-len(t) % 8))


def creer_coffre(nom: str, phrase: str) -> tuple[str, bytes, bytes, str]:
    """Rend (identifiant, objet à garder sur le serveur, clé K, code de secours à noter)."""
    if len(phrase) < 10:
        raise CoffreErreur("La phrase du coffre doit avoir au moins 10 caractères.")
    ident = "coffre-" + base64.b32encode(secrets.token_bytes(10)).decode().lower()
    k = secrets.token_bytes(32)
    secret = secrets.token_bytes(20)
    sel = secrets.token_bytes(16)
    aad = ("coffre:" + ident).encode()
    objet = {
        "v": 1,
        "kdf": {"algo": "scrypt", **SCRYPT, "sel": b64(sel)},
        "cle_phrase": _envelopper(_scrypt(phrase, sel, SCRYPT), k, aad),
        "cle_secours": _envelopper(hkdf(secret, b"secours"), k, aad),
        "nom": _envelopper(hkdf(k, b"nom-coffre"), normaliser(nom).encode(), aad),
    }
    return ident, json.dumps(objet).encode(), k, code_secours_texte(secret)


def ouvrir_coffre(ident: str, objet: bytes, phrase: str | None = None, secours: str | None = None) -> bytes:
    o = json.loads(objet)
    aad = ("coffre:" + ident).encode()
    try:
        if phrase is not None:
            p = o["kdf"]
            if p.get("algo") != "scrypt" or p["n"] > 2 ** 20 or p["r"] > 16 or p["p"] > 4:
                raise CoffreErreur("Réglages de chiffrement inconnus.")
            return _desenvelopper(_scrypt(phrase, deb64(p["sel"]), p), o["cle_phrase"], aad)
        if secours is not None:
            return _desenvelopper(hkdf(code_secours_octets(secours), b"secours"), o["cle_secours"], aad)
    except (InvalidTag, ValueError, KeyError):
        raise CoffreErreur("Phrase ou code de secours incorrect.")
    raise CoffreErreur("Phrase manquante.")


def nom_coffre(ident: str, objet: bytes, k: bytes) -> str:
    o = json.loads(objet)
    try:
        return _desenvelopper(hkdf(k, b"nom-coffre"), o["nom"], ("coffre:" + ident).encode()).decode()
    except (InvalidTag, ValueError, KeyError):
        raise CoffreErreur("Nom du coffre illisible.")


def changer_phrase(ident: str, objet: bytes, k: bytes, nouvelle: str) -> bytes:
    if len(nouvelle) < 10:
        raise CoffreErreur("La phrase du coffre doit avoir au moins 10 caractères.")
    o = json.loads(objet)
    sel = secrets.token_bytes(16)
    o["kdf"] = {"algo": "scrypt", **SCRYPT, "sel": b64(sel)}
    o["cle_phrase"] = _envelopper(_scrypt(nouvelle, sel, SCRYPT), k, ("coffre:" + ident).encode())
    return json.dumps(o).encode()


class CleCoffre:
    def __init__(self, k: bytes):
        if len(k) != 32:
            raise CoffreErreur("Clé de coffre invalide.")
        self.contenu = AESGCM(hkdf(k, b"contenu"))
        self.noms = hkdf(k, b"noms")
        self.meta = AESGCM(hkdf(k, b"meta"))

    # -- noms ---------------------------------------------------------------
    def ident(self, chemin: str) -> str:
        d = hmac.new(self.noms, normaliser(chemin).encode(), hashlib.sha256).digest()[:20]
        t = base64.b32encode(d).decode().lower()
        return t[:2] + "/" + t

    def chiffrer_meta(self, ident: str, meta: dict) -> str:
        n = secrets.token_bytes(12)
        return b64(n + self.meta.encrypt(n, json.dumps(meta, separators=(",", ":")).encode(), b"meta:" + ident.encode()))

    def dechiffrer_meta(self, ident: str, s: str) -> dict:
        try:
            d = deb64(s)
            m = json.loads(self.meta.decrypt(d[:12], d[12:], b"meta:" + ident.encode()))
        except (InvalidTag, ValueError):
            raise CoffreErreur("Méta illisible ou modifiée.")
        if self.ident(m.get("c", "")) != ident:
            raise CoffreErreur("Méta déplacée.")  # le serveur ne peut pas échanger deux fichiers
        return m

    # -- contenu ------------------------------------------------------------
    def chiffrer(self, source: Path, destination: Path, ident: str) -> None:
        fk = secrets.token_bytes(32)
        n = secrets.token_bytes(12)
        prefixe = secrets.token_bytes(7)
        enveloppe = self.contenu.encrypt(n, fk, MAGIQUE + ident.encode())
        aes = AESGCM(fk)
        longueur = source.stat().st_size
        total = padme(8 + longueur)
        with open(source, "rb") as src, open(destination, "wb") as dst:
            dst.write(MAGIQUE + n + enveloppe + prefixe)
            flux = _Remplissage(struct.pack(">Q", longueur), src, total)
            i = 0
            morceau = flux.lire(MORCEAU)
            while True:
                suivant = flux.lire(MORCEAU)
                dernier = not suivant
                dst.write(aes.encrypt(prefixe + struct.pack(">I", i) + (b"\x01" if dernier else b"\x00"), morceau, None))
                if dernier:
                    break
                morceau, i = suivant, i + 1
        if flux.lus != longueur:
            raise CoffreErreur("Le fichier a changé pendant le chiffrement.")

    def cle_fichier(self, source: Path, ident: str) -> bytes:
        """Clé propre à ce fichier : pour un lien de partage (mise dans l'adresse après « # »)."""
        with open(source, "rb") as f:
            e = f.read(ENTETE)
        if len(e) != ENTETE or e[:4] != MAGIQUE:
            raise CoffreErreur("Fichier de coffre invalide.")
        try:
            return self.contenu.decrypt(e[4:16], e[16:64], MAGIQUE + ident.encode())
        except InvalidTag:
            raise CoffreErreur("Fichier de coffre modifié ou déplacé.")

    def dechiffrer(self, source: Path, destination: Path, ident: str) -> None:
        dechiffrer_avec_cle(source, destination, self.cle_fichier(source, ident))


def dechiffrer_avec_cle(source: Path, destination: Path, fk: bytes) -> None:
    aes = AESGCM(fk)
    with open(source, "rb") as src, open(destination, "wb") as dst:
        e = src.read(ENTETE)
        if len(e) != ENTETE or e[:4] != MAGIQUE:
            raise CoffreErreur("Fichier de coffre invalide.")
        prefixe = e[64:71]
        i, reste = 0, None
        bloc = src.read(MORCEAU + 16)
        while True:
            suivant = src.read(MORCEAU + 16)
            dernier = not suivant
            try:
                clair = aes.decrypt(prefixe + struct.pack(">I", i) + (b"\x01" if dernier else b"\x00"), bloc, None)
            except InvalidTag:
                raise CoffreErreur("Fichier de coffre abîmé ou modifié.")
            if i == 0:
                if len(clair) < 8:
                    raise CoffreErreur("Fichier de coffre invalide.")
                reste = struct.unpack(">Q", clair[:8])[0]
                clair = clair[8:]
            ecrire = clair[:reste]
            dst.write(ecrire)
            reste -= len(ecrire)
            if dernier:
                break
            bloc, i = suivant, i + 1
        if reste:
            raise CoffreErreur("Fichier de coffre tronqué.")


class _Remplissage:
    """Longueur (8 octets), contenu du fichier, puis des zéros jusqu'à la taille Padmé."""

    def __init__(self, debut: bytes, f, total: int):
        self.debut, self.f, self.restant, self.lus = debut, f, total, 0

    def lire(self, n: int) -> bytes:
        sortie = b""
        if self.debut:
            sortie, self.debut = self.debut[:n], self.debut[n:]
        while len(sortie) < n and self.restant > len(sortie):
            d = self.f.read(n - len(sortie)) if self.f else b""
            if not d:
                self.f = None
                break
            self.lus += len(d)
            sortie += d
        manque = min(n, self.restant) - len(sortie)
        if manque > 0:
            sortie += b"\x00" * manque
        sortie = sortie[:self.restant]
        self.restant -= len(sortie)
        return sortie


# --------------------------------------------------------------------------
# Clés des coffres ouverts sur cet appareil : dans le trousseau du système
# (GNOME/KDE Secret Service, Trousseau macOS, DPAPI Windows), sinon fichier privé.
# --------------------------------------------------------------------------
def _dossier_cles() -> Path:
    from .config import DOSSIER_CONFIG
    d = DOSSIER_CONFIG / "coffres"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def garder_cle(ident: str, k: bytes) -> str:
    import subprocess
    import sys
    texte = b64(k)
    if sys.platform == "darwin":
        r = subprocess.run(["security", "add-generic-password", "-U", "-s", "SyncMaison", "-a", ident, "-w", texte],
                           capture_output=True)
        if r.returncode == 0:
            (_dossier_cles() / f"{ident}.trousseau").write_text("mac")
            return "trousseau"
    elif sys.platform == "win32":
        (_dossier_cles() / f"{ident}.dpapi").write_bytes(_dpapi(k, True))
        return "dpapi"
    else:
        try:
            r = subprocess.run(["secret-tool", "store", "--label", "SyncMaison : coffre", "application", "syncmaison",
                                "coffre", ident], input=texte.encode(), capture_output=True, timeout=30)
            if r.returncode == 0:
                (_dossier_cles() / f"{ident}.trousseau").write_text("secret-service")
                return "trousseau"
        except (OSError, subprocess.TimeoutExpired):
            pass
    p = _dossier_cles() / f"{ident}.cle"
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(texte)
    return "fichier"


def lire_cle(ident: str) -> bytes | None:
    import subprocess
    import sys
    d = _dossier_cles()
    try:
        if (d / f"{ident}.dpapi").exists():
            return _dpapi((d / f"{ident}.dpapi").read_bytes(), False)
        if (d / f"{ident}.trousseau").exists():
            if sys.platform == "darwin":
                r = subprocess.run(["security", "find-generic-password", "-s", "SyncMaison", "-a", ident, "-w"],
                                   capture_output=True, text=True)
            else:
                r = subprocess.run(["secret-tool", "lookup", "application", "syncmaison", "coffre", ident],
                                   capture_output=True, text=True, timeout=30)
            return deb64(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None
        if (d / f"{ident}.cle").exists():
            return deb64((d / f"{ident}.cle").read_text().strip())
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    return None


def oublier_cle(ident: str):
    """Verrouille le coffre sur cet appareil (il faudra la phrase pour le rouvrir)."""
    import subprocess
    import sys
    d = _dossier_cles()
    if (d / f"{ident}.trousseau").exists():
        try:
            if sys.platform == "darwin":
                subprocess.run(["security", "delete-generic-password", "-s", "SyncMaison", "-a", ident],
                               capture_output=True)
            else:
                subprocess.run(["secret-tool", "clear", "application", "syncmaison", "coffre", ident],
                               capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            pass
    for ext in ("trousseau", "dpapi", "cle"):
        (d / f"{ident}.{ext}").unlink(missing_ok=True)


def _dpapi(donnees: bytes, chiffrer: bool) -> bytes:
    """Windows : chiffré avec la session de l'utilisateur (CryptProtectData)."""
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    tampon = ctypes.create_string_buffer(donnees, len(donnees))
    entree = BLOB(len(donnees), ctypes.cast(tampon, ctypes.POINTER(ctypes.c_char)))
    sortie = BLOB()
    fonction = ctypes.windll.crypt32.CryptProtectData if chiffrer else ctypes.windll.crypt32.CryptUnprotectData
    if not fonction(ctypes.byref(entree), None, None, None, None, 0x1, ctypes.byref(sortie)):
        raise OSError("DPAPI a refusé")
    try:
        return ctypes.string_at(sortie.pbData, sortie.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(sortie.pbData)


# --------------------------------------------------------------------------
# Pour la synchro : une « Api » qui chiffre et déchiffre au passage. La synchro (fichiers.py)
# voit les vrais noms et les vraies empreintes ; le serveur ne voit que du chiffré.
# --------------------------------------------------------------------------
class ApiCoffre:
    def __init__(self, api, cle: CleCoffre, tmp: Path, serveur: str | None = None):
        """serveur : vrai nom du dossier sur le serveur, si la synchro locale en utilise un autre
        (chiffrement complet : « c:documents » ici, « documents » sur le serveur)."""
        self.api, self.cle, self.tmp, self.serveur = api, cle, tmp, serveur
        tmp.mkdir(parents=True, exist_ok=True)

    def _d(self, dossier: str) -> str:
        return self.serveur or dossier

    def _clair(self, e: dict | None) -> dict | None:
        if e is None or not e.get("meta"):
            return None
        m = self.cle.dechiffrer_meta(e["chemin"], e["meta"])
        e = dict(e)
        e.update({"chemin": m["c"], "hash": None if e.get("supprime") else m["h"], "mtime": m.get("m"),
                  "taille": m.get("t", 0), "ident": e["chemin"]})
        e.pop("meta", None)
        return e

    def changements(self, dossier: str, depuis: int) -> dict:
        import logging
        r = self.api.changements(self._d(dossier), depuis)
        entrees = []
        for e in r["entrees"]:
            try:
                c = self._clair(e)
            except CoffreErreur as err:
                logging.getLogger("syncmaison.coffre").warning("Coffre : entrée ignorée (%s).", err)
                continue
            if c is not None:
                entrees.append(c)
        return {"seq": r["seq"], "entrees": entrees}

    def entree(self, dossier: str, chemin: str) -> dict | None:
        return self._clair(self.api.entree(self._d(dossier), self.cle.ident(chemin)))

    def _conflit(self, c):
        from .api import Conflit
        try:
            c.donnees["actuel"] = self._clair(c.donnees.get("actuel"))
        except CoffreErreur:
            c.donnees["actuel"] = None
        if c.donnees["actuel"] is None:
            # entrée illisible : on la traite comme absente (l'envoi suivant la remplacera)
            raise RuntimeError("conflit sur une entrée de coffre illisible")
        raise Conflit(c.donnees)

    def envoyer(self, dossier: str, chemin: str, fichier: Path, base: int, hash_: str, mtime: float | None,
                **_ignore) -> dict:
        from .api import Conflit
        ident = self.cle.ident(chemin)
        tmp = self.tmp / ("envoi-" + secrets.token_hex(6))
        try:
            self.cle.chiffrer(fichier, tmp, ident)
            meta = self.cle.chiffrer_meta(ident, {"c": normaliser(chemin), "h": hash_, "m": mtime,
                                                  "t": fichier.stat().st_size})
            try:
                rep = self.api.envoyer(self._d(dossier), ident, tmp, base, _hash(tmp), None, meta=meta, delta=False)
            except Conflit as c:
                self._conflit(c)
            return self._clair(rep)
        finally:
            tmp.unlink(missing_ok=True)

    def telecharger(self, dossier: str, chemin: str, destination: Path, ancien: Path | None = None) -> str:
        ident = self.cle.ident(chemin)
        tmp = self.tmp / ("recu-" + secrets.token_hex(6))
        try:
            self.api.telecharger(self._d(dossier), ident, tmp)
            self.cle.dechiffrer(tmp, destination, ident)
            return _hash(destination)
        finally:
            tmp.unlink(missing_ok=True)

    def supprimer(self, dossier: str, chemin: str, base: int) -> dict:
        from .api import Conflit
        try:
            return self._clair(self.api.supprimer(self._d(dossier), self.cle.ident(chemin), base)) or {}
        except Conflit as c:
            self._conflit(c)

    def creer_lien(self, dossier: str, chemin: str, source_chiffree: Path | None = None, **options) -> dict:
        """Lien vers UN fichier du coffre : la clé du fichier va après « # » (jamais envoyée au serveur)."""
        ident = self.cle.ident(chemin)
        tmp = self.tmp / ("lien-" + secrets.token_hex(6))
        try:
            self.api.telecharger(self._d(dossier), ident, tmp)
            fk = self.cle.cle_fichier(tmp, ident)
        finally:
            tmp.unlink(missing_ok=True)
        d = self.api.creer_lien(self._d(dossier), ident, **options)
        nom = normaliser(chemin).rsplit("/", 1)[-1]
        d["url"] += "#k=" + b64(fk) + "&n=" + b64(nom.encode())
        return d


def _hash(chemin: Path) -> str:
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1024 * 1024), b""):
            h.update(bloc)
    return h.hexdigest()
