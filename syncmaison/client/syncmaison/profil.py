"""Chiffrement complet d'un utilisateur (client 1.18).

Quand il est activé, TOUS les fichiers de l'utilisateur (Bureau, Documents, Images…) sont chiffrés sur
ses appareils avant l'envoi, comme dans un coffre : le serveur et l'emplacement de stockage (NAS, disque
USB, disque du PC ou du Mac) ne voient ni les noms, ni le contenu.

- Clé de l'utilisateur K (32 octets au hasard). Chaque dossier a sa sous-clé HKDF(K, « dossier:<nom> »).
- Clé de secours : 64 lettres et chiffres (320 bits), à noter sur papier. Elle chiffre K (scrypt +
  AES-256-GCM) dans l'objet « profil/cle » du serveur : seul moyen de tout relire si tous les appareils
  sont perdus.
- Appareils : chacun a sa paire de clés P-256. Un nouvel appareil demande l'accès (« profil/demande-<id> ») ;
  un appareil déjà approuvé reçoit une notification, compare le code à 6 chiffres affiché des deux côtés,
  puis lui donne K chiffrée pour sa clé publique (ECDH + HKDF + AES-256-GCM, « profil/acces-<id> »).
  Le serveur ne peut ni lire K, ni substituer sa propre clé sans que les codes diffèrent.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
import time
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import coffre
from .langue import T

log = logging.getLogger("syncmaison.profil")
ALPHABET_SECOURS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # sans 0/O ni 1/I : facile à recopier
LONGUEUR_SECOURS = 64
SCRYPT_SECOURS = {"n": 2 ** 15, "r": 8, "p": 1}  # la clé de secours est déjà très forte (320 bits)
NOM_CLE = "profil"  # dans le trousseau : clé K de l'utilisateur
NOM_PRIVEE = "profil-appareil"  # dans le trousseau : clé privée P-256 de cet appareil


class ProfilErreur(Exception):
    pass


def ident_appareil(nom: str) -> str:
    return base64.b32encode(hashlib.sha256(nom.encode()).digest()).decode().lower()[:26]


def cle_dossier(k: bytes, dossier: str) -> bytes:
    return coffre.hkdf(k, ("dossier:" + dossier).encode())


# -- clé de secours ----------------------------------------------------------------
def nouvelle_cle_secours() -> str:
    while True:
        c = "".join(secrets.choice(ALPHABET_SECOURS) for _ in range(LONGUEUR_SECOURS))
        if any(x.isdigit() for x in c) and any(x.isalpha() for x in c):
            return c


def afficher_secours(c: str) -> str:
    return "-".join(c[i:i + 8] for i in range(0, len(c), 8))


def normaliser_secours(texte: str) -> str:
    return "".join(x for x in texte.upper() if x.isalnum())


def valider_secours(texte: str) -> str:
    t = normaliser_secours(texte)
    if len(t) < 50 or not any(x.isdigit() for x in t) or not any(x.isalpha() for x in t):
        raise ProfilErreur(T("La clé de secours doit avoir au moins 50 lettres et chiffres."))
    return t


def objet_secours(k: bytes, secours: str, utilisateur: str) -> bytes:
    sel = secrets.token_bytes(16)
    kek = coffre._scrypt(valider_secours(secours), sel, SCRYPT_SECOURS)
    return json.dumps({"v": 1, "kdf": {"algo": "scrypt", **SCRYPT_SECOURS, "sel": coffre.b64(sel)},
                       "cle": coffre._envelopper(kek, k, ("profil:" + utilisateur).encode())}).encode()


def ouvrir_secours(objet: bytes, secours: str, utilisateur: str) -> bytes:
    o = json.loads(objet)
    p = o["kdf"]
    if p.get("algo") != "scrypt" or p["n"] > 2 ** 20 or p["r"] > 16 or p["p"] > 4:
        raise ProfilErreur(T("Réglages de chiffrement inconnus."))
    try:
        kek = coffre._scrypt(valider_secours(secours), coffre.deb64(p["sel"]), p)
        return coffre._desenvelopper(kek, o["cle"], ("profil:" + utilisateur).encode())
    except Exception:
        raise ProfilErreur(T("Clé de secours incorrecte."))


# -- clés des appareils (P-256) ---------------------------------------------------------
def _privee_appareil() -> ec.EllipticCurvePrivateKey:
    brut = coffre.lire_cle(NOM_PRIVEE)
    if brut is None:
        cle = ec.generate_private_key(ec.SECP256R1())
        brut = cle.private_numbers().private_value.to_bytes(32, "big")
        coffre.garder_cle(NOM_PRIVEE, brut)
        return cle
    return ec.derive_private_key(int.from_bytes(brut, "big"), ec.SECP256R1())


def _point(cle) -> bytes:
    return cle.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def code_verification(pub: bytes) -> str:
    """6 chiffres affichés sur le nouvel appareil ET sur celui qui approuve : ils doivent être pareils."""
    n = int.from_bytes(hashlib.sha256(b"syncmaison-code:" + pub).digest()[:4], "big") % 1000000
    return f"{n // 1000:03d} {n % 1000:03d}"


def _kek(secret_partage: bytes, eph: bytes, pub: bytes, appareil: str) -> bytes:
    return coffre.hkdf(secret_partage, b"profil-appareil:" + appareil.encode() + eph + pub)


def envelopper_pour(k: bytes, pub: bytes, appareil: str) -> dict:
    eph = ec.generate_private_key(ec.SECP256R1())
    autre = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), pub)
    e = _point(eph.public_key())
    kek = _kek(eph.exchange(ec.ECDH(), autre), e, pub, appareil)
    n = secrets.token_bytes(12)
    return {"v": 1, "eph": coffre.b64(e), "cle": coffre.b64(n + AESGCM(kek).encrypt(n, k, appareil.encode()))}


def desenvelopper(o: dict, appareil: str) -> bytes:
    priv = _privee_appareil()
    pub = _point(priv.public_key())
    e = coffre.deb64(o["eph"])
    autre = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), e)
    kek = _kek(priv.exchange(ec.ECDH(), autre), e, pub, appareil)
    d = coffre.deb64(o["cle"])
    return AESGCM(kek).decrypt(d[:12], d[12:], appareil.encode())


# -- avec le serveur -------------------------------------------------------------------
def cle_locale() -> bytes | None:
    return coffre.lire_cle(NOM_CLE)


def _objets(api) -> dict:
    try:
        return api.objets("profil")
    except Exception as e:
        log.debug("Objets du profil : %s", e)
        return {}


def demander_acces(api, appareil: str) -> str:
    """Ce nouvel appareil demande la clé. Rend le code à comparer sur l'appareil qui approuve."""
    pub = _point(_privee_appareil().public_key())
    cle = "demande-" + ident_appareil(appareil)
    o = _objets(api).get(cle)
    if o is None or json.loads(o["contenu"] or b"{}").get("pub") != coffre.b64(pub):
        api.ecrire_objet("profil", cle, o["version"] if o else 0,
                         json.dumps({"appareil": appareil, "pub": coffre.b64(pub), "quand": time.time()}).encode())
    return code_verification(pub)


def recuperer_acces(api, appareil: str) -> bytes | None:
    """La clé a-t-elle été donnée à cet appareil ? Si oui, elle est gardée dans le trousseau."""
    o = _objets(api).get("acces-" + ident_appareil(appareil))
    if not o:
        return None
    d = json.loads(o["contenu"] or b"{}")
    if d.get("refuse"):
        raise ProfilErreur(T("L'accès a été refusé par un de tes appareils."))
    try:
        k = desenvelopper(d, appareil)
    except Exception:
        return None  # donnée pour une autre clé de cet appareil (réinstallé) : il faut redemander
    coffre.garder_cle(NOM_CLE, k)
    return k


def demandes(api, moi: str) -> list[dict]:
    """Demandes d'accès d'autres appareils, pas encore approuvées ni refusées."""
    objs = _objets(api)
    sortie = []
    for cle, o in objs.items():
        if not cle.startswith("demande-"):
            continue
        try:
            d = json.loads(o["contenu"])
            pub = coffre.deb64(d["pub"])
        except (ValueError, KeyError):
            continue
        if d.get("appareil") == moi or o.get("appareil") != d.get("appareil"):
            continue  # la mienne, ou écrite par un autre appareil que celui annoncé
        acces = objs.get("acces-" + cle[8:])
        if acces and acces["version"] > o["version"]:
            continue  # déjà réglée
        sortie.append({"cle": cle[8:], "appareil": d["appareil"], "code": code_verification(pub), "pub": pub,
                       "quand": d.get("quand")})
    return sortie


def repondre(api, k: bytes, demande: dict, accepter: bool):
    cle = "acces-" + demande["cle"]
    o = _objets(api).get(cle)
    contenu = envelopper_pour(k, demande["pub"], demande["appareil"]) if accepter else {"refuse": True}
    api.ecrire_objet("profil", cle, o["version"] if o else 0, json.dumps(contenu).encode())


def activer(api, utilisateur: str) -> str:
    """Active le chiffrement complet. Rend la clé de secours (à noter : elle n'est plus jamais affichée)."""
    secours = preparer_cle(api, utilisateur)
    api.regler_chiffrement(True)
    return secours


def nouvelle_secours(api, utilisateur: str) -> str:
    """Remplace la clé de secours (l'ancienne ne marche plus). Il faut la clé de l'utilisateur sur cet appareil."""
    k = cle_locale()
    if k is None:
        raise ProfilErreur(T("Cet appareil n'a pas la clé : approuve-le d'abord (ou utilise la clé de secours)."))
    secours = nouvelle_cle_secours()
    o = _objets(api).get("cle")
    api.ecrire_objet("profil", "cle", o["version"] if o else 0, objet_secours(k, secours, utilisateur))
    return secours


def preparer_cle(api, utilisateur: str) -> str | None:
    """Crée la clé de l'utilisateur et l'objet « profil/cle » si besoin. Rend la nouvelle clé de secours (ou None)."""
    etat = api.chiffrement()
    if etat["actif"] and cle_locale() is not None:
        return None
    k = cle_locale() if etat["cle"] else None
    if etat["cle"] and k is None:
        # Une clé existe déjà (chiffrement activé avant) : en créer une autre rendrait les autres appareils
        # incompatibles. On la retrouve d'abord avec la clé de secours.
        raise ProfilErreur(T("Cet appareil n'a pas ta clé : utilise d'abord ta clé de secours."))
    secours = None
    if k is None:
        k = secrets.token_bytes(32)
        secours = nouvelle_cle_secours()
        o = _objets(api).get("cle")
        api.ecrire_objet("profil", "cle", o["version"] if o else 0, objet_secours(k, secours, utilisateur))
        coffre.garder_cle(NOM_CLE, k)
    return secours


def ouvrir_avec_secours(api, secours: str, utilisateur: str) -> bytes:
    o = _objets(api).get("cle")
    if not o:
        raise ProfilErreur(T("Aucune clé de secours sur le serveur."))
    k = ouvrir_secours(o["contenu"], secours, utilisateur)
    coffre.garder_cle(NOM_CLE, k)
    return k


# -- recopie des fichiers dans l'autre mode (à l'activation ou à la désactivation) ------------------
def migrer(api, k: bytes, dossier: str, vers_chiffre: bool, tmp: Path) -> dict:
    """Recopie sur le serveur, dans le nouveau mode, les fichiers qui n'y sont pas encore.
    Rend {"copies": n, "restants": n} ; « restants » = 0 : l'ancien mode peut être effacé (purger)."""
    ac = coffre.ApiCoffre(api, coffre.CleCoffre(cle_dossier(k, dossier)), tmp)
    clairs = {e["chemin"]: e for e in api.changements(dossier, 0)["entrees"]
              if not e.get("meta") and not e["supprime"]}
    chiffres = {e["chemin"]: e for e in ac.changements(dossier, 0)["entrees"] if not e["supprime"]}
    source, cible = (clairs, chiffres) if vers_chiffre else (chiffres, clairs)
    copies, restants = 0, 0
    tmp.mkdir(parents=True, exist_ok=True)
    for chemin, e in source.items():
        if chemin in cible:
            continue  # déjà là (peut-être plus récent) : on n'y touche pas
        f = tmp / ("migr-" + secrets.token_hex(6))
        try:
            if vers_chiffre:
                api.telecharger(dossier, chemin, f)
                if coffre._hash(f) != e["hash"]:
                    raise ProfilErreur("empreinte")
                ac.envoyer(dossier, chemin, f, 0, e["hash"], e.get("mtime"))
            else:
                ac.telecharger(dossier, chemin, f)
                if coffre._hash(f) != e["hash"]:
                    raise ProfilErreur("empreinte")
                api.envoyer(dossier, chemin, f, 0, e["hash"], e.get("mtime"), delta=False)
            copies += 1
        except Exception as err:
            restants += 1
            log.warning("Recopie de %s/%s impossible : %s", dossier, chemin, err)
        finally:
            f.unlink(missing_ok=True)
    return {"copies": copies, "restants": restants}
