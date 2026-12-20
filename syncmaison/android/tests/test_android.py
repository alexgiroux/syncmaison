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


@unittest.skipUnless(CLASSES, "CLASSES_ANDROID non défini")
class TestAndroid(Banc):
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
