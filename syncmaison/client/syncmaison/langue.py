"""Traductions de SyncMaison. Le texte français sert de clé : langues/<code>.json = {"français": "traduction"}.

Une clé peut contenir {} pour une partie qui change (« Version {} installée ») ; dans la traduction,
{} prend les parties dans l'ordre, {0}, {1}… dans l'ordre voulu. Pour ajouter une langue : copie
langues/en.json vers langues/<code>.json et traduis les valeurs."""
from __future__ import annotations

import json
import locale
import os
import re
from pathlib import Path

DOSSIER = Path(__file__).with_name("langues")
NOMS = {"fr": "Français", "en": "English", "es": "Español"}
_catalogue: dict[str, str] = {}
_motifs: list[tuple[re.Pattern, str]] = []
_code = "fr"


def disponibles() -> dict[str, str]:
    codes = ["fr"] + sorted(p.stem for p in DOSSIER.glob("*.json"))
    return {c: NOMS.get(c, c) for c in codes}


def detecter() -> str:
    for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        v = os.environ.get(var, "")
        if v and v not in ("C", "POSIX", "C.UTF-8"):
            return v.split(":")[0][:2].lower()
    import sys
    if sys.platform == "win32":
        try:
            import ctypes
            return locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), "fr")[:2].lower()
        except Exception:
            pass
    if sys.platform == "darwin":
        try:
            import subprocess
            sortie = subprocess.run(["defaults", "read", "-g", "AppleLanguages"], capture_output=True,
                                    text=True, timeout=5).stdout
            return sortie.split('"')[1][:2].lower()
        except Exception:
            pass
    try:
        return (locale.getlocale()[0] or "fr")[:2].lower()
    except ValueError:
        return "fr"


def code() -> str:
    return _code


def choisir(langue: str = "") -> str:
    """Charge la langue demandée ("" = celle du système). Retourne le code choisi."""
    global _catalogue, _motifs, _code
    langue = (langue or detecter())[:2].lower()
    fichier = DOSSIER / f"{langue}.json"
    _catalogue, _motifs, _code = {}, [], "fr"
    if langue != "fr" and fichier.exists():
        try:
            _catalogue = {k: v for k, v in json.loads(fichier.read_text(encoding="utf-8")).items() if v}
            _code = langue
        except (OSError, ValueError):
            _catalogue = {}
    for cle, trad in _catalogue.items():
        if "{}" in cle:
            rx = "(.*?)".join(re.escape(m) for m in cle.split("{}"))
            _motifs.append((re.compile(rx, re.S), trad))
    # Les motifs les plus précis d'abord (« {} · sur {} » avant « {} sur {} »).
    _motifs.sort(key=lambda m: -len(m[0].pattern.replace("(.*?)", "")))
    return _code


def _remplir(trad: str, valeurs) -> str:
    i = iter(range(len(valeurs)))

    def rempl(m):
        n = int(m.group(1)) if m.group(1) else next(i, 0)
        return valeurs[n] if n < len(valeurs) else ""
    return re.sub(r"\{(\d*)\}", rempl, trad)


def T(texte: str) -> str:
    """Traduit un texte français (tel quel s'il n'y a pas de traduction)."""
    if not _catalogue or not isinstance(texte, str):
        return texte
    r = _catalogue.get(texte)
    if r is not None:
        return r
    for rx, trad in _motifs:
        m = rx.fullmatch(texte)
        if m:
            return _remplir(trad, m.groups())
    return texte


def _au_demarrage():
    try:
        from .config import langue_enregistree
        return langue_enregistree()
    except Exception:  # noqa: BLE001 - jamais bloquant
        return ""


choisir(_au_demarrage())
