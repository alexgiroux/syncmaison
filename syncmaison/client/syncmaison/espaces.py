"""Dossiers partagés, coffres chiffrés, fichiers à la demande, liens et édition (client 1.17).

Utilisé par le service (quels dossiers synchroniser), la ligne de commande et les fenêtres.
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import webbrowser
from pathlib import Path

from .config import DOSSIER_DONNEES, Config, sauver
from .langue import T

log = logging.getLogger("syncmaison.espaces")
FICHIER_PARTAGES = DOSSIER_DONNEES / "partages.json"  # dernière liste reçue (si le serveur ne répond pas)


def nom_sur(nom: str) -> str:
    """Nom de dossier sans caractère interdit sous Windows."""
    return re.sub(r'[\\/:*?"<>|\x00]', "-", nom).strip(" .") or "Dossier"


def partages(api, rafraichir=True) -> list[dict]:
    if rafraichir:
        try:
            liste = api.partages()
            FICHIER_PARTAGES.parent.mkdir(parents=True, exist_ok=True)
            FICHIER_PARTAGES.write_text(json.dumps(liste))
            return liste
        except Exception as e:
            log.debug("Dossiers partagés : %s", e)
    try:
        return json.loads(FICHIER_PARTAGES.read_text())
    except (OSError, ValueError):
        return []


def dossiers_complets(config: Config, api, rafraichir=True) -> tuple[dict[str, Path], dict]:
    """Tous les dossiers à synchroniser : les dossiers normaux, les partages et les coffres ouverts ici.
    Rend (dossiers, apis propres aux coffres)."""
    from . import coffre
    dossiers = dict(config.dossiers)
    apis = {}
    if config.sync_partages:
        for p in partages(api, rafraichir):
            dossiers[p["id"]] = config.dossier_partages / nom_sur(p["nom"])
    chiffrement_complet(config, api, dossiers, apis, rafraichir)
    for ident, chemin in config.coffres.items():
        k = coffre.lire_cle(ident)
        if k is None:
            log.info("Coffre %s verrouillé sur cet appareil : pas synchronisé.", chemin.name)
            continue
        dossiers[ident] = chemin
        apis[ident] = coffre.ApiCoffre(api, coffre.CleCoffre(k), DOSSIER_DONNEES / "coffres-tmp")
    # Dossier d'un partage ou d'un coffre : créé la première fois seulement. S'il disparaît plus tard
    # (supprimé, disque débranché), la synchro l'ignore au lieu d'annoncer « tout supprimé ».
    nouveaux = [i for i, c in dossiers.items() if i.startswith(("partage-", "coffre-")) and not c.exists()]
    if nouveaux:
        from . import fichiers
        etat = fichiers.Etat(config.donnees / "fichiers.db")
        for ident in nouveaux:
            if etat.curseur(ident) == 0 and not etat.fichiers(ident):
                dossiers[ident].mkdir(parents=True, exist_ok=True)
    return dossiers, apis


FICHIER_CHIFFREMENT = DOSSIER_DONNEES / "chiffrement.json"


def etat_chiffrement(api, rafraichir=True) -> dict:
    """{"actif": bool, ...} du serveur, gardé pour les moments où il ne répond pas."""
    if rafraichir:
        try:
            e = api.chiffrement()
            FICHIER_CHIFFREMENT.parent.mkdir(parents=True, exist_ok=True)
            ancien = json.loads(FICHIER_CHIFFREMENT.read_text()) if FICHIER_CHIFFREMENT.exists() else {}
            FICHIER_CHIFFREMENT.write_text(json.dumps({**ancien, "actif": e["actif"], "cle": e.get("cle", False)}))
            return {**ancien, **e}
        except Exception as e:
            log.debug("État du chiffrement : %s", e)
    try:
        return json.loads(FICHIER_CHIFFREMENT.read_text())
    except (OSError, ValueError):
        return {"actif": False}


def nom_profil(config: Config, api) -> str:
    """Nom de cet appareil tel que le serveur le connaît (il peut avoir été renommé dans la Console) :
    c'est lui qui sert pour les demandes d'accès. Gardé pour les moments sans réseau."""
    try:
        nom = api.moi().get("appareil") or ""
        if nom:
            _noter_chiffrement(nom_serveur=nom)
            return nom
    except Exception as e:
        log.debug("Nom de l'appareil sur le serveur : %s", e)
    try:
        return json.loads(FICHIER_CHIFFREMENT.read_text()).get("nom_serveur") or config.nom_appareil
    except (OSError, ValueError):
        return config.nom_appareil


def _noter_chiffrement(**valeurs):
    e = json.loads(FICHIER_CHIFFREMENT.read_text()) if FICHIER_CHIFFREMENT.exists() else {}
    e.update(valeurs)
    FICHIER_CHIFFREMENT.parent.mkdir(parents=True, exist_ok=True)
    FICHIER_CHIFFREMENT.write_text(json.dumps(e))


def chiffrement_complet(config: Config, api, dossiers: dict, apis: dict, rafraichir=True):
    """Chiffrement complet : les dossiers de l'utilisateur passent par une Api qui chiffre (« c:<dossier> »).
    Sans la clé (appareil pas encore approuvé), ils sont mis en pause : rien n'est envoyé ni supprimé."""
    from . import coffre, fichiers, profil
    from .plateforme import notifier
    e = etat_chiffrement(api, rafraichir)
    actif = bool(e.get("actif"))
    k = profil.cle_locale() if actif else None
    nom = nom_profil(config, api) if actif and rafraichir else config.nom_appareil
    if actif and k is None and rafraichir:
        try:
            k = profil.recuperer_acces(api, nom)
            if k is None:
                code = profil.demander_acces(api, nom)
                if e.get("code") != code:
                    _noter_chiffrement(code=code)
                    notifier(T("SyncMaison : approbation nécessaire"),
                             T("Confirme ce PC sur un de tes appareils déjà approuvés. Code : ") + code)
        except Exception as err:
            log.warning("Chiffrement : %s", err)
    if actif and k is not None and rafraichir:
        try:  # un nouvel appareil demande l'accès : notification (une fois par demande)
            vues = set(e.get("notifies", []))
            for dm in profil.demandes(api, nom):
                if dm["cle"] + dm["code"] in vues:
                    continue
                notifier(T("SyncMaison : nouvel appareil"),
                         T(f"« {dm['appareil']} » demande l'accès à tes fichiers (code {dm['code']}). "
                           "Ouvre SyncMaison › Chiffrement pour approuver ou refuser."))
                vues.add(dm["cle"] + dm["code"])
                _noter_chiffrement(notifies=sorted(vues)[-50:])
        except Exception as err:
            log.debug("Demandes d'accès : %s", err)
    modes = e.get("modes", {})
    change = False
    etat = None
    for d in [d for d in list(dossiers) if d in fichiers_reguliers(config)]:
        if actif and k is None:
            log.info("Chiffrement complet : %s en pause (cet appareil attend son approbation).", d)
            del dossiers[d]
            continue
        mode = "c" if actif else "p"
        cle_etat = ("c:" + d) if actif else d
        if modes.get(d, "p") != mode:  # on vient de changer de mode : repartir à neuf, par empreintes
            etat = etat or fichiers.Etat(config.donnees / "fichiers.db")
            etat.reinitialiser(cle_etat)
            modes[d] = mode
            change = True
        if actif:
            chemin = dossiers.pop(d)
            dossiers[cle_etat] = chemin
            apis[cle_etat] = coffre.ApiCoffre(api, coffre.CleCoffre(profil.cle_dossier(k, d)),
                                              DOSSIER_DONNEES / "coffres-tmp", serveur=d)
            if rafraichir:
                try:
                    etat = etat or fichiers.Etat(config.donnees / "fichiers.db")
                    retirer_copies_chiffrees(api, apis[cle_etat], etat, d, chemin)
                except Exception as err:
                    log.warning("Copies chiffrées dans %s : %s", d, err)
    if change:
        _noter_chiffrement(modes=modes)


MOTIF_CHIFFRE = re.compile(r"([a-z2-7]{2})/(\1[a-z2-7]{30})")
DOSSIER_RETIRES = DOSSIER_DONNEES / "copies-chiffrees-retirees"


def retirer_copies_chiffrees(api, ac, etat, d: str, racine: Path) -> int:
    """Corrige un bogue des versions 1.18.0 à 1.18.2 : un PC encore en mode normal pouvait télécharger
    les fichiers chiffrés tels quels (dossiers « 2a », « 2b »… pleins de noms illisibles), puis les
    renvoyer une fois approuvé. Ces copies illisibles sont déplacées hors du dossier (jamais effacées)
    et leurs doubles sur le serveur vont dans « Fichiers supprimés ». Les vrais fichiers ne sont pas touchés."""
    import shutil
    if not racine.is_dir():
        return 0
    candidats = {}
    for p in racine.glob("??/*"):
        rel = p.relative_to(racine).as_posix()
        if MOTIF_CHIFFRE.fullmatch(rel) and p.is_file():
            candidats[rel] = p
    try:
        verifies = set(json.loads(FICHIER_CHIFFREMENT.read_text()).get("copies_verifiees", []))
    except (OSError, ValueError):
        verifies = set()
    if not candidats and d in verifies:
        return 0  # déjà vérifié et rien de neuf ici : pas besoin de relire tout le serveur
    doubles = [e for e in ac.changements(d, 0)["entrees"]
               if not e["supprime"] and MOTIF_CHIFFRE.fullmatch(e["chemin"])]
    if not candidats and not doubles:
        _noter_chiffrement(copies_verifiees=sorted(verifies | {d}))
        return 0
    chiffres = {e["chemin"] for e in api.changements(d, 0)["entrees"] if e.get("meta")}
    n, echec = 0, False
    for rel, p in candidats.items():
        if rel not in chiffres:
            continue  # un vrai fichier qui ressemble par hasard : on n'y touche pas
        dest = DOSSIER_RETIRES / d / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            dest = dest.with_name(dest.name + "-" + str(os.getpid()))
        shutil.move(str(p), str(dest))
        n += 1
        try:
            p.parent.rmdir()
        except OSError:
            pass
    for e in doubles:
        if e["chemin"] not in chiffres:
            continue
        try:
            ac.supprimer(d, e["chemin"], e["version"])
        except Exception as err:
            log.warning("Double chiffré %s/%s : %s", d, e["chemin"], err)
            echec = True
            continue
        etat.oublier("c:" + d, e["chemin"])
    if not echec:
        _noter_chiffrement(copies_verifiees=sorted(verifies | {d}))
    if n:
        log.warning("%d copie(s) chiffrée(s) illisible(s) retirée(s) de %s (gardées dans %s).", n, racine, DOSSIER_RETIRES)
    return n


def fichiers_reguliers(config: Config) -> set:
    return set(config.dossiers)


def trouver(config: Config, api, chemin: Path):
    """Pour un fichier local : (SyncDossier, chemin relatif). Accepte aussi une marque « .enligne »."""
    from . import fichiers
    from .plateforme import depuis_local
    chemin = Path(os.path.abspath(chemin))
    if chemin.name.endswith(fichiers.EXT_EN_LIGNE):
        chemin = chemin.with_name(chemin.name[:-len(fichiers.EXT_EN_LIGNE)])
    dossiers, apis = dossiers_complets(config, api, rafraichir=False)
    for ident, racine in sorted(dossiers.items(), key=lambda x: -len(str(x[1]))):
        try:
            rel = chemin.relative_to(Path(os.path.abspath(racine)))
        except ValueError:
            continue
        sd = fichiers.SyncDossier(apis.get(ident, api), fichiers.Etat(config.donnees / "fichiers.db"), ident,
                                  racine, config.nom_appareil, dossiers, ident in config.a_la_demande)
        return sd, depuis_local(rel.as_posix())
    raise SystemExit(T("Ce fichier n'est pas dans un dossier synchronisé par SyncMaison."))


def ouvrir_fichier(chemin: Path):
    if sys.platform == "win32":
        os.startfile(str(chemin))  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(chemin)])
    else:
        subprocess.Popen(["xdg-open", str(chemin)])


# --------------------------------------------------------------------------
# Coffres
# --------------------------------------------------------------------------
def creer_coffre(config: Config, api, nom: str, phrase: str, dossier: Path | None = None) -> tuple[str, str]:
    """Crée le coffre et l'ouvre sur cet appareil. Rend (identifiant, code de secours à noter !)."""
    from . import coffre
    ident, objet, k, secours = coffre.creer_coffre(nom, phrase)
    api.ecrire_objet("coffres", ident, 0, objet)
    coffre.garder_cle(ident, k)
    config.coffres[ident] = dossier or (Path.home() / "Coffres" / nom_sur(nom))
    config.coffres[ident].mkdir(parents=True, exist_ok=True)
    sauver(config)
    return ident, secours


def coffres_du_serveur(api) -> dict[str, bytes]:
    return {cle: o["contenu"] for cle, o in api.objets("coffres").items()}


def ouvrir_coffre(config: Config, api, ident: str, phrase: str | None = None, secours: str | None = None,
                  dossier: Path | None = None) -> str:
    """Ouvre un coffre existant sur cet appareil (phrase ou code de secours). Rend son nom."""
    from . import coffre
    objet = coffres_du_serveur(api).get(ident)
    if objet is None:
        raise SystemExit(T("Coffre inconnu sur le serveur."))
    k = coffre.ouvrir_coffre(ident, objet, phrase, secours)
    nom = coffre.nom_coffre(ident, objet, k)
    coffre.garder_cle(ident, k)
    config.coffres[ident] = dossier or config.coffres.get(ident) or (Path.home() / "Coffres" / nom_sur(nom))
    config.coffres[ident].mkdir(parents=True, exist_ok=True)
    sauver(config)
    return nom


def verrouiller_coffre(config: Config, ident: str):
    """Oublie la clé sur cet appareil. Les fichiers déjà ici restent ; la synchro s'arrête."""
    from . import coffre
    coffre.oublier_cle(ident)


def changer_phrase(api, ident: str, k: bytes, nouvelle: str):
    from . import coffre
    o = api.objets("coffres")[ident]
    api.ecrire_objet("coffres", ident, o["version"], coffre.changer_phrase(ident, o["contenu"], k, nouvelle))


# --------------------------------------------------------------------------
# Liens et édition
# --------------------------------------------------------------------------
def creer_lien(config: Config, api, chemin: Path, jours=7, mot_de_passe=None, maximum=0) -> dict:
    chemin = Path(os.path.abspath(chemin))
    sd, rel = trouver(config, api, chemin)
    entier = chemin.is_dir()
    if hasattr(sd.api, "cle"):
        if entier:
            raise SystemExit(T("Dans un coffre, on partage un fichier à la fois."))
        return sd.api.creer_lien(sd.dossier, rel, jours=jours, mot_de_passe=mot_de_passe, maximum=maximum)
    return api.creer_lien(sd.dossier, "" if rel == "." else rel, entier, jours, mot_de_passe, maximum)


def editer(config: Config, api, chemin: Path):
    """Ouvre le fichier texte dans l'éditeur à plusieurs (navigateur)."""
    from urllib.parse import quote
    sd, rel = trouver(config, api, chemin)
    if sd.dossier.startswith("coffre-"):
        raise SystemExit(T("Un fichier de coffre est chiffré : il s'ouvre seulement sur tes appareils."))
    if sd.dossier.startswith("c:") or type(sd.api).__name__ == "ApiCoffre":
        raise SystemExit(T("Chiffrement complet : ce fichier est chiffré, le navigateur ne peut pas l'ouvrir. "
                           "Modifie-le ici, il se synchronise tout seul."))
    api.choisir()
    url = api.session_web()
    jeton = url.split("#w=", 1)[1]
    url = url.split("/app#", 1)[0] + "/app/editeur.html#w=" + jeton + "&d=" + quote(sd.dossier) + "&c=" + quote(rel)
    webbrowser.open(url)
    return url


def rapatrier(config: Config, api, marque: Path, ouvrir=True) -> Path:
    api.choisir()
    sd, rel = trouver(config, api, marque)
    p = sd.rapatrier(rel)
    if ouvrir:
        ouvrir_fichier(p)
    return p


def liberer(config: Config, api, chemin: Path) -> int:
    """Libère un fichier (ou tous les fichiers d'un dossier) : il reste sur le serveur."""
    sd, rel = trouver(config, api, chemin)
    from .fichiers import ignore
    n = 0
    p = Path(os.path.abspath(chemin))
    cibles = [p] if p.is_file() else [f for f in p.rglob("*") if f.is_file() and not ignore(f.name)]
    for f in cibles:
        _sd, r = trouver(config, api, f)
        if sd.liberer(r):
            n += 1
    return n


# --------------------------------------------------------------------------
# Ouvrir les fichiers « .enligne » d'un double-clic (Linux, Windows)
# --------------------------------------------------------------------------
def associer_en_ligne(commande: list[str]):
    """Linux : type MIME + lanceur ; Windows : extension .enligne dans le registre de l'utilisateur."""
    if sys.platform == "win32":
        import winreg
        cmd = " ".join(f'"{c}"' for c in commande) + ' ouvrir "%1"'
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\.enligne") as k:
            winreg.SetValue(k, "", winreg.REG_SZ, "SyncMaison.EnLigne")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\SyncMaison.EnLigne") as k:
            winreg.SetValue(k, "", winreg.REG_SZ, "Fichier SyncMaison (sur le serveur)")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\SyncMaison.EnLigne\shell\open\command") as k:
            winreg.SetValue(k, "", winreg.REG_SZ, cmd)
        return
    if sys.platform == "darwin":
        return
    partage = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    (partage / "mime" / "packages").mkdir(parents=True, exist_ok=True)
    (partage / "mime" / "packages" / "syncmaison-enligne.xml").write_text(
        '<?xml version="1.0"?>\n<mime-info xmlns="http://www.freedesktop.org/standards/shared-mime-info">\n'
        '  <mime-type type="application/x-syncmaison-enligne">\n'
        '    <comment>Fichier SyncMaison (sur le serveur)</comment>\n'
        '    <icon name="folder-remote"/>\n    <glob pattern="*.enligne"/>\n  </mime-type>\n</mime-info>\n')
    (partage / "applications").mkdir(parents=True, exist_ok=True)
    (partage / "applications" / "syncmaison-enligne.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=SyncMaison (télécharger et ouvrir)\n"
        "Exec=" + " ".join(commande) + " ouvrir %f\nMimeType=application/x-syncmaison-enligne;\n"
        "NoDisplay=true\nIcon=folder-remote\n")
    for cmd in (["update-mime-database", str(partage / "mime")],
                ["update-desktop-database", str(partage / "applications")],
                ["xdg-mime", "default", "syncmaison-enligne.desktop", "application/x-syncmaison-enligne"]):
        try:
            subprocess.run(cmd, capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            pass
    # Clic droit dans Fichiers (Nautilus) : Scripts › …
    scripts = partage / "nautilus" / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    for nom, action in (("SyncMaison - Libérer de l'espace", "liberer"), ("SyncMaison - Lien de partage", "lien"),
                        ("SyncMaison - Modifier à plusieurs", "editer"),
                        ("SyncMaison - Garder sur cet appareil", "ouvrir-sans-lancer")):
        f = scripts / nom
        f.write_text("#!/bin/sh\n# Créé par SyncMaison\nIFS='\n'\nfor f in $NAUTILUS_SCRIPT_SELECTED_FILE_PATHS; do\n"
                     f"  {' '.join(commande)} {action} --notifier \"$f\"\ndone\n")
        f.chmod(0o755)


# --------------------------------------------------------------------------
# Chiffrement complet (activer, désactiver, approuver un appareil, effacer l'ancien mode)
# --------------------------------------------------------------------------
def _utilisateur(api) -> str:
    return api.moi().get("utilisateur") or ""


def resume_chiffrement(config: Config, api) -> dict:
    """Pour les fenêtres : {actif, cle_serveur, a_cle, code (si cet appareil attend), demandes}."""
    from . import profil
    api.choisir()
    e = api.chiffrement()
    a_cle = profil.cle_locale() is not None
    nom = nom_profil(config, api)
    r = {"actif": e["actif"], "cle_serveur": e.get("cle", False), "ancien": e.get("ancien", False),
         "a_cle": a_cle, "code": None, "demandes": [], "refuse": False}
    if e["actif"] and not a_cle:
        try:
            if profil.recuperer_acces(api, nom) is not None:
                r["a_cle"] = True
            else:
                r["code"] = profil.demander_acces(api, nom)
        except profil.ProfilErreur:
            r["refuse"] = True
    if r["a_cle"]:
        r["demandes"] = profil.demandes(api, nom)
    return r


def repondre_demande(config: Config, api, demande: dict, accepter: bool):  # noqa: ARG001
    from . import profil
    k = profil.cle_locale()
    if k is None:
        raise SystemExit(T("Cet appareil n'a pas la clé : il ne peut pas en approuver d'autres."))
    profil.repondre(api, k, demande, accepter)


def secours_chiffrement(api, texte: str):
    from . import profil
    profil.ouvrir_avec_secours(api, texte, _utilisateur(api))


def activer_chiffrement(config: Config, api) -> tuple[str | None, dict, str | None]:
    """Rend (clé de secours à noter — None si elle existait déjà —, {dossier: recopie}, erreur ou None).
    La clé de secours est rendue même si la suite échoue : elle doit toujours être montrée."""
    from . import profil
    secours = profil.preparer_cle(api, _utilisateur(api))
    rapport = {}
    try:
        api.regler_chiffrement(True)
        k = profil.cle_locale()
        for d in config.dossiers:
            try:
                rapport[d] = profil.migrer(api, k, d, True, DOSSIER_DONNEES / "coffres-tmp")
            except Exception as e:  # ce dossier sera repris (bouton Activer de nouveau, ou par la synchro)
                rapport[d] = {"copies": 0, "restants": 1, "erreur": str(e)}
    except Exception as e:
        if secours is None:
            raise
        return secours, rapport, str(e)
    return secours, rapport, None


def nouvelle_secours(api) -> str:
    from . import profil
    return profil.nouvelle_secours(api, _utilisateur(api))


def desactiver_chiffrement(config: Config, api) -> dict:
    from . import profil
    k = profil.cle_locale()
    if k is None:
        raise SystemExit(T("Cet appareil n'a pas la clé : approuve-le d'abord (ou utilise la clé de secours)."))
    api.regler_chiffrement(False)
    return {d: profil.migrer(api, k, d, False, DOSSIER_DONNEES / "coffres-tmp") for d in config.dossiers}


def effacer_ancien_mode(config: Config, api) -> dict:
    """Après vérification : efface du serveur les copies de l'ancien mode (en clair après l'activation)."""
    from . import profil
    actif = api.chiffrement()["actif"]
    k = profil.cle_locale()
    if k is None:
        raise SystemExit(T("Cet appareil n'a pas la clé : approuve-le d'abord (ou utilise la clé de secours)."))
    sortie = {}
    for d in config.dossiers:
        r = profil.migrer(api, k, d, actif, DOSSIER_DONNEES / "coffres-tmp")  # rattrape ce qui manque
        if r["restants"]:
            raise SystemExit(T(f"{d} : {r['restants']} fichier(s) pas encore recopiés. Rien n'a été effacé."))
        sortie[d] = api.purger(d)
    return sortie


# -- remettre comme avant (1.20) ------------------------------------------------------------------
def moments_restaurer() -> list[tuple[str, int]]:
    """Choix simples : (texte, secondes en arrière)."""
    return [(T("Il y a 1 heure"), 3600), (T("Il y a 3 heures"), 3 * 3600), (T("Hier à la même heure"), 86400),
            (T("Il y a 2 jours"), 2 * 86400), (T("Il y a 1 semaine"), 7 * 86400), (T("Il y a 1 mois"), 30 * 86400)]


def texte_essai(essai: dict, retirer: bool) -> str:
    lignes = [T(f"{essai.get('a_remettre', 0)} fichier(s) seront remis comme avant.")]
    if essai.get("nouveaux"):
        lignes.append(T(f"{essai['nouveaux']} fichier(s) créés depuis seront mis dans « Fichiers supprimés ».")
                      if retirer else T(f"{essai['nouveaux']} fichier(s) créés depuis seront gardés."))
    if essai.get("introuvables"):
        lignes.append(T(f"{essai['introuvables']} fichier(s) sont trop vieux pour être remis."))
    lignes.append(T("Rien n'est effacé : la version d'aujourd'hui reste gardée sur le NAS."))
    return "\n".join(lignes)
