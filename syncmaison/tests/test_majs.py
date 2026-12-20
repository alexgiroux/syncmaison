"""Mises à jour : le Pi sert le zip déposé sur le NAS, le PC s'installe tout seul."""
import os
import zipfile
from pathlib import Path

from tests.test_fichiers import Banc, ICI
from syncmaison import majs


def faire_zip(dest: Path, version_pc: str, code_android: int):
    with zipfile.ZipFile(dest, "w") as z:
        for p in (ICI / "client").rglob("*"):
            if p.is_file() and "__pycache__" not in p.parts:
                contenu = p.read_bytes()
                if p.name == "__init__.py" and p.parent.name == "syncmaison":
                    contenu = f'__version__ = "{version_pc}"\n'.encode()
                z.writestr("syncmaison/" + p.relative_to(ICI).as_posix(), contenu)
        z.writestr("syncmaison/serveur/syncmaison_serveur.py", "# serveur\n")
        z.writestr("syncmaison/android/AndroidManifest.xml",
                   f'<manifest android:versionCode="{code_android}" android:versionName="{version_pc}"/>')
        z.writestr("syncmaison/android/SyncMaison.apk", b"APK" * 1000)


class TestMajs(Banc):
    def test_pc_et_android(self):
        api = self.pc["bureau"][0].api
        self.assertIsNone(api.mises_a_jour()["pc"])
        d = self.cfg.stockage / "fichiers" / "documents" / "Mises à jour Pi"
        d.mkdir(parents=True)
        faire_zip(d / "syncmaison-vieux.zip", "1.0.0", 1)
        faire_zip(self.cfg.stockage / "fichiers" / "telechargements" / "syncmaison.zip", "9.9.9", 99)
        infos = api.mises_a_jour()
        self.assertEqual(infos["pc"]["version"], "9.9.9")
        self.assertEqual(infos["android"], {"version": "9.9.9", "code": 99})
        self.assertEqual(majs.nouvelle_version(api), "9.9.9")
        t = Path(self.tmp.name)
        api.telecharger_maj("android", t / "a.apk")
        self.assertEqual((t / "a.apk").read_bytes(), b"APK" * 1000)

        # Installation dans un faux dossier personnel ; pkexec et systemctl sont simulés.
        faux = t / "faux-bin"
        faux.mkdir()
        for nom in ("pkexec", "systemctl"):
            (faux / nom).write_text(f'#!/bin/sh\necho "{nom} $@" >> {t}/appels.txt\n')
            (faux / nom).chmod(0o755)
        maison = t / "maison"
        maison.mkdir()
        ancien = dict(os.environ)
        os.environ.update(HOME=str(maison), PATH=f"{faux}:{os.environ['PATH']}")
        try:
            v = majs.telecharger_et_installer(api)
        finally:
            os.environ.clear()
            os.environ.update(ancien)
        self.assertEqual(v, "9.9.9")
        installe = (maison / ".local/lib/syncmaison/syncmaison/__init__.py").read_text()
        self.assertIn("9.9.9", installe)
        self.assertTrue((maison / ".local/bin/syncmaison").exists())
        self.assertIn("restart syncmaison.service", (t / "appels.txt").read_text())
