"""Ce qui change entre Linux (GNOME), Windows et macOS : corbeille, notifications, presse-papier, noms."""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

SYSTEME = "windows" if sys.platform == "win32" else "mac" if sys.platform == "darwin" else "linux"
log = logging.getLogger("syncmaison.plateforme")

# --- noms de fichiers ----------------------------------------------------------------------
# Windows refuse « : ? * " < > | » et les noms finissant par un point ou une espace. On les
# remplace sur le disque par des caractères Unicode privés (comme WSL et Cygwin) ; le vrai nom
# reste celui du serveur et des autres appareils.
_INTERDITS = '<>:"|?*'
_RESERVES = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def vers_local(chemin: str, systeme: str = SYSTEME) -> str:
    if systeme != "windows":
        return chemin
    parties = []
    for p in chemin.split("/"):
        p = "".join(chr(0xF000 + ord(c)) if c in _INTERDITS else c for c in p)
        if p and p[-1] in ". ":
            p = p[:-1] + chr(0xF000 + ord(p[-1]))
        if p.split(".")[0].upper() in _RESERVES:
            p = chr(0xF000 + ord(p[0])) + p[1:]
        parties.append(p)
    return "/".join(parties)


def depuis_local(chemin: str, systeme: str = SYSTEME) -> str:
    if systeme != "windows":
        return chemin
    return "".join(chr(ord(c) - 0xF000) if 0xF000 < ord(c) < 0xF080 else c for c in chemin)


# --- corbeille -------------------------------------------------------------------------------
def mettre_a_la_corbeille(p: Path):
    """Corbeille du système quand c'est possible (récupérable), sinon suppression."""
    try:
        if SYSTEME == "linux":
            subprocess.run(["gio", "trash", str(p)], check=True, capture_output=True)
            return
        if SYSTEME == "mac":
            script = f'tell application "Finder" to delete (POSIX file {json.dumps(str(p))} as alias)'
            subprocess.run(["osascript", "-e", script], check=True, capture_output=True, timeout=30)
            return
        if SYSTEME == "windows" and _corbeille_windows(p):
            return
    except (OSError, subprocess.SubprocessError):
        pass
    p.unlink(missing_ok=True)


def _corbeille_windows(p: Path) -> bool:
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]
    # FO_DELETE, FOF_SILENT | FOF_NOCONFIRMATION | FOF_ALLOWUNDO | FOF_NOERRORUI
    op = SHFILEOPSTRUCTW(None, 3, str(p) + "\0", None, 0x0004 | 0x0010 | 0x0040 | 0x0400, False, None, None)
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not p.exists()


# --- notifications ---------------------------------------------------------------------------
def notifier(titre: str, texte: str):
    try:
        if SYSTEME == "linux" and shutil.which("notify-send"):
            subprocess.run(["notify-send", "-a", "SyncMaison", titre, texte], check=False)
        elif SYSTEME == "mac":
            script = f"display notification {json.dumps(texte)} with title {json.dumps(titre)}"
            subprocess.run(["osascript", "-e", script], check=False, capture_output=True, timeout=10)
        elif SYSTEME == "windows":
            from .fenetre_simple import notifier_windows
            notifier_windows(titre, texte)
    except Exception as e:
        log.debug("Notification impossible : %s", e)


# --- presse-papier (Windows et macOS : sous GNOME, c'est l'extension qui s'en charge) ----------
def lire_presse_papier() -> str | None:
    if SYSTEME == "mac":
        r = subprocess.run(["pbpaste"], capture_output=True, timeout=5)
        return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None
    if SYSTEME == "windows":
        return _presse_papier_windows()
    return None


def ecrire_presse_papier(texte: str):
    if SYSTEME == "mac":
        subprocess.run(["pbcopy"], input=texte.encode(), timeout=5)
    elif SYSTEME == "windows":
        _presse_papier_windows(texte)


def _presse_papier_windows(texte: str | None = None) -> str | None:
    import ctypes
    from ctypes import wintypes
    u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    u32.GetClipboardData.restype = wintypes.HANDLE
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalAlloc.restype = wintypes.HGLOBAL
    CF_UNICODETEXT = 13
    for _ in range(10):  # une autre app peut tenir le presse-papier un instant
        if u32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return None
    try:
        if texte is None:
            h = u32.GetClipboardData(CF_UNICODETEXT)
            if not h:
                return ""
            p = k32.GlobalLock(h)
            try:
                return ctypes.wstring_at(p)
            finally:
                k32.GlobalUnlock(h)
        u32.EmptyClipboard()
        donnees = (texte + "\0").encode("utf-16-le")
        h = k32.GlobalAlloc(0x0002, len(donnees))  # GMEM_MOVEABLE
        p = k32.GlobalLock(h)
        ctypes.memmove(p, donnees, len(donnees))
        k32.GlobalUnlock(h)
        u32.SetClipboardData(CF_UNICODETEXT, h)
        return texte
    finally:
        u32.CloseClipboard()


def surveiller_presse_papier(dossier: Path, arret: threading.Event | None = None):
    """Fait ce que l'extension GNOME fait sous Linux : écrit ce qui est copié dans local.json
    et colle ce qui arrive dans distant.json."""
    arret = arret or threading.Event()

    def boucle():
        dernier = lire_presse_papier()
        mtime_distant = None
        while not arret.is_set():
            try:
                d = dossier / "distant.json"
                if d.exists() and d.stat().st_mtime_ns != mtime_distant:
                    premier = mtime_distant is None
                    mtime_distant = d.stat().st_mtime_ns
                    if not premier:
                        texte = json.loads(d.read_text()).get("texte", "")
                        if texte:
                            ecrire_presse_papier(texte)
                            dernier = texte
                actuel = lire_presse_papier()
                if actuel and actuel != dernier:
                    dernier = actuel
                    tmp = dossier / "local.tmp"
                    tmp.write_text(json.dumps({"texte": actuel}, ensure_ascii=False))
                    os.replace(tmp, dossier / "local.json")
            except Exception as e:
                log.debug("Presse-papier : %s", e)
            arret.wait(1)
    threading.Thread(target=boucle, name="presse-papier-systeme", daemon=True).start()


def commande_syncmaison() -> list[str]:
    """Comment relancer SyncMaison (pour l'association des fichiers « .enligne » et les scripts)."""
    import shutil
    if getattr(sys, "frozen", False):
        return [sys.executable]
    if SYSTEME == "linux" and shutil.which("syncmaison"):
        return [shutil.which("syncmaison")]
    py = sys.executable
    if SYSTEME == "windows" and Path(py).with_name("pythonw.exe").exists():
        py = str(Path(py).with_name("pythonw.exe"))
    dossier = str(Path(__file__).resolve().parent.parent)
    return [py, "-c", f"import sys; sys.path.insert(0, r'{dossier}'); from syncmaison.principal import main; main()"]
