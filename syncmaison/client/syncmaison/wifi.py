"""Synchronisation des réseaux Wi-Fi (NetworkManager).

Les mots de passe sont chiffrés sur le PC avec ta phrase secrète avant
d'être envoyés : le Pi et le NAS ne voient jamais les mots de passe en clair.
Un réseau oublié sur un PC n'est PAS effacé des autres (par sécurité).
"""
from __future__ import annotations
from .langue import T

import base64
import hashlib
import json
import logging
import subprocess
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from .api import Api, Conflit

log = logging.getLogger("syncmaison.wifi")
SECURITES_GEREES = ("wpa-psk", "sae", "")  # Wi-Fi maison (WPA2/WPA3) et réseaux ouverts


def cle_chiffrement(phrase: str) -> Fernet:
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=b"syncmaison-wifi-v1", iterations=600_000)
    return Fernet(base64.urlsafe_b64encode(kdf.derive(phrase.encode())))


def _nmcli(*args) -> str:
    return subprocess.run(["nmcli", *args], capture_output=True, text=True, check=True).stdout


def reseaux_locaux() -> dict[str, dict]:
    """{ssid: {"ssid", "securite", "mdp"}} pour les Wi-Fi enregistrés sur ce PC."""
    reseaux = {}
    for ligne in _nmcli("-t", "-f", "NAME,TYPE", "connection", "show").splitlines():
        nom, _, type_ = ligne.rpartition(":")
        if type_ != "802-11-wireless":
            continue
        nom = nom.replace("\\:", ":")
        try:
            ssid, securite, mdp = _nmcli(
                "-s", "-g", "802-11-wireless.ssid,802-11-wireless-security.key-mgmt,802-11-wireless-security.psk",
                "connection", "show", "id", nom).split("\n")[:3]
        except (subprocess.CalledProcessError, ValueError):
            continue
        if securite in SECURITES_GEREES and ssid:
            reseaux[ssid] = {"ssid": ssid, "securite": securite, "mdp": mdp}
    return reseaux


def _connexion_pour_ssid(ssid: str) -> str | None:
    """UUID de la connexion de ce PC qui porte ce SSID (son nom peut être différent)."""
    for ligne in _nmcli("-t", "-f", "UUID,TYPE", "connection", "show").splitlines():
        uuid, _, type_ = ligne.partition(":")
        if type_ == "802-11-wireless" and _nmcli("-g", "802-11-wireless.ssid", "connection", "show", "uuid", uuid).strip() == ssid:
            return uuid
    return None


def ajouter_ou_modifier(reseau: dict, existe: bool):
    ssid = reseau["ssid"]
    uuid = _connexion_pour_ssid(ssid) if existe else None
    if uuid:
        if reseau["securite"]:
            _nmcli("connection", "modify", "uuid", uuid, "wifi-sec.key-mgmt", reseau["securite"],
                   "wifi-sec.psk", reseau["mdp"])
        log.info("Wi-Fi « %s » mis à jour.", ssid)
        return
    args = ["connection", "add", "type", "wifi", "con-name", ssid, "ssid", ssid]
    if reseau["securite"]:
        args += ["wifi-sec.key-mgmt", reseau["securite"], "wifi-sec.psk", reseau["mdp"]]
    _nmcli(*args)
    log.info("Wi-Fi « %s » ajouté.", ssid)


def identifiant(ssid: str) -> str:
    return hashlib.sha256(ssid.encode()).hexdigest()[:24]  # le nom du réseau n'apparaît pas en clair


def empreinte(reseau: dict) -> str:
    return hashlib.sha256(json.dumps(reseau, sort_keys=True).encode()).hexdigest()


class SyncWifi:
    def __init__(self, api: Api, phrase: str, fichier_etat: Path):
        if not phrase:
            raise ValueError(T("phrase_wifi vide dans la configuration"))
        self.api, self.fernet, self.fichier = api, cle_chiffrement(phrase), fichier_etat
        self.etat: dict[str, dict] = json.loads(fichier_etat.read_text()) if fichier_etat.exists() else {}

    def _sauver(self):
        self.fichier.parent.mkdir(parents=True, exist_ok=True)
        self.fichier.write_text(json.dumps(self.etat))
        self.fichier.chmod(0o600)

    def synchroniser(self, lire=reseaux_locaux, ecrire=ajouter_ou_modifier):
        locaux = {identifiant(s): r for s, r in lire().items()}
        distants = self.api.objets("wifi")
        for ident in set(locaux) | set(distants):
            local, connu, dist = locaux.get(ident), self.etat.get(ident), distants.get(ident)
            if dist and (connu is None or dist["version"] != connu["version"]):
                # Changé ailleurs : on l'applique ici (le plus récent gagne).
                try:
                    reseau = json.loads(self.fernet.decrypt(dist["contenu"]))
                except InvalidToken:
                    log.error(T("Impossible de déchiffrer un Wi-Fi : la phrase secrète est-elle la même sur tous les PC ?"))
                    continue
                if local is None or empreinte(local) != empreinte(reseau):
                    try:
                        ecrire(reseau, existe=local is not None)
                    except Exception as e:  # un réseau en erreur ne bloque pas les autres
                        log.error("Wi-Fi « %s » non ajouté : %s", reseau["ssid"], e)
                        continue
                self.etat[ident] = {"version": dist["version"], "empreinte": empreinte(reseau)}
            elif local and (connu is None or connu["empreinte"] != empreinte(local)):
                # Nouveau ou changé ici : on l'envoie (chiffré).
                base = dist["version"] if dist else 0
                try:
                    v = self.api.ecrire_objet("wifi", ident, base, self.fernet.encrypt(json.dumps(local).encode()))
                except Conflit:
                    continue  # on réessaiera au prochain tour
                self.etat[ident] = {"version": v, "empreinte": empreinte(local)}
                log.info("Wi-Fi « %s » envoyé.", local["ssid"])
        self._sauver()
