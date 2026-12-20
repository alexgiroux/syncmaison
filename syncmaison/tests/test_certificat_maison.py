"""Le client (Linux, Windows, macOS) reconnaît le serveur par son certificat maison, reçu au jumelage."""
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ICI = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ICI / "serveur"))
sys.path.insert(0, str(ICI / "client"))

import syncmaison_serveur as srv  # noqa: E402

try:
    import cryptography  # noqa: F401
    import requests  # noqa: F401
    from syncmaison import plateforme  # noqa: E402
    from syncmaison.api import Api, analyser_lien, empreinte_pem  # noqa: E402
    OK = True
except ImportError:
    OK = False


@unittest.skipUnless(OK, "cryptography ou requests absent")
class TestCertificatMaison(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        cfg = srv.Config(None)
        cfg.adresse, cfg.port = "127.0.0.1", 0
        cfg.stockage = t / "f" / "synchronisation" / "moi"
        cfg.racine, cfg.utilisateur_principal = cfg.stockage.parent, "moi"
        cfg.base, cfg.appareils = t / "e" / "etat.db", t / "e" / "appareils.json"
        cfg.tri, cfg.tls = False, "auto"
        self.cfg = cfg
        self.serveur = srv.creer_serveur(cfg)
        threading.Thread(target=self.serveur.serve_forever, daemon=True).start()
        self.url = f"https://127.0.0.1:{self.serveur.server_address[1]}"
        self.t = t

    def tearDown(self):
        self.serveur.shutdown()
        self.serveur.server_close()
        self.tmp.cleanup()

    def test_jumelage_puis_synchro(self):
        code = srv.creer_code(self.cfg, "pc-windows")
        lien = analyser_lien(f"{self.url}/relier#c={code}&l=&e={srv.empreinte_serveur(self.cfg)}")
        api = Api(lien["serveur"], "", 10, empreinte_attendue=lien["empreinte"])
        d = api.appairer(lien["code"])
        self.assertEqual(d["appareil"], "pc-windows")
        self.assertEqual(empreinte_pem(api.ca_pem), srv.empreinte_serveur(self.cfg))
        ca = self.t / "ca.pem"
        ca.write_text(api.ca_pem)
        api2 = Api(self.url, d["jeton"], 10, ca=str(ca))
        self.assertEqual(api2.moi()["appareil"], "pc-windows")

    def test_mauvaise_empreinte_refusee(self):
        code = srv.creer_code(self.cfg, "pc")
        api = Api(self.url, "", 10, empreinte_attendue="00" * 32)
        with self.assertRaises(RuntimeError):
            api.appairer(code)
        # Le code n'a pas été envoyé : il marche encore avec la bonne empreinte.
        Api(self.url, "", 10, empreinte_attendue=srv.empreinte_serveur(self.cfg)).appairer(code)

    def test_autre_certificat_refuse(self):
        jeton = srv.ajouter_appareil(self.cfg, "pc")
        autre = srv.Config(None)
        autre.base, autre.tls = self.t / "autre" / "etat.db", "auto"
        srv.preparer_tls(autre)  # un autre serveur (ou un imposteur) avec son propre certificat
        api = Api(self.url, jeton, 5, ca=str(autre.ca))
        with self.assertRaises(Exception):
            api.moi()

    def test_noms_windows_aller_retour(self):
        for nom in ("a:b?.txt", "notes/CON.txt", "fin. ", "normal/é.txt"):
            local = plateforme.vers_local(nom, "windows")
            self.assertFalse(set('<>:"|?*') & set(local))
            self.assertEqual(plateforme.depuis_local(local, "windows"), nom)
        self.assertEqual(plateforme.vers_local("a:b", "mac"), "a:b")


if __name__ == "__main__":
    unittest.main()
