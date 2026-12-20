"""Client 1.17 : coffres chiffrés de bout en bout, fichiers à la demande, synchro par morceaux, liens."""
import json
import os
import random
import secrets
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fichiers import Banc, fichiers, srv  # noqa: E402
from syncmaison import coffre  # noqa: E402
from syncmaison import api as module_api  # noqa: E402

coffre.SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}  # plus rapide pour les tests (le vrai : 2^17)


class TestFormat(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name)
        self.cle = coffre.CleCoffre(secrets.token_bytes(32))

    def tearDown(self):
        self.tmp.cleanup()

    def aller_retour(self, donnees: bytes) -> bytes:
        (self.t / "a").write_bytes(donnees)
        ident = self.cle.ident("Impôts/2025.pdf")
        self.cle.chiffrer(self.t / "a", self.t / "c", ident)
        c = (self.t / "c").read_bytes()
        self.assertNotIn(b"Imp", c)
        self.assertGreaterEqual(len(c), coffre.ENTETE + 16 + 8 + len(donnees))
        self.cle.dechiffrer(self.t / "c", self.t / "b", ident)
        return (self.t / "b").read_bytes()

    def test_tailles(self):
        rnd = random.Random(3)
        for n in (0, 1, 7, 8, 65535 - 8, 65536 - 8, 65536, 200000, 3 * 65536 + 11):
            d = bytes(rnd.getrandbits(8) for _ in range(n))
            self.assertEqual(self.aller_retour(d), d, n)

    def test_taille_cachee(self):
        self.assertEqual(coffre.padme(1000000), 1015808)
        for n in range(2, 5000):
            self.assertGreaterEqual(coffre.padme(n), n)
            self.assertLessEqual(coffre.padme(n), n * 1.13 + 2)

    def test_modifie_tronque_deplace(self):
        (self.t / "a").write_bytes(b"x" * 200000)
        ident = self.cle.ident("a.txt")
        self.cle.chiffrer(self.t / "a", self.t / "c", ident)
        c = bytearray((self.t / "c").read_bytes())
        # un octet changé
        m = bytearray(c)
        m[100] ^= 1
        (self.t / "m").write_bytes(m)
        with self.assertRaises(coffre.CoffreErreur):
            self.cle.dechiffrer(self.t / "m", self.t / "b", ident)
        # dernier morceau enlevé
        (self.t / "m").write_bytes(c[:coffre.ENTETE + (65536 + 16) * 2])
        with self.assertRaises(coffre.CoffreErreur):
            self.cle.dechiffrer(self.t / "m", self.t / "b", ident)
        # le serveur met ce fichier à la place d'un autre
        with self.assertRaises(coffre.CoffreErreur):
            self.cle.dechiffrer(self.t / "c", self.t / "b", self.cle.ident("autre.txt"))
        # mauvaise clé
        with self.assertRaises(coffre.CoffreErreur):
            coffre.CleCoffre(secrets.token_bytes(32)).dechiffrer(self.t / "c", self.t / "b", ident)

    def test_meta(self):
        ident = self.cle.ident("dossier/é.txt")
        self.assertRegex(ident, r"^[a-z2-7]{2}/[a-z2-7]{32}$")
        self.assertEqual(ident, self.cle.ident("dossier/e\u0301.txt"))  # même nom, autre forme Unicode
        s = self.cle.chiffrer_meta(ident, {"c": "dossier/é.txt", "h": "abc"})
        self.assertEqual(self.cle.dechiffrer_meta(ident, s)["h"], "abc")
        with self.assertRaises(coffre.CoffreErreur):
            self.cle.dechiffrer_meta(self.cle.ident("x"), s)

    def test_phrase_et_secours(self):
        ident, objet, k, secours = coffre.creer_coffre("Papiers", "une phrase assez longue")
        self.assertNotIn(b"Papiers", objet)
        self.assertEqual(coffre.ouvrir_coffre(ident, objet, phrase="une phrase assez longue"), k)
        self.assertEqual(coffre.ouvrir_coffre(ident, objet, secours=secours.lower().replace("-", " ")), k)
        self.assertEqual(coffre.nom_coffre(ident, objet, k), "Papiers")
        with self.assertRaises(coffre.CoffreErreur):
            coffre.ouvrir_coffre(ident, objet, phrase="mauvaise phrase!!")
        with self.assertRaises(coffre.CoffreErreur):
            coffre.ouvrir_coffre("coffre-autre", objet, phrase="une phrase assez longue")
        objet2 = coffre.changer_phrase(ident, objet, k, "nouvelle phrase longue")
        self.assertEqual(coffre.ouvrir_coffre(ident, objet2, phrase="nouvelle phrase longue"), k)
        self.assertEqual(coffre.ouvrir_coffre(ident, objet2, secours=secours), k)
        with self.assertRaises(coffre.CoffreErreur):
            coffre.creer_coffre("x", "court")


class TestCoffreSynchro(Banc):
    def test_deux_pc(self):
        api_b = self.pc["bureau"][0].api
        ident, objet, k, _s = coffre.creer_coffre("Papiers", "une phrase assez longue")
        api_b.ecrire_objet("coffres", ident, 0, objet)
        t = Path(self.tmp.name)
        sd = {}
        for n in ("bureau", "portable"):
            racine = t / n / "Coffre"
            racine.mkdir()
            a = coffre.ApiCoffre(self.pc[n][0].api, coffre.CleCoffre(k), t / n / "tmp")
            sd[n] = fichiers.SyncDossier(a, self.pc[n][0].etat, ident, racine, n)
        self.toucher(t / "bureau" / "Coffre" / "Banque" / "relevé.txt", "solde secret 1234")
        sd["bureau"].synchroniser()
        sd["portable"].synchroniser()
        self.assertEqual((t / "portable" / "Coffre" / "Banque" / "relevé.txt").read_text(), "solde secret 1234")
        # Sur le NAS : aucun nom, aucun contenu lisible.
        tout = b"".join(p.read_bytes() for p in self.cfg.stockage.rglob("*") if p.is_file())
        noms = " ".join(str(p) for p in self.cfg.stockage.rglob("*"))
        self.assertNotIn(b"solde", tout)
        self.assertNotIn("Banque", noms)
        self.assertNotIn("relev", noms)
        # Modification et suppression passent aussi.
        self.toucher(t / "portable" / "Coffre" / "Banque" / "relevé.txt", "solde 99")
        sd["portable"].synchroniser()
        sd["bureau"].synchroniser()
        self.assertEqual((t / "bureau" / "Coffre" / "Banque" / "relevé.txt").read_text(), "solde 99")
        (t / "bureau" / "Coffre" / "Banque" / "relevé.txt").unlink()
        sd["bureau"].synchroniser()
        sd["portable"].synchroniser()
        self.assertFalse((t / "portable" / "Coffre" / "Banque" / "relevé.txt").exists())
        # Conflit : on garde les deux.
        self.toucher(t / "bureau" / "Coffre" / "n.txt", "1")
        sd["bureau"].synchroniser()
        sd["portable"].synchroniser()
        self.toucher(t / "bureau" / "Coffre" / "n.txt", "bureau")
        self.toucher(t / "portable" / "Coffre" / "n.txt", "portable")
        sd["bureau"].synchroniser()
        sd["portable"].synchroniser()
        sd["bureau"].synchroniser()
        noms_b = sorted(p.name for p in (t / "bureau" / "Coffre").iterdir())
        self.assertEqual(len([x for x in noms_b if x.startswith("n")]), 2)


class TestALaDemande(Banc):
    def test_marque_ouvrir_liberer(self):
        b, p = self.pc["bureau"][0], self.pc["portable"][0]
        p.a_la_demande = True
        self.toucher(self.racine("bureau") / "film.mkv", "image" * 100)
        self.sync()
        marque = self.racine("portable") / "film.mkv.enligne"
        self.assertTrue(marque.exists())
        self.assertFalse((self.racine("portable") / "film.mkv").exists())
        self.assertEqual(json.loads(marque.read_text())["chemin"], "film.mkv")
        self.sync()  # la marque n'est pas prise pour une suppression
        self.assertTrue((self.cfg.stockage / "fichiers/documents/film.mkv").exists())
        # Modifié ailleurs : la marque suit
        self.toucher(self.racine("bureau") / "film.mkv", "autre")
        self.sync()
        self.assertEqual(json.loads(marque.read_text())["taille"], 5)
        # Ouvert : téléchargé, la marque disparaît
        p.rapatrier("film.mkv")
        self.assertEqual((self.racine("portable") / "film.mkv").read_text(), "autre")
        self.assertFalse(marque.exists())
        self.sync()
        self.assertTrue((self.cfg.stockage / "fichiers/documents/film.mkv").exists())
        # Libéré : la marque revient, rien n'est supprimé sur le serveur
        self.assertTrue(p.liberer("film.mkv"))
        self.sync()
        self.assertTrue(marque.exists())
        self.assertTrue((self.racine("bureau") / "film.mkv").exists())
        # Marque effacée = fichier supprimé partout (comme OneDrive)
        marque.unlink()
        self.sync("portable", "bureau")
        self.assertFalse((self.racine("bureau") / "film.mkv").exists())

    def test_modifie_non_envoye_pas_libere(self):
        p = self.pc["portable"][0]
        self.toucher(self.racine("portable") / "a.txt", "1")
        self.sync("portable")
        self.toucher(self.racine("portable") / "a.txt", "2")
        self.assertFalse(p.liberer("a.txt"))
        self.assertEqual((self.racine("portable") / "a.txt").read_text(), "2")


class TestMorceauxClient(Banc):
    def test_envoi_et_reception_par_morceaux(self):
        rnd = random.Random(5)
        gros = self.racine("bureau") / "disque.img"
        gros.write_bytes(bytes(rnd.getrandbits(8) for _ in range(6 * 1024 * 1024)))
        self.sync()
        self.assertEqual((self.racine("portable") / "disque.img").read_bytes(), gros.read_bytes())
        d = bytearray(gros.read_bytes())
        d[3 * 1024 * 1024 + 5] ^= 0xFF
        gros.write_bytes(bytes(d))
        os.utime(gros, (time.time() - 100, time.time() - 100))
        envois, plages = [], []
        vrai_put = module_api.requests.Session.put
        vrai_get = module_api.requests.Session.get

        def put(s, url, *a, **k):
            envois.append((url, len(k.get("data") or b"")))
            return vrai_put(s, url, *a, **k)

        def get(s, url, *a, **k):
            if (k.get("headers") or {}).get("Range"):
                plages.append(k["headers"]["Range"])
            return vrai_get(s, url, *a, **k)
        with mock.patch.object(module_api.requests.Session, "put", put), \
                mock.patch.object(module_api.requests.Session, "get", get):
            self.sync()
        self.assertTrue(envois[0][0].endswith("/delta"), envois)
        self.assertLess(envois[0][1], 1024 * 1024 + 1000)
        self.assertEqual(plages, [f"bytes={3 * 1024 * 1024}-{4 * 1024 * 1024 - 1}"])
        self.assertEqual((self.racine("portable") / "disque.img").read_bytes(), bytes(d))


class TestLienCoffre(Banc):
    def test_lien_chiffre(self):
        api_b = self.pc["bureau"][0].api
        ident, objet, k, _s = coffre.creer_coffre("Papiers", "une phrase assez longue")
        api_b.ecrire_objet("coffres", ident, 0, objet)
        t = Path(self.tmp.name)
        racine = t / "bureau" / "Coffre"
        racine.mkdir()
        a = coffre.ApiCoffre(api_b, coffre.CleCoffre(k), t / "tmp")
        self.toucher(racine / "passeport.pdf", "PDF secret")
        fichiers.SyncDossier(a, self.pc["bureau"][0].etat, ident, racine, "bureau").synchroniser()
        d = a.creer_lien(ident, "passeport.pdf", jours=1)
        url, fragment = d["url"].split("#")
        q = dict(x.split("=", 1) for x in fragment.split("&"))
        self.assertEqual(coffre.deb64(q["n"]).decode(), "passeport.pdf")
        import urllib.request
        chemin = "/" + url.split("/", 3)[3]
        base = f"http://127.0.0.1:{self.serveur.server_address[1]}"
        infos = json.loads(urllib.request.urlopen(base + chemin + "/infos").read())
        self.assertEqual(infos["nom"], "")  # le serveur ne connaît pas le nom
        brut = urllib.request.urlopen(f"{base}{chemin}/fichier?t={infos['ticket']}").read()
        (t / "lien.c").write_bytes(brut)
        coffre.dechiffrer_avec_cle(t / "lien.c", t / "lien.pdf", coffre.deb64(q["k"]))
        self.assertEqual((t / "lien.pdf").read_text(), "PDF secret")


if __name__ == "__main__":
    unittest.main()
