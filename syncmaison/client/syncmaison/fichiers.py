"""Synchronisation des dossiers (Bureau, Documents, etc.) avec le serveur.

Principe :
- Le serveur numérote chaque changement (« version »).
- Le PC se souvient, pour chaque fichier, de la version qu'il a vue en dernier
  et de son empreinte (hash). Il sait ainsi ce qui a changé chez lui et
  ce qui a changé ailleurs.
- Si le même fichier a changé des deux côtés, on garde les deux : la copie
  locale est renommée « nom (conflit NOM-DU-PC AAAA-MM-JJ).ext ».
- Rien n'est perdu : le serveur garde les anciennes versions sur le NAS.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import logging
import os
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from .api import Api, Conflit

log = logging.getLogger("syncmaison.fichiers")

# Fichiers qu'on ne synchronise jamais (temporaires, téléchargements en cours...).
IGNORES = [
    ".syncmaison-*", "*.part", "*.crdownload", "*.partial", "*.tmp", "*.swp", "*~",
    ".~lock.*#", "~$*", ".goutputstream-*", ".Trash-*", ".DS_Store", "Thumbs.db",
    "desktop.ini", "*.!qB", "*.opdownload", "*.enligne",
]
EXT_EN_LIGNE = ".enligne"  # fichier « à la demande » : seulement sur le serveur, ouvert d'un double-clic
DELAI_STABLE = 5  # secondes : on attend qu'un fichier ne bouge plus avant de l'envoyer


def ignore(nom: str) -> bool:
    return any(fnmatch.fnmatch(nom, motif) for motif in IGNORES)


def empreinte(chemin: Path) -> str:
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1024 * 1024), b""):
            h.update(bloc)
    return h.hexdigest()


@dataclass
class Local:
    """Ce qu'on voit sur le disque pour un fichier."""
    hash: str
    taille: int
    mtime_ns: int


class Etat:
    """Mémoire locale : ce que le PC sait du serveur."""

    def __init__(self, chemin: Path):
        chemin.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(chemin)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS fichiers (
                dossier TEXT, chemin TEXT, hash TEXT, taille INTEGER, mtime_ns INTEGER, version INTEGER,
                PRIMARY KEY (dossier, chemin));
            CREATE TABLE IF NOT EXISTS curseurs (dossier TEXT PRIMARY KEY, seq INTEGER);
        """)
        colonnes = {r[1] for r in self.db.execute("PRAGMA table_info(fichiers)")}
        if "enligne" not in colonnes:  # 1.17 : fichiers à la demande
            self.db.execute("ALTER TABLE fichiers ADD COLUMN enligne INTEGER NOT NULL DEFAULT 0")
            self.db.commit()

    def fichiers(self, dossier: str) -> dict[str, tuple]:
        return {r[0]: r[1:] for r in self.db.execute(
            "SELECT chemin, hash, taille, mtime_ns, version FROM fichiers WHERE dossier=?", (dossier,))}

    def noter(self, dossier, chemin, hash_, taille, mtime_ns, version, enligne=False):
        self.db.execute("INSERT OR REPLACE INTO fichiers(dossier, chemin, hash, taille, mtime_ns, version, enligne) "
                        "VALUES(?,?,?,?,?,?,?)", (dossier, chemin, hash_, taille, mtime_ns, version, int(enligne)))
        self.db.commit()

    def en_ligne(self, dossier) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT chemin FROM fichiers WHERE dossier=? AND enligne=1", (dossier,))}

    def oublier(self, dossier, chemin):
        self.db.execute("DELETE FROM fichiers WHERE dossier=? AND chemin=?", (dossier, chemin))
        self.db.commit()

    def reinitialiser(self, dossier):
        """Oublie tout d'un dossier (changement de mode de chiffrement) : la prochaine synchro
        compare les fichiers par leur empreinte, sans rien supprimer."""
        self.db.execute("DELETE FROM fichiers WHERE dossier=?", (dossier,))
        self.db.execute("DELETE FROM curseurs WHERE dossier=?", (dossier,))
        self.db.commit()

    def curseur(self, dossier) -> int:
        r = self.db.execute("SELECT seq FROM curseurs WHERE dossier=?", (dossier,)).fetchone()
        return r[0] if r else 0

    def un(self, dossier, chemin) -> tuple | None:
        return self.db.execute("SELECT hash, taille, mtime_ns, version FROM fichiers WHERE dossier=? AND chemin=?",
                               (dossier, chemin)).fetchone()

    def avancer(self, dossier, seq):
        self.db.execute("INSERT OR REPLACE INTO curseurs VALUES(?,?)", (dossier, seq))
        self.db.commit()


from .plateforme import depuis_local, mettre_a_la_corbeille, vers_local  # noqa: E402,F401


class SyncDossier:
    def __init__(self, api: Api, etat: Etat, dossier: str, racine: Path, appareil: str,
                 dossiers: dict[str, Path] | None = None, a_la_demande: bool = False):
        self.api, self.etat, self.dossier, self.racine, self.appareil = api, etat, dossier, racine, appareil
        self.dossiers = dossiers or {dossier: racine}
        self.a_la_demande = a_la_demande

    def _local(self, rel: str) -> Path:
        return self.racine / vers_local(rel)

    def _marque(self, rel: str) -> Path:
        p = self._local(rel)
        return p.with_name(p.name + EXT_EN_LIGNE)

    # -- fichiers à la demande -------------------------------------------------
    def _ecrire_marque(self, rel: str, distante: dict):
        """Petit fichier « nom.ext.enligne » : le vrai fichier reste sur le serveur jusqu'à ce qu'on l'ouvre."""
        m = self._marque(rel)
        m.parent.mkdir(parents=True, exist_ok=True)
        m.write_text(json.dumps({
            "syncmaison": "en-ligne", "dossier": self.dossier, "chemin": rel, "taille": distante.get("taille"),
            "version": distante["version"],
            "aide": "Ouvre ce fichier avec SyncMaison (double-clic) pour télécharger « %s »." % Path(rel).name},
            ensure_ascii=False, indent=1), encoding="utf-8")
        if distante.get("mtime"):
            os.utime(m, (distante["mtime"], distante["mtime"]))
        self.etat.noter(self.dossier, rel, distante["hash"], distante.get("taille") or 0, 0, distante["version"],
                        enligne=True)
        log.info("☁ %s/%s (à la demande)", self.dossier, rel)

    def rapatrier(self, rel: str) -> Path:
        """Télécharge un fichier « à la demande » et retire sa marque."""
        distante = self.api.entree(self.dossier, rel)
        if distante is None or distante.get("supprime"):
            raise FileNotFoundError(rel)
        self._telecharger(rel, distante)
        self._marque(rel).unlink(missing_ok=True)
        return self._local(rel)

    def liberer(self, rel: str) -> bool:
        """Remplace un fichier déjà synchronisé par sa marque (l'espace disque est libéré)."""
        p, connu = self._local(rel), self.etat.un(self.dossier, rel)
        if connu is None or not p.is_file():
            return False
        st = p.stat()
        if (st.st_size, st.st_mtime_ns) != (connu[1], connu[2]) and empreinte(p) != connu[0]:
            return False  # changé ici et pas encore envoyé : on garde
        self._ecrire_marque(rel, {"version": connu[3], "hash": connu[0], "taille": st.st_size,
                                  "mtime": st.st_mtime})
        p.unlink()
        return True

    # -- lecture du disque -------------------------------------------------
    def scanner(self, connus: dict) -> tuple[dict[str, Local], set[str]]:
        """Retourne (fichiers présents, fichiers trop récents pour être envoyés)."""
        presents: dict[str, Local] = {}
        instables: set[str] = set()
        maintenant = time.time()
        for dirpath, dirnames, noms in os.walk(self.racine):
            dirnames[:] = [d for d in dirnames if not ignore(d)]
            for nom in noms:
                if ignore(nom):
                    continue
                p = Path(dirpath) / nom
                try:
                    st = p.lstat()
                except FileNotFoundError:
                    continue
                if not p.is_file() or p.is_symlink():
                    continue
                rel = depuis_local(p.relative_to(self.racine).as_posix())
                if 0 <= maintenant - st.st_mtime < DELAI_STABLE:
                    instables.add(rel)
                    continue
                ancien = connus.get(rel)
                if ancien and ancien[1] == st.st_size and ancien[2] == st.st_mtime_ns:
                    h = ancien[0]  # inchangé : pas besoin de relire le fichier
                else:
                    try:
                        h = empreinte(p)
                    except OSError:
                        continue
                presents[rel] = Local(h, st.st_size, st.st_mtime_ns)
        return presents, instables

    # -- actions -----------------------------------------------------------
    def _telecharger(self, rel: str, distante: dict):
        dest = self._local(rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.parent / f".syncmaison-{os.getpid()}-{dest.name}"
        try:
            self.api.telecharger(self.dossier, rel, tmp, ancien=dest if dest.is_file() else None)
            h = empreinte(tmp)
            if distante.get("hash") and h != distante["hash"]:
                log.warning("Téléchargement de %s abîmé, on réessaiera.", rel)
                return
            if distante.get("mtime"):
                os.utime(tmp, (distante["mtime"], distante["mtime"]))
            os.replace(tmp, dest)
            st = dest.stat()
            self.etat.noter(self.dossier, rel, h, st.st_size, st.st_mtime_ns, distante["version"])
            log.info("↓ %s/%s", self.dossier, rel)
        finally:
            tmp.unlink(missing_ok=True)

    def _envoyer(self, rel: str, local: Local, base: int):
        reponse = self.api.envoyer(self.dossier, rel, self._local(rel), base, local.hash, local.mtime_ns / 1e9)
        self.etat.noter(self.dossier, rel, local.hash, local.taille, local.mtime_ns, reponse["version"])
        log.info("↑ %s/%s", self.dossier, rel)

    def _supprimer_local(self, rel: str):
        p = self._local(rel)
        if p.exists():
            mettre_a_la_corbeille(p)
            log.info("✗ %s/%s (supprimé ailleurs)", self.dossier, rel)
        self.etat.oublier(self.dossier, rel)
        parent = p.parent
        while parent != self.racine and self.racine in parent.parents:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent

    # -- fichiers rangés par le tri du Pi : on les déplace ici aussi --------
    def _deplacer_local(self, dossier_src, rel_src, dossier_dest, rel_dest, hash_, version) -> bool:
        """Déplace un fichier inchangé d'un dossier synchronisé à un autre, sans rien retélécharger."""
        if dossier_src not in self.dossiers or dossier_dest not in self.dossiers:
            return False
        connu = self.etat.un(dossier_src, rel_src)
        src = self.dossiers[dossier_src] / vers_local(rel_src)
        if connu is None or connu[0] != hash_ or not src.is_file():
            return False
        st = src.stat()
        if (st.st_size, st.st_mtime_ns) != (connu[1], connu[2]):
            return False  # modifié ici entre-temps : on laisse la synchro normale s'en occuper
        dest = self.dossiers[dossier_dest] / vers_local(rel_dest)
        if dest.exists():
            if self.etat.un(dossier_dest, rel_dest) is None or self.etat.un(dossier_dest, rel_dest)[0] != hash_:
                return False
            src.unlink()  # déjà rangé ici : l'ancien n'est qu'un doublon
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.replace(src, dest)
            st = dest.stat()
            self.etat.noter(dossier_dest, rel_dest, hash_, st.st_size, st.st_mtime_ns, version)
        self.etat.oublier(dossier_src, rel_src)
        racine = self.dossiers[dossier_src]
        parent = src.parent
        while parent != racine and racine in parent.parents:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent
        log.info("→ %s/%s rangé dans %s/%s", dossier_src, rel_src, dossier_dest, rel_dest)
        return True

    def _nom_conflit(self, rel: str) -> str:
        p = Path(rel)
        suffixe = f" (conflit {self.appareil} {time.strftime('%Y-%m-%d %H%M')})"
        nom = p.stem + suffixe + p.suffix
        return (p.parent / nom).as_posix() if str(p.parent) != "." else nom

    def _resoudre(self, rel: str, distante: dict, local: Local | None, connu: tuple | None):
        """Le fichier a changé ici ET sur le serveur."""
        if distante["supprime"]:
            if local is None:
                self.etat.oublier(self.dossier, rel)
            else:  # modifié ici, supprimé ailleurs : on garde la modification
                self._envoyer(rel, local, distante["version"])
            return
        if local is None:  # supprimé ici, modifié ailleurs : la modification gagne
            self._telecharger(rel, distante)
            return
        if local.hash == distante["hash"]:  # même contenu des deux côtés
            self.etat.noter(self.dossier, rel, local.hash, local.taille, local.mtime_ns, distante["version"])
            return
        # Vrai conflit : on garde les deux versions.
        copie = self._nom_conflit(rel)
        os.replace(self._local(rel), self._local(copie))
        log.warning("Conflit sur %s/%s : ta version est gardée sous « %s ».", self.dossier, rel, copie)
        self._telecharger(rel, distante)
        st = (self._local(copie)).stat()
        self._envoyer(copie, Local(local.hash, st.st_size, st.st_mtime_ns), 0)

    # -- un cycle complet --------------------------------------------------
    def synchroniser(self):
        if not self.racine.is_dir():
            # Sécurité : si le dossier a disparu (disque débranché...), on ne
            # veut surtout pas annoncer au serveur que tout a été supprimé.
            log.warning("Dossier %s introuvable, ignoré.", self.racine)
            return
        connus = self.etat.fichiers(self.dossier)
        presents, instables = self.scanner(connus)
        en_ligne = self.etat.en_ligne(self.dossier)
        # Fichier « à la demande » : seule sa marque est ici. Il est présent tant que la marque l'est.
        marques = {rel for rel in en_ligne if rel not in presents and self._marque(rel).exists()}
        for rel in en_ligne - marques:
            if rel in presents:  # le vrai fichier est revenu (ouvert, ou recopié) : plus à la demande
                self._marque(rel).unlink(missing_ok=True)

        # Ce qui a changé ici.
        locaux: dict[str, Local | None] = {}
        for rel, loc in presents.items():
            c = connus.get(rel)
            if c is None or c[0] != loc.hash:
                locaux[rel] = loc
            elif c[1] != loc.taille or c[2] != loc.mtime_ns:
                self.etat.noter(self.dossier, rel, loc.hash, loc.taille, loc.mtime_ns, c[3])
        for rel in connus:
            if rel in marques:
                continue
            if rel not in presents and rel not in instables and not (self._local(rel)).exists():
                locaux[rel] = None  # supprimé ici (ou sa marque « à la demande » a été effacée)

        # Ce qui a changé sur le serveur.
        reponse = self.api.changements(self.dossier, self.etat.curseur(self.dossier))
        # Une entrée avec « meta » est chiffrée : seule l'Api d'un coffre (qui l'enlève) sait la lire.
        # En mode normal, on ne la télécharge jamais telle quelle.
        distants = {e["chemin"]: e for e in reponse["entrees"] if not e.get("meta")}

        for rel, distante in distants.items():
            if rel in instables:
                continue  # on y reviendra au prochain tour
            connu = connus.get(rel)
            if connu and connu[3] == distante["version"]:
                continue  # c'est notre propre envoi : rien de neuf
            if rel in locaux:
                self._resoudre(rel, distante, locaux.pop(rel), connu)
            elif rel in marques:
                if distante["supprime"]:
                    self._marque(rel).unlink(missing_ok=True)
                    self.etat.oublier(self.dossier, rel)
                else:
                    self._ecrire_marque(rel, distante)
            elif distante["supprime"]:
                vers = distante.get("vers")
                if vers and self._deplacer_local(self.dossier, rel, vers["dossier"], vers["chemin"],
                                                 vers.get("hash"), vers["version"]):
                    continue
                if connu is not None or (self._local(rel)).exists():
                    self._supprimer_local(rel)
            elif connu and connu[0] == distante["hash"]:
                self.etat.noter(self.dossier, rel, connu[0], connu[1], connu[2], distante["version"])
            else:
                deja = self.etat.un(self.dossier, rel)
                if deja and deja[3] == distante["version"]:
                    continue  # déjà déplacé ici par le tri
                de = distante.get("de")
                if de and not (self._local(rel)).exists() and self._deplacer_local(
                        de["dossier"], de["chemin"], self.dossier, rel, distante["hash"], distante["version"]):
                    continue
                if self.a_la_demande and not self._local(rel).exists():
                    self._ecrire_marque(rel, distante)
                    continue
                self._telecharger(rel, distante)

        for rel, local in locaux.items():
            connu = connus.get(rel)
            base = connu[3] if connu else 0
            try:
                if local is None:
                    self.api.supprimer(self.dossier, rel, base)
                    self.etat.oublier(self.dossier, rel)
                    log.info("✗ %s/%s (envoyé au serveur)", self.dossier, rel)
                else:
                    self._envoyer(rel, local, base)
            except Conflit as c:
                # Quelqu'un a changé le fichier entre-temps : on règle ça tout de suite.
                self._resoudre(rel, c.donnees["actuel"], local, connu)
            except FileNotFoundError:
                pass  # le fichier a disparu pendant l'envoi : prochain tour

        # Un échec de téléchargement ne doit pas faire perdre un changement :
        # on n'avance le curseur que si tous les changements distants sont appliqués.
        connus_apres = self.etat.fichiers(self.dossier)
        def applique(r, d):
            c = connus_apres.get(r)
            if r in marques and d["supprime"]:
                return c is None
            return (c is not None and c[3] >= d["version"]) or (d["supprime"] and c is None)
        en_retard = [r for r, d in distants.items() if not applique(r, d)]
        if not en_retard:
            self.etat.avancer(self.dossier, reponse["seq"])
        else:
            log.info("%d fichier(s) de %s à reprendre au prochain tour.", len(en_retard), self.dossier)


def synchroniser_tous(api: Api, etat: Etat, dossiers: dict[str, Path], appareil: str,
                      a_la_demande: set[str] | None = None, apis: dict | None = None):
    """apis : une Api propre à certains dossiers (les coffres chiffrent au passage)."""
    for ident, racine in dossiers.items():
        try:
            SyncDossier((apis or {}).get(ident, api), etat, ident, racine, appareil, dossiers,
                        ident.removeprefix("c:") in (a_la_demande or set())).synchroniser()
        except Exception as e:  # un dossier en erreur ne bloque pas les autres
            log.error("Erreur sur %s : %s", ident, e)
