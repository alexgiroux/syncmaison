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
        elif config.sync_apps:  # Windows (winget), Mac (Homebrew) : la fenêtre montre les apps proposées
            from .autres import SyncAppsAutres
            self.apps = SyncAppsAutres(self.api, config.nom_appareil, d / "apps.json")
        if linux and config.sync_parametres:
            from .parametres import SyncParametres
            self.parametres = SyncParametres(self.api, d / "parametres.json", config.parametres_exclus,
                                             config.touches_f_locales)
        self.wifi = None
        if config.sync_wifi and config.phrase_wifi:
            from .wifi import SyncWifi  # chargé seulement si utilisé
            self.wifi = SyncWifi(self.api, config.phrase_wifi, d / "wifi.json")
            if not linux:
                from . import autres
                self.wifi.lire, self.wifi.ecrire = autres.wifi_locaux, autres.wifi_ajouter
        self.bluetooth = None
        if linux and config.sync_bluetooth and config.phrase_wifi and shutil.which("bluetoothctl"):
            from .bluetooth import SyncBluetooth
            self.bluetooth = SyncBluetooth(self.api, config.phrase_wifi, config.nom_appareil, d / "bluetooth.json")
        self.derniere_verif_maj = 0.0
        self.reveil = threading.Event()
        self.journal = GestionnaireJournal()
        logging.getLogger("syncmaison").addHandler(self.journal)

    def sync_fichiers(self, rafraichir=False):
        from .espaces import dossiers_complets
        dossiers, apis = dossiers_complets(self.config, self.api, rafraichir)
        fichiers.synchroniser_tous(self.api, self.etat_fichiers, dossiers, self.config.nom_appareil,
                                   set(self.config.a_la_demande), apis)

    def sync_reste(self):
        for nom, module in (("apps", self.apps), (T("paramètres"), self.parametres), ("Wi-Fi", self.wifi), ("Bluetooth", self.bluetooth)):
            if module is None:
                continue
            try:
                if module is self.bluetooth:
                    module.synchroniser(notifier=notifier)
                elif module is self.wifi and not hasattr(module, "lire"):
                    module.synchroniser()
                elif module is self.wifi:
                    module.synchroniser(lire=module.lire, ecrire=module.ecrire)
                elif module is self.apps and SYSTEME != "linux":
                    if module.synchroniser():
                        notifier(T("Apps de tes autres appareils"),
                                 T("De nouvelles apps sont proposées. Ouvre SyncMaison pour les installer (ou dire non)."))
                else:
                    module.synchroniser()
            except Exception as e:
                log.error("Erreur %s : %s", nom, e)

    def verifier_maj(self):
        """Toutes les 6 heures : y a-t-il une nouvelle version (sur le NAS ; sur GitHub pour Windows et Mac) ?"""
        if time.time() - self.derniere_verif_maj < 6 * 3600:
            return
        self.derniere_verif_maj = time.time()
        from .majs import nouvelle_version
        try:
            if SYSTEME == "linux":
                v = nouvelle_version(self.api)
            else:
                from .autres import verifier_maj
                v = (verifier_maj() or {}).get("version")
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
        self.sync_fichiers(rafraichir=tout)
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
        try:  # double-clic sur un fichier « .enligne » : SyncMaison le télécharge et l'ouvre
            from .espaces import associer_en_ligne
            from .plateforme import commande_syncmaison
            associer_en_ligne(commande_syncmaison())
        except Exception as e:
            log.debug("Association des fichiers .enligne : %s", e)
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


def commandes_espaces(args, config: Config):
    from pathlib import Path
    from . import espaces
    api = creer_api(config, 60)
    notifier_fin = getattr(args, "notifier", False)

    def dire(titre, texte):
        print(texte)
        if notifier_fin:
            notifier(titre, texte)
    try:
        c = args.commande
        if c in ("ouvrir", "ouvrir-sans-lancer"):
            p = espaces.rapatrier(config, api, Path(args.fichier), ouvrir=c == "ouvrir")
            if c == "ouvrir-sans-lancer":
                dire("SyncMaison", T(f"« {p.name} » est maintenant sur cet appareil."))
        elif c == "liberer":
            api.choisir()
            n = espaces.liberer(config, api, Path(args.fichier))
            dire("SyncMaison", T(f"{n} fichier(s) libéré(s) : ils restent sur le serveur (double-clic pour les rouvrir)."))
        elif c == "editer":
            espaces.editer(config, api, Path(args.fichier))
        elif c == "lien":
            api.choisir()
            mdp = getpass.getpass(T("Mot de passe du lien : ")) if args.mot_de_passe else None
            d = espaces.creer_lien(config, api, Path(args.fichier), args.jours, mdp, args.max)
            try:
                from .plateforme import ecrire_presse_papier
                ecrire_presse_papier(d["url"])
                copie = T(" (copié)")
            except Exception:
                copie = ""
            dire(T("Lien de partage") + copie, d["url"])
        elif c == "liens":
            api.choisir()
            for lien in api.liens():
                fin = time.strftime("%Y-%m-%d", time.localtime(lien["expire"]))
                print(f"{lien['id']}  {lien['dossier']}/{lien['chemin'] or '.'}  {T('jusqu’au')} {fin}  "
                      f"{T('téléchargements')} {lien['nb']}{'/' + str(lien['max']) if lien['max'] else ''}"
                      f"{'  🔒' if lien['mot_de_passe'] else ''}")
        elif c == "lien-retirer":
            api.choisir()
            print(T("Lien désactivé.") if api.retirer_lien(args.id) else T("Lien introuvable."))
        elif c == "a-la-demande":
            ids = set(config.a_la_demande)
            (ids.add if args.etat == "oui" else ids.discard)(args.dossier)
            config.a_la_demande = sorted(ids)
            sauver(config)
            print(T("Réglé. Pour libérer l'espace des fichiers déjà là : syncmaison liberer <dossier>."))
        elif c == "partages":
            api.choisir()
            for p in espaces.partages(api):
                print(f"{p['nom']}  ({', '.join(p['membres'])})  -> {config.dossier_partages / espaces.nom_sur(p['nom'])}")
        elif c == "coffres":
            api.choisir()
            from . import coffre
            for ident, objet in espaces.coffres_du_serveur(api).items():
                k = coffre.lire_cle(ident)
                nom = coffre.nom_coffre(ident, objet, k) if k else T("(verrouillé ici)")
                print(f"{ident}  {nom}  {config.coffres.get(ident, '')}")
        elif c == "coffre-creer":
            api.choisir()
            phrase = getpass.getpass(T("Phrase du coffre (10 caractères ou plus) : "))
            if getpass.getpass(T("Encore une fois : ")) != phrase:
                raise SystemExit(T("Les deux phrases sont différentes."))
            ident, secours = espaces.creer_coffre(config, api, args.nom, phrase)
            print(T("Coffre créé :"), config.coffres[ident])
            print(T("\nCODE DE SECOURS (note-le sur papier, il ne sera plus affiché) :\n\n    ") + secours +
                  T("\n\nSans la phrase NI ce code, personne (pas même toi) ne pourra lire le coffre."))
        elif c == "coffre-ouvrir":
            api.choisir()
            if args.secours:
                nom = espaces.ouvrir_coffre(config, api, args.id, secours=input(T("Code de secours : ")))
            else:
                nom = espaces.ouvrir_coffre(config, api, args.id, phrase=getpass.getpass(T("Phrase du coffre : ")))
            print(T(f"Coffre « {nom} » ouvert : {config.coffres[args.id]}"))
        elif c == "chiffrement":
            api.choisir()
            from . import profil
            e = api.chiffrement()
            print(T("Chiffrement complet : ") + (T("activé") if e["actif"] else T("désactivé")))
            if e["actif"]:
                print(T("Cet appareil a la clé.") if profil.cle_locale() else
                      T("Cet appareil attend son approbation. Code : ") + profil.demander_acces(api, espaces.nom_profil(config, api)))
        elif c == "chiffrement-activer":
            api.choisir()
            print(T("Activation et recopie chiffrée des fichiers du serveur (peut être long)…"))
            secours, rapport, erreur = espaces.activer_chiffrement(config, api)
            if erreur:
                print(T("Erreur : {}").replace("{}", erreur))
            for d, r in rapport.items():
                print(f"  {d} : {r['copies']} " + T("copié(s)") + (f", {r['restants']} " + T("à reprendre") if r["restants"] else ""))
            if secours:
                from .profil import afficher_secours
                print(T("\nCLÉ DE SECOURS (note-la sur papier, elle ne sera plus affichée) :\n\n    ") +
                      afficher_secours(secours) +
                      T("\n\nSi tous tes appareils sont perdus, c'est le SEUL moyen de relire tes fichiers."))
            print(T("\nQuand tout est vérifié : syncmaison chiffrement-effacer-clair"))
        elif c == "chiffrement-desactiver":
            api.choisir()
            for d, r in espaces.desactiver_chiffrement(config, api).items():
                print(f"  {d} : {r['copies']} " + T("copié(s)") + (f", {r['restants']} " + T("à reprendre") if r["restants"] else ""))
        elif c == "chiffrement-effacer-clair":
            api.choisir()
            for d, n in espaces.effacer_ancien_mode(config, api).items():
                print(f"  {d} : {n} " + T("fichier(s) de l'ancien mode effacés"))
        elif c == "chiffrement-secours":
            api.choisir()
            from . import profil
            profil.ouvrir_avec_secours(api, getpass.getpass(T("Clé de secours : ")), espaces._utilisateur(api))
            print(T("Clé retrouvée : cet appareil peut lire tes fichiers."))
        elif c == "chiffrement-nouvelle-secours":
            api.choisir()
            from .profil import afficher_secours
            print(T("\nCLÉ DE SECOURS (note-la sur papier, elle ne sera plus affichée) :\n\n    ") +
                  afficher_secours(espaces.nouvelle_secours(api)) +
                  T("\n\nSi tous tes appareils sont perdus, c'est le SEUL moyen de relire tes fichiers."))
        elif c == "approuver":
            api.choisir()
            from . import profil
            k = profil.cle_locale()
            if k is None:
                raise SystemExit(T("Cet appareil n'a pas la clé : il ne peut pas en approuver d'autres."))
            liste = profil.demandes(api, espaces.nom_profil(config, api))
            if not liste:
                print(T("Aucune demande en attente."))
            for dm in liste:
                print(T(f"« {dm['appareil']} » demande l'accès à tes fichiers. Code affiché sur cet appareil : {dm['code']}"))
                r = input(T("Le code est-il le même ? [o = approuver / n = refuser / Entrée = plus tard] ")).strip().lower()
                if r in ("o", "y", "s"):
                    profil.repondre(api, k, dm, True)
                    print(T("Approuvé."))
                elif r == "n":
                    profil.repondre(api, k, dm, False)
                    print(T("Refusé."))
        elif c == "coffre-verrouiller":
            espaces.verrouiller_coffre(config, args.id)
            print(T("Coffre verrouillé sur cet appareil."))
    except SystemExit:
        raise
    except Exception as e:
        dire("SyncMaison", T(f"Erreur : {e}"))
        raise SystemExit(1)
    if notifier_fin is False and args.commande in ("ouvrir", "liberer", "coffre-creer", "coffre-ouvrir",
                                                   "a-la-demande", "coffre-verrouiller"):
        try:
            (DOSSIER_DONNEES / "maintenant").touch()
        except OSError:
            pass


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
    for nom, aide in (("ouvrir", "télécharger un fichier « à la demande » (.enligne) et l'ouvrir"),
                      ("ouvrir-sans-lancer", "télécharger un fichier « à la demande » et le garder ici"),
                      ("liberer", "libérer l'espace : le fichier (ou le dossier) reste seulement sur le serveur"),
                      ("editer", "modifier un fichier texte à plusieurs, dans le navigateur")):
        x = sous.add_parser(nom, help=aide)
        x.add_argument("fichier")
        x.add_argument("--notifier", action="store_true", help=argparse.SUPPRESS)
    li = sous.add_parser("lien", help="créer un lien de partage pour un fichier ou un dossier")
    li.add_argument("fichier")
    li.add_argument("--jours", type=int, default=7)
    li.add_argument("--mot-de-passe", action="store_true", help="demander un mot de passe pour ouvrir le lien")
    li.add_argument("--max", type=int, default=0, help="nombre de téléchargements permis (0 = sans limite)")
    li.add_argument("--notifier", action="store_true", help=argparse.SUPPRESS)
    sous.add_parser("liens", help="liste tes liens de partage")
    lr = sous.add_parser("lien-retirer", help="désactiver un lien de partage")
    lr.add_argument("id")
    ad = sous.add_parser("a-la-demande", help="fichiers à la demande pour un dossier (ex. videos, partage-famille)")
    ad.add_argument("dossier")
    ad.add_argument("etat", choices=["oui", "non"])
    sous.add_parser("partages", help="dossiers partagés auxquels tu as accès")
    sous.add_parser("coffres", help="liste les coffres chiffrés")
    cc = sous.add_parser("coffre-creer", help="créer un coffre chiffré de bout en bout")
    cc.add_argument("nom")
    co = sous.add_parser("coffre-ouvrir", help="ouvrir un coffre sur cet appareil (phrase ou code de secours)")
    co.add_argument("id")
    co.add_argument("--secours", action="store_true", help="utiliser le code de secours")
    cv = sous.add_parser("coffre-verrouiller", help="oublier la clé du coffre sur cet appareil")
    cv.add_argument("id")
    sous.add_parser("chiffrement", help="état du chiffrement complet de tes fichiers")
    sous.add_parser("chiffrement-activer", help="chiffrer tous tes fichiers sur tes appareils (clé de secours)")
    sous.add_parser("chiffrement-desactiver", help="revenir aux fichiers non chiffrés")
    sous.add_parser("chiffrement-effacer-clair", help="effacer du serveur les copies de l'ancien mode")
    sous.add_parser("chiffrement-secours", help="retrouver la clé avec la clé de secours")
    sous.add_parser("chiffrement-nouvelle-secours", help="créer une nouvelle clé de secours (l'ancienne ne marche plus)")
    sous.add_parser("approuver", help="approuver (ou refuser) un nouvel appareil qui demande l'accès")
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
    if args.commande in ("ouvrir", "ouvrir-sans-lancer", "liberer", "editer", "lien", "liens", "lien-retirer",
                         "a-la-demande", "partages", "coffres", "coffre-creer", "coffre-ouvrir", "coffre-verrouiller",
                         "chiffrement", "chiffrement-activer", "chiffrement-desactiver", "chiffrement-effacer-clair",
                         "chiffrement-secours", "chiffrement-nouvelle-secours", "approuver"):
        return commandes_espaces(args, config)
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
