"""Point d'entrée : « syncmaison configurer | service | maintenant | etat »."""
from __future__ import annotations
from .langue import T

import argparse
import getpass
import json
import logging
import os
import shutil
import signal
import sys
import threading
import time

from . import __version__, fichiers
from .api import Api, analyser_lien, est_code
from .config import (ADRESSE_LOCALE_DEFAUT, Config, FICHIER_CONFIG, DOSSIER_DONNEES, enregistrer_ca,
                     nom_ordinateur, sauver)
from .plateforme import SYSTEME, notifier

log = logging.getLogger("syncmaison")
FICHIER_STATUT = DOSSIER_DONNEES / "statut.json"


def creer_api(config: Config, delai: float = 60) -> Api:
    return Api(config.serveur, config.jeton, delai, config.adresse_locale, ca=config.ca)


def configurer():
    print(T("Configuration de SyncMaison\n"))
    serveur = input(T("Adresse publique du serveur (ex. https://maison.duckdns.org:8770) : ")).strip()
    locale = input(T(f"Adresse du Pi à la maison [{ADRESSE_LOCALE_DEFAUT}] : ")).strip() or ADRESSE_LOCALE_DEFAUT
    jeton = getpass.getpass(T("Code de jumelage (Console Pi ou « ajouter-appareil ») : ")).strip()
    lien = analyser_lien(jeton)
    if lien["serveur"]:  # lien collé : l'adresse, l'adresse locale et l'empreinte viennent avec
        jeton, serveur, locale = lien["code"], lien["serveur"], lien["locale"] or locale
    phrase = getpass.getpass(T("Phrase secrète (la même sur tous tes appareils) : ")).strip()
    config = Config(serveur=serveur, jeton=jeton, nom_appareil=nom_ordinateur(), adresse_locale=locale,
                    phrase_wifi=phrase)
    try:
        api = Api(config.serveur, "", 15, config.adresse_locale, empreinte_attendue=lien["empreinte"])
        if est_code(jeton):
            d = api.appairer(jeton)
            config.jeton, config.nom_appareil = d["jeton"], d.get("appareil") or config.nom_appareil
            enregistrer_ca(config, api.ca_pem)
            api = creer_api(config, 15)
        mode = api.choisir()
        moi = api.moi()
    except Exception as e:
        sys.exit(T(f"Impossible de joindre le serveur : {e}"))
    sauver(config)
    print(T(f"\nC'est bon ! Le serveur te connaît comme « {moi['appareil']} » (connexion : {mode})."))
    print(T(f"Configuration enregistrée dans {FICHIER_CONFIG}"))


def ecrire_statut(**valeurs):
    """Petit fichier lu par la fenêtre de l'application."""
    try:
        statut = json.loads(FICHIER_STATUT.read_text()) if FICHIER_STATUT.exists() else {}
    except ValueError:
        statut = {}
    statut.update(valeurs)
    FICHIER_STATUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = FICHIER_STATUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(statut))
    os.replace(tmp, FICHIER_STATUT)


class GestionnaireJournal(logging.Handler):
    """Garde les derniers messages pour les montrer dans la fenêtre."""

    def __init__(self):
        super().__init__(logging.INFO)
        self.messages: list[str] = []

    def emit(self, record):
        self.messages = (self.messages + [f"{time.strftime('%H:%M')} {record.getMessage()}"])[-30:]


class Client:
    def __init__(self, config: Config):
        self.config = config
        self.api = creer_api(config)
        d = config.donnees
        self.etat_fichiers = fichiers.Etat(d / "fichiers.db")
        linux = SYSTEME == "linux"  # apps, paramètres GNOME, Wi-Fi et Bluetooth : seulement sous Linux
        self.apps = self.parametres = None
        if linux and config.sync_apps:
            from .apps import SyncApps
            self.apps = SyncApps(self.api, config.nom_appareil, d / "apps.json")
        if linux and config.sync_parametres:
            from .parametres import SyncParametres
            self.parametres = SyncParametres(self.api, d / "parametres.json", config.parametres_exclus,
                                             config.touches_f_locales)
        self.wifi = None
        if linux and config.sync_wifi and config.phrase_wifi:
            from .wifi import SyncWifi  # chargé seulement si utilisé
            self.wifi = SyncWifi(self.api, config.phrase_wifi, d / "wifi.json")
        self.bluetooth = None
        if linux and config.sync_bluetooth and config.phrase_wifi and shutil.which("bluetoothctl"):
            from .bluetooth import SyncBluetooth
            self.bluetooth = SyncBluetooth(self.api, config.phrase_wifi, config.nom_appareil, d / "bluetooth.json")
        self.derniere_verif_maj = 0.0
        self.reveil = threading.Event()
        self.journal = GestionnaireJournal()
        logging.getLogger("syncmaison").addHandler(self.journal)

    def sync_fichiers(self):
        fichiers.synchroniser_tous(self.api, self.etat_fichiers, self.config.dossiers, self.config.nom_appareil)

    def sync_reste(self):
        for nom, module in (("apps", self.apps), (T("paramètres"), self.parametres), ("Wi-Fi", self.wifi), ("Bluetooth", self.bluetooth)):
            if module is None:
                continue
            try:
                if module is self.bluetooth:
                    module.synchroniser(notifier=notifier)
                else:
                    module.synchroniser()
            except Exception as e:
                log.error("Erreur %s : %s", nom, e)

    def verifier_maj(self):
        """Toutes les 6 heures : y a-t-il une nouvelle version sur le NAS ?"""
        if time.time() - self.derniere_verif_maj < 6 * 3600:
            return
        self.derniere_verif_maj = time.time()
        from .majs import nouvelle_version
        try:
            v = nouvelle_version(self.api)
        except Exception as e:
            log.debug("Vérification des mises à jour impossible : %s", e)
            return
        statut = json.loads(FICHIER_STATUT.read_text()) if FICHIER_STATUT.exists() else {}
        ecrire_statut(maj=v)
        if v and statut.get("maj_notifiee") != v:
            notifier(T("Mise à jour de SyncMaison"), T(f"La version {v} est prête. Ouvre SyncMaison pour l'installer."))
            ecrire_statut(maj_notifiee=v)

    def un_tour(self, tout: bool):
        ecrire_statut(etat="synchronisation", pid=os.getpid(), version=__version__)
        mode = self.api.choisir()
        self.sync_fichiers()
        if tout:
            self.sync_reste()
            self.verifier_maj()
        ecrire_statut(etat="a_jour", connexion=mode, derniere=time.time(), journal=self.journal.messages)

    def boucle(self):
        ecrire_statut(version=__version__, pid=os.getpid())
        log.info("SyncMaison " + __version__ + " démarré (%s), dossiers : %s", self.config.nom_appareil,
                 ", ".join(f"{k}={v}" for k, v in self.config.dossiers.items()))
        # « Synchroniser maintenant » dans la fenêtre : signal USR1 (Linux, macOS) ou fichier « maintenant ».
        if hasattr(signal, "SIGUSR1"):
            signal.signal(signal.SIGUSR1, lambda *_: self.reveil.set())
        demande = DOSSIER_DONNEES / "maintenant"

        def surveiller_demande():
            while True:
                if demande.exists():
                    demande.unlink(missing_ok=True)
                    self.reveil.set()
                time.sleep(1)
        threading.Thread(target=surveiller_demande, daemon=True).start()
        from .presse_papier import DOSSIER as DOSSIER_PP
        drapeau = DOSSIER_PP / "actif"  # l'extension GNOME ne lit le presse-papier que s'il existe
        if self.config.sync_presse_papier and self.config.phrase_wifi:
            from .presse_papier import SyncPressePapier
            DOSSIER_PP.mkdir(parents=True, exist_ok=True, mode=0o700)
            drapeau.touch()
            # Sa propre connexion : il attend le serveur en parallèle de la synchro des fichiers.
            SyncPressePapier(creer_api(self.config, 30), self.config.phrase_wifi, self.config.nom_appareil).demarrer()
            if SYSTEME != "linux":  # sous GNOME, c'est l'extension qui lit le presse-papier
                from .plateforme import surveiller_presse_papier
                surveiller_presse_papier(DOSSIER_PP)
        else:
            drapeau.unlink(missing_ok=True)
            (DOSSIER_PP / "local.json").unlink(missing_ok=True)
        goa_fait = False
        dernier_reste = 0.0
        while True:
            tout = time.time() - dernier_reste >= self.config.intervalle_reste or self.reveil.is_set()
            self.reveil.clear()
            if tout and not goa_fait and SYSTEME == "linux":
                try:  # compte « SyncMaison » dans GNOME (contacts et calendriers) ; réessayé si pas prêt
                    from . import goa
                    goa_fait = goa.regler(self.config) != "indisponible"
                except Exception as e:
                    log.warning("Contacts et calendriers dans GNOME : %s", e)
            try:
                self.un_tour(tout)
                if tout:
                    dernier_reste = time.time()
                attente = self.config.intervalle_fichiers
            except Exception as e:
                log.warning("Serveur injoignable (%s), nouvel essai dans 60 s.", e)
                ecrire_statut(etat="hors_ligne", erreur=str(e), journal=self.journal.messages)
                attente = 60
            self.reveil.wait(attente)


def main(argv=None):
    if argv is None and len(sys.argv) == 1:  # double-clic sur l'appli (Windows, macOS) : la fenêtre
        argv = ["fenetre"]
    if sys.stderr is None:  # appli sans console (pythonw, .exe fenêtré) : journal dans un fichier
        DOSSIER_DONNEES.mkdir(parents=True, exist_ok=True)
        sys.stdout = sys.stderr = open(DOSSIER_DONNEES / "syncmaison.log", "a", encoding="utf-8", buffering=1)
    ap = argparse.ArgumentParser(prog="syncmaison", description=T("Synchronise ce PC avec ton Raspberry Pi."))
    ap.add_argument("-v", "--verbeux", action="store_true")
    sous = ap.add_subparsers(dest="commande", required=True)
    sous.add_parser("configurer", help="relier ce PC au serveur (en mode texte)")
    sous.add_parser("service", help="tourner en continu (utilisé par systemd)")
    sous.add_parser("maintenant", help="faire une synchronisation tout de suite")
    sous.add_parser("etat", help="afficher la configuration")
    sous.add_parser("fenetre", help="ouvrir l'application")
    sous.add_parser("version", help="afficher la version installée")
    sous.add_parser("contacts-calendriers", help="ajouter (ou retirer) le compte SyncMaison dans GNOME")
    sous.add_parser("android-presse-papier",
                    help="donner au téléphone/à la tablette branché en USB la permission du presse-papier auto")
    pa = sous.add_parser("partage", help="Internet mobile (Bluetooth + point d'accès)")
    pa.add_argument("action", nargs="?", default="allumer",
                    choices=["allumer", "eteindre", "basculer", "info", "connecter-auto"])
    pa.add_argument("valeur", nargs="?", choices=["oui", "non"])
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbeux else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")

    if args.commande == "version":
        return print(f"SyncMaison {__version__}")
    if args.commande == "configurer":
        return configurer()
    if args.commande == "android-presse-papier":
        from .android_adb import main as donner
        raise SystemExit(donner())
    if args.commande == "fenetre":
        if SYSTEME == "linux":
            from .fenetre import lancer
        else:
            from .fenetre_simple import lancer
        return lancer()
    config = Config.charger()
    if args.commande == "contacts-calendriers":
        from . import goa
        return print({"ajouté": T("Compte « SyncMaison » ajouté : ouvre Agenda ou Contacts."),
                      "retiré": T("Compte « SyncMaison » retiré de GNOME."),
                      "rien": T("Déjà en place.") if config.sync_contacts else T("Option désactivée."),
                      "indisponible": T("Comptes en ligne de GNOME introuvables (es-tu dans ta session ?).")}
                     [goa.regler(config)])
    if args.commande == "partage":
        from .partage import _etat, main as partage, regler_connexion_auto
        if args.action == "connecter-auto":
            regler_connexion_auto(args.valeur == "oui")
            return print(T("Connexion automatique au point d'accès :"), args.valeur == "oui")
        action = args.action
        if action == "basculer":
            action = "eteindre" if _etat().get("actif") else "allumer"
        raise SystemExit(partage(action.upper(), config.phrase_wifi))
    if args.commande == "etat":
        print(T(f"Serveur : {config.serveur} (à la maison : {config.adresse_locale})\nCe PC : {config.nom_appareil}"))
        for k, v in config.dossiers.items():
            print(f"  {k:16} {v}")
        print(T(f"Apps : {config.sync_apps}  Paramètres : {config.sync_parametres}  "
              f"Wi-Fi : {config.sync_wifi and bool(config.phrase_wifi)}"))
        api = creer_api(config, 10)
        print("Connexion :", api.choisir(), "-", api.moi()["appareil"])
        return
    client = Client(config)
    if args.commande == "maintenant":
        client.un_tour(True)
    else:
        client.boucle()


if __name__ == "__main__":
    main()
