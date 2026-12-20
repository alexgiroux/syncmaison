"""Presse-papier partagé : deux PC passent par le vrai serveur (texte chiffré, attente longue)."""
import json
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from syncmaison import presse_papier
from tests.test_fichiers import Banc


class TestPressePapier(Banc):
    def creer(self, n):
        api = self.pc[n][0].api
        with mock.patch.object(presse_papier, "cle_chiffrement", self.cle):
            return presse_papier.SyncPressePapier(api, "phrase", n, Path(self.tmp.name) / n / "pp")

    def setUp(self):
        super().setUp()
        from cryptography.fernet import Fernet
        k = Fernet.generate_key()
        self.cle = lambda _p: Fernet(k)
        self.a, self.b = self.creer("bureau"), self.creer("portable")

    def copier(self, pp, texte):
        p = pp.dossier / "local.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"texte": texte}))
        time.sleep(0.01)

    def test_copier_ici_coller_la_bas(self):
        mt = []
        self.copier(self.a, "ancien")
        self.assertFalse(self.a.regarder_local(mt))  # le contenu du démarrage n'est pas envoyé
        self.assertIsNone(self.b.recevoir(0))  # premier contact du portable : rien d'écrit
        self.copier(self.a, "Bonjour de Marie é")
        self.assertTrue(self.a.regarder_local(mt))
        self.assertEqual(self.b.recevoir(0), "Bonjour de Marie é")
        self.assertEqual(json.loads((self.b.dossier / "distant.json").read_text())["de"], "bureau")
        # Le PC qui a copié ne se renvoie pas son propre texte.
        self.a.version = 0
        self.assertIsNone(self.a.recevoir(0))
        # Le portable colle le texte reçu : son extension réécrit local.json, mais rien n'est renvoyé.
        mtb = []
        self.b.regarder_local(mtb)
        self.copier(self.b, "Bonjour de Marie é")
        self.assertFalse(self.b.regarder_local(mtb))
        # Le Pi ne voit que du texte chiffré.
        brut = self.serveur.depot.lire_objet("presse-papier", "dernier")["contenu"]
        self.assertNotIn("Bonjour", brut)

    def test_premiere_copie_apres_ouverture_de_session(self):
        mt = []
        self.assertFalse(self.a.regarder_local(mt))  # pas encore de local.json
        self.b.recevoir(0)
        self.copier(self.a, "première copie")
        self.assertTrue(self.a.regarder_local(mt))
        self.assertEqual(self.b.recevoir(0), "première copie")

    def test_attente_longue_reveillee(self):
        self.b.recevoir(0)
        recu = []
        t = threading.Thread(target=lambda: recu.append(self.b.recevoir(20)))
        debut = time.time()
        t.start()
        time.sleep(0.5)
        mt = []
        self.copier(self.a, "x")
        self.a.regarder_local(mt)
        self.copier(self.a, "vite")
        self.a.regarder_local(mt)
        t.join(15)
        self.assertEqual(recu, ["vite"])
        self.assertLess(time.time() - debut, 8)


if __name__ == "__main__":
    unittest.main()


class TestAdb(unittest.TestCase):
    def test_permission_donnee_a_chaque_appareil(self):
        from types import SimpleNamespace
        from syncmaison import android_adb
        appels = []

        def lancer(cmd, **_):
            appels.append(cmd)
            if cmd[-4:] == ["settings", "get", "secure", "enabled_accessibility_services"]:
                return SimpleNamespace(returncode=0, stderr="", stdout="com.autre/.Service\n")
            if cmd[1:] == ["devices", "-l"]:
                return SimpleNamespace(returncode=0, stderr="", stdout="List of devices attached\n"
                                       "R5CX1 device usb:1 product:x model:SM_S948W device:y\n"
                                       "R9TAB unauthorized usb:2\n")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        self.assertEqual(android_adb.main(lancer, lambda _n: "/usr/bin/adb"), 0)
        self.assertIn(["/usr/bin/adb", "-s", "R5CX1", "shell", "pm", "grant", android_adb.PAQUET,
                       "android.permission.READ_LOGS"], appels)
        self.assertFalse(any("R9TAB" in c for c in appels))
        self.assertIn(["/usr/bin/adb", "-s", "R5CX1", "shell", "settings", "put", "secure",
                       "enabled_accessibility_services", "com.autre/.Service:" + android_adb.SERVICE_ACCESSIBILITE],
                      appels)

    def test_sans_adb(self):
        from syncmaison import android_adb
        self.assertEqual(android_adb.main(lambda *a, **k: None, lambda _n: None), 1)
