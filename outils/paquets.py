#!/usr/bin/env python3
"""Fabrique les fichiers d'une version (page « Releases » de GitHub) à partir du dépôt.

    python3 outils/paquets.py SORTIE [--apk chemin/SyncMaison.apk]

- installation-pi.zip : installation du serveur Linux / Raspberry Pi + Console (sudo ./installer.sh)
- syncmaison-pc.zip   : app Linux (GNOME) (./installer-pc.sh)
- syncmaison.zip      : mise à jour par la Console Pi et les apps (Documents › Mises à jour Pi)
- piadmin.zip         : mise à jour de la Console Pi
Les apps Windows et macOS sont construites par GitHub Actions (.github/workflows/versions.yml).
"""
from __future__ import annotations

import argparse
import hashlib
import zipfile
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
EXCLUS_DOSSIERS = {"__pycache__", "tests", ".git"}
EXCLUS_SUFFIXES = {".pyc", ".jks", ".idsig", ".class"}


def fichiers(dossier: Path, garder_tests: bool = False):
    for p in sorted(dossier.rglob("*")):
        rel = p.relative_to(dossier)
        exclus = EXCLUS_DOSSIERS - ({"tests"} if garder_tests else set())
        if p.is_file() and not (set(rel.parts) & exclus) and p.suffix not in EXCLUS_SUFFIXES \
                and p.name != "SyncMaison.apk":
            yield p, rel


def ajouter(z: zipfile.ZipFile, source: Path, dans: str, garder_tests: bool = False):
    for p, rel in fichiers(source, garder_tests):
        info = zipfile.ZipInfo(f"{dans}/{rel.as_posix()}", date_time=(2026, 1, 1, 0, 0, 0))
        info.external_attr = (0o755 if p.suffix == ".sh" or p.name == "syncmaison_serveur.py" else 0o644) << 16
        info.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(info, p.read_bytes())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sortie", type=Path)
    ap.add_argument("--apk", type=Path, help="APK signé à mettre dans syncmaison.zip")
    a = ap.parse_args()
    a.sortie.mkdir(parents=True, exist_ok=True)
    sm, pa = RACINE / "syncmaison", RACINE / "piadmin"

    with zipfile.ZipFile(a.sortie / "installation-pi.zip", "w") as z:
        for nom in ("installer.sh", "langue.sh"):
            ajouter_un(z, RACINE / nom, f"installation-pi/{nom}")
        ajouter(z, RACINE / "langues", "installation-pi/langues")
        ajouter(z, pa, "installation-pi/piadmin")
        ajouter(z, sm / "serveur", "installation-pi/syncmaison/serveur")
        ajouter(z, sm / "client", "installation-pi/syncmaison/client")
    with zipfile.ZipFile(a.sortie / "syncmaison-pc.zip", "w") as z:
        ajouter(z, sm / "client", "syncmaison-pc")
    with zipfile.ZipFile(a.sortie / "piadmin.zip", "w") as z:
        ajouter(z, pa, "piadmin")
    with zipfile.ZipFile(a.sortie / "syncmaison.zip", "w") as z:
        for sous in ("serveur", "client", "android"):
            ajouter(z, sm / sous, f"syncmaison/{sous}")
        if a.apk and a.apk.exists():
            ajouter_un(z, a.apk, "syncmaison/android/SyncMaison.apk")
    for p in sorted(a.sortie.iterdir()):
        print(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}")


def ajouter_un(z: zipfile.ZipFile, p: Path, nom: str):
    info = zipfile.ZipInfo(nom, date_time=(2026, 1, 1, 0, 0, 0))
    info.external_attr = (0o755 if p.suffix == ".sh" else 0o644) << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    z.writestr(info, p.read_bytes())


if __name__ == "__main__":
    main()
