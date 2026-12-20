"""Tests de bout en bout : un serveur + deux « PC » simulés dans des dossiers temporaires."""
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ICI = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ICI / "serveur"))
sys.path.insert(0, str(ICI / "client"))

import syncmaison_serveur as srv  # noqa: E402
from syncmaison import fichiers  # noqa: E402
from syncmaison.api import Api  # noqa: E402

fichiers.DELAI_STABLE = 0
fichiers.mettre_a_la_corbeille = lambda p: p.unlink()


class Banc(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        cfg = srv.Config(None)
        cfg.adresse, cfg.port = "127.0.0.1", 0
        cfg.stockage = t / "nas" / "ancien dossier"  # espace dans le nom
        cfg.base = t / "pi" / "etat.db"
        cfg.appareils = t / "pi" / "appareils.json"
        self.cfg = cfg
        jetons = {n: srv.ajouter_appareil(cfg, n) for n in ("bureau", "portable")}
        self.serveur = srv.creer_serveur(cfg)
        threading.Thread(target=self.serveur.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{self.serveur.server_address[1]}"
        self.pc = {}
        for n, j in jetons.items():
            racine = t / n / "Documents"
            racine.mkdir(parents=True)
            etat = fichiers.Etat(t / n / "etat.db")
            self.pc[n] = (fichiers.SyncDossier(Api(url, j), etat, "documents", racine, n), racine)

    def tearDown(self):
        self.serveur.shutdown()
        self.serveur.server_close()
        self.tmp.cleanup()

    def sync(self, *noms):
        for n in noms or ("bureau", "portable"):
            self.pc[n][0].synchroniser()

    def racine(self, n):
        return self.pc[n][1]

    def toucher(self, p: Path, texte: str):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(texte)
        Banc.horloge = getattr(Banc, "horloge", time.time() - 100000) + 10  # mtime distinct à chaque écriture
        t = Banc.horloge
        os.utime(p, (t, t))


class TestFichiers(Banc):
    def test_creation_puis_modification(self):
        self.toucher(self.racine("bureau") / "a" / "note.txt", "bonjour")
        self.sync("bureau", "portable")
        self.assertEqual((self.racine("portable") / "a" / "note.txt").read_text(), "bonjour")
        self.assertTrue((self.cfg.stockage / "fichiers/documents/a/note.txt").exists())

        self.toucher(self.racine("portable") / "a" / "note.txt", "salut")
        self.sync("portable", "bureau")
        self.assertEqual((self.racine("bureau") / "a" / "note.txt").read_text(), "salut")
        # L'ancienne version est gardée sur le NAS.
        self.assertEqual(len(list((self.cfg.stockage / "versions/documents/a").iterdir())), 1)

    def test_suppression(self):
        self.toucher(self.racine("bureau") / "x" / "y.txt", "1")
        self.sync("bureau", "portable")
        (self.racine("portable") / "x" / "y.txt").unlink()
        self.sync("portable", "bureau")
        self.assertFalse((self.racine("bureau") / "x" / "y.txt").exists())
        self.assertFalse((self.racine("bureau") / "x").exists())  # dossier vide nettoyé
        # Gardé sur le NAS dans « Fichiers supprimés », avec la même arborescence.
        garde = self.cfg.stockage / "Fichiers supprimés" / "Documents" / "x" / "y.txt"
        self.assertEqual(garde.read_text(), "1")
        # Supprimé une 2e fois avec le même nom : les deux copies restent.
        self.toucher(self.racine("bureau") / "x" / "y.txt", "2")
        self.sync("bureau", "portable")
        (self.racine("portable") / "x" / "y.txt").unlink()
        self.sync("portable", "bureau")
        noms = sorted(p.name for p in garde.parent.iterdir())
        self.assertEqual(len(noms), 2, noms)
        # Après un an, effacés pour de bon.
        import syncmaison_serveur as srv
        depot = self.serveur.depot if hasattr(self.serveur, "depot") else None
        if depot is None:
            depot = srv.Depot(self.cfg)
        depot.db.execute("UPDATE supprimes SET quand = quand - 366 * 86400")
        depot.purger_vieilles_versions()
        self.assertFalse((self.cfg.stockage / "Fichiers supprimés" / "Documents").exists())

    def test_conflit_garde_les_deux(self):
        self.toucher(self.racine("bureau") / "c.txt", "base")
        self.sync("bureau", "portable")
        self.toucher(self.racine("bureau") / "c.txt", "version bureau")
        self.toucher(self.racine("portable") / "c.txt", "version portable")
        self.sync("bureau", "portable", "bureau", "portable")
        for n in ("bureau", "portable"):
            noms = sorted(p.name for p in self.racine(n).iterdir())
            self.assertEqual(len(noms), 2, noms)
            self.assertEqual((self.racine(n) / "c.txt").read_text(), "version bureau")
            copie = [x for x in noms if "conflit portable" in x]
            self.assertEqual((self.racine(n) / copie[0]).read_text(), "version portable")

    def test_modifie_ici_supprime_ailleurs(self):
        self.toucher(self.racine("bureau") / "m.txt", "v1")
        self.sync("bureau", "portable")
        (self.racine("bureau") / "m.txt").unlink()
        self.toucher(self.racine("portable") / "m.txt", "v2")
        self.sync("bureau", "portable", "bureau")
        for n in ("bureau", "portable"):
            self.assertEqual((self.racine(n) / "m.txt").read_text(), "v2")

    def test_deuxieme_pc_avec_memes_fichiers(self):
        self.toucher(self.racine("bureau") / "pareil.txt", "même")
        self.toucher(self.racine("portable") / "pareil.txt", "même")
        self.sync("bureau", "portable", "bureau")
        self.assertEqual(sorted(p.name for p in self.racine("portable").iterdir()), ["pareil.txt"])

    def test_fichier_vide_et_ignores(self):
        self.toucher(self.racine("bureau") / "vide.txt", "")
        self.toucher(self.racine("bureau") / "film.mkv.part", "en cours")
        self.sync("bureau", "portable")
        self.assertTrue((self.racine("portable") / "vide.txt").exists())
        self.assertFalse((self.racine("portable") / "film.mkv.part").exists())

    def test_dossier_disparu_ne_supprime_rien(self):
        self.toucher(self.racine("bureau") / "important.txt", "!")
        self.sync("bureau")
        os.rename(self.racine("bureau"), str(self.racine("bureau")) + "-ailleurs")
        self.sync("bureau", "portable")
        self.assertTrue((self.racine("portable") / "important.txt").exists())

    def test_chemin_malveillant_refuse(self):
        for mauvais in ("../evasion", "/etc/passwd", "a/../../b", ".syncmaison/x"):
            with self.assertRaises(srv.CheminInvalide):
                srv.nettoyer_chemin(mauvais)

    def test_jeton_invalide(self):
        api = Api(f"http://127.0.0.1:{self.serveur.server_address[1]}", "faux")
        with self.assertRaises(RuntimeError):
            api.moi()


if __name__ == "__main__":
    unittest.main()


class TestConnexion(Banc):
    def test_maison_puis_distance(self):
        port = self.serveur.server_address[1]
        jeton = srv.ajouter_appareil(self.cfg, "test-connexion")
        # À la maison : l'adresse locale répond.
        api = Api("http://public.invalide:1", jeton, adresse_locale=f"127.0.0.1:{port}")
        self.assertEqual(api.choisir(), "maison")
        # Ailleurs : l'adresse locale ne répond pas, on passe par l'adresse publique.
        api = Api(f"http://127.0.0.1:{port}", jeton, adresse_locale="127.0.0.1:9")
        self.assertEqual(api.choisir(), "distance")
