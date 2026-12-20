"""Presse-papier partagé entre tes PC, ton téléphone et ta tablette.

Sous Wayland, seul GNOME Shell peut lire le presse-papier en arrière-plan : c'est
donc l'extension « Internet mobile » (la même) qui le surveille. Elle écrit ce qui
est copié dans « local.json » et colle ce qui arrive dans « distant.json ».
Ce module fait le lien avec le Pi : le texte y est stocké chiffré avec la phrase
secrète (le Pi ne peut pas le lire), et les autres appareils sont réveillés
tout de suite (attente longue côté serveur).
"""
from __future__ import annotations
from .langue import T

import hashlib
import json
import logging
import os
import sys
import threading
import time
from pathlib import Path

from cryptography.fernet import InvalidToken

from .api import Api, Conflit
from .config import DOSSIER_DONNEES
from .wifi import cle_chiffrement

log = logging.getLogger("syncmaison.presse_papier")
ESPACE, CLE = "presse-papier", "dernier"
DOSSIER = (Path.home() / ".local/state/syncmaison/presse-papier" if sys.platform.startswith("linux")
           else DOSSIER_DONNEES / "presse-papier")
TAILLE_MAX = 1024 * 1024  # 1 Mo de texte


def _empreinte(texte: str) -> str:
    return hashlib.sha256(texte.encode()).hexdigest()


def _ecrire_atomique(p: Path, donnees: dict):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(donnees, ensure_ascii=False))
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)


class SyncPressePapier:
    def __init__(self, api: Api, phrase: str, appareil: str, dossier: Path = DOSSIER):
        self.api, self.appareil, self.dossier = api, appareil, dossier
        self.fernet = cle_chiffrement(phrase)
        self.version = -1
        self.derniere = None  # empreinte du dernier texte envoyé ou reçu (évite les allers-retours)
        self.verrou = threading.Lock()
        self.arret = threading.Event()
        self.route = threading.Event()  # la route vers le Pi est choisie

    # -- envoyer ---------------------------------------------------------------
    def envoyer(self, texte: str) -> bool:
        if not texte or len(texte.encode()) > TAILLE_MAX:
            return False
        jeton = self.fernet.encrypt(json.dumps({"texte": texte, "appareil": self.appareil,
                                                "quand": time.time()}).encode())
        for _ in range(3):
            try:
                with self.verrou:
                    base = max(self.version, 0)
                v = self.api.ecrire_objet(ESPACE, CLE, base, jeton)
                with self.verrou:
                    self.version = max(self.version, v)
                return True
            except Conflit as c:
                with self.verrou:
                    self.version = int(c.donnees.get("version", self.version))
        return False

    def regarder_local(self, fichier_mtime: list) -> bool:
        """Envoie le texte de local.json s'il a changé ; rend True si envoyé."""
        p = self.dossier / "local.json"
        try:
            m = p.stat().st_mtime_ns
        except FileNotFoundError:
            if not fichier_mtime:
                fichier_mtime[:] = [None]  # pas encore de fichier : la première copie sera envoyée
            return False
        if fichier_mtime and fichier_mtime[0] == m:
            return False
        premier = not fichier_mtime
        fichier_mtime[:] = [m]
        if premier:
            return False  # au démarrage, on n'envoie pas l'ancien contenu
        try:
            texte = json.loads(p.read_text()).get("texte", "")
        except (OSError, ValueError):
            return False
        e = _empreinte(texte)
        with self.verrou:
            if e == self.derniere:
                return False
            self.derniere = e
        return self.envoyer(texte)

    # -- recevoir ------------------------------------------------------------------
    def recevoir(self, attendre: float = 25) -> str | None:
        """Attend un nouveau texte des autres appareils ; l'écrit dans distant.json."""
        with self.verrou:
            apres = self.version
        o = self.api.attendre_objet(ESPACE, CLE, apres, attendre)
        v = int(o.get("version", 0))
        if v <= apres:
            return None
        with self.verrou:
            self.version = v
        if apres < 0 or not o.get("contenu"):
            return None  # premier contact : on ne remplace pas ton presse-papier au démarrage
        try:
            d = json.loads(self.fernet.decrypt(o["contenu"]))
        except InvalidToken:
            log.error(T("Presse-papier illisible : la phrase secrète est-elle la même partout ?"))
            return None
        texte = d.get("texte", "")
        if d.get("appareil") == self.appareil or not texte:
            return None
        e = _empreinte(texte)
        with self.verrou:
            if e == self.derniere:
                return None
            self.derniere = e
        _ecrire_atomique(self.dossier / "distant.json", {"texte": texte, "de": d.get("appareil", ""),
                                                          "quand": d.get("quand", time.time())})
        return texte

    # -- en continu --------------------------------------------------------------------
    def demarrer(self):
        threading.Thread(target=self._boucle_envoi, name="presse-papier-envoi", daemon=True).start()
        threading.Thread(target=self._boucle_reception, name="presse-papier-reception", daemon=True).start()

    def _boucle_envoi(self):
        mtime: list = []
        while not self.arret.is_set():
            if not self.route.wait(1):
                continue
            try:
                self.regarder_local(mtime)
            except Exception as e:
                log.debug("Presse-papier (envoi) : %s", e)
                self.arret.wait(10)
            self.arret.wait(0.5)

    def _boucle_reception(self):
        route_ok = False
        while not self.arret.is_set():
            try:
                if not route_ok:
                    self.api.choisir()  # à la maison : le Pi directement ; ailleurs : DuckDNS
                    route_ok = True
                    self.route.set()
                self.recevoir()
            except Exception as e:
                log.debug("Presse-papier (réception) : %s", e)
                route_ok = False
                self.arret.wait(15)
