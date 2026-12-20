"""Serveur 1.18 : dossiers partagés, liens de partage, synchro par morceaux, coffres, édition à plusieurs."""
import hashlib
import json
import random
import sys
import time
import unittest
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_multiplateforme import Base, srv  # noqa: E402

MO = srv.TAILLE_BLOC


def h(d: bytes) -> str:
    return hashlib.sha256(d).hexdigest()


class Commun(Base):
    def setUp(self):
        super().setUp()
        srv.ajouter_utilisateur(self.cfg, "papa")
        self.jeton_papa = srv.ajouter_appareil(self.cfg, "tel-papa", "papa")
        srv.ajouter_utilisateur(self.cfg, "invite")
        self.jeton_invite = srv.ajouter_appareil(self.cfg, "tel-invite", "invite")

    def json(self, methode, chemin, corps=None, jeton=True, entetes=None):
        donnees = json.dumps(corps).encode() if isinstance(corps, (dict, list)) else corps
        s, d, hd = self.req(methode, chemin, donnees, entetes, jeton)
        try:
            return s, json.loads(d or b"{}"), hd
        except ValueError:
            return s, d, hd

    def envoyer(self, dossier, chemin, contenu, base=0, jeton=True, meta=None):
        e = {"X-Meta": meta} if meta else None
        return self.json("PUT", f"/api/dossiers/{dossier}/fichier?chemin={quote(chemin)}&base={base}&hash={h(contenu)}",
                         contenu, jeton, e)


class TestPartages(Commun):
    def test_dossier_partage(self):
        i = srv.creer_partage(self.cfg, "Famille", ["moi", "papa"])
        self.assertEqual(i, "partage-famille")
        s, d, _ = self.json("GET", "/api/partages")
        self.assertEqual([p["nom"] for p in d["partages"]], ["Famille"])
        s, d, _ = self.envoyer(i, "recettes/tarte.txt", b"sucre")
        self.assertEqual(s, 200)
        # Le fichier est lisible tel quel sur le NAS.
        self.assertEqual((self.cfg.racine / "Dossiers partagés" / "Famille" / "recettes" / "tarte.txt").read_bytes(),
                         b"sucre")
        s, d, _ = self.json("GET", f"/api/dossiers/{i}/changements?depuis=0", jeton=self.jeton_papa)
        self.assertEqual([e["chemin"] for e in d["entrees"]], ["recettes/tarte.txt"])
        s, d, _ = self.json("GET", f"/api/dossiers/{i}/changements?depuis=0", jeton=self.jeton_invite)
        self.assertEqual(s, 400)  # pas membre
        s, d, _ = self.json("GET", "/api/partages", jeton=self.jeton_invite)
        self.assertEqual(d["partages"], [])
        # Le dossier interne ne peut pas être touché par un appareil.
        s, _, _ = self.envoyer(i, ".syncmaison/versions/x", b"x")
        self.assertEqual(s, 400)
        # Les versions vont dans .syncmaison/
        self.envoyer(i, "recettes/tarte.txt", b"sucre et beurre", base=1)
        self.assertTrue(any((self.cfg.racine / "Dossiers partagés" / "Famille" / ".syncmaison" / "versions").rglob("*")))

    def test_noms(self):
        with self.assertRaises(ValueError):
            srv.creer_partage(self.cfg, "a/b", ["moi"])
        with self.assertRaises(ValueError):
            srv.creer_partage(self.cfg, "X", ["personne"])
        srv.creer_partage(self.cfg, "Été 2026", ["moi"])
        with self.assertRaises(ValueError):
            srv.creer_partage(self.cfg, "été 2026", ["moi"])
        self.assertIn("partage-ete-2026", srv.lire_partages(self.cfg))


class TestMorceaux(Commun):
    def test_blocs_delta_et_plage(self):
        rnd = random.Random(1)
        v1 = bytes(rnd.getrandbits(8) for _ in range(3 * MO + 500))
        s, e, _ = self.envoyer("documents", "gros.bin", v1)
        s, b, _ = self.json("GET", "/api/dossiers/documents/blocs?chemin=gros.bin")
        self.assertEqual(len(b["blocs"]), 4)
        self.assertEqual(b["blocs"][1], h(v1[MO:2 * MO])[:32])
        # On change seulement le 3e bloc et on ajoute à la fin.
        v2 = v1[:2 * MO] + b"X" * MO + v1[3 * MO:] + b"fin"
        neuf = v2[2 * MO:3 * MO]
        fin = v2[3 * MO:]
        plan = json.dumps({"taille": len(v2), "plan": [["a", 0], ["a", 1], ["n", len(neuf)], ["n", len(fin)]]}).encode()
        corps = len(plan).to_bytes(4, "big") + plan + neuf + fin
        s, d, _ = self.json("PUT", f"/api/dossiers/documents/delta?chemin=gros.bin&base={e['version']}&hash={h(v2)}",
                            corps)
        self.assertEqual(s, 200, d)
        self.assertEqual((self.cfg.stockage / "fichiers" / "documents" / "gros.bin").read_bytes(), v2)
        # Mauvaise base : conflit
        s, d, _ = self.json("PUT", f"/api/dossiers/documents/delta?chemin=gros.bin&base=1&hash={h(v2)}", corps)
        self.assertEqual(s, 409)
        # Mauvaise empreinte : refusé, rien ne change
        s, d, _ = self.json("PUT", f"/api/dossiers/documents/delta?chemin=gros.bin&base={d['actuel']['version']}"
                            f"&hash={h(b'autre')}", corps)
        self.assertEqual(s, 400)
        self.assertEqual((self.cfg.stockage / "fichiers" / "documents" / "gros.bin").read_bytes(), v2)
        # Plage (Range)
        s, d, hd = self.req("GET", "/api/dossiers/documents/fichier?chemin=gros.bin", entetes={"Range": f"bytes={MO}-{MO + 9}"})
        self.assertEqual((s, d), (206, v2[MO:MO + 10]))
        self.assertEqual(hd["Content-Range"], f"bytes {MO}-{MO + 9}/{len(v2)}")

    def test_blocs_anciens_fichiers(self):
        self.envoyer("documents", "a.txt", b"abc")
        self.serveur.depot.db.execute("UPDATE fichiers SET blocs=NULL")
        s, b, _ = self.json("GET", "/api/dossiers/documents/blocs?chemin=a.txt")
        self.assertEqual(b["blocs"], [h(b"abc")[:32]])


class TestCoffres(Commun):
    def test_coffre(self):
        s, _, _ = self.envoyer("coffre-abcdefgh12", "ab/cd", b"x")
        self.assertEqual(s, 400)  # coffre pas encore créé
        s, _, _ = self.json("PUT", "/api/objets/coffres/pas-un-coffre?base=0", b"{}")
        self.assertEqual(s, 400)
        s, _, _ = self.json("PUT", "/api/objets/coffres/coffre-abcdefgh12?base=0", b'{"v":1}')
        self.assertEqual(s, 200)
        s, d, _ = self.envoyer("coffre-abcdefgh12", "ab/cdef", b"\x00chiffre", meta="bm9tLWNoaWZmcmU")
        self.assertEqual(s, 200, d)
        s, d, _ = self.json("GET", "/api/dossiers/coffre-abcdefgh12/changements?depuis=0")
        self.assertEqual(d["entrees"][0]["meta"], "bm9tLWNoaWZmcmU")
        s, _, _ = self.envoyer("coffre-abcdefgh12", "ab/x", b"y", meta="pas valide!")
        self.assertEqual(s, 400)
        # Un coffre ne s'ouvre pas dans l'éditeur web et ne se partage pas en dossier entier
        s, _, _ = self.json("POST", "/api/edition/ouvrir", {"dossier": "coffre-abcdefgh12", "chemin": "ab/cdef"})
        self.assertEqual(s, 400)
        s, _, _ = self.json("POST", "/api/liens", {"dossier": "coffre-abcdefgh12", "dossier_entier": True})
        self.assertEqual(s, 400)
        s, d, _ = self.json("POST", "/api/liens", {"dossier": "coffre-abcdefgh12", "chemin": "ab/cdef"})
        self.assertTrue(d["chiffre"])


class TestLiens(Commun):
    def test_lien_simple(self):
        self.envoyer("documents", "photos/chat.jpg", b"miaou")
        s, d, _ = self.json("POST", "/api/liens", {"dossier": "documents", "chemin": "photos/chat.jpg", "jours": 2})
        self.assertEqual(s, 200)
        url = d["url"]
        s, i, _ = self.json("GET", url + "/infos", jeton=False)
        self.assertEqual((i["nom"], i["taille"]), ("chat.jpg", 5))
        s, f, hd = self.req("GET", f"{url}/fichier?t={i['ticket']}", jeton=False)
        self.assertEqual((s, f), (200, b"miaou"))
        self.assertIn("chat.jpg", hd["Content-Disposition"])
        s, _, _ = self.req("GET", f"{url}/fichier?t=mauvais", jeton=False)
        self.assertEqual(s, 401)
        s, l, _ = self.json("GET", "/api/liens")
        self.assertEqual(len(l["liens"]), 1)
        self.assertNotIn(url.split("/")[-1], json.dumps(l))  # le jeton n'est jamais gardé en clair
        s, _, _ = self.json("DELETE", "/api/liens/" + l["liens"][0]["id"])
        self.assertEqual(s, 200)
        s, _, _ = self.json("GET", url + "/infos", jeton=False)
        self.assertEqual(s, 404)

    def test_mot_de_passe_et_maximum(self):
        self.envoyer("documents", "secret.txt", b"chut")
        s, d, _ = self.json("POST", "/api/liens", {"dossier": "documents", "chemin": "secret.txt",
                                                    "mot_de_passe": "bonjour123", "max": 1})
        url = d["url"]
        s, i, _ = self.json("GET", url + "/infos", jeton=False)
        self.assertEqual(i, {"mdp": True, "expire": i["expire"]})
        s, _, _ = self.json("POST", url + "/acces", {"mot_de_passe": "non"}, jeton=False)
        self.assertEqual(s, 401)
        s, i, _ = self.json("POST", url + "/acces", {"mot_de_passe": "bonjour123"}, jeton=False)
        self.assertEqual(s, 200)
        s, f, _ = self.req("GET", f"{url}/fichier?t={i['ticket']}", jeton=False)
        self.assertEqual(f, b"chut")
        s, _, _ = self.req("GET", f"{url}/fichier?t={i['ticket']}", jeton=False)
        self.assertEqual(s, 410)

    def test_lien_dossier_et_expiration(self):
        self.envoyer("images", "Voyage/a.jpg", b"a")
        self.envoyer("images", "Voyage/b.jpg", b"b")
        self.envoyer("images", "Autre/c.jpg", b"c")
        s, d, _ = self.json("POST", "/api/liens", {"dossier": "images", "chemin": "Voyage", "dossier_entier": True})
        s, i, _ = self.json("GET", d["url"] + "/infos", jeton=False)
        self.assertEqual([f["chemin"] for f in i["fichiers"]], ["Voyage/a.jpg", "Voyage/b.jpg"])
        s, f, _ = self.req("GET", f"{d['url']}/fichier?t={i['ticket']}&chemin=Voyage/b.jpg", jeton=False)
        self.assertEqual(f, b"b")
        s, _, _ = self.req("GET", f"{d['url']}/fichier?t={i['ticket']}&chemin=Autre/c.jpg", jeton=False)
        self.assertEqual(s, 404)
        self.liens().db.execute("UPDATE liens SET expire=1")
        s, _, _ = self.json("GET", d["url"] + "/infos", jeton=False)
        self.assertEqual(s, 404)

    def liens(self):
        return self.serveur.RequestHandlerClass.liens


class TestOT(unittest.TestCase):
    @staticmethod
    def hasard(rnd, texte):
        op, i, n = [], 0, srv._u16(texte)
        while i < n:
            k = rnd.randint(1, max(1, n - i))
            c = rnd.random()
            if c < 0.4:
                op.append(k)
            elif c < 0.7:
                op.append(-k)
            else:
                op.append(k)
                op.append(rnd.choice(["é", "ab", "🙂", "\n"]))
            i += k
        if rnd.random() < 0.5:
            op.append("fin")
        return srv.ot_normaliser(op)

    def test_convergence(self):
        rnd = random.Random(7)
        for _ in range(500):
            texte = "".join(rnd.choice("abcé🙂 \n") for _ in range(rnd.randint(0, 30)))
            d = texte.encode("utf-16-le", "surrogatepass")
            a, b = self.hasard(rnd, texte), self.hasard(rnd, texte)
            a1, b1 = srv.ot_transformer(a, b)
            self.assertEqual(srv.ot_appliquer(srv.ot_appliquer(d, a), b1), srv.ot_appliquer(srv.ot_appliquer(d, b), a1))

    def test_difference(self):
        a, b = "Bonjour tout le monde".encode("utf-16-le"), "Bonsoir tout 🙂 monde".encode("utf-16-le", "surrogatepass")
        self.assertEqual(srv.ot_appliquer(a, srv.ot_difference(a, b)), b)


class TestEdition(Commun):
    def test_deux_personnes(self):
        i = srv.creer_partage(self.cfg, "Famille", ["moi", "papa"])
        self.envoyer(i, "liste.txt", "Lait\n".encode())
        s, a, _ = self.json("POST", "/api/edition/ouvrir", {"dossier": i, "chemin": "liste.txt"})
        s, b, _ = self.json("POST", "/api/edition/ouvrir", {"dossier": i, "chemin": "liste.txt"}, jeton=self.jeton_papa)
        self.assertEqual(a["doc"], b["doc"])
        s, _, _ = self.json("POST", "/api/edition/ouvrir", {"dossier": i, "chemin": "liste.txt"}, jeton=self.jeton_invite)
        self.assertEqual(s, 400)
        doc = a["doc"]
        # Les deux écrivent en même temps à partir de la révision 0.
        s, r1, _ = self.json("POST", f"/api/edition/{doc}/op", {"client": a["client"], "rev": 0, "op": [5, "Œufs\n"]})
        s, r2, _ = self.json("POST", f"/api/edition/{doc}/op", {"client": b["client"], "rev": 0, "op": ["Pain\n", 5]},
                             jeton=self.jeton_papa)
        self.assertEqual((r1["rev"], r2["rev"]), (1, 2))
        s, w, _ = self.json("GET", f"/api/edition/{doc}/attendre?rev=1&client={a['client']}&attendre=0")
        self.assertEqual(w["ops"][0]["op"], ["Pain\n", 10])
        s, d, _ = self.json("POST", f"/api/edition/{doc}/enregistrer", b"")
        self.assertTrue(d["enregistre"])
        self.assertEqual((self.cfg.racine / "Dossiers partagés" / "Famille" / "liste.txt").read_text(),
                         "Pain\nLait\nŒufs\n")
        # L'invité ne voit pas le document
        s, _, _ = self.json("GET", f"/api/edition/{doc}/attendre?rev=0&client=x&attendre=0", jeton=self.jeton_invite)
        self.assertEqual(s, 404)

    def test_conflit_garde_tout(self):
        self.envoyer("documents", "n.txt", b"a")
        s, a, _ = self.json("POST", "/api/edition/ouvrir", {"dossier": "documents", "chemin": "n.txt"})
        self.json("POST", f"/api/edition/{a['doc']}/op", {"client": "c", "rev": 0, "op": [1, "b"]})
        self.envoyer("documents", "n.txt", b"z", base=1)  # changé ailleurs pendant ce temps
        self.json("POST", f"/api/edition/{a['doc']}/enregistrer", b"")
        copies = list((self.cfg.stockage / "fichiers" / "documents").glob("n (conflit édition *).txt"))
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0].read_text(), "ab")
        self.assertEqual((self.cfg.stockage / "fichiers" / "documents" / "n.txt").read_text(), "z")
        s, w, _ = self.json("GET", f"/api/edition/{a['doc']}/attendre?rev=0&client=c&attendre=0")
        self.assertIn("gardé", w["message"])

    def test_session_web(self):
        s, d, _ = self.json("POST", "/api/session-web", b"")
        s, m, _ = self.json("GET", "/api/moi", jeton=d["jeton"])
        self.assertEqual(m["appareil"], "iphone")
        srv.retirer_appareil(self.cfg, "iphone")  # appareil retiré : la session ne marche plus
        s, _, _ = self.json("GET", "/api/moi", jeton=d["jeton"])
        self.assertEqual(s, 401)


if __name__ == "__main__":
    unittest.main()
