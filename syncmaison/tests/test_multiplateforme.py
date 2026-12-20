"""Serveur sur Windows/macOS : noms de fichiers, HTTPS maison, page d'administration, app web, profil Apple."""
import json
import plistlib
import ssl
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ICI = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ICI / "serveur"))

import syncmaison_serveur as srv  # noqa: E402

try:
    import cryptography  # noqa: F401
    CRYPTO = True
except ImportError:
    CRYPTO = False


class TestNomsWindows(unittest.TestCase):
    def test_caracteres_interdits(self):
        with mock.patch.object(srv, "SYSTEME", "windows"):
            self.assertEqual(srv.sur_disque("Notes/réunion 10:30?.txt"),
                             "Notes/réunion 10\uf03a30\uf03f.txt")
            self.assertEqual(srv.sur_disque("dossier./CON.txt"), "dossier\uf02e/\uf043ON.txt")
            self.assertEqual(srv.sur_disque("normal/fichier.txt"), "normal/fichier.txt")

    def test_rien_ne_change_ailleurs(self):
        with mock.patch.object(srv, "SYSTEME", "linux"):
            self.assertEqual(srv.sur_disque("a:b?.txt"), "a:b?.txt")

    def test_chemins_par_defaut(self):
        with mock.patch.object(srv, "SYSTEME", "windows"), \
                mock.patch.dict("os.environ", {"LOCALAPPDATA": "C:/Users/x/AppData/Local"}):
            self.assertEqual(srv.dossier_systeme().parts[-2:], ("SyncMaison", "Serveur"))
        with mock.patch.object(srv, "SYSTEME", "mac"):
            self.assertIn("Application Support", str(srv.dossier_systeme()))
            self.assertEqual(srv.stockage_defaut().parent.name, "synchronisation")


class Base(unittest.TestCase):
    tls = ""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        cfg = srv.Config(None)
        cfg.adresse, cfg.port = "127.0.0.1", 0
        cfg.stockage = t / "fichiers" / "synchronisation" / "moi"
        cfg.racine = cfg.stockage.parent
        cfg.utilisateur_principal = "moi"
        cfg.base = t / "etat" / "etat.db"
        cfg.appareils = t / "etat" / "appareils.json"
        cfg.tri = False
        cfg.tls = self.tls
        self.cfg = cfg
        self.jeton = srv.ajouter_appareil(cfg, "iphone")
        self.serveur = srv.creer_serveur(cfg)
        threading.Thread(target=self.serveur.serve_forever, daemon=True).start()
        schema = "https" if cfg.certificat else "http"
        self.url = f"{schema}://127.0.0.1:{self.serveur.server_address[1]}"
        self.ctx = None
        if cfg.ca:
            self.ctx = ssl.create_default_context(cafile=str(cfg.ca))
            self.ctx.check_hostname = True

    def tearDown(self):
        self.serveur.shutdown()
        self.serveur.server_close()
        self.tmp.cleanup()

    def req(self, methode, chemin, corps=None, entetes=None, jeton=True):
        h = dict(entetes or {})
        if jeton:
            h["Authorization"] = f"Bearer {self.jeton if jeton is True else jeton}"
        r = urllib.request.Request(self.url + chemin, data=corps, method=methode, headers=h)
        try:
            with urllib.request.urlopen(r, context=self.ctx) as rep:
                return rep.status, rep.read(), rep.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers


class TestSecurite(Base):
    def test_entetes(self):
        s, _, h = self.req("GET", "/api/moi")
        self.assertEqual(s, 200)
        self.assertEqual(h["X-Content-Type-Options"], "nosniff")
        self.assertEqual(h["Referrer-Policy"], "no-referrer")

    def test_http_refuse_hors_maison(self):
        with mock.patch.object(srv.Gestionnaire, "_a_la_maison", return_value=False):
            s, d, _ = self.req("GET", "/api/moi")
        self.assertEqual(s, 403)
        self.assertIn("HTTPS", json.loads(d)["erreur"])

    def test_trop_de_mauvaises_cles(self):
        srv.Gestionnaire.echecs.clear()
        for _ in range(30):
            self.assertEqual(self.req("GET", "/api/moi", jeton="mauvais")[0], 401)
        self.assertEqual(self.req("GET", "/api/moi")[0], 429)  # même la bonne clé attend
        srv.Gestionnaire.echecs.clear()
        self.assertEqual(self.req("GET", "/api/moi")[0], 200)

    def test_admin_secret_obligatoire(self):
        s, d, h = self.req("GET", "/admin", jeton=False)
        self.assertEqual(s, 200)
        self.assertIn(srv.SECRET_ADMIN.encode(), d)
        self.assertEqual(self.req("GET", "/admin/etat", jeton=False)[0], 403)
        s, d, _ = self.req("GET", "/admin/etat", entetes={"X-Admin": srv.SECRET_ADMIN}, jeton=False)
        self.assertEqual(json.loads(d)["appareils"], [{"nom": "iphone", "utilisateur": "moi"}])

    def test_admin_refuse_autre_hote(self):  # protège contre le « DNS rebinding »
        s, _, _ = self.req("GET", "/admin", entetes={"Host": "pirate.example"}, jeton=False)
        self.assertEqual(s, 404)

    def test_admin_code_et_retirer(self):
        h = {"X-Admin": srv.SECRET_ADMIN, "Content-Type": "application/json"}
        s, d, _ = self.req("POST", "/admin/code", json.dumps({"nom": "mac-marie"}).encode(), h, jeton=False)
        r = json.loads(d)
        self.assertEqual(s, 200)
        self.assertIn("/relier#c=" + r["code"], r["lien"])
        self.assertTrue(r["qr"].startswith("<svg"))
        s, d, _ = self.req("POST", "/admin/retirer", json.dumps({"nom": "iphone"}).encode(), h, jeton=False)
        self.assertTrue(json.loads(d)["ok"])
        self.assertEqual(self.req("GET", "/api/moi")[0], 401)


class TestAppWeb(Base):
    def test_pages(self):
        s, d, h = self.req("GET", "/app", jeton=False)
        self.assertEqual(s, 200)
        self.assertIn(b"apple-mobile-web-app-capable", d)
        self.assertIn("connect-src 'self'", h["Content-Security-Policy"])
        self.assertEqual(self.req("GET", "/app/icone.png", jeton=False)[0], 200)
        self.assertEqual(self.req("GET", "/app/../serveur.toml", jeton=False)[0], 404)

    def test_profil_apple_usage_unique(self):
        s, d, _ = self.req("POST", "/api/profil-apple")
        url = json.loads(d)["url"]
        s, d, h = self.req("GET", url, jeton=False)
        self.assertEqual(s, 200)
        self.assertEqual(h["Content-Type"], "application/x-apple-aspen-config")
        p = plistlib.loads(d)
        types = {c["PayloadType"]: c for c in p["PayloadContent"]}
        self.assertEqual(types["com.apple.carddav.account"]["CardDAVPassword"], self.jeton)
        self.assertEqual(types["com.apple.caldav.account"]["CalDAVPrincipalURL"], "/dav/")
        self.assertTrue(types["com.apple.webClip.managed"]["URL"].endswith("/app#j=" + self.jeton))
        self.assertEqual(self.req("GET", url, jeton=False)[0], 404)  # une seule fois


@unittest.skipUnless(CRYPTO, "module cryptography absent")
class TestHttpsMaison(Base):
    tls = "auto"

    def test_certificat_et_empreinte(self):
        self.assertTrue(self.url.startswith("https://"))
        s, d, _ = self.req("GET", "/api/certificat", jeton=False)  # vérifié avec le certificat racine maison
        r = json.loads(d)
        self.assertEqual(r["empreinte"], srv.empreinte_serveur(self.cfg))
        self.assertIn("BEGIN CERTIFICATE", r["ca"])
        self.assertEqual(self.req("GET", "/api/moi")[0], 200)

    def test_pas_refait_a_chaque_demarrage(self):
        avant = Path(self.cfg.certificat).read_bytes()
        emp = srv.empreinte_serveur(self.cfg)
        srv.preparer_tls(self.cfg)
        self.assertEqual(Path(self.cfg.certificat).read_bytes(), avant)
        self.assertEqual(srv.empreinte_serveur(self.cfg), emp)

    def test_lien_de_jumelage_avec_empreinte(self):
        h = {"X-Admin": srv.SECRET_ADMIN, "Content-Type": "application/json"}
        s, d, _ = self.req("POST", "/admin/code", json.dumps({"nom": "pc"}).encode(), h, jeton=False)
        self.assertTrue(json.loads(d)["lien"].endswith("&e=" + srv.empreinte_serveur(self.cfg)))

    def test_profil_contient_le_certificat(self):
        s, d, _ = self.req("POST", "/api/profil-apple")
        p = plistlib.loads(self.req("GET", json.loads(d)["url"], jeton=False)[1])
        racine = [c for c in p["PayloadContent"] if c["PayloadType"] == "com.apple.security.root"][0]
        self.assertEqual(racine["PayloadContent"], ssl.PEM_cert_to_DER_cert(self.cfg.ca.read_text()))


if __name__ == "__main__":
    unittest.main()
