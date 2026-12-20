"""Plusieurs utilisateurs : chacun son dossier dans « synchronisation », rien de partagé."""
import base64
import json
import sys
import tempfile
import threading
import tomllib
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ICI = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ICI / "serveur"))

import syncmaison_serveur as srv  # noqa: E402


class TestUtilisateurs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.t = Path(self.tmp.name)
        cfg = srv.Config(None)
        cfg.adresse, cfg.port = "127.0.0.1", 0
        cfg.stockage = t / "nas" / "ancien dossier"
        cfg.racine = t / "nas" / "synchronisation"
        cfg.base = t / "pi" / "etat.db"
        cfg.appareils = t / "pi" / "appareils.json"
        cfg.tri = False
        self.cfg = cfg
        self.j_principal = srv.ajouter_appareil(cfg, "pc-bureau")
        srv.ajouter_utilisateur(cfg, "marie")
        self.j_marie = srv.ajouter_appareil(cfg, "pc-marie", "marie")
        self.serveur = srv.creer_serveur(cfg)
        threading.Thread(target=self.serveur.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.serveur.server_address[1]}"

    def tearDown(self):
        self.serveur.shutdown()
        self.serveur.server_close()
        self.tmp.cleanup()

    def req(self, jeton, methode, chemin, corps=None, entetes=None, basic=False):
        h = dict(entetes or {})
        if basic:
            h["Authorization"] = "Basic " + base64.b64encode(f"x:{jeton}".encode()).decode()
        else:
            h["Authorization"] = f"Bearer {jeton}"
        r = urllib.request.Request(self.url + chemin, data=corps, method=methode, headers=h)
        try:
            with urllib.request.urlopen(r) as rep:
                return rep.status, rep.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_dossiers_separes(self):
        self.assertTrue((self.cfg.racine / "marie").is_dir())
        s, d = self.req(self.j_marie, "GET", "/api/moi")
        self.assertEqual(json.loads(d)["utilisateur"], "marie")
        s, d = self.req(self.j_principal, "GET", "/api/moi")
        self.assertEqual(json.loads(d)["utilisateur"], "principal")
        # Un fichier de Marie va dans synchronisation/marie, invisible pour le propriétaire
        s, _ = self.req(self.j_marie, "PUT", "/api/dossiers/documents/fichier?chemin=secret.txt&base=0&mtime=1",
                        b"a moi", {"Content-Length": "5"})
        self.assertEqual(s, 200)
        self.assertTrue((self.cfg.racine / "marie/fichiers/documents/secret.txt").exists())
        self.assertFalse((self.cfg.stockage / "fichiers/documents/secret.txt").exists())
        _, d = self.req(self.j_principal, "GET", "/api/dossiers/documents/changements?depuis=0")
        self.assertNotIn("secret.txt", d.decode())
        _, d = self.req(self.j_marie, "GET", "/api/dossiers/documents/changements?depuis=0")
        self.assertIn("secret.txt", d.decode())
        s, _ = self.req(self.j_principal, "GET", "/api/dossiers/documents/fichier?chemin=secret.txt")
        self.assertEqual(s, 404)
        self.assertTrue((self.t / "pi" / "utilisateurs" / "marie.db").exists())

    def test_presse_papier_et_contacts_separes(self):
        self.serveur.espaces.pour_utilisateur("marie")[0].ecrire_objet(
            "presse-papier", "dernier", 0, b"texte de marie", "pc-marie")
        self.assertIsNone(self.serveur.depot.lire_objet("presse-papier", "dernier"))
        vcf = b"BEGIN:VCARD\r\nVERSION:3.0\r\nUID:1\r\nFN:Ami de Marie\r\nEND:VCARD\r\n"
        s, d = self.req(self.j_marie, "PROPFIND", "/dav/", None, {"Depth": "1"}, basic=True)
        self.assertEqual(s, 207)  # crée ses carnets par défaut
        s, _ = self.req(self.j_marie, "PUT", "/dav/contacts/1.vcf", vcf,
                        {"Content-Type": "text/vcard"}, basic=True)
        self.assertIn(s, (201, 204))
        self.assertTrue((self.cfg.racine / "marie" / srv.DAV_DOSSIER / "contacts" / "1.vcf").exists())
        s, _ = self.req(self.j_principal, "GET", "/dav/contacts/1.vcf", basic=True)
        self.assertEqual(s, 404)

    def test_code_de_jumelage_pour_un_utilisateur(self):
        code = srv.creer_code(self.cfg, "telephone-marie", "marie")
        r = urllib.request.Request(self.url + "/api/appairage", method="POST",
                                   data=json.dumps({"code": code}).encode(),
                                   headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(r) as rep:
            jeton = json.loads(rep.read())["jeton"]
        _, d = self.req(jeton, "GET", "/api/moi")
        self.assertEqual(json.loads(d)["utilisateur"], "marie")
        # La Console Pi lit appareils.json : il garde sa forme (nom en texte)
        self.assertTrue(all(isinstance(v, str) for v in srv.lire_appareils(self.cfg.appareils).values()))

    def test_nouvelle_cle_par_code(self):
        code = srv.creer_code(self.cfg, "pc-marie", remplacer=True)
        self.assertEqual(self.req(self.j_marie, "GET", "/api/moi")[0], 200)  # l'ancienne marche encore
        sys.path.insert(0, str(ICI / "client"))
        from syncmaison.api import Api, analyser_jumelage, est_code
        lien = f"{self.url}/relier#c={code}&l=127.0.0.1:1"
        c, serveur, locale = analyser_jumelage(lien)
        self.assertEqual((c, serveur, locale), (code, self.url, "127.0.0.1:1"))
        self.assertTrue(est_code(c))
        self.assertFalse(est_code(self.j_marie))
        d = Api(serveur, "", 15).appairer(c)
        self.assertEqual((d["appareil"], d["utilisateur"]), ("pc-marie", "marie"))
        self.assertEqual(self.req(self.j_marie, "GET", "/api/moi")[0], 401)  # l'ancienne ne marche plus
        _, m = self.req(d["jeton"], "GET", "/api/moi")
        self.assertEqual(json.loads(m)["utilisateur"], "marie")
        with self.assertRaises(RuntimeError):  # une seule fois
            Api(serveur, "", 15).appairer(c)
        with self.assertRaises(SystemExit):
            srv.creer_code(self.cfg, "inconnu", remplacer=True)

    def test_reglage_tri_par_utilisateur(self):
        _, d = self.req(self.j_marie, "GET", "/api/reglages")
        self.assertEqual(json.loads(d)["tri"], "pays")
        s, d = self.req(self.j_marie, "PUT", "/api/reglages", json.dumps({"tri": "region"}).encode(),
                        {"Content-Type": "application/json"})
        self.assertEqual((s, json.loads(d)["tri"]), (200, "region"))
        self.assertEqual(json.loads(self.req(self.j_principal, "GET", "/api/reglages")[1])["tri"], "pays")
        s, _ = self.req(self.j_principal, "PUT", "/api/reglages", b'{"tri": "n importe"}')
        self.assertEqual(s, 400)

    def test_page_relier(self):
        with urllib.request.urlopen(self.url + "/relier") as r:
            page = r.read().decode()
            self.assertEqual(r.headers["Cache-Control"], "no-store")
        self.assertIn("intent://relier?", page)
        self.assertIn("io.github.syncmaison.android", page)

    def test_refus(self):
        with self.assertRaises(SystemExit):
            srv.ajouter_utilisateur(self.cfg, "marie")
        with self.assertRaises(SystemExit):
            srv.ajouter_utilisateur(self.cfg, "principal")
        with self.assertRaises(SystemExit):
            srv.ajouter_utilisateur(self.cfg, "../x")
        with self.assertRaises(SystemExit):
            srv.ajouter_appareil(self.cfg, "pc-x", "inconnu")

    def test_demenager(self):
        self.serveur.shutdown()
        self.serveur.server_close()
        (self.cfg.stockage / "fichiers" / "images" / "photo.jpg").write_bytes(b"jpg")
        conf = self.t / "serveur.toml"
        conf.write_text(f'# mon réglage\nport = 8770\nstockage = "{self.cfg.stockage}"\n')
        piadmin = self.t / "piadmin.toml"
        piadmin.write_text('adresse = "127.0.0.1"\n\n[liens]\nplex = "http://x"\n')
        ancien = self.cfg.stockage
        lignes = srv.demenager_principal(self.cfg, str(conf), piadmin, service=False)
        nouveau = self.cfg.racine / "principal"
        self.assertFalse(ancien.exists())
        self.assertEqual((nouveau / "fichiers/images/photo.jpg").read_bytes(), b"jpg")
        self.assertTrue((self.cfg.racine / "marie").is_dir())
        self.assertIn("# mon réglage", conf.read_text())
        self.assertEqual(srv.Config(str(conf)).stockage, nouveau)
        p = tomllib.loads(piadmin.read_text())
        self.assertEqual(p["mises_a_jour"][0], str(nouveau / "fichiers/documents/Mises à jour Pi"))
        self.assertEqual(p["liens"]["plex"], "http://x")
        self.assertTrue(lignes)
        # Une 2e fois : refus, rien ne bouge
        with self.assertRaises(SystemExit):
            srv.demenager_principal(srv.Config(str(conf)), str(conf), piadmin, service=False)
        self.redemarrer()

    def test_demenager_avec_liste_existante(self):
        self.serveur.shutdown()
        self.serveur.server_close()
        conf = self.t / "serveur.toml"
        conf.write_text(f'stockage = "{self.cfg.stockage}"\n')
        piadmin = self.t / "piadmin.toml"
        piadmin.write_text(f'mises_a_jour = [\n  "{self.cfg.stockage}/fichiers/telechargements",\n]\n')
        srv.demenager_principal(self.cfg, str(conf), piadmin, service=False)
        p = tomllib.loads(piadmin.read_text())
        self.assertEqual(p["mises_a_jour"], [str(self.cfg.racine / "principal/fichiers/telechargements")])
        self.redemarrer()

    def redemarrer(self):  # pour tearDown
        self.serveur = srv.creer_serveur(self.cfg)
        threading.Thread(target=self.serveur.serve_forever, daemon=True).start()


if __name__ == "__main__":
    unittest.main()
