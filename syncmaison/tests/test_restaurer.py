"""Remettre un dossier comme il était à une date (1.20) : rien n'est perdu, les PC reçoivent l'ancien contenu."""
import json
import sys
import time
import unittest
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fichiers import Banc, srv  # noqa: E402


class TestRestaurer(Banc):
    def test_remettre_comme_avant(self):
        r = self.racine("bureau")
        self.toucher(r / "a.txt", "bon A")
        self.toucher(r / "b.txt", "bon B")
        self.toucher(r / "c.txt", "bon C")
        self.sync("bureau", "portable")
        time.sleep(0.05)
        moment = time.time()
        time.sleep(0.05)
        # « rançongiciel » : modifie A, supprime B, crée un fichier nouveau
        self.toucher(r / "a.txt", "CHIFFRÉ")
        (r / "b.txt").unlink()
        self.toucher(r / "LISEZMOI.txt", "payez")
        self.sync("bureau", "portable")
        self.assertEqual((self.racine("portable") / "a.txt").read_text(), "CHIFFRÉ")
        self.assertFalse((self.racine("portable") / "b.txt").exists())

        depot = self.serveur.espaces.principal[0]
        essai = depot.restaurer("documents", moment, essai=True)
        self.assertEqual((essai["a_remettre"], essai["nouveaux"]), (2, 1))
        bilan = depot.restaurer("documents", moment, retirer_nouveaux=True)
        self.assertEqual((bilan["remis"], bilan["retires"]), (2, 1))
        self.sync("portable", "bureau")
        for n in ("bureau", "portable"):
            self.assertEqual((self.racine(n) / "a.txt").read_text(), "bon A")
            self.assertEqual((self.racine(n) / "b.txt").read_text(), "bon B")
            self.assertEqual((self.racine(n) / "c.txt").read_text(), "bon C")
            self.assertFalse((self.racine(n) / "LISEZMOI.txt").exists())
        # rien de perdu : la version « CHIFFRÉ » et LISEZMOI sont gardées sur le NAS
        gardes = [p.read_text() for p in self.cfg.stockage.rglob("*") if p.is_file() and p.suffix != ".db"]
        self.assertIn("CHIFFRÉ", gardes)
        self.assertIn("payez", gardes)
        # Deuxième fois : plus rien à faire
        self.assertEqual(depot.restaurer("documents", moment, essai=True)["a_remettre"], 0)

    def test_ancien_historique_repris(self):
        """Versions gardées avant la 1.20 : reprises au démarrage."""
        d = self.cfg.stockage / "versions" / "documents" / "x"
        d.mkdir(parents=True)
        (d / "note.txt.20261201-101500").write_text("vieux")
        (self.cfg.stockage / "versions" / "documents" / "ab").mkdir()
        (self.cfg.stockage / "versions" / "documents" / "ab" / ("c" * 32 + ".20261201-101500")).write_text("chiffré")
        depot = srv.Depot(self.cfg)
        depot.db.execute("DELETE FROM reglages WHERE cle='historique_importe'")
        depot.db.execute("DELETE FROM historique")
        depot._importer_historique()
        lignes = [dict(x) for x in depot.db.execute("SELECT * FROM historique")]
        self.assertEqual([x["chemin"] for x in lignes], ["x/note.txt"])

    def test_api(self):
        r = self.racine("bureau")
        self.toucher(r / "a.txt", "un")
        self.sync("bureau")
        moment = time.time()
        time.sleep(0.05)
        self.toucher(r / "a.txt", "deux")
        self.sync("bureau")
        base = f"http://127.0.0.1:{self.serveur.server_address[1]}"
        jeton = self.pc["bureau"][0].api.session.headers["Authorization"][7:]

        def req(chemin, corps=None):
            q = urllib.request.Request(base + chemin, data=json.dumps(corps).encode() if corps else None,
                                       headers={"Authorization": "Bearer " + jeton,
                                                "Content-Type": "application/json"},
                                       method="POST" if corps else "GET")
            return json.loads(urllib.request.urlopen(q).read())
        self.assertEqual(req(f"/api/restaurer?dossier=documents&quand={moment}")["a_remettre"], 1)
        req("/api/restaurer", {"dossier": "documents", "quand": moment})
        for _ in range(50):
            e = req("/api/restaurer/etat")
            if e["etat"] != "en_cours":
                break
            time.sleep(0.05)
        self.assertEqual(e["etat"], "fini")
        self.assertEqual(e["bilan"]["remis"], 1)
        self.sync("bureau")
        self.assertEqual((r / "a.txt").read_text(), "un")


if __name__ == "__main__":
    unittest.main()
