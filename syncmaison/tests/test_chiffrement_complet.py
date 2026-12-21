"""Chiffrement complet d'un utilisateur (serveur 1.19, client 1.18) : approbation des appareils,
clé de secours, recopie chiffrée, rien en clair sur le serveur, désactivation."""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ICI = Path(__file__).resolve().parent
sys.path.insert(0, str(ICI.parent / "client"))
sys.path.insert(0, str(ICI.parent / "serveur"))

from syncmaison import coffre, fichiers, profil  # noqa: E402
from tests.test_fichiers import Banc  # noqa: E402

coffre.SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}
profil.SCRYPT_SECOURS = {"n": 2 ** 12, "r": 8, "p": 1}


class Trousseau:
    """Le trousseau d'un appareil (chaque appareil a le sien)."""

    def __init__(self):
        self.cles = {}

    def __enter__(self):
        self.p = [mock.patch.object(coffre, "lire_cle", lambda i: self.cles.get(i)),
                  mock.patch.object(coffre, "garder_cle", lambda i, k: self.cles.__setitem__(i, k))]
        for x in self.p:
            x.start()
        return self

    def __exit__(self, *a):
        for x in self.p:
            x.stop()


class TestChiffrementComplet(Banc):
    def setUp(self):
        super().setUp()
        self.t = Path(self.tmp.name)
        self.api = {n: self.pc[n][0].api for n in ("bureau", "portable")}
        self.tr = {n: Trousseau() for n in ("bureau", "portable")}

    def sd_chiffre(self, n, k):
        racine = self.racine(n)
        a = coffre.ApiCoffre(self.api[n], coffre.CleCoffre(profil.cle_dossier(k, "documents")), self.t / n / "tmp",
                             serveur="documents")
        return fichiers.SyncDossier(a, self.pc[n][0].etat, "c:documents", racine, n)

    def contenu_nas(self):
        tout, noms = b"", ""
        for p in self.cfg.stockage.rglob("*"):
            noms += str(p.relative_to(self.cfg.stockage)) + "\n"
            if p.is_file() and p.suffix not in (".db", ".db-wal", ".db-shm"):
                tout += p.read_bytes()
        return tout, noms

    def test_tout(self):
        import requests
        # Avant : des fichiers en clair sur le serveur (et une ancienne version).
        self.toucher(self.racine("bureau") / "Banque" / "relevé.txt", "solde 1")
        self.sync("bureau")
        self.toucher(self.racine("bureau") / "Banque" / "relevé.txt", "solde secret 1234")
        self.toucher(self.racine("bureau") / "photo.jpg", "image privée")
        self.sync("bureau")
        self.sync("portable")
        # Activer sans clé de secours : refusé par le serveur.
        with self.assertRaises(RuntimeError):
            self.api["bureau"].regler_chiffrement(True)
        with self.tr["bureau"]:
            secours = profil.activer(self.api["bureau"], "principal")
            self.assertGreaterEqual(len(secours), 50)
            self.assertTrue(any(c.isdigit() for c in secours) and any(c.isalpha() for c in secours))
            k = profil.cle_locale()
            r = profil.migrer(self.api["bureau"], k, "documents", True, self.t / "tmp")
            self.assertEqual(r, {"copies": 2, "restants": 0})
        self.assertTrue(self.api["bureau"].chiffrement()["actif"])
        # Le serveur refuse le clair, et les apps qui ne savent pas chiffrer (ex. app web).
        url = self.api["bureau"].serveur + "/api/dossiers/documents/fichier"
        jeton = self.api["bureau"].session.headers["Authorization"]
        r = requests.put(url, params={"chemin": "x.txt", "base": 0}, data=b"clair",
                         headers={"Authorization": jeton, "X-Chiffrement": "1"})
        self.assertEqual(r.status_code, 403)
        r = requests.get(self.api["bureau"].serveur + "/api/dossiers/documents/changements",
                         headers={"Authorization": jeton})
        self.assertEqual(r.status_code, 426)
        # Le portable n'a pas la clé : il demande l'accès ; le bureau voit la demande avec le même code.
        with self.tr["portable"]:
            code = profil.demander_acces(self.api["portable"], "portable")
            self.assertIsNone(profil.recuperer_acces(self.api["portable"], "portable"))
        with self.tr["bureau"]:
            dm = profil.demandes(self.api["bureau"], "bureau")
            self.assertEqual([(d["appareil"], d["code"]) for d in dm], [("portable", code)])
            profil.repondre(self.api["bureau"], k, dm[0], True)
            self.assertEqual(profil.demandes(self.api["bureau"], "bureau"), [])
        # Un appareil ne peut pas déposer une demande au nom d'un autre.
        with self.assertRaises(RuntimeError):
            self.api["bureau"].ecrire_objet("profil", "demande-" + profil.ident_appareil("portable"), 99, b"{}")
        with self.tr["portable"]:
            k2 = profil.recuperer_acces(self.api["portable"], "portable")
        self.assertEqual(k2, k)
        # Synchro chiffrée des deux côtés (état neuf « c:documents »), dans les deux sens.
        b, p = self.sd_chiffre("bureau", k), self.sd_chiffre("portable", k)
        b.synchroniser()
        p.synchroniser()
        self.toucher(self.racine("portable") / "nouveau.txt", "écrit sur le portable")
        p.synchroniser()
        b.synchroniser()
        self.assertEqual((self.racine("bureau") / "nouveau.txt").read_text(), "écrit sur le portable")
        self.assertEqual((self.racine("portable") / "Banque" / "relevé.txt").read_text(), "solde secret 1234")
        # Effacer l'ancien mode : plus rien en clair sur le NAS (fichiers, anciennes versions, noms).
        self.assertGreater(self.api["bureau"].purger("documents"), 0)
        tout, noms = self.contenu_nas()
        for secret in (b"solde", b"image priv", "écrit".encode()):
            self.assertNotIn(secret, tout)
        for nom in ("Banque", "relev", "photo", "nouveau"):
            self.assertNotIn(nom, noms)
        p.synchroniser()  # la purge ne supprime rien chez les appareils
        self.assertTrue((self.racine("portable") / "photo.jpg").exists())
        # Clé de secours : la bonne redonne la même clé, une mauvaise est refusée.
        with Trousseau():
            self.assertEqual(profil.ouvrir_avec_secours(self.api["bureau"], profil.afficher_secours(secours).lower(),
                                                        "principal"), k)
            with self.assertRaises(profil.ProfilErreur):
                profil.ouvrir_avec_secours(self.api["bureau"], "A1" * 30, "principal")
        # Désactiver : tout revient en clair, sans perte.
        self.api["bureau"].regler_chiffrement(False)
        r = profil.migrer(self.api["bureau"], k, "documents", False, self.t / "tmp")
        self.assertEqual(r["restants"], 0)
        self.assertEqual(r["copies"], 3)
        self.api["bureau"].purger("documents")
        etat = self.pc["portable"][0].etat
        etat.reinitialiser("documents")
        (self.racine("portable") / "nouveau.txt").unlink()
        self.sync("portable")
        self.assertEqual((self.racine("portable") / "nouveau.txt").read_text(), "écrit sur le portable")

    def test_copies_chiffrees_brutes(self):
        """Bogue 1.18.x : un PC en mode normal téléchargeait les fichiers chiffrés tels quels (dossiers 2a, 2b…)."""
        from syncmaison import espaces
        self.toucher(self.racine("bureau") / "Vacances" / "plage.jpg", "photo de plage")
        self.sync("bureau")
        self.sync("portable")
        with self.tr["bureau"]:
            profil.activer(self.api["bureau"], "principal")
            k = profil.cle_locale()
            profil.migrer(self.api["bureau"], k, "documents", True, self.t / "tmp")
        b = self.sd_chiffre("bureau", k)
        b.synchroniser()
        self.toucher(self.racine("bureau") / "neuve.jpg", "photo neuve")
        b.synchroniser()
        # 1) Le mode normal n'applique plus jamais une entrée chiffrée.
        self.sync("portable")
        bruts = [p for p in self.racine("portable").glob("??/*") if espaces.MOTIF_CHIFFRE.fullmatch(
            p.relative_to(self.racine("portable")).as_posix())]
        self.assertEqual(bruts, [])
        # 2) Réparer un PC déjà touché : copies brutes posées à la main, puis renvoyées chiffrées (ancien bogue).
        chiffres = [e for e in self.api["portable"].changements("documents", 0)["entrees"] if e.get("meta")]
        self.assertTrue(chiffres)
        for e in chiffres:
            dest = self.racine("portable") / e["chemin"]
            dest.parent.mkdir(parents=True, exist_ok=True)
            self.api["portable"].telecharger("documents", e["chemin"], dest)
        p = self.sd_chiffre("portable", k)
        p.synchroniser()  # renvoie les doubles chiffrés (comme la 1.18.2)
        b.synchroniser()
        self.assertTrue(list(self.racine("bureau").glob("??/*")))
        retires = self.t / "retires"
        with mock.patch.object(espaces, "DOSSIER_RETIRES", retires), \
                mock.patch.object(espaces, "FICHIER_CHIFFREMENT", self.t / "chiffrement.json"):
            n = espaces.retirer_copies_chiffrees(self.api["portable"], p.api, self.pc["portable"][0].etat,
                                                 "documents", self.racine("portable"))
            self.assertEqual(n, len(chiffres))
            self.assertEqual(espaces.retirer_copies_chiffrees(self.api["portable"], p.api, self.pc["portable"][0].etat,
                                                              "documents", self.racine("portable")), 0)
        self.assertEqual(len([f for f in retires.rglob("*") if f.is_file()]), len(chiffres))  # gardées, pas effacées
        p.synchroniser()
        b.synchroniser()
        for n_ in ("bureau", "portable"):
            r = self.racine(n_)
            self.assertEqual([x for x in r.glob("??/*")], [], n_)
            self.assertEqual((r / "Vacances" / "plage.jpg").read_text(), "photo de plage")
            self.assertEqual((r / "neuve.jpg").read_text(), "photo neuve")

    def test_appareil_renomme(self):
        """Le PC s'appelle autrement sur le serveur (renommé dans la Console) : la demande marche quand même."""
        from syncmaison import espaces
        with self.tr["bureau"]:
            profil.activer(self.api["bureau"], "principal")
        with self.tr["portable"]:
            r = espaces.resume_chiffrement(mock.Mock(nom_appareil="alex-X870-local"), self.api["portable"])
            self.assertTrue(r["code"])
        with self.tr["bureau"]:
            self.assertEqual([(d["appareil"], d["code"]) for d in profil.demandes(self.api["bureau"], "bureau")],
                             [("portable", r["code"])])

    def test_refus_et_tri(self):
        import syncmaison_serveur as srv
        import tri
        with self.tr["bureau"]:
            profil.activer(self.api["bureau"], "principal")
            k = profil.cle_locale()
        with self.tr["portable"]:
            profil.demander_acces(self.api["portable"], "portable")
        with self.tr["bureau"]:
            profil.repondre(self.api["bureau"], k, profil.demandes(self.api["bureau"], "bureau")[0], False)
        with self.tr["portable"]:
            with self.assertRaises(profil.ProfilErreur):
                profil.recuperer_acces(self.api["portable"], "portable")
        d = srv.Depot(self.cfg)
        self.assertEqual(tri.Trieur(d).mode(), "non")
        # Les mises à jour passent par un dossier partagé (jamais chiffré) : Documents est chiffré.
        self.assertIn(srv.PARTAGE_MAJ, [p["nom"] for p in srv.lire_partages(self.cfg).values()])
        self.assertIn(self.cfg.racine / srv.DOSSIER_PARTAGES / srv.PARTAGE_MAJ, srv.dossiers_maj(self.cfg))
        # Résumé pour les fenêtres : le portable refusé, le bureau sans demande.
        from syncmaison import espaces
        cfg_p = mock.Mock(nom_appareil="nom-local-different")  # renommé dans la Console
        with self.tr["portable"]:
            self.assertTrue(espaces.resume_chiffrement(cfg_p, self.api["portable"])["refuse"])
        with self.tr["bureau"]:
            r = espaces.resume_chiffrement(mock.Mock(nom_appareil="autre-nom"), self.api["bureau"])
            self.assertEqual((r["actif"], r["a_cle"], r["demandes"]), (True, True, []))
        # Désactivé puis réactivé depuis un appareil sans la clé : refusé (sinon une 2e clé serait créée).
        self.api["bureau"].regler_chiffrement(False)
        with Trousseau():
            with self.assertRaises(profil.ProfilErreur):
                profil.activer(self.api["portable"], "principal")
        with self.tr["bureau"]:
            self.assertIsNone(profil.activer(self.api["bureau"], "principal"))
            # Nouvelle clé de secours : la nouvelle marche, l'ancienne plus.
            k = profil.cle_locale()
            s2 = profil.nouvelle_secours(self.api["bureau"], "principal")
        with Trousseau():
            self.assertEqual(profil.ouvrir_avec_secours(self.api["bureau"], s2, "principal"), k)


if __name__ == "__main__":
    unittest.main()


MAGIQUE = b"SMR1"


class TestContactsChiffresAuRepos(Banc):
    def attendre(self, condition, delai=10):
        import time
        fin = time.time() + delai
        while not condition():
            self.assertLess(time.time(), fin, "délai dépassé")
            time.sleep(0.05)

    def test_contacts_et_calendriers(self):
        import base64
        import requests
        import syncmaison_serveur as srv
        api = self.pc["bureau"][0].api
        jeton = api.session.headers["Authorization"].split(" ", 1)[1]
        auth = {"Authorization": "Basic " + base64.b64encode(f"x:{jeton}".encode()).decode()}
        url = api.serveur + "/dav/"
        vcf = "BEGIN:VCARD\r\nVERSION:3.0\r\nUID:1\r\nFN:Grand-maman Secrète\r\nTEL:5145551234\r\nEND:VCARD\r\n"
        self.assertEqual(requests.request("PROPFIND", url, headers={**auth, "Depth": "1"}).status_code, 207)
        self.assertIn(requests.put(url + "contacts/1.vcf", data=vcf.encode(), headers=auth).status_code, (201, 204))
        racine = self.cfg.stockage / srv.DAV_DOSSIER
        self.assertIn(b"Secr", (racine / "contacts" / "1.vcf").read_bytes())
        with Trousseau():
            profil.activer(api, "principal")  # convertit tout ce qui est déjà rangé (en arrière-plan)
        self.attendre(lambda: MAGIQUE in (racine / "contacts" / "1.vcf").read_bytes()[:4])
        self.attendre(lambda: all(f.read_bytes()[:4] == MAGIQUE for f in racine.rglob("*") if f.is_file()))
        tout = b"".join(f.read_bytes() for f in racine.rglob("*") if f.is_file())
        self.assertNotIn(b"Secr", tout)
        self.assertNotIn(b"Contacts", tout)  # nom du carnet (.collection.json) aussi
        # Toujours lisible et modifiable par CardDAV (GNOME, iPhone, Android).
        r = requests.get(url + "contacts/1.vcf", headers=auth)
        self.assertEqual(r.content.decode(), vcf)
        v2 = vcf.replace("1234", "9999")
        self.assertEqual(requests.put(url + "contacts/1.vcf", data=v2.encode(),
                                      headers={**auth, "If-Match": r.headers["ETag"]}).status_code, 204)
        tout = b"".join(f.read_bytes() for f in self.cfg.stockage.rglob("*") if f.is_file() and ".db" not in f.name)
        self.assertNotIn(b"5145551234", tout)  # l'ancienne version (versions/) aussi chiffrée
        self.assertNotIn(b"Secr", tout)
        # La clé n'est pas dans le stockage.
        self.assertFalse(any(f.name == "cle-repos.key" for f in self.cfg.stockage.rglob("*")))
        self.assertTrue((self.cfg.appareils.parent / "cle-repos.key").exists())
        # Désactiver : tout redevient lisible tel quel.
        api.regler_chiffrement(False)
        self.attendre(lambda: b"9999" in (racine / "contacts" / "1.vcf").read_bytes())
        self.assertEqual(requests.get(url + "contacts/1.vcf", headers=auth).content.decode(), v2)
