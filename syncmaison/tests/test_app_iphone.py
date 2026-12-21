"""App iPhone (app web) avec le chiffrement complet et les coffres, jouée dans Chromium (Playwright pour Node)."""
import json
import shutil
import subprocess
import threading
import time
import unittest
from pathlib import Path

from tests.test_chiffrement_complet import Trousseau
from tests.test_fichiers import Banc
import syncmaison_serveur as srv
from syncmaison import coffre, fichiers, profil


def playwright_ok():
    if not shutil.which("node"):
        return False
    return subprocess.run(["node", "-e", "require('playwright')"], capture_output=True).returncode == 0


@unittest.skipUnless(playwright_ok(), "Playwright pour Node absent")
class TestAppIphone(Banc):
    def test_chiffrement_coffre_langue(self):
        t = Path(self.tmp.name)
        api = self.pc["bureau"][0].api
        url = f"http://127.0.0.1:{self.serveur.server_address[1]}"
        jeton_iphone = srv.ajouter_appareil(self.cfg, "iphone")
        tr = Trousseau()
        with tr:
            profil.activer(api, api.moi()["utilisateur"])
            k = profil.cle_locale()
        # Un fichier chiffré dans Documents (envoyé par le PC).
        racine = self.racine("bureau")
        ac = coffre.ApiCoffre(api, coffre.CleCoffre(profil.cle_dossier(k, "documents")), t / "tmp", serveur="documents")
        self.toucher(racine / "Banque" / "relevé.txt", "solde secret 1234")
        fichiers.SyncDossier(ac, self.pc["bureau"][0].etat, "c:documents", racine, "bureau").synchroniser()
        # Un coffre avec un fichier.
        ident, objet, kc, _code = coffre.creer_coffre("Mes papiers", "phrase du coffre ok")
        api.ecrire_objet("coffres", ident, 0, objet)
        (t / "p.txt").write_text("numéro")
        acc = coffre.ApiCoffre(api, coffre.CleCoffre(kc), t / "tmp2")
        acc.envoyer(ident, "passeport.txt", t / "p.txt", 0, coffre._hash(t / "p.txt"), time.time())

        # Le PC approuve l'iPhone dès que sa demande arrive.
        approuve = {}

        def approuver():
            fin = time.time() + 60
            while time.time() < fin and not approuve:
                for d in profil.demandes(api, "bureau"):
                    if d["appareil"] == "iphone":
                        profil.repondre(api, k, d, True)
                        approuve["code"] = d["code"]
                time.sleep(0.3)
        threading.Thread(target=approuver, daemon=True).start()
        r = subprocess.run(["node", str(Path(__file__).parent / "web" / "iphone.js"), url, jeton_iphone,
                            "phrase du coffre ok"], capture_output=True, text=True, timeout=240)
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        s = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertNotIn("erreurs", s)
        self.assertEqual(s["code"], approuve["code"])  # même code des deux côtés
        self.assertEqual(s["contenu"], "solde secret 1234")
        self.assertTrue(s["coffre"] and s["langue"])
        # La photo envoyée par l'iPhone : chiffrée sur le serveur, lisible par le PC.
        ai = coffre.ApiCoffre(api, coffre.CleCoffre(profil.cle_dossier(k, "images")), t / "tmp3", serveur="images")
        entrees = ai.changements("images", 0)["entrees"]
        self.assertEqual([e["chemin"] for e in entrees], ["Appareil photo iphone/Été.jpg"])
        ai.telecharger("images", entrees[0]["chemin"], t / "photo.jpg")
        self.assertEqual((t / "photo.jpg").read_bytes(), bytes([7]) * 150000)
        self.assertEqual(entrees[0]["hash"], coffre._hash(t / "photo.jpg"))
        tout = b"".join(p.read_bytes() for p in self.cfg.stockage.rglob("*") if p.is_file() and ".db" not in p.name)
        self.assertNotIn(bytes([7]) * 1000, tout)  # rien en clair sur le NAS
        self.assertNotIn("Été".encode(), b"".join(str(p).encode() for p in self.cfg.stockage.rglob("*")))


if __name__ == "__main__":
    unittest.main()
