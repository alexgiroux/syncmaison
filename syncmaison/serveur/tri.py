"""Tri automatique des photos et vidéos, fait par le Pi.

- Les vidéos de Téléchargements et des dossiers « Appareil photo … » (DCIM des
  téléphones) vont dans Vidéos.
- Les photos qui ont une position GPS sont classées par pays (réglage « pays », par défaut)
  ou par Pays/Région (réglage « region ») ; réglage « non » : rien ne bouge.
  Chaque utilisateur choisit dans l'app du téléphone (table reglages, clé « tri »).
  Changer de réglage reclasse les photos déjà rangées par le tri (seulement si le dossier
  correspond vraiment à leur position GPS : tes propres dossiers ne bougent pas).
- Ancien comportement, réglage « region » :
  celles du DCIM des téléphones restent dans leur DCIM (ex. DCIM/Camera/Canada/Québec),
  celles de Téléchargements et de la racine d'Images vont dans Images/Pays/Région.
- Les photos sans position et les sous-dossiers que tu as créés toi-même dans
  Images ne bougent pas.

Le pays et la région sont trouvés hors ligne (données GeoNames, CC BY 4.0) :
la position des photos ne sort jamais de la maison. La position est lue avec
exiftool (paquet « libimage-exiftool-perl »).
"""
from __future__ import annotations

import csv
import gzip
import json
import math
import shutil
import subprocess
import sys
import time
from pathlib import Path, PurePosixPath

ICI = Path(__file__).resolve().parent
VIDEOS = {".mp4", ".mov", ".m4v", ".3gp", ".mkv", ".avi", ".webm", ".mts", ".m2ts", ".wmv"}
PHOTOS = {".jpg", ".jpeg", ".heic", ".heif", ".png", ".webp", ".dng", ".tif", ".tiff"}
ATTENTE = 600  # secondes : on laisse un fichier tranquille 10 minutes avant de le ranger
PREFIXE_DCIM = "Appareil photo "


def propre(nom: str) -> str:
    return nom.replace("/", "-").replace("\\", "-").strip(" .") or "Inconnu"


class Lieux:
    """Pays et région les plus proches d'une position (sans Internet)."""

    def __init__(self, donnees: Path = ICI / "donnees"):
        self.grille: dict[tuple[int, int], list] = {}
        with gzip.open(donnees / "lieux.csv.gz", "rt", encoding="utf-8") as f:
            for lat, lon, region, cc in csv.reader(f):
                lat, lon = float(lat), float(lon)
                self.grille.setdefault((math.floor(lat), math.floor(lon)), []).append((lat, lon, region, cc))
        self.pays = json.loads((donnees / "pays_fr.json").read_text(encoding="utf-8"))
        self.regions = json.loads((donnees / "regions_fr.json").read_text(encoding="utf-8"))

    def trouver(self, lat: float, lon: float) -> tuple[str, str] | None:
        """(pays en français, région) ou None si rien à moins d'environ 500 km."""
        meilleur, distance = None, float("inf")
        cl, cg = math.floor(lat), math.floor(lon)
        coslat = max(math.cos(math.radians(lat)), 0.01)
        for anneau in range(0, 6):
            for dl in range(-anneau, anneau + 1):
                for dg in range(-anneau, anneau + 1):
                    if max(abs(dl), abs(dg)) != anneau:
                        continue
                    g = (cg + dg + 180) % 360 - 180
                    for p in self.grille.get((cl + dl, g), ()):
                        dlon = (p[1] - lon + 180) % 360 - 180
                        d = (p[0] - lat) ** 2 + (dlon * coslat) ** 2
                        if d < distance:
                            meilleur, distance = p, d
            # Les cases plus loin ne peuvent pas être plus proches que le meilleur trouvé.
            if meilleur is not None and math.sqrt(distance) <= anneau * coslat:
                break
        if meilleur is None:
            return None
        _, _, region, cc = meilleur
        region = self.regions.get(f"{cc}|{region}", region)
        return propre(self.pays.get(cc, cc)), propre(region) if region else ""


def lire_positions(exiftool: str, fichiers: list[Path]) -> dict[str, tuple[float, float] | None]:
    """{chemin: (lat, lon) ou None} grâce à exiftool (gère JPEG, HEIC, DNG...)."""
    resultat: dict[str, tuple[float, float] | None] = {str(f): None for f in fichiers}
    for i in range(0, len(fichiers), 200):
        lot = fichiers[i:i + 200]
        r = subprocess.run([exiftool, "-j", "-n", "-q", "-q", "-GPSLatitude", "-GPSLongitude", "-charset",
                            "filename=utf8", "-@", "-"], input="\n".join(str(f) for f in lot),
                           capture_output=True, text=True)
        try:
            for item in json.loads(r.stdout or "[]"):
                lat, lon = item.get("GPSLatitude"), item.get("GPSLongitude")
                if isinstance(lat, (int, float)) and isinstance(lon, (int, float)) and (lat, lon) != (0, 0):
                    resultat[item["SourceFile"]] = (float(lat), float(lon))
        except ValueError:
            pass
    return resultat


class Trieur:
    def __init__(self, depot, exiftool: str | None = None, lieux: Lieux | None = None, attente: float = ATTENTE):
        self.depot = depot
        self.exiftool = exiftool if exiftool is not None else shutil.which("exiftool")
        self._lieux = lieux
        self.attente = attente
        self.vus: dict[tuple[str, str], float] = {}
        with depot.verrou:
            depot.db.execute("CREATE TABLE IF NOT EXISTS positions (hash TEXT PRIMARY KEY, lat REAL, lon REAL)")
        self.averti = False

    @property
    def lieux(self) -> Lieux:
        if self._lieux is None:
            self._lieux = Lieux()
        return self._lieux

    def candidats(self):
        for dossier in ("telechargements", "images"):
            for e in self.depot.fichiers_vivants(dossier):
                p = PurePosixPath(e["chemin"])
                ext = p.suffix.lower()
                dcim = dossier == "images" and p.parts[0].startswith(PREFIXE_DCIM)
                if dossier == "images" and not (dcim or len(p.parts) == 1):
                    if ext in PHOTOS and len(p.parts) <= 3:
                        yield dossier, e, "classee"  # peut-être rangée par le tri (vérifié avec le GPS)
                    continue  # sinon : sous-dossier fait par toi, on n'y touche pas
                if ext in VIDEOS and (dossier == "telechargements" or dcim):
                    yield dossier, e, "video"
                elif ext in PHOTOS and (not dcim or len(p.parts) == 2):
                    # Dans DCIM, seulement les photos pas encore classées (pas dans un sous-dossier).
                    yield dossier, e, "photo"
                elif ext in PHOTOS and dcim and len(p.parts) <= 4:
                    yield dossier, e, "classee"

    def _position_connue(self, h: str):
        r = self.depot.db.execute("SELECT lat, lon FROM positions WHERE hash=?", (h,)).fetchone()
        if r is None:
            return False
        return (r[0], r[1]) if r[0] is not None else None

    def mode(self) -> str:
        lire = getattr(self.depot, "reglage", None)
        if lire and lire("chiffrement", "non") == "oui":
            return "non"  # chiffrement complet : le serveur ne voit ni les photos ni leurs noms
        m = lire("tri", "pays") if lire else "pays"
        return m if m in ("pays", "region", "non") else "pays"

    def un_tour(self) -> int:
        mode = self.mode()
        if mode == "non":
            self.vus = {}
            return 0
        maintenant = time.time()
        prets, encore = [], set()
        for dossier, e, genre in self.candidats():
            cle = (dossier, e["chemin"])
            encore.add(cle)
            debut = self.vus.setdefault(cle, maintenant)
            if maintenant - debut >= self.attente:
                prets.append((dossier, e, genre))
        self.vus = {k: v for k, v in self.vus.items() if k in encore}

        deplaces = 0
        photos = []
        for dossier, e, genre in prets:
            if genre == "classee":
                photos.append((dossier, e))
            elif genre == "video":
                if self.depot.deplacer(dossier, e["chemin"], "videos", PurePosixPath(e["chemin"]).name, e["hash"]):
                    deplaces += 1
            else:
                photos.append((dossier, e))
        if photos and not self.exiftool:
            if not self.averti:
                print("Tri : installe exiftool pour ranger les photos par pays "
                      "(sudo apt install libimage-exiftool-perl).", file=sys.stderr)
                self.averti = True
            photos = []

        a_lire = [(d, e) for d, e in photos if self._position_connue(e["hash"]) is False]
        if a_lire:
            reels = {str(self.depot.chemin_reel(d, e["chemin"])): e["hash"] for d, e in a_lire}
            for chemin, pos in lire_positions(self.exiftool, [Path(c) for c in reels]).items():
                with self.depot.verrou:
                    self.depot.db.execute("INSERT OR REPLACE INTO positions VALUES(?,?,?)",
                                          (reels[chemin], *(pos if pos else (None, None))))

        for dossier, e in photos:
            pos = self._position_connue(e["hash"])
            if not pos:
                continue  # pas de position : la photo reste où elle est
            lieu = self.lieux.trouver(*pos)
            if lieu is None:
                continue
            pays, region = lieu
            p = PurePosixPath(e["chemin"])
            par_region = f"{pays}/{region}/{p.name}" if region else f"{pays}/{p.name}"
            par_pays = f"{pays}/{p.name}"
            dest, autre = (par_region, par_pays) if mode == "region" else (par_pays, par_region)
            prefixe = ""
            if dossier == "images" and p.parts[0].startswith(PREFIXE_DCIM):
                prefixe = p.parts[0] + "/"  # les photos du téléphone restent dans son DCIM
            dest, autre = prefixe + dest, prefixe + autre
            if dossier == "images" and dest == e["chemin"]:
                continue
            reste = PurePosixPath(e["chemin"]).parts[1 if prefixe else 0:]
            if dossier == "images" and len(reste) > 1 and e["chemin"] != autre:
                continue  # dans un dossier qui ne vient pas du tri : on n'y touche pas
            if self.depot.deplacer(dossier, e["chemin"], "images", dest, e["hash"]):
                deplaces += 1
        if deplaces:
            print(f"Tri : {deplaces} fichier(s) rangé(s).", file=sys.stderr)
        return deplaces
