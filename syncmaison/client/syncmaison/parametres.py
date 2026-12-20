"""Synchronisation des paramètres GNOME (fond d'écran, thème, raccourcis, dock...).

On lit les réglages avec « dconf dump /org/gnome/ » et on les compare clé par clé.
Si les deux PC changent des réglages différents en même temps, les deux
changements sont gardés (fusion). Si c'est le même réglage, le dernier gagne.
"""
from __future__ import annotations

import configparser
import json
import logging
import re
import subprocess
from pathlib import Path

from .api import Api, Conflit

log = logging.getLogger("syncmaison.parametres")

RACINE = "/org/gnome/"
# Réglages propres à chaque machine qu'on ne copie pas d'un PC à l'autre.
EXCLUS_DEFAUT = [
    "settings-daemon/plugins/power",   # veille, batterie : différent portable/bureau
    "desktop/peripherals",             # pavé tactile, souris
    "settings-daemon/plugins/color",
    "mutter/displays",
    "evolution-data-server",
    "control-center",
    "gnome-system-monitor",
    "nautilus/window-state",
    "shell/extensions/ding",           # position des icônes du bureau
]
MOTS_EXCLUS = ("window-", "geometry", "last-", "recent", "-size", "position", "maximized")

# Les raccourcis qui utilisent les touches F1 à F12 restent propres à chaque PC :
# sur un portable, ces touches servent souvent à autre chose (luminosité, son...).
TOUCHE_F = re.compile(r"(?<![A-Za-z0-9_])F(?:[1-9]|1[0-2])(?![A-Za-z0-9_])")


CLE_LOCALES = "#reglages-propres-a-chaque-pc"


def _section_raccourcis(section: str) -> bool:
    return "keybindings" in section or section.startswith("settings-daemon/plugins/media-keys")


def reglages_touches_f(*dicos: dict | None) -> set[str]:
    """Clés (« section/cle ») des raccourcis qui touchent F1-F12, d'un côté ou de l'autre.

    Pour un raccourci personnalisé (…/custom-keybindings/customN), toute sa
    section (nom, commande, touche) reste locale."""
    sections, cles = set(), set()
    for d in dicos:
        for cle, valeur in (d or {}).items():
            section = cle.rpartition("/")[0]
            if _section_raccourcis(section) and TOUCHE_F.search(valeur):
                cles.add(cle)
                if "/custom-keybindings/" in cle:
                    sections.add(section)
    for d in dicos:
        for cle in d or {}:
            if cle.rpartition("/")[0] in sections:
                cles.add(cle)
    return cles


def sans(d: dict | None, cles: set[str]) -> dict | None:
    return None if d is None else {k: v for k, v in d.items() if k not in cles}


def lire_dconf() -> str:
    return subprocess.run(["dconf", "dump", RACINE], capture_output=True, text=True, check=True).stdout


def analyser(texte: str, exclus: list[str]) -> dict[str, str]:
    """Texte dconf -> {"section/cle": valeur} sans les réglages exclus."""
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    cp.optionxform = str  # garder la casse des clés
    cp.read_string(texte)
    resultat = {}
    for section in cp.sections():
        if any(section == e or section.startswith(e + "/") for e in exclus):
            continue
        for cle, valeur in cp.items(section, raw=True):
            if any(m in cle for m in MOTS_EXCLUS):
                continue
            resultat[f"{section}/{cle}"] = valeur
    return resultat


def appliquer(changements: dict[str, str | None], ecrire=None):
    """Écrit les réglages dans dconf (None = remettre la valeur par défaut)."""
    for cle, valeur in changements.items():
        chemin = RACINE + cle
        if ecrire:
            ecrire(chemin, valeur)
        elif valeur is None:
            subprocess.run(["dconf", "reset", chemin], check=False)
        else:
            subprocess.run(["dconf", "write", chemin, valeur], check=False)


class SyncParametres:
    CLE = "gnome"

    def __init__(self, api: Api, fichier_etat: Path, exclus: list[str] | None = None,
                 touches_f_locales: bool = True):
        self.api, self.fichier = api, fichier_etat
        self.touches_f_locales = touches_f_locales
        self.exclus = EXCLUS_DEFAUT + list(exclus or [])
        self.etat = {"version": 0, "connu": None}
        if fichier_etat.exists():
            self.etat.update(json.loads(fichier_etat.read_text()))

    def _sauver(self):
        self.fichier.parent.mkdir(parents=True, exist_ok=True)
        self.fichier.write_text(json.dumps(self.etat))

    def synchroniser(self, lire=lire_dconf, ecrire=None):
        for _ in range(3):  # quelques essais si l'autre PC écrit en même temps
            local = analyser(lire(), self.exclus)
            distant_obj = self.api.objets("parametres").get(self.CLE)
            distant_brut = json.loads(distant_obj["contenu"]) if distant_obj else None
            version_distante = distant_obj["version"] if distant_obj else 0
            distant = dict(distant_brut) if distant_brut is not None else None
            # Raccourcis F1-F12 déclarés « propres à chaque PC » par un des PC.
            garder = set(json.loads(distant.pop(CLE_LOCALES))) if distant and CLE_LOCALES in distant else set()
            connu = self.etat["connu"]
            if self.touches_f_locales:
                garder |= reglages_touches_f(local, distant, connu)
            local, distant, connu = sans(local, garder), sans(distant, garder), sans(connu, garder)

            if connu is None:
                # Premier lancement de ce PC : s'il y a déjà des réglages sur le
                # serveur, ce sont eux qui s'appliquent ; sinon on envoie les nôtres.
                cible = dict(distant) if distant is not None else local
            else:
                # Ce qui a changé ici depuis la dernière synchro, posé par-dessus le serveur.
                cible = dict(distant if distant is not None else connu)
                for cle in set(local) | set(connu):
                    if local.get(cle) != connu.get(cle):
                        if cle in local:
                            cible[cle] = local[cle]
                        else:
                            cible.pop(cle, None)

            # Appliquer ici ce qui vient d'ailleurs.
            a_ecrire = {c: cible.get(c) for c in set(cible) | set(local) if cible.get(c) != local.get(c)}
            if a_ecrire:
                appliquer(a_ecrire, ecrire)
                log.info("%d réglage(s) GNOME appliqué(s).", len(a_ecrire))

            # Envoyer au serveur si nécessaire.
            envoi = dict(cible)
            if garder:
                envoi[CLE_LOCALES] = json.dumps(sorted(garder))
            if envoi != distant_brut:
                try:
                    version_distante = self.api.ecrire_objet(
                        "parametres", self.CLE, version_distante, json.dumps(envoi, sort_keys=True).encode())
                except Conflit:
                    continue
                log.info("Réglages GNOME envoyés au serveur.")
            self.etat = {"version": version_distante, "connu": cible}
            self._sauver()
            return
