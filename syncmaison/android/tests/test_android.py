"""Teste le moteur de l'app Android (Java, sur la JVM) contre le vrai serveur et le client Ubuntu."""
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

ICI = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ICI))
from tests.test_fichiers import Banc  # noqa: E402
from syncmaison.api import Api  # noqa: E402

CLASSES = os.environ.get("CLASSES_ANDROID")
ANDROID_JAR = os.environ.get("ANDROID_JAR", "")


class BancAndroid(Banc):
    def setUp(self):
        super().setUp()
        import syncmaison_serveur as srv
        self.url = f"http://127.0.0.1:{self.serveur.server_address[1]}"
        self.jeton = srv.ajouter_appareil(self.cfg, "telephone")
        t = Path(self.tmp.name)
        self.tel = {n: t / "tel" / n for n in ("Documents", "Pictures", "DCIM/Camera")}
        for p in self.tel.values():
            p.mkdir(parents=True)

    def android(self, ident, dossier, prefixe, racine, *exclus):
        env = {**os.environ, "JAVA_TOOL_OPTIONS": "", "_JAVA_OPTIONS": ""}
        r = subprocess.run(["java", "-cp", f"{CLASSES}:{ANDROID_JAR}", "OutilSync", self.url, self.jeton,
                            str(Path(self.tmp.name) / "tel-memoire.json"), ident, dossier, prefixe, str(racine),
                            "telephone", *exclus], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def vieillir(self, p):
        t = time.time() - 60
        os.utime(p, (t, t))


@unittest.skipUnless(CLASSES, "CLASSES_ANDROID non défini")
class TestAndroid(BancAndroid):
    def test_aller_retour_conflit_suppression(self):
        # PC -> téléphone
        self.toucher(self.racine("bureau") / "notes" / "liste épicerie.txt", "lait")
        self.sync("bureau")
        self.android("documents", "documents", "", self.tel["Documents"])
        self.assertEqual((self.tel["Documents"] / "notes" / "liste épicerie.txt").read_text(), "lait")
        # téléphone -> PC
        p = self.tel["Documents"] / "du téléphone.txt"
        p.write_text("bonjour")
        self.vieillir(p)
        self.android("documents", "documents", "", self.tel["Documents"])
        self.sync("bureau")
        self.assertEqual((self.racine("bureau") / "du téléphone.txt").read_text(), "bonjour")
        # Conflit : les deux changent le même fichier.
        self.toucher(self.racine("bureau") / "du téléphone.txt", "version PC")
        self.sync("bureau")
        p.write_text("version téléphone")
        self.vieillir(p)
        self.android("documents", "documents", "", self.tel["Documents"])
        self.assertEqual(p.read_text(), "version PC")
        copies = [f for f in self.tel["Documents"].iterdir() if "conflit telephone" in f.name]
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0].read_text(), "version téléphone")
        self.sync("bureau")
        self.assertTrue((self.racine("bureau") / copies[0].name).exists())
        # Suppression sur le PC -> supprimé sur le téléphone.
        (self.racine("bureau") / "notes" / "liste épicerie.txt").unlink()
        self.sync("bureau")
        self.android("documents", "documents", "", self.tel["Documents"])
        self.assertFalse((self.tel["Documents"] / "notes").exists())
        # Suppression sur le téléphone -> supprimé sur le PC.
        p.unlink()
        self.android("documents", "documents", "", self.tel["Documents"])
        self.sync("bureau")
        self.assertFalse((self.racine("bureau") / "du téléphone.txt").exists())

    def test_appareil_photo(self):
        # Photo prise sur le téléphone -> Images/Appareil photo telephone/ sur le serveur.
        photo = self.tel["DCIM/Camera"] / "IMG_0001.jpg"
        photo.write_bytes(b"\xff\xd8photo")
        self.vieillir(photo)
        prefixe = "Appareil photo telephone/"
        self.android("images@camera", "images", prefixe, self.tel["DCIM/Camera"])
        api = Api(self.url, self.jeton)
        chemins = [e["chemin"] for e in api.changements("images", 0)["entrees"]]
        self.assertEqual(chemins, ["Appareil photo telephone/IMG_0001.jpg"])
        # Autre sous-dossier de DCIM -> son propre dossier dans Images.
        capture = Path(self.tmp.name) / "tel" / "DCIM" / "Screenshots" / "ecran.png"
        capture.parent.mkdir(parents=True)
        capture.write_bytes(b"png")
        self.vieillir(capture)
        self.android("images@dcim:Screenshots", "images", "Appareil photo telephone - Screenshots/", capture.parent)
        chemins = sorted(e["chemin"] for e in api.changements("images", 0)["entrees"])
        self.assertEqual(chemins, ["Appareil photo telephone - Screenshots/ecran.png",
                                   "Appareil photo telephone/IMG_0001.jpg"])
        # Le dossier Pictures du téléphone ne les télécharge pas une deuxième fois.
        self.android("images", "images", "", self.tel["Pictures"], "Appareil photo telephone")
        self.assertEqual(list(self.tel["Pictures"].iterdir()), [])


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(CLASSES, "CLASSES_ANDROID non défini")
class TestAndroidSecret(Banc):
    def java(self, *args):
        env = {**os.environ, "JAVA_TOOL_OPTIONS": "", "_JAVA_OPTIONS": ""}
        r = subprocess.run(["java", "-cp", f"{CLASSES}:{ANDROID_JAR}", "OutilSecret", *args],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_fernet_compatible(self):
        from syncmaison.wifi import cle_chiffrement
        f = cle_chiffrement("phrase commune")
        jeton = f.encrypt("Réseau maison ✓".encode()).decode()
        self.assertEqual(self.java("dechiffrer", "phrase commune", jeton), "Réseau maison ✓")
        venant_java = self.java("chiffrer", "phrase commune", "du téléphone")
        self.assertEqual(f.decrypt(venant_java.encode()).decode(), "du téléphone")
        with self.assertRaises(AssertionError):
            self.java("dechiffrer", "autre phrase", jeton)

    def test_bluetooth_et_wifi_avec_les_pc(self):
        import json
        import syncmaison_serveur as srv
        from syncmaison.bluetooth import SyncBluetooth
        from syncmaison.wifi import SyncWifi
        url = f"http://127.0.0.1:{self.serveur.server_address[1]}"
        jeton = srv.ajouter_appareil(self.cfg, "telephone")
        t = Path(self.tmp.name)
        casque = {"mac": "AA:BB:CC:DD:EE:01", "nom": "Casque", "icone": "audio-headset"}
        pc = SyncBluetooth(self.pc["bureau"][0].api, "phrase commune", "bureau", t / "b1.json")
        pc.synchroniser(lambda: {casque["mac"]: casque})
        # Le téléphone voit le casque du PC et publie ses écouteurs.
        ecouteurs = {"mac": "11:22:33:44:55:66", "nom": "Écouteurs", "icone": "audio-headset"}
        etat = json.loads(self.java("bt", "phrase commune", url, jeton, "telephone",
                                    json.dumps({ecouteurs["mac"]: ecouteurs}), "{}"))
        self.assertEqual([(a["nom"], a["appareil"]) for a in etat["en_attente"]], [("Casque", "bureau")])
        pc.synchroniser(lambda: {casque["mac"]: casque})
        self.assertEqual([(a["nom"], a["appareil"]) for a in pc.etat["en_attente"]], [("Écouteurs", "telephone")])
        # Wi-Fi des PC visible sur le téléphone (sans mot de passe dans la liste).
        w = SyncWifi(self.pc["bureau"][0].api, "phrase commune", t / "w.json")
        w.synchroniser(lambda: {"Maison": {"ssid": "Maison", "securite": "wpa-psk", "mdp": "motdepasse123"}},
                       lambda r, existe: None)
        reseaux = json.loads(self.java("wifi", "phrase commune", url, jeton))
        self.assertEqual([(r["ssid"], r["securite"]) for r in reseaux], [("Maison", "wpa-psk")])
        self.assertNotIn("motdepasse123", json.dumps(reseaux))

    def test_presse_papier_avec_les_pc(self):
        import json
        import syncmaison_serveur as srv
        from syncmaison.presse_papier import SyncPressePapier
        url = f"http://127.0.0.1:{self.serveur.server_address[1]}"
        jeton = srv.ajouter_appareil(self.cfg, "telephone")
        t = Path(self.tmp.name)
        self.assertEqual(self.java("pp-dernier", "phrase commune", url, jeton, "telephone"), "{}")
        pc = SyncPressePapier(self.pc["bureau"][0].api, "phrase commune", "bureau", t / "pp")
        pc.recevoir(0)
        # Copié sur le PC -> visible sur le téléphone.
        pc.envoyer("Copié sur le PC é")
        r = json.loads(self.java("pp-dernier", "phrase commune", url, jeton, "telephone"))
        self.assertEqual((r["texte"], r["de"]), ("Copié sur le PC é", "bureau"))
        self.assertGreater(r["quand"], 0)
        # Partagé depuis le téléphone -> arrive sur le PC.
        self.java("pp-envoyer", "phrase commune", url, jeton, "telephone", "Du téléphone ✓")
        self.assertEqual(pc.recevoir(0), "Du téléphone ✓")
        self.assertEqual(json.loads((t / "pp" / "distant.json").read_text())["de"], "telephone")


@unittest.skipUnless(CLASSES, "CLASSES_ANDROID non défini")
class TestAndroidTri(Banc):
    def test_dcim_range_sans_retelecharger(self):
        import syncmaison_serveur as srv
        import tri
        url = f"http://127.0.0.1:{self.serveur.server_address[1]}"
        jeton = srv.ajouter_appareil(self.cfg, "telephone")
        t = Path(self.tmp.name) / "tel"
        dossiers = {n: t / n for n in ("DCIM/Camera", "Pictures", "Movies", "Download")}
        for d in dossiers.values():
            d.mkdir(parents=True)
        specs = [f"images@camera|images|Appareil photo telephone/|{dossiers['DCIM/Camera']}|",
                 f"images|images||{dossiers['Pictures']}|Appareil photo telephone",
                 f"videos|videos||{dossiers['Movies']}|",
                 f"telechargements|telechargements||{dossiers['Download']}|"]

        def tel():
            env = {**os.environ, "JAVA_TOOL_OPTIONS": "", "_JAVA_OPTIONS": ""}
            r = subprocess.run(["java", "-cp", f"{CLASSES}:{ANDROID_JAR}", "OutilSyncMulti", url, jeton,
                                str(Path(self.tmp.name) / "tel.json"), "telephone", *specs],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            return r.stdout

        photo = dossiers["DCIM/Camera"] / "IMG_1.jpg"
        video = dossiers["DCIM/Camera"] / "VID_1.mp4"
        photo.write_bytes(b"photo montreal")
        video.write_bytes(b"video")
        for f in (photo, video):
            ancien = time.time() - 60
            os.utime(f, (ancien, ancien))
        tel()
        tri.lire_positions = lambda exe, chemins: {str(c): (45.5, -73.57) if c.name == "IMG_1.jpg" else None
                                                  for c in chemins}
        trieur = tri.Trieur(self.serveur.depot, exiftool="exiftool", attente=0)
        self.assertEqual(trieur.un_tour(), 2)
        sortie = tel()
        self.assertNotIn("↓", sortie)  # rien n'a été retéléchargé
        self.assertEqual((dossiers["DCIM/Camera"] / "Canada" / "IMG_1.jpg").read_bytes(), b"photo montreal")
        self.assertEqual((dossiers["Movies"] / "VID_1.mp4").read_bytes(), b"video")
        self.assertFalse(photo.exists())
        self.assertFalse(video.exists())
        # Un deuxième tour ne change plus rien et ne renvoie rien.
        sortie = tel()
        self.assertNotIn("↑", sortie)
        self.assertNotIn("↓", sortie)


@unittest.skipUnless(CLASSES, "CLASSES_ANDROID non défini")
class TestAndroidCertificatMaison(unittest.TestCase):
    """Android reconnaît le serveur par l'empreinte du code QR (tls = "auto")."""

    def setUp(self):
        import tempfile
        import threading
        sys.path.insert(0, str(ICI / "serveur"))
        import syncmaison_serveur as srv
        self.srv = srv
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

    def tearDown(self):
        self.serveur.shutdown()
        self.serveur.server_close()
        self.tmp.cleanup()

    def java(self, code, empreinte):
        return subprocess.run(["java", "-cp", f"{CLASSES}:{ANDROID_JAR}", "OutilCertificat", self.url, code,
                               empreinte], capture_output=True, text=True, timeout=60)

    def test_bonne_empreinte(self):
        r = self.java(self.srv.creer_code(self.cfg, "tel"), self.srv.empreinte_serveur(self.cfg))
        self.assertEqual(r.stdout.split(), ["tel", "tel"], r.stderr[-500:])

    def test_mauvaise_empreinte(self):
        r = self.java(self.srv.creer_code(self.cfg, "tel"), "00" * 32)
        self.assertNotEqual(r.returncode, 0)


@unittest.skipUnless(CLASSES, "CLASSES_ANDROID non défini")
class TestAndroid118(BancAndroid):
    """Coffres, fichiers à la demande, synchro par morceaux et dossiers partagés (app 1.20)."""

    def java(self, *args):
        env = {**os.environ, "JAVA_TOOL_OPTIONS": "", "_JAVA_OPTIONS": ""}
        r = subprocess.run(["java", "-cp", f"{CLASSES}:{ANDROID_JAR}", *args], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_format_coffre_identique_au_pc(self):
        import json
        import secrets
        from syncmaison import coffre
        t = Path(self.tmp.name)
        # coffre créé sur Android, ouvert sur le PC (phrase et code de secours) et inversement
        ident, objet, k, secours = json.loads(self.java("OutilCoffre", "creer", "Papiers é", "une phrase assez longue",
                                                        "16384"))
        self.assertEqual(coffre.ouvrir_coffre(ident, objet.encode(), phrase="une phrase assez longue"), coffre.deb64(k))
        self.assertEqual(coffre.ouvrir_coffre(ident, objet.encode(), secours=secours), coffre.deb64(k))
        self.assertEqual(coffre.nom_coffre(ident, objet.encode(), coffre.deb64(k)), "Papiers é")
        ident2, objet2, k2, secours2 = coffre.creer_coffre("Banque", "autre phrase longue")
        (t / "objet").write_bytes(objet2)
        self.assertEqual(self.java("OutilCoffre", "ouvrir", ident2, str(t / "objet"), "autre phrase longue").split(),
                         [coffre.b64(k2), "Banque"])
        self.assertEqual(self.java("OutilCoffre", "ouvrir", ident2, str(t / "objet"), "-", secours2.lower()).split()[0],
                         coffre.b64(k2))
        env = {**os.environ, "JAVA_TOOL_OPTIONS": "", "_JAVA_OPTIONS": ""}
        r = subprocess.run(["java", "-cp", f"{CLASSES}:{ANDROID_JAR}", "OutilCoffre", "ouvrir", ident2, str(t / "objet"),
                            "mauvaise phrase!!"], capture_output=True, text=True, env=env)
        self.assertNotEqual(r.returncode, 0)
        # noms, méta et contenu (plusieurs tailles, dont des multiples exacts des morceaux)
        kb = secrets.token_bytes(32)
        cle = coffre.CleCoffre(kb)
        self.assertEqual(self.java("OutilCoffre", "ident", coffre.b64(kb), "Dossier/Été.txt").strip(),
                         cle.ident("Dossier/Été.txt"))
        i = cle.ident("a/b.txt")
        m = self.java("OutilCoffre", "meta", coffre.b64(kb), i, json.dumps({"c": "a/b.txt", "h": "ab", "m": 12.5, "t": 3}))
        self.assertEqual(cle.dechiffrer_meta(i, m.strip())["h"], "ab")
        m2 = cle.chiffrer_meta(i, {"c": "a/b.txt", "h": "cd", "m": None, "t": 3})
        self.assertEqual(json.loads(self.java("OutilCoffre", "demeta", coffre.b64(kb), i, m2))["h"], "cd")
        for n in (0, 1, 65536 - 8, 65536, 65536 * 2 - 8, 300001):
            d = secrets.token_bytes(n)
            (t / "clair").write_bytes(d)
            self.java("OutilCoffre", "chiffrer", coffre.b64(kb), i, str(t / "clair"), str(t / "chiffre"))
            cle.dechiffrer(t / "chiffre", t / "pc", i)
            self.assertEqual((t / "pc").read_bytes(), d, n)
            cle.chiffrer(t / "clair", t / "chiffre2", i)
            self.java("OutilCoffre", "dechiffrer", coffre.b64(kb), i, str(t / "chiffre2"), str(t / "and"))
            self.assertEqual((t / "and").read_bytes(), d, n)
            self.assertEqual((t / "chiffre").stat().st_size, (t / "chiffre2").stat().st_size)

    def test_coffre_pc_et_telephone(self):
        import secrets
        from syncmaison import coffre, fichiers
        t = Path(self.tmp.name)
        k = secrets.token_bytes(32)
        ident = "coffre-" + "a" * 16
        api_b = self.pc["bureau"][0].api
        api_b.ecrire_objet("coffres", ident, 0, b'{"v":1}')
        racine_pc = t / "bureau" / "Coffre"
        racine_pc.mkdir()
        sd = fichiers.SyncDossier(coffre.ApiCoffre(api_b, coffre.CleCoffre(k), t / "tmp"), self.pc["bureau"][0].etat,
                                  ident, racine_pc, "bureau")
        tel = t / "tel" / "Coffres" / "Papiers"
        tel.mkdir(parents=True)
        self.toucher(racine_pc / "Banque" / "relevé.txt", "solde secret 1234")
        sd.synchroniser()
        self.android(ident, ident, "", tel, "--coffre=" + coffre.b64(k))
        self.assertEqual((tel / "Banque" / "relevé.txt").read_text(), "solde secret 1234")
        p = tel / "du téléphone.txt"
        p.write_text("photo du passeport")
        self.vieillir(p)
        self.android(ident, ident, "", tel, "--coffre=" + coffre.b64(k))
        sd.synchroniser()
        self.assertEqual((racine_pc / "du téléphone.txt").read_text(), "photo du passeport")
        tout = b"".join(f.read_bytes() for f in self.cfg.stockage.rglob("*") if f.is_file())
        noms = " ".join(str(f) for f in self.cfg.stockage.rglob("*"))
        for secret in (b"solde", b"passeport"):
            self.assertNotIn(secret, tout)
        self.assertNotIn("Banque", noms)
        self.assertNotIn("phone", noms)
        # suppression sur le téléphone -> supprimé sur le PC
        p.unlink()
        self.android(ident, ident, "", tel, "--coffre=" + coffre.b64(k))
        sd.synchroniser()
        self.assertFalse((racine_pc / "du téléphone.txt").exists())
        # mauvaise clé : rien n'est appliqué (entrées illisibles ignorées)
        autre = t / "tel" / "Autre"
        autre.mkdir()
        self.android(ident, ident, "", autre, "--coffre=" + coffre.b64(secrets.token_bytes(32)))
        self.assertEqual(list(autre.iterdir()), [])

    def test_a_la_demande(self):
        doc = self.tel["Documents"]
        self.toucher(self.racine("bureau") / "gros" / "film.txt", "contenu du film")
        self.sync("bureau")
        self.android("documents", "documents", "", doc, "--demande")
        self.assertFalse((doc / "gros" / "film.txt").exists())
        marque = doc / "gros" / "film.txt.enligne"
        self.assertTrue(marque.exists())
        self.assertIn('"syncmaison": "en-ligne"', marque.read_text())
        # rien ne doit partir vers le serveur au tour suivant
        self.android("documents", "documents", "", doc, "--demande")
        self.sync("bureau")
        self.assertTrue((self.racine("bureau") / "gros" / "film.txt").exists())
        # ouvrir (télécharger), puis libérer
        self.android("documents", "documents", "", doc, "--demande", "--rapatrier=gros/film.txt")
        self.assertEqual((doc / "gros" / "film.txt").read_text(), "contenu du film")
        self.assertFalse(marque.exists())
        self.android("documents", "documents", "", doc, "--demande")
        out = self.android("documents", "documents", "", doc, "--demande", "--liberer=gros/film.txt")
        self.assertIn("libere true", out)
        self.assertFalse((doc / "gros" / "film.txt").exists())
        self.assertTrue(marque.exists())
        # modifié ailleurs : la marque suit ; supprimer la marque = supprimer partout
        self.toucher(self.racine("bureau") / "gros" / "film.txt", "nouvelle version")
        self.sync("bureau")
        self.android("documents", "documents", "", doc, "--demande")
        self.assertTrue(marque.exists())
        marque.unlink()
        self.android("documents", "documents", "", doc, "--demande")
        self.sync("bureau")
        self.assertFalse((self.racine("bureau") / "gros" / "film.txt").exists())

    def test_morceaux(self):
        import os as _os
        doc = self.tel["Documents"]
        gros = self.racine("bureau") / "disque.img"
        d = bytearray(_os.urandom(6 * 1024 * 1024))
        gros.write_bytes(d)
        self.vieillir(gros)
        self.sync("bureau")
        self.android("documents", "documents", "", doc)
        self.assertEqual((doc / "disque.img").read_bytes(), d)
        # le téléphone change un bloc : seul ce bloc voyage (le serveur reconstruit et vérifie l'empreinte)
        d[3 * 1024 * 1024 + 5] ^= 0xff
        (doc / "disque.img").write_bytes(d)
        self.vieillir(doc / "disque.img")
        out = self.android("documents", "documents", "", doc)
        self.assertIn("↑", out)
        self.sync("bureau")
        self.assertEqual(gros.read_bytes(), d)
        # le PC change un autre bloc : le téléphone ne télécharge que lui
        d[100] ^= 0xff
        gros.write_bytes(d)
        self.toucher_mtime(gros)
        self.sync("bureau")
        self.android("documents", "documents", "", doc)
        self.assertEqual((doc / "disque.img").read_bytes(), d)

    def toucher_mtime(self, p):
        Banc.horloge = getattr(Banc, "horloge", time.time() - 100000) + 10
        os.utime(p, (Banc.horloge, Banc.horloge))

    def test_dossier_partage(self):
        import syncmaison_serveur as srv
        srv.ajouter_utilisateur(self.cfg, "marie") if hasattr(srv, "ajouter_utilisateur") else None
        ident = srv.creer_partage(self.cfg, "Famille", [self.cfg.utilisateur_principal])
        fam = Path(self.tmp.name) / "tel" / "Dossiers partagés" / "Famille"
        fam.mkdir(parents=True)
        p = fam / "liste.txt"
        p.write_text("pain")
        self.vieillir(p)
        self.android(ident, ident, "", fam)
        self.assertEqual((self.cfg.racine / srv.DOSSIER_PARTAGES / "Famille" / "liste.txt").read_text(), "pain")


@unittest.skipUnless(CLASSES, "CLASSES_ANDROID non défini")
class TestAndroid121(BancAndroid):
    """Chiffrement complet (app 1.21) : approbation PC <-> téléphone, clé de secours, synchro chiffrée, tri."""

    def java(self, *args):
        env = {**os.environ, "JAVA_TOOL_OPTIONS": "", "_JAVA_OPTIONS": ""}
        r = subprocess.run(["java", "-cp", f"{CLASSES}:{ANDROID_JAR}", *args], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def profil(self, commande, *args, trousseau="tel.json", appareil="telephone"):
        return self.java("io.github.syncmaison.android.OutilProfil", commande, self.url, self.jeton,
                         str(Path(self.tmp.name) / trousseau), appareil, *args)

    def test_chiffrement_complet(self):
        from unittest import mock
        from syncmaison import coffre, profil
        sys.path.insert(0, str(ICI / "tests"))
        from tests.test_chiffrement_complet import Trousseau
        coffre.SCRYPT = {"n": 2 ** 12, "r": 8, "p": 1}
        profil.SCRYPT_SECOURS = {"n": 2 ** 12, "r": 8, "p": 1}
        api_b = self.pc["bureau"][0].api
        api_p = self.pc["portable"][0].api
        self.toucher(self.racine("bureau") / "Banque" / "relevé.txt", "solde secret 1234")
        self.sync("bureau")
        # Le PC active ; le téléphone demande l'accès, le PC voit le même code et approuve.
        tb = Trousseau()
        with tb:
            secours = profil.activer(api_b, "principal")
            k = profil.cle_locale()
            self.assertEqual(profil.migrer(api_b, k, "documents", True, Path(self.tmp.name) / "t")["restants"], 0)
        code = self.profil("demander")
        self.assertEqual(self.profil("recuperer"), "aucune")
        with tb:
            dm = profil.demandes(api_b, "bureau")
            self.assertEqual([(d["appareil"], d["code"]) for d in dm], [("telephone", code)])
            profil.repondre(api_b, k, dm[0], True)
        self.assertEqual(self.profil("recuperer"), coffre.b64(k))
        self.assertEqual(self.profil("cle-dossier", "documents"), coffre.b64(profil.cle_dossier(k, "documents")))
        # Synchro chiffrée du téléphone : il lit le fichier du PC, et ce qu'il envoie est chiffré.
        doc = self.tel["Documents"]
        cle = "--coffre=" + coffre.b64(profil.cle_dossier(k, "documents"))
        self.android("c:documents", "documents", "", doc, cle)
        self.assertEqual((doc / "Banque" / "relevé.txt").read_text(), "solde secret 1234")
        p = doc / "du téléphone.txt"
        p.write_text("numéro d'assurance")
        self.vieillir(p)
        self.android("c:documents", "documents", "", doc, cle)
        api_b.purger("documents")
        tout = b"".join(f.read_bytes() for f in self.cfg.stockage.rglob("*") if f.is_file() and ".db" not in f.name)
        self.assertNotIn(b"assurance", tout)
        self.assertNotIn(b"solde", tout)
        # Le téléphone approuve le portable (sens inverse) ; le portable lit la clé.
        tp = Trousseau()
        with tp:
            code_p = profil.demander_acces(api_p, "portable")
        self.assertEqual(self.profil("approuver"), "portable|" + code_p)
        with tp:
            self.assertEqual(profil.recuperer_acces(api_p, "portable"), k)
        # Clé de secours du PC ouverte par le téléphone (autre trousseau), mauvaise clé refusée.
        self.assertEqual(self.profil("secours", "principal", profil.afficher_secours(secours).lower(),
                                     trousseau="tel2.json"), coffre.b64(k))
        env = {**os.environ, "JAVA_TOOL_OPTIONS": "", "_JAVA_OPTIONS": ""}
        r = subprocess.run(["java", "-cp", f"{CLASSES}:{ANDROID_JAR}", "io.github.syncmaison.android.OutilProfil",
                            "secours", self.url, self.jeton, str(Path(self.tmp.name) / "tel3.json"), "telephone",
                            "principal", "A1" * 30], capture_output=True, text=True, env=env)
        self.assertNotEqual(r.returncode, 0)
        # Désactiver puis réactiver depuis le téléphone (il a la clé : pas de nouvelle clé de secours).
        api_b.regler_chiffrement(False)
        self.assertEqual(self.profil("activer", "principal"), "null")
        self.assertTrue(api_b.chiffrement()["actif"])
        del mock

    def test_secours_cree_sur_le_telephone(self):
        from syncmaison import coffre, profil
        profil.SCRYPT_SECOURS = {"n": 2 ** 12, "r": 8, "p": 1}
        secours = self.profil("activer", "principal")
        self.assertEqual(len(secours), 64)
        self.assertTrue(any(c.isdigit() for c in secours) and any(c.isalpha() for c in secours))
        k = profil.ouvrir_secours(self.pc["bureau"][0].api.objets("profil")["cle"]["contenu"], secours, "principal")
        import json
        tel = json.loads((Path(self.tmp.name) / "tel.json").read_text())
        self.assertEqual(coffre.b64(k), tel["profil"])

    def test_tri_sur_le_telephone(self):
        donnees = str(ICI / "serveur" / "donnees")
        self.assertEqual(self.java("io.github.syncmaison.android.OutilProfil", "lieux", donnees, "46.81", "-71.21"),
                         "Canada|Québec")
        import tri
        self.assertEqual(tri.Lieux().trouver(48.85, 2.35),
                         tuple(self.java("io.github.syncmaison.android.OutilProfil", "lieux", donnees, "48.85",
                                         "2.35").split("|")))
        t = Path(self.tmp.name)
        dcim, videos = t / "DCIM" / "Camera", t / "Movies"
        dcim.mkdir(parents=True)
        videos.mkdir()
        for n in ("gps1.jpg", "sans.jpg", "film.mp4", "gps2.heic"):
            (dcim / n).write_text(n)
        (dcim / "Mes choses").mkdir()
        (dcim / "Mes choses" / "gps3.jpg").write_text("x")
        self.assertEqual(self.java("io.github.syncmaison.android.OutilProfil", "tri", donnees, "region", str(dcim),
                                   str(videos), "46.81", "-71.21"), "3")
        self.assertTrue((dcim / "Canada" / "Québec" / "gps1.jpg").exists())
        self.assertTrue((dcim / "Canada" / "Québec" / "gps2.heic").exists())
        self.assertTrue((dcim / "sans.jpg").exists())
        self.assertTrue((dcim / "Mes choses" / "gps3.jpg").exists())
        self.assertTrue((videos / "film.mp4").exists())


@unittest.skipUnless(CLASSES, "CLASSES_ANDROID non défini")
class TestAndroidApps(BancAndroid):
    def apps(self, appareil, installees, *refuser):
        jeton = self.jeton if appareil == "telephone" else self.jeton_tablette
        env = {**os.environ, "JAVA_TOOL_OPTIONS": "", "_JAVA_OPTIONS": ""}
        table = ICI / "client" / "syncmaison" / "equivalents-apps.json"
        r = subprocess.run(["java", "-cp", f"{CLASSES}:{ANDROID_JAR}", "OutilApps", self.url, jeton, appareil,
                            str(Path(self.tmp.name) / f"apps-{appareil}.json"), ",".join(installees), str(table),
                            *refuser], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        import json
        return int(r.stdout), json.loads((Path(self.tmp.name) / f"apps-{appareil}.json").read_text())

    def test_apps_entre_telephone_tablette_et_pc(self):
        import syncmaison_serveur as srv
        self.jeton_tablette = srv.ajouter_appareil(self.cfg, "tablette")
        # 1er tour : on mémorise sans rien annoncer.
        self.assertEqual(self.apps("telephone", ["com.ancienne"])[0], 0)
        self.assertEqual(self.apps("tablette", [])[0], 0)
        # Le téléphone installe Discord ; un PC installe Spotify (Flatpak) et GIMP (pas sur Android).
        self.apps("telephone", ["com.ancienne", "com.discord"])
        self.pc["bureau"][0].api.annoncer_apps([{"source": "flatpak", "nom": "com.spotify.Client"},
                                                {"source": "flatpak", "nom": "org.gimp.GIMP"}])
        n, etat = self.apps("tablette", [])
        self.assertEqual(n, 2)
        self.assertEqual(sorted((p["paquet"], p["appareil"]) for p in etat["en_attente"]),
                         [("com.discord", "telephone"), ("com.spotify.music", "bureau")])
        # « Non » à Spotify : plus jamais proposé ; Discord installé : disparaît de la liste.
        self.apps("tablette", [], "com.spotify.music")
        n, etat = self.apps("tablette", ["com.discord"])
        self.assertEqual(n, 0)
        self.assertEqual(etat["en_attente"], [])
        self.assertEqual(etat["refusees"], ["com.spotify.music"])
        # Le téléphone ne se fait pas proposer sa propre app ; il voit Spotify du PC.
        n, etat = self.apps("telephone", ["com.ancienne", "com.discord"])
        self.assertEqual([p["paquet"] for p in etat["en_attente"]], ["com.spotify.music"])
