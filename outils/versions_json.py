"""Écrit versions.json (joint à chaque version GitHub) : l'app Windows/Mac y voit s'il y a plus récent."""
import json
import re
from pathlib import Path

ICI = Path(__file__).resolve().parents[1] / "syncmaison"


def chercher(fichier: Path, motif: str) -> str:
    m = re.search(motif, fichier.read_text(encoding="utf-8"))
    return m.group(1) if m else ""


print(json.dumps({
    "pc": chercher(ICI / "client/syncmaison/__init__.py", r'__version__ = "([^"]+)"'),
    "serveur": chercher(ICI / "serveur/syncmaison_serveur.py", r'(?m)^VERSION = "([^"]+)"'),
    "android": chercher(ICI / "android/AndroidManifest.xml", r'android:versionName="([^"]+)"'),
}, indent=1))
