"""1.21 : les apps trouvent le serveur sur le réseau de la maison (UDP)."""
import random
import sys
import tempfile
import time
import unittest
from pathlib import Path

ICI = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ICI / "serveur"))
sys.path.insert(0, str(ICI / "client"))

import syncmaison_serveur as srv  # noqa: E402
from syncmaison.api import decouvrir  # noqa: E402


class TestDecouverte(unittest.TestCase):
    def test_trouve_le_serveur(self):
        with tempfile.TemporaryDirectory() as t:
            cfg = srv.Config(None)
            cfg.port = random.randint(20000, 40000)
            cfg.stockage = Path(t)
            srv.demarrer_decouverte(cfg)
            time.sleep(0.2)
            trouves = decouvrir(1.5, port=cfg.port + 2)
            self.assertTrue(trouves)
            self.assertTrue(trouves[0]["serveur"].endswith(f":{cfg.port}"))
            self.assertIn(trouves[0]["serveur"].split("://")[0], ("http", "https"))

    def test_rien_sans_serveur(self):
        self.assertEqual(decouvrir(0.5, port=random.randint(41000, 50000)), [])


if __name__ == "__main__":
    unittest.main()
