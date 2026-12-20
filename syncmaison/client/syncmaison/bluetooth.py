"""Partage des appareils Bluetooth jumelés (casque, souris, clavier, manette...).

Une limite du Bluetooth : l'appareil retient l'adresse de CHAQUE ordinateur.
On ne peut donc pas copier un jumelage d'un PC à l'autre. À la place,
SyncMaison garde la liste de tes appareils : quand un appareil est jumelé sur
un PC, les autres te le proposent et le jumellent en un clic (il suffit de
mettre l'appareil en mode jumelage).

La liste est chiffrée avec la phrase secrète (la même que pour le Wi-Fi).
"""
from __future__ import annotations
from .langue import T

import hashlib
import json
import logging
import os
import re
import subprocess
import time
from pathlib import Path

from cryptography.fernet import InvalidToken

from .api import Api, Conflit
from .wifi import cle_chiffrement

log = logging.getLogger("syncmaison.bluetooth")
ESPACE, CLE = "parametres", "bluetooth"  # rangé avec les réglages : pas besoin de mettre le Pi à jour
MAC = re.compile(r"^Device ((?:[0-9A-F]{2}:){5}[0-9A-F]{2}) (.*)$", re.I)


def _btctl(*args, timeout=20) -> str:
    env = {**os.environ, "LC_ALL": "C"}
    try:
        return subprocess.run(["bluetoothctl", *args], capture_output=True, text=True, timeout=timeout, env=env).stdout
    except subprocess.TimeoutExpired as e:
        return e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")


def appareils_jumeles() -> dict[str, dict]:
    """{mac: {"mac", "nom", "icone"}} des appareils jumelés sur ce PC."""
    sortie = _btctl("devices", "Paired")
    if "Device" not in sortie:  # anciennes versions de BlueZ
        sortie = _btctl("paired-devices")
    appareils = {}
    for ligne in sortie.splitlines():
        m = MAC.match(ligne.strip())
        if not m:
            continue
        mac = m.group(1).upper()
        icone = ""
        for l in _btctl("info", mac).splitlines():
            if l.strip().startswith("Icon:"):
                icone = l.split(":", 1)[1].strip()
        appareils[mac] = {"mac": mac, "nom": m.group(2).strip(), "icone": icone}
    return appareils


def jumeler(mac: str, attente: int = 40) -> tuple[bool, str]:
    """Cherche l'appareil (il doit être en mode jumelage), le jumelle et s'y connecte."""
    _btctl("power", "on")
    recherche = subprocess.Popen(["bluetoothctl", "--timeout", str(attente), "scan", "on"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        fin = time.time() + attente
        while mac.upper() not in _btctl("devices").upper():
            if time.time() > fin:
                return False, T("Appareil introuvable. Est-il allumé et en mode jumelage ?")
            time.sleep(2)
        sortie = _btctl("pair", mac, timeout=60)
        if "Pairing successful" not in sortie and "AlreadyExists" not in sortie:
            return False, (sortie.strip().splitlines() or [T("Échec du jumelage")])[-1]
        _btctl("trust", mac)
        _btctl("connect", mac)
        return True, T("Jumelé")
    finally:
        recherche.terminate()


def identifiant(mac: str) -> str:
    return hashlib.sha256(mac.upper().encode()).hexdigest()[:24]


class SyncBluetooth:
    def __init__(self, api: Api, phrase: str, appareil: str, fichier_etat: Path):
        if not phrase:
            raise ValueError(T("phrase secrète vide"))
        self.api, self.fernet, self.moi, self.fichier = api, cle_chiffrement(phrase), appareil, fichier_etat
        self.etat = {"en_attente": [], "refuses": [], "notifies": []}
        if fichier_etat.exists():
            self.etat.update(json.loads(fichier_etat.read_text()))

    def _sauver(self):
        self.fichier.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.fichier.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.etat, indent=1))
        tmp.chmod(0o600)
        os.replace(tmp, self.fichier)

    def _lire_serveur(self):
        obj = self.api.objets(ESPACE).get(CLE)
        if not obj:
            return {}, {}, 0
        brut = json.loads(obj["contenu"])
        liste = {}
        for ident, jeton in brut.items():
            try:
                liste[ident] = json.loads(self.fernet.decrypt(jeton.encode()))
            except InvalidToken:
                log.error(T("Liste Bluetooth illisible : la phrase secrète est-elle la même sur tous les PC ?"))
        return brut, liste, obj["version"]

    def synchroniser(self, lire=appareils_jumeles, notifier=None):
        # Relire l'état : la fenêtre a pu ignorer ou jumeler un appareil entre-temps.
        if self.fichier.exists():
            self.etat.update(json.loads(self.fichier.read_text()))
        locaux = {identifiant(m): a for m, a in lire().items()}
        for _ in range(3):
            brut, liste, version = self._lire_serveur()
            nouveau = dict(brut)
            for ident, app in locaux.items():
                entree = liste.get(ident, {"mac": app["mac"], "sur": []})
                if self.moi not in entree["sur"] or entree.get("nom") != app["nom"] or (
                        app["icone"] and entree.get("icone") != app["icone"]):
                    entree = {**entree, "nom": app["nom"], "icone": app["icone"] or entree.get("icone", ""),
                              "sur": sorted(set(entree["sur"]) | {self.moi})}
                    nouveau[ident] = self.fernet.encrypt(json.dumps(entree).encode()).decode()
                    liste[ident] = entree
            for ident, entree in liste.items():
                if ident not in locaux and self.moi in entree.get("sur", []):
                    # Oublié sur ce PC : on ne le propose plus ici.
                    entree = {**entree, "sur": [p for p in entree["sur"] if p != self.moi]}
                    nouveau[ident] = self.fernet.encrypt(json.dumps(entree).encode()).decode()
                    liste[ident] = entree
                    if ident not in self.etat["refuses"]:
                        self.etat["refuses"].append(ident)
            if nouveau != brut:
                try:
                    self.api.ecrire_objet(ESPACE, CLE, version, json.dumps(nouveau, sort_keys=True).encode())
                except Conflit:
                    continue
            break

        attente = []
        for ident, e in sorted(liste.items(), key=lambda x: x[1].get("nom", "")):
            autres = [p for p in e.get("sur", []) if p != self.moi]
            if ident not in locaux and ident not in self.etat["refuses"] and autres:
                attente.append({"ident": ident, "mac": e["mac"], "nom": e.get("nom") or e["mac"],
                                "icone": e.get("icone", ""), "appareil": ", ".join(autres)})
        nouveaux = [a for a in attente if a["ident"] not in self.etat["notifies"]]
        if nouveaux and notifier:
            noms = ", ".join(a["nom"] for a in nouveaux)
            notifier(T("Appareil Bluetooth à jumeler"),
                     T(f"{noms} : déjà jumelé sur ton autre PC. Ouvre SyncMaison pour le jumeler ici."))
        self.etat["notifies"] = sorted(set(self.etat["notifies"]) | {a["ident"] for a in nouveaux})
        self.etat["en_attente"] = attente
        self._sauver()
