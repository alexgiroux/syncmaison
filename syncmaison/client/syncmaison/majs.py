"""Mises à jour de l'app PC à partir du zip « syncmaison*.zip » déposé sur le NAS.

Le Pi trouve le zip le plus récent (Documents/Mises à jour Pi ou Téléchargements)
et le donne aux PC. L'installation se fait sans terminal : le mot de passe n'est
demandé (fenêtre d'Ubuntu) que si un paquet système manque ou si l'assistant
d'installation des apps a changé.
"""
from __future__ import annotations
from .langue import T

import filecmp
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from . import __version__

log = logging.getLogger("syncmaison.majs")

PAQUETS = ["python3", "python3-requests", "python3-cryptography", "python3-gi", "gir1.2-gtk-4.0", "gir1.2-adw-1",
           "zenity", "libnotify-bin", "dconf-cli", "network-manager", "xdg-user-dirs", "dpkg-repack", "fakeroot",
           "bluez"]
ICONE = "io.github.syncmaison.SyncMaison"
EXTENSION = "internet-telephone@syncmaison"


def installer_extension(client: Path, home: Path | None = None) -> bool:
    """Copie l'extension GNOME « Internet mobile » et l'active (visible après reconnexion)."""
    home = home or Path.home()
    src = client / "donnees" / "extension" / EXTENSION
    if not src.is_dir():
        return False
    dest = home / ".local/share/gnome-shell/extensions" / EXTENSION
    shutil.rmtree(dest, ignore_errors=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dest)
    try:
        r = subprocess.run(["gsettings", "get", "org.gnome.shell", "enabled-extensions"],
                           capture_output=True, text=True, timeout=10)
        texte = r.stdout.strip()
        if r.returncode != 0 or not texte:
            return False
        if texte.startswith("@as "):
            texte = texte[4:]
        import ast
        actives = list(ast.literal_eval(texte))
        if EXTENSION not in actives:
            actives.append(EXTENSION)
            liste = "[" + ", ".join("'" + a.replace("\\", "\\\\").replace("'", "\\'") + "'" for a in actives) + "]"
            subprocess.run(["gsettings", "set", "org.gnome.shell", "enabled-extensions", liste], timeout=10)
        subprocess.run(["gnome-extensions", "enable", EXTENSION], capture_output=True, timeout=10)
        return True
    except (OSError, ValueError, SyntaxError, subprocess.TimeoutExpired):
        return False


def version_tuple(v: str | None) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:3]) or (0,)


def nouvelle_version(api) -> str | None:
    """La version disponible sur le NAS si elle est plus récente que celle-ci."""
    pc = (api.mises_a_jour() or {}).get("pc")
    if pc and pc.get("version") and version_tuple(pc["version"]) > version_tuple(__version__):
        return pc["version"]
    return None


def _extraire(zip_: Path, dest: Path) -> Path:
    """Extrait le zip en refusant les chemins dangereux. Retourne le dossier « client »."""
    with zipfile.ZipFile(zip_) as z:
        for n in z.namelist():
            if n.startswith("/") or ".." in n.split("/"):
                raise RuntimeError(T("zip de mise à jour invalide"))
        z.extractall(dest)
    trouves = list(dest.glob("*/client/syncmaison/__init__.py")) + list(dest.glob("client/syncmaison/__init__.py"))
    if not trouves:
        raise RuntimeError(T("le zip n'a pas l'app PC"))
    return trouves[0].parent.parent


def telecharger_et_installer(api) -> str:
    """Télécharge la mise à jour et lance l'installateur de la NOUVELLE version. Retourne la version installée."""
    with tempfile.TemporaryDirectory(prefix="syncmaison-maj-") as t:
        t = Path(t)
        api.telecharger_maj("pc", t / "maj.zip")
        client = _extraire(t / "maj.zip", t / "x")
        # Le code de la nouvelle version sait ce qu'il faut installer : on lui passe la main.
        # cwd=client : sinon Python prendrait un vieux dossier « syncmaison » du dossier courant.
        r = subprocess.run([sys.executable, "-m", "syncmaison.majs", "installer", str(client)], cwd=str(client),
                           env={**os.environ, "PYTHONPATH": str(client)}, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout).strip()[-800:] or T("installation échouée"))
        return r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""


def _paquets_manquants() -> list[str]:
    manquants = []
    for p in PAQUETS:
        r = subprocess.run(["dpkg-query", "-W", "-f=${Status}", p], capture_output=True, text=True)
        if "install ok installed" not in r.stdout:
            manquants.append(p)
    return manquants


def installer(client: Path):
    """Installe le dossier « client » extrait (même chose qu'installer-pc.sh, sans terminal)."""
    home = Path.home()
    manquants = _paquets_manquants()
    if manquants:
        subprocess.run(["pkexec", "apt-get", "install", "-y", "-q", *manquants], check=True)
    helper = Path("/usr/local/lib/syncmaison/installer-apps")
    if not helper.exists() or not filecmp.cmp(client / "installer-apps", helper, shallow=False):
        subprocess.run(["pkexec", "install", "-D", "-m", "755", "-o", "root", "-g", "root",
                        str(client / "installer-apps"), str(helper)], check=True)

    dest = home / ".local/lib/syncmaison"
    dest.mkdir(parents=True, exist_ok=True)
    nouveau = dest / "syncmaison.nouveau"
    shutil.rmtree(nouveau, ignore_errors=True)
    shutil.copytree(client / "syncmaison", nouveau, ignore=shutil.ignore_patterns("__pycache__"))
    ancien = dest / "syncmaison.ancien"
    shutil.rmtree(ancien, ignore_errors=True)
    if (dest / "syncmaison").exists():
        os.replace(dest / "syncmaison", ancien)
    os.replace(nouveau, dest / "syncmaison")

    bin_ = home / ".local/bin/syncmaison"
    bin_.parent.mkdir(parents=True, exist_ok=True)
    bin_.write_text(f'#!/bin/sh\nPYTHONPATH="{dest}" exec /usr/bin/python3 -P -m syncmaison "$@"\n')
    bin_.chmod(0o755)
    icone = home / f".local/share/icons/hicolor/scalable/apps/{ICONE}.svg"
    icone.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(client / "donnees" / f"{ICONE}.svg", icone)
    bureau = home / f".local/share/applications/{ICONE}.desktop"
    bureau.parent.mkdir(parents=True, exist_ok=True)
    bureau.write_text((client / "donnees" / f"{ICONE}.desktop").read_text()
                      .replace("@BIN@", str(bin_)).replace("@ICONE@", str(icone)))
    installer_extension(client, home)
    unite = home / ".config/systemd/user/syncmaison.service"
    unite.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(client / "syncmaison.service", unite)
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
    subprocess.run(["systemctl", "--user", "restart", "syncmaison.service"], check=False)
    print(__version__)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "installer":
        installer(Path(sys.argv[2]))
    else:
        print(T("usage : python3 -m syncmaison.majs installer DOSSIER_CLIENT"), file=sys.stderr)
        sys.exit(2)
