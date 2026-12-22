"""Petit client HTTP pour parler au serveur du Pi."""
from __future__ import annotations
from .langue import T

import base64
import hashlib
import json
import time
import logging
import ssl
from pathlib import Path
import re
from urllib.parse import parse_qs, quote, urlsplit

import requests
from requests.adapters import HTTPAdapter

log = logging.getLogger("syncmaison.api")


DELTA_MIN = 4 * 1024 * 1024  # en dessous, on envoie le fichier en entier
TAILLE_BLOC_DELTA = 1024 * 1024


def empreintes_blocs(chemin: Path) -> list[str]:
    sortie = []
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(TAILLE_BLOC_DELTA), b""):
            sortie.append(hashlib.sha256(bloc).hexdigest()[:32])
    return sortie


class CorpsDelta:
    """Corps d'un envoi par morceaux : longueur du plan, plan JSON, puis les blocs neufs (lus au fur et à mesure)."""

    def __init__(self, fichier: Path, plan: list, neufs: list):
        p = json.dumps({"taille": fichier.stat().st_size, "plan": plan}).encode()
        self.entete = len(p).to_bytes(4, "big") + p
        self.fichier, self.neufs = fichier, neufs

    def __len__(self):
        return len(self.entete) + sum(n for _d, n in self.neufs)

    def __iter__(self):
        yield self.entete
        with open(self.fichier, "rb") as f:
            for debut, n in self.neufs:
                f.seek(debut)
                yield f.read(n)


class Conflit(Exception):
    def __init__(self, donnees: dict):
        super().__init__("conflit")
        self.donnees = donnees


class AdaptateurNomFixe(HTTPAdapter):
    """Se connecte à l'IP locale du Pi tout en vérifiant le certificat de l'adresse DuckDNS."""

    def __init__(self, nom: str, **kw):
        self.nom = nom
        super().__init__(**kw)

    def init_poolmanager(self, *args, **kwargs):
        kwargs["server_hostname"] = self.nom
        kwargs["assert_hostname"] = self.nom
        super().init_poolmanager(*args, **kwargs)


class AdaptateurCertificatMaison(HTTPAdapter):
    """Serveur avec certificat maison (tls = "auto") : on n'accepte QUE son certificat racine,
    reçu au jumelage. L'adresse (IP qui change, nom.local) n'a pas besoin de correspondre."""

    def __init__(self, cafile: str, **kw):
        self.cafile = cafile
        super().__init__(**kw)

    def init_poolmanager(self, *args, **kwargs):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_REQUIRED
        ctx.load_verify_locations(cafile=self.cafile)
        kwargs["ssl_context"] = ctx
        kwargs["assert_hostname"] = False
        super().init_poolmanager(*args, **kwargs)


def empreinte_pem(pem: str) -> str:
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()


def recuperer_ca(base: str, attendue: str = "") -> str:
    """Certificat racine maison du serveur (vide s'il a un vrai certificat, ex. Let's Encrypt).
    Si le lien de jumelage donnait une empreinte, elle doit correspondre : sinon quelqu'un
    se fait passer pour le serveur."""
    if not base.startswith("https://"):
        return ""
    try:  # première rencontre : rien à vérifier encore, on compare ensuite l'empreinte
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            r = requests.get(base + "/api/certificat", timeout=15, verify=False)
        pem = r.json().get("ca", "") if r.ok else ""
    except (requests.RequestException, ValueError):
        pem = ""
    if not pem:
        if attendue:
            raise RuntimeError(T("Le serveur ne présente pas le certificat attendu. Jumelage annulé."))
        return ""
    if attendue and empreinte_pem(pem) != attendue.lower():
        raise RuntimeError(T("L'empreinte du certificat ne correspond pas : quelqu'un se fait peut-être "
                             "passer pour ton serveur. Jumelage annulé."))
    return pem


def analyser_lien(texte: str) -> dict:
    """Comme analyser_jumelage, avec en plus l'empreinte du certificat (« e= »)."""
    texte = texte.strip()
    if texte.startswith(("https://", "http://")):
        u = urlsplit(texte)
        p = parse_qs(u.fragment)
        return {"code": p.get("c", [""])[0].strip(), "serveur": f"{u.scheme}://{u.netloc}",
                "locale": p.get("l", [""])[0].strip(), "empreinte": p.get("e", [""])[0].strip().lower()}
    return {"code": texte, "serveur": "", "locale": "", "empreinte": ""}


PORT_DECOUVERTE = 8772


def decouvrir(delai: float = 2.0, port: int = PORT_DECOUVERTE) -> list[dict]:
    """Cherche les serveurs SyncMaison sur le réseau de la maison (diffusion UDP).
    Retourne [{"serveur": "https://192.168.1.10:8770", "locale": ip, "empreinte": ..., "nom": ...}]."""
    import socket
    trouves: dict[str, dict] = {}
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(0.3)
    except OSError:
        return []
    try:
        fin = time.time() + delai
        envoi = 0.0
        while time.time() < fin:
            if time.time() - envoi > 0.7:  # quelques essais : un paquet UDP peut se perdre
                envoi = time.time()
                for cible in ("255.255.255.255", "127.0.0.1"):
                    try:
                        sock.sendto(b"SYNCMAISON-OU?", (cible, port))
                    except OSError:
                        pass
            try:
                donnees, (ip, _p) = sock.recvfrom(4096)
                r = json.loads(donnees)
            except (OSError, ValueError):
                continue
            if isinstance(r, dict) and r.get("syncmaison") == 1 and str(r.get("serveur", "")).startswith(
                    ("https://", "http://")):
                if ip == "127.0.0.1" and len(trouves):
                    continue
                trouves.setdefault(r["serveur"], {
                    "serveur": r["serveur"], "locale": str(r.get("locale") or ip),
                    "empreinte": str(r.get("empreinte", "")).lower(), "nom": str(r.get("nom", ""))})
    finally:
        sock.close()
    return list(trouves.values())


def analyser_jumelage(texte: str) -> tuple[str, str, str]:
    """Code de jumelage tapé, ou lien de la Console Pi (https://…:8770/relier#c=ABCD-EFGH&l=192.168.1.10).
    Retourne (code ou jeton, adresse publique ou "", adresse locale ou "")."""
    texte = texte.strip()
    if texte.startswith(("https://", "http://")):
        u = urlsplit(texte)
        p = parse_qs(u.fragment)
        return (p.get("c", [""])[0].strip(), f"{u.scheme}://{u.netloc}", p.get("l", [""])[0].strip())
    return texte, "", ""


def est_code(texte: str) -> bool:
    """Un code de jumelage (8 caractères, tiret permis), pas une clé complète."""
    return bool(re.fullmatch(r"[A-Za-z0-9]{4}-?[A-Za-z0-9]{4}", texte.strip()))


class Api:
    """Parle au serveur. À la maison, passe directement par l'IP locale du Pi
    (plus rapide) ; ailleurs, par l'adresse publique (DuckDNS)."""

    def __init__(self, serveur: str, jeton: str, delai: float = 60, adresse_locale: str = "",
                 ca: str = "", empreinte_attendue: str = ""):
        self.publique = serveur.rstrip("/")
        self.ca = ca  # fichier du certificat racine maison (vide = certificats publics habituels)
        self.ca_pem = ""  # reçu au jumelage, à enregistrer par l'appelant
        self.empreinte_attendue = empreinte_attendue
        self.serveur = self.publique
        self.mode = "distance"
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"Bearer {jeton}"
        self.session.headers["X-Chiffrement"] = "1"  # cette app sait chiffrer (chiffrement complet)
        self.delai = delai
        self.locale = ""
        if adresse_locale:
            u = urlsplit(self.publique)
            # « 192.168.1.10 » prend le même port que l'adresse publique ; « 192.168.1.10:8770 » est gardé tel quel.
            port = f":{u.port}" if u.port and ":" not in adresse_locale else ""
            self.locale = f"{u.scheme}://{adresse_locale}{port}"
            if u.scheme == "https" and not ca:
                self.session.mount(self.locale + "/", AdaptateurNomFixe(u.hostname))
        if ca:
            self._monter_ca(ca)

    def _monter_ca(self, ca: str):
        self.ca = ca
        self.session.verify = ca  # seulement ce certificat racine, pas ceux du système
        for base in {self.publique, self.locale} - {""}:
            self.session.mount(base + "/", AdaptateurCertificatMaison(ca))

    def choisir(self) -> str:
        """Choisit la meilleure route vers le serveur. Retourne « maison » ou « distance »."""
        erreur_locale = None
        if self.locale:
            self.serveur = self.locale
            try:
                self.moi(delai=5)
                self.mode = "maison"
                return self.mode
            except Exception as e:
                erreur_locale = e
        self.serveur = self.publique
        try:
            self.moi(delai=15)
        except Exception as e:
            if erreur_locale is not None:
                raise RuntimeError(T(f"maison ({self.locale}) : {erreur_locale} | "
                                   f"DuckDNS ({self.publique}) : {e}")) from e
            raise
        self.mode = "distance" if self.locale else "direct"
        return self.mode

    def _url(self, chemin: str) -> str:
        return self.serveur + "/api/" + "/".join(quote(p, safe="") for p in chemin.split("/"))

    def _verifier(self, r: requests.Response):
        if r.status_code == 409:
            raise Conflit(r.json())
        if r.status_code >= 400:
            try:
                message = r.json().get("erreur", r.text)
            except ValueError:
                message = r.text
            raise RuntimeError(f"Serveur : {r.status_code} {message}")
        return r

    def appairer(self, code: str) -> dict:
        """Échange un code de jumelage contre la clé de ce PC (une seule fois, 15 minutes).
        Retourne {"jeton", "appareil", "utilisateur"}. La clé ne passe jamais par l'écran."""
        derniere = None
        for base in ([self.locale] if self.locale else []) + [self.publique]:
            try:
                if not self.ca:
                    pem = recuperer_ca(base, self.empreinte_attendue)
                    if pem:
                        import tempfile
                        f = tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False)
                        f.write(pem)
                        f.close()
                        self.ca_pem = pem
                        self._monter_ca(f.name)
                r = self.session.post(base + "/api/appairage", json={"code": code}, timeout=15,
                                      headers={"Authorization": None})
            except requests.RequestException as e:
                derniere = e
                continue
            self.serveur = base
            d = self._verifier(r).json()
            self.session.headers["Authorization"] = f"Bearer {d['jeton']}"
            return d
        raise derniere

    # -- général -----------------------------------------------------------
    def moi(self, delai: float | None = None) -> dict:
        return self._verifier(self.session.get(self._url("moi"), timeout=delai or self.delai)).json()

    # -- fichiers ----------------------------------------------------------
    def changements(self, dossier: str, depuis: int) -> dict:
        r = self.session.get(self._url(f"dossiers/{dossier}/changements"), params={"depuis": depuis}, timeout=self.delai)
        return self._verifier(r).json()

    def entree(self, dossier: str, chemin: str) -> dict | None:
        r = self.session.get(self._url(f"dossiers/{dossier}/entree"), params={"chemin": chemin}, timeout=self.delai)
        return self._verifier(r).json()["entree"]

    def envoyer(self, dossier: str, chemin: str, fichier: Path, base: int, hash_: str, mtime: float | None,
                meta: str | None = None, delta: bool = True) -> dict:
        """Envoie un fichier. S'il est gros et que le serveur en a déjà une version,
        seuls les blocs de 1 Mio qui ont changé voyagent (synchro par morceaux)."""
        taille = fichier.stat().st_size
        if delta and base and taille >= DELTA_MIN and meta is None:
            try:
                rep = self._envoyer_delta(dossier, chemin, fichier, base, hash_, mtime)
                if rep is not None:
                    return rep
            except Conflit:
                raise
            except (RuntimeError, OSError, ValueError, requests.RequestException) as e:
                log.info("Envoi par morceaux impossible pour %s (%s) : envoi complet.", chemin, e)
        params = {"chemin": chemin, "base": base, "hash": hash_}
        if mtime is not None:
            params["mtime"] = repr(mtime)
        with open(fichier, "rb") as f:
            # Fichier vide : on envoie b"" pour avoir un Content-Length (pas d'envoi « chunked »).
            corps = f if taille > 0 else b""
            r = self.session.put(self._url(f"dossiers/{dossier}/fichier"), params=params, data=corps,
                                 timeout=self.delai * 10, headers={"X-Meta": meta} if meta else None)
        return self._verifier(r).json()

    def blocs(self, dossier: str, chemin: str) -> dict | None:
        r = self.session.get(self._url(f"dossiers/{dossier}/blocs"), params={"chemin": chemin}, timeout=self.delai * 4)
        if r.status_code == 404:
            return None
        return self._verifier(r).json()

    def _envoyer_delta(self, dossier, chemin, fichier: Path, base, hash_, mtime) -> dict | None:
        b = self.blocs(dossier, chemin)
        if not b or b["version"] != base or b.get("bloc") != TAILLE_BLOC_DELTA:
            return None  # le serveur a autre chose : l'envoi normal gérera le conflit
        connus = {}
        for i, e in enumerate(b["blocs"]):
            connus.setdefault(e, i)
        plan, neufs = [], []
        for i, e in enumerate(empreintes_blocs(fichier)):
            if e in connus:
                plan.append(["a", connus[e]])
            else:
                debut = i * TAILLE_BLOC_DELTA
                longueur = min(TAILLE_BLOC_DELTA, fichier.stat().st_size - debut)
                plan.append(["n", longueur])
                neufs.append((debut, longueur))
        if len(neufs) * 4 > len(plan) * 3:
            return None  # presque tout a changé : autant tout envoyer
        corps = CorpsDelta(fichier, plan, neufs)
        params = {"chemin": chemin, "base": base, "hash": hash_}
        if mtime is not None:
            params["mtime"] = repr(mtime)
        r = self.session.put(self._url(f"dossiers/{dossier}/delta"), params=params, data=corps,
                             timeout=self.delai * 10, headers={"Content-Length": str(len(corps))})
        if r.status_code == 400:
            return None
        rep = self._verifier(r).json()
        log.info("↑ %s : %d bloc(s) sur %d envoyés", chemin, len(neufs), len(plan))
        return rep

    def telecharger(self, dossier: str, chemin: str, destination: Path, ancien: Path | None = None) -> str:
        """Télécharge dans « destination ». Retourne l'empreinte annoncée par le serveur.
        Avec « ancien » (la copie locale actuelle), seuls les blocs qui ont changé sont téléchargés."""
        if ancien is not None:
            try:
                if ancien.is_file() and ancien.stat().st_size >= DELTA_MIN:
                    h = self._telecharger_delta(dossier, chemin, destination, ancien)
                    if h:
                        return h
            except (RuntimeError, OSError, ValueError, requests.RequestException) as e:
                log.info("Téléchargement par morceaux impossible pour %s (%s).", chemin, e)
        with self.session.get(self._url(f"dossiers/{dossier}/fichier"), params={"chemin": chemin},
                              stream=True, timeout=self.delai * 10) as r:
            self._verifier(r)
            with open(destination, "wb") as f:
                for bloc in r.iter_content(1024 * 1024):
                    f.write(bloc)
            return r.headers.get("X-Hash", "")

    def _telecharger_delta(self, dossier, chemin, destination: Path, ancien: Path) -> str | None:
        b = self.blocs(dossier, chemin)
        if not b or b.get("bloc") != TAILLE_BLOC_DELTA or not b["blocs"]:
            return None
        locaux = {}
        for i, e in enumerate(empreintes_blocs(ancien)):
            locaux.setdefault(e, i)
        manquants = [j for j, e in enumerate(b["blocs"]) if e not in locaux]
        if len(manquants) * 4 > len(b["blocs"]) * 3:
            return None
        url = self._url(f"dossiers/{dossier}/fichier")
        with open(ancien, "rb") as src, open(destination, "wb") as f:
            j = 0
            while j < len(b["blocs"]):
                e = b["blocs"][j]
                if e in locaux:
                    src.seek(locaux[e] * TAILLE_BLOC_DELTA)
                    f.write(src.read(TAILLE_BLOC_DELTA))
                    j += 1
                    continue
                fin = j  # blocs manquants à la suite : une seule requête
                while fin + 1 < len(b["blocs"]) and b["blocs"][fin + 1] not in locaux:
                    fin += 1
                debut_o, fin_o = j * TAILLE_BLOC_DELTA, min((fin + 1) * TAILLE_BLOC_DELTA, b["taille"]) - 1
                with self.session.get(url, params={"chemin": chemin}, stream=True, timeout=self.delai * 10,
                                      headers={"Range": f"bytes={debut_o}-{fin_o}"}) as r:
                    self._verifier(r)
                    if r.status_code != 206 or r.headers.get("X-Version") != str(b["version"]):
                        return None  # a changé entre-temps
                    for morceau in r.iter_content(1024 * 1024):
                        f.write(morceau)
                j = fin + 1
            f.truncate(b["taille"])
        log.info("↓ %s : %d bloc(s) sur %d téléchargés", chemin, len(manquants), len(b["blocs"]))
        return b["hash"]

    # -- dossiers partagés, liens, édition --------------------------------------
    def partages(self) -> list[dict]:
        r = self.session.get(self._url("partages"), timeout=self.delai)
        if r.status_code == 404:
            return []  # serveur d'avant la 1.18
        return self._verifier(r).json()["partages"]

    def creer_lien(self, dossier: str, chemin: str, dossier_entier=False, jours=7, mot_de_passe=None,
                   maximum=0) -> dict:
        r = self.session.post(self._url("liens"), json={
            "dossier": dossier, "chemin": chemin, "dossier_entier": dossier_entier, "jours": jours,
            "mot_de_passe": mot_de_passe or None, "max": maximum}, timeout=self.delai * 3)
        d = self._verifier(r).json()
        d["url"] = self.publique + d["url"]
        return d

    def liens(self) -> list[dict]:
        return self._verifier(self.session.get(self._url("liens"), timeout=self.delai)).json()["liens"]

    def retirer_lien(self, ident: str) -> bool:
        return self._verifier(self.session.delete(self._url(f"liens/{ident}"), timeout=self.delai)).json()["retire"]

    def chiffrement(self) -> dict:
        """{"actif": bool, "cle": bool} : chiffrement complet de cet utilisateur."""
        r = self.session.get(self._url("chiffrement"), timeout=self.delai)
        if r.status_code == 404:
            return {"actif": False, "cle": False, "ancien": True}  # serveur d'avant la 1.19
        return self._verifier(r).json()

    def regler_chiffrement(self, actif: bool) -> dict:
        return self._verifier(self.session.put(self._url("chiffrement"), json={"actif": actif},
                                               timeout=self.delai)).json()

    def purger(self, dossier: str) -> int:
        """Efface pour de bon les fichiers de l'ancien mode (après une recopie complète)."""
        return self._verifier(self.session.post(self._url("chiffrement/purger"), json={"dossier": dossier},
                                                timeout=self.delai * 10)).json()["effaces"]

    # -- remettre un dossier comme il était à une date (serveur 1.20) -------------------------
    def restauration_essai(self, dossier: str, quand: float) -> dict:
        """{"a_remettre", "nouveaux", "introuvables"} : ce qui changerait (rien n'est fait)."""
        r = self.session.get(self._url("restaurer"), params={"dossier": dossier, "quand": f"{quand:.3f}"},
                             timeout=self.delai * 5)
        if r.status_code == 404:
            raise RuntimeError("Le serveur est trop vieux : mets à jour le Pi (1.20 ou plus).")
        return self._verifier(r).json()

    def restaurer(self, dossier: str, quand: float, retirer_nouveaux: bool = False, progres=None) -> dict:
        """Lance la remise en état sur le serveur et attend la fin. Retourne le bilan."""
        self._verifier(self.session.post(self._url("restaurer"), json={
            "dossier": dossier, "quand": quand, "retirer_nouveaux": retirer_nouveaux}, timeout=self.delai))
        while True:
            e = self._verifier(self.session.get(self._url("restaurer/etat"), timeout=self.delai)).json()
            if e.get("etat") == "erreur":
                raise RuntimeError(e.get("erreur", "erreur"))
            if e.get("etat") != "en_cours":
                return e.get("bilan", {})
            if progres:
                progres(e.get("fait", 0), e.get("total", 0))
            time.sleep(1)

    def session_web(self) -> str:
        """Adresse de l'app web (12 h) pour ouvrir l'éditeur dans le navigateur de cet ordinateur."""
        d = self._verifier(self.session.post(self._url("session-web"), data=b"", timeout=self.delai)).json()
        return self.serveur + d["url"]

    def supprimer(self, dossier: str, chemin: str, base: int) -> dict:
        r = self.session.delete(self._url(f"dossiers/{dossier}/fichier"),
                                params={"chemin": chemin, "base": base}, timeout=self.delai)
        return self._verifier(r).json()

    # -- objets (paramètres, Wi-Fi, inventaires) ---------------------------
    def objets(self, espace: str) -> dict[str, dict]:
        r = self._verifier(self.session.get(self._url(f"objets/{espace}"), timeout=self.delai)).json()
        resultat = {}
        for o in r["objets"]:
            o["contenu"] = base64.b64decode(o["contenu"])
            resultat[o["cle"]] = o
        return resultat

    def ecrire_objet(self, espace: str, cle: str, base: int, contenu: bytes) -> int:
        r = self.session.put(self._url(f"objets/{espace}/{cle}"), params={"base": base},
                             data=contenu, timeout=self.delai)
        return self._verifier(r).json()["version"]

    def attendre_objet(self, espace: str, cle: str, apres: int, attendre: float = 25) -> dict:
        """Attend (côté serveur) que l'objet change ; rend {cle, version, appareil, contenu}."""
        r = self.session.get(self._url(f"objets/{espace}/{cle}"), params={"apres": apres, "attendre": attendre},
                             timeout=attendre + 30)
        o = self._verifier(r).json()
        o["contenu"] = base64.b64decode(o.get("contenu") or "")
        return o

    # -- mises à jour (zips déposés sur le NAS) -----------------------------
    def mises_a_jour(self) -> dict:
        return self._verifier(self.session.get(self._url("mises-a-jour"), timeout=self.delai)).json()

    def telecharger_maj(self, quoi: str, destination: Path):
        with self.session.get(self._url(f"mises-a-jour/{quoi}"), stream=True, timeout=self.delai * 10) as r:
            self._verifier(r)
            with open(destination, "wb") as f:
                for bloc in r.iter_content(1024 * 1024):
                    f.write(bloc)

    # -- apps --------------------------------------------------------------
    def annoncer_apps(self, apps: list[dict]) -> list[int]:
        r = self.session.post(self._url("apps/evenements"), data=json.dumps(apps), timeout=self.delai)
        return self._verifier(r).json()["ids"]

    def evenements_apps(self, depuis: int) -> list[dict]:
        r = self.session.get(self._url("apps/evenements"), params={"depuis": depuis}, timeout=self.delai)
        return self._verifier(r).json()["evenements"]
