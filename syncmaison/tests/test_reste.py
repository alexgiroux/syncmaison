"""Tests apps / paramètres GNOME / Wi-Fi avec deux PC simulés."""
import json
from pathlib import Path

from tests.test_fichiers import Banc
from syncmaison.api import Api
from syncmaison.apps import SyncApps, EXCLUS
from syncmaison.parametres import SyncParametres, analyser
from syncmaison.wifi import SyncWifi
from syncmaison.bluetooth import SyncBluetooth


def api(banc, nom):
    return banc.pc[nom][0].api


class FauxDconf:
    """Imite dconf : un dict {"section/cle": valeur}."""

    def __init__(self, valeurs):
        self.v = dict(valeurs)

    def lire(self):
        sections = {}
        for k, val in self.v.items():
            s, _, c = k.rpartition("/")
            sections.setdefault(s, []).append(f"{c}={val}")
        return "\n".join(f"[{s}]\n" + "\n".join(l) + "\n" for s, l in sections.items())

    def ecrire(self, chemin, valeur):
        cle = chemin.removeprefix("/org/gnome/")
        if valeur is None:
            self.v.pop(cle, None)
        else:
            self.v[cle] = valeur


class TestApps(Banc):
    def test_annonce_et_question(self):
        t = Path(self.tmp.name)
        a = SyncApps(api(self, "bureau"), "bureau", t / "a.json")
        b = SyncApps(api(self, "portable"), "portable", t / "b.json")
        a.synchroniser({"apt-app:vlc"})
        b.synchroniser({"apt-app:vlc"})
        a.synchroniser({"apt-app:vlc", "snap:spotify", "flatpak:org.gimp.GIMP"})  # deux nouvelles apps

        questions, installees = [], []
        def repondre(props):
            questions.append(props)
            return [p for p in props if p["nom"] == "spotify"], [p for p in props if p["nom"] != "spotify"]
        b.synchroniser({"apt-app:vlc"}, demander_fn=repondre, installer_fn=lambda l: installees.extend(l) or True)
        self.assertEqual(sorted(p["nom"] for p in questions[0]), ["org.gimp.GIMP", "spotify"])
        self.assertEqual([p["nom"] for p in installees], ["spotify"])
        # GIMP refusé : plus jamais proposé ; le PC qui l'a installé ne se le fait pas proposer.
        b.etat["derniere_question"] = 0
        b.synchroniser({"apt-app:vlc", "snap:spotify"}, demander_fn=lambda p: self.fail("ne doit pas redemander"))
        a.synchroniser({"apt-app:vlc", "snap:spotify", "flatpak:org.gimp.GIMP"},
                       demander_fn=lambda p: self.fail("ne doit pas se proposer ses propres apps"))

    def test_plus_tard(self):
        t = Path(self.tmp.name)
        a = SyncApps(api(self, "bureau"), "bureau", t / "a.json")
        b = SyncApps(api(self, "portable"), "portable", t / "b.json")
        a.synchroniser(set()); b.synchroniser(set())
        a.synchroniser({"apt-app:htop"})
        b.synchroniser(set(), demander_fn=lambda p: None)
        self.assertEqual([p["nom"] for p in b.etat["en_attente"]], ["htop"])

    def test_exclusions(self):
        for x in ("apt-app:libssl3", "snap:core22", "snap:gnome-42-2204", "flatpak:org.gnome.Platform"):
            self.assertTrue(EXCLUS.match(x), x)
        for x in ("apt-app:vlc", "snap:spotify", "flatpak:org.gimp.GIMP"):
            self.assertFalse(EXCLUS.match(x), x)


class TestAppsTelephone(Banc):
    def test_app_du_telephone_proposee_au_pc(self):
        t = Path(self.tmp.name)
        a = SyncApps(api(self, "bureau"), "bureau", t / "a.json")
        a.outils = {"flatpak", "apt-app"}
        a.synchroniser(set())
        # Le téléphone annonce VLC (existe sur Ubuntu), WhatsApp (non) et un nom bizarre.
        api(self, "portable").annoncer_apps([{"source": "android", "nom": n}
                                             for n in ("org.videolan.vlc", "com.whatsapp", "com.spotify.music")])
        vues = []
        a.synchroniser({"snap:spotify"}, demander_fn=lambda p: vues.extend(p) or None)
        # Spotify est déjà là en Snap : pas proposé une 2e fois en Flatpak.
        self.assertEqual([(p["source"], p["nom"], p["appareil"]) for p in vues],
                         [("flatpak", "org.videolan.VLC", "portable")])

    def test_tableau_des_equivalents(self):
        from syncmaison.apps import equivalents
        vus = set()
        for e in equivalents():
            self.assertTrue(e["nom"] and e["android"], e)
            for c in e["pc"]:
                self.assertIn(c.partition(":")[0], ("flatpak", "snap", "apt-app"), c)
                self.assertNotIn(c, vus, c)
                vus.add(c)


class TestFiltreApps(Banc):
    def test_vieux_paquets_techniques_ignores(self):
        import syncmaison.apps as m
        m._CATALOGUE = {"synaptic", "vlc"}
        t = Path(self.tmp.name)
        a = SyncApps(api(self, "bureau"), "bureau", t / "a.json")
        a.synchroniser(set())
        api(self, "portable").annoncer_apps([{"source": "apt", "nom": n} for n in ("sed", "python3-yaml", "synaptic")]
                                            + [{"source": "snap", "nom": "spotify"}])
        vues = []
        a.synchroniser(set(), demander_fn=lambda p: vues.extend(p) or None)
        self.assertEqual(sorted(p["nom"] for p in vues), ["spotify", "synaptic"])
        m._CATALOGUE = None

    def test_migration_sans_avalanche(self):
        t = Path(self.tmp.name)
        a = SyncApps(api(self, "bureau"), "bureau", t / "a.json")
        a.etat["inventaire"] = ["apt:vlc", "apt:sed"]
        a.synchroniser({"apt-app:vlc"})
        self.assertEqual(api(self, "bureau").evenements_apps(0), [])


class TestParametres(Banc):
    def test_fusion(self):
        t = Path(self.tmp.name)
        d1 = FauxDconf({"desktop/interface/color-scheme": "'prefer-dark'", "desktop/interface/clock-format": "'24h'"})
        d2 = FauxDconf({"desktop/interface/color-scheme": "'default'"})
        p1 = SyncParametres(api(self, "bureau"), t / "p1.json")
        p2 = SyncParametres(api(self, "portable"), t / "p2.json")
        p1.synchroniser(d1.lire, d1.ecrire)
        p2.synchroniser(d2.lire, d2.ecrire)  # nouveau PC : prend les réglages du serveur
        self.assertEqual(d2.v, d1.v)
        # Changements différents sur chaque PC : les deux sont gardés.
        d1.v["desktop/interface/clock-format"] = "'12h'"
        d2.v["desktop/background/picture-uri"] = "'file:///chat.jpg'"
        p1.synchroniser(d1.lire, d1.ecrire)
        p2.synchroniser(d2.lire, d2.ecrire)
        p1.synchroniser(d1.lire, d1.ecrire)
        self.assertEqual(d1.v, d2.v)
        self.assertEqual(d1.v["desktop/interface/clock-format"], "'12h'")
        self.assertEqual(d1.v["desktop/background/picture-uri"], "'file:///chat.jpg'")

    def test_touches_f_restent_locales(self):
        t = Path(self.tmp.name)
        mk = "settings-daemon/plugins/media-keys"
        d1 = FauxDconf({"desktop/interface/clock-format": "'24h'",
                        mk + "/help": "['F1']",
                        mk + "/custom-keybindings/custom0/binding": "'<Super>F5'",
                        mk + "/custom-keybindings/custom0/command": "'firefox'",
                        "desktop/wm/keybindings/close": "['<Alt>F4']",
                        "desktop/wm/keybindings/show-desktop": "['<Super>d']"})
        d2 = FauxDconf({mk + "/help": "['<Super>F12']", "desktop/wm/keybindings/close": "['<Super>q']"})
        p1 = SyncParametres(api(self, "bureau"), t / "p1.json")
        p2 = SyncParametres(api(self, "portable"), t / "p2.json")
        p1.synchroniser(d1.lire, d1.ecrire)
        p2.synchroniser(d2.lire, d2.ecrire)
        self.assertEqual(d2.v, {mk + "/help": "['<Super>F12']", "desktop/wm/keybindings/close": "['<Super>q']",
                                "desktop/interface/clock-format": "'24h'",
                                "desktop/wm/keybindings/show-desktop": "['<Super>d']"})
        # Le portable change sa touche F : le bureau ne bouge pas.
        d2.v[mk + "/help"] = "['F2']"
        p2.synchroniser(d2.lire, d2.ecrire)
        p1.synchroniser(d1.lire, d1.ecrire)
        self.assertEqual(d1.v[mk + "/help"], "['F1']")
        self.assertEqual(d1.v["desktop/wm/keybindings/close"], "['<Alt>F4']")
        self.assertIn(mk + "/custom-keybindings/custom0/command", d1.v)
        # Pas de faux positif : une couleur #F1F1F1 hors raccourcis reste synchronisée.
        d1.v["desktop/interface/accent"] = "'#F1F1F1'"
        p1.synchroniser(d1.lire, d1.ecrire)
        p2.synchroniser(d2.lire, d2.ecrire)
        self.assertEqual(d2.v["desktop/interface/accent"], "'#F1F1F1'")

    def test_exclusions(self):
        texte = "[settings-daemon/plugins/power]\nsleep-inactive-ac-timeout=0\n\n[nautilus/preferences]\nwindow-size=(1,2)\nshow-hidden-files=true\n"
        self.assertEqual(analyser(texte, ["settings-daemon/plugins/power"]), {"nautilus/preferences/show-hidden-files": "true"})


class TestWifi(Banc):
    def test_wifi_chiffre_et_partage(self):
        t = Path(self.tmp.name)
        maison = {"ssid": "Maison", "securite": "wpa-psk", "mdp": "motdepasse123"}
        reseaux_b, ajoutes = {"Maison": maison}, []
        w1 = SyncWifi(api(self, "bureau"), "phrase commune", t / "w1.json")
        w2 = SyncWifi(api(self, "portable"), "phrase commune", t / "w2.json")
        w1.synchroniser(lambda: reseaux_b, lambda r, existe: None)
        w2.synchroniser(lambda: {}, lambda r, existe: ajoutes.append((r, existe)))
        self.assertEqual(ajoutes, [(maison, False)])
        # Le serveur ne voit pas le mot de passe en clair.
        brut = b"".join(o["contenu"] for o in api(self, "bureau").objets("wifi").values())
        self.assertNotIn(b"motdepasse123", brut)
        self.assertNotIn(b"Maison", brut)
        # Mauvaise phrase : rien n'est appliqué.
        w3 = SyncWifi(api(self, "portable"), "autre phrase", t / "w3.json")
        w3.synchroniser(lambda: {}, lambda r, existe: self.fail("ne doit rien appliquer"))


if __name__ == "__main__":
    import unittest
    unittest.main()


class TestBluetooth(Banc):
    def test_proposer_sur_autre_pc(self):
        t = Path(self.tmp.name)
        casque = {"mac": "AA:BB:CC:DD:EE:01", "nom": "Casque", "icone": "audio-headset"}
        b1 = SyncBluetooth(api(self, "bureau"), "phrase commune", "bureau", t / "b1.json")
        b2 = SyncBluetooth(api(self, "portable"), "phrase commune", "portable", t / "b2.json")
        notes = []
        b1.synchroniser(lambda: {casque["mac"]: casque})
        b2.synchroniser(lambda: {}, notifier=lambda *a: notes.append(a))
        self.assertEqual([(a["nom"], a["mac"], a["appareil"]) for a in b2.etat["en_attente"]],
                         [("Casque", casque["mac"], "bureau")])
        self.assertEqual(len(notes), 1)
        brut = b"".join(o["contenu"] for o in api(self, "bureau").objets("parametres").values())
        self.assertNotIn(b"Casque", brut)
        self.assertNotIn(b"AA:BB", brut)
        # Une seule notification ; une fois jumelé ici, plus proposé.
        b2.synchroniser(lambda: {}, notifier=lambda *a: notes.append(a))
        self.assertEqual(len(notes), 1)
        b2.synchroniser(lambda: {casque["mac"]: casque})
        self.assertEqual(b2.etat["en_attente"], [])
        # Oublié sur le bureau : pas reproposé au bureau.
        b1.synchroniser(lambda: {})
        self.assertEqual(b1.etat["en_attente"], [])
        # Les réglages GNOME ne sont pas dérangés par la liste Bluetooth.
        d = FauxDconf({"desktop/interface/clock-format": "'24h'"})
        SyncParametres(api(self, "bureau"), t / "p.json").synchroniser(d.lire, d.ecrire)
        self.assertEqual(d.v, {"desktop/interface/clock-format": "'24h'"})


class TestAppairage(Banc):
    def test_code_unique(self):
        import requests
        import syncmaison_serveur as srv
        url = f"http://127.0.0.1:{self.serveur.server_address[1]}/api/appairage"
        code = srv.creer_code(self.cfg, "telephone")
        self.assertEqual(requests.post(url, json={"code": "XXXX-XXXX"}).status_code, 403)
        r = requests.post(url, json={"code": code.lower()})
        self.assertEqual(r.status_code, 200)
        jeton = r.json()["jeton"]
        self.assertEqual(Api(url.rsplit("/api", 1)[0], jeton).moi()["appareil"], "telephone")
        self.assertEqual(requests.post(url, json={"code": code}).status_code, 403)  # une seule fois
        for _ in range(10):
            requests.post(url, json={"code": "AAAA-AAAA"})
        code2 = srv.creer_code(self.cfg, "tablette")
        self.assertEqual(requests.post(url, json={"code": code2}).status_code, 429)  # trop d'essais


import unittest  # noqa: E402


class TestFusionContacts(unittest.TestCase):
    def test_doublons_fusionnes_sans_perte(self):
        import tempfile
        import syncmaison_serveur as srv
        with tempfile.TemporaryDirectory() as t:
            cfg = srv.Config(None)
            cfg.stockage = Path(t) / "nas"
            d = srv.DepotDav(cfg)
            d.creer("perso", "carnet", "Perso")
            a = ("BEGIN:VCARD\r\nVERSION:3.0\r\nUID:1\r\nFN:Marie  Tremblay\r\nN:Tremblay;Marie;;;\r\n"
                 "TEL;TYPE=CELL:514-555-0001\r\nitem1.EMAIL:marie@a.ca\r\nitem1.X-ABLabel:Perso\r\n"
                 "NOTE:Amie d'enfance\r\nEND:VCARD\r\n")
            b = ("BEGIN:VCARD\r\nVERSION:3.0\r\nUID:2\r\nFN:marie tremblay\r\nN:Tremblay;Marie;;;\r\n"
                 "TEL;TYPE=WORK:+1 (514) 555-0001\r\nTEL;TYPE=HOME:418 555 0002\r\nitem1.EMAIL:m@travail.ca\r\n"
                 "item1.X-ABLabel:Bureau\r\nEND:VCARD\r\n")
            autre = "BEGIN:VCARD\r\nVERSION:3.0\r\nUID:3\r\nFN:Paul\r\nTEL:1\r\nEND:VCARD\r\n"
            for n, v in (("a.vcf", a), ("b.vcf", b), ("p.vcf", autre)):
                d.ecrire("perso", n, v.encode(), None, False)
            r = d.fusionner_contacts(False)
            self.assertEqual(len(r), 1, r)
            self.assertIn("2 fiches -> 1", r[0])
            self.assertEqual(len(d.fiches("perso")), 3)  # essai : rien changé
            d.fusionner_contacts(True)
            self.assertEqual(sorted(d.fiches("perso")), ["a.vcf", "p.vcf"])
            f = d.lire("perso", "a.vcf").decode()
            self.assertEqual(f.count("TEL"), 2)  # 514-555-0001 une seule fois, + 418
            self.assertIn("418 555 0002", f)
            self.assertIn("item2.EMAIL:m@travail.ca", f)
            self.assertIn("item2.X-ABLabel:Bureau", f)
            self.assertIn("NOTE:Amie d'enfance", f)
            self.assertEqual(f.count("FN:"), 1)
            self.assertTrue((cfg.stockage / "Fichiers supprimés" / "Contacts et calendriers" / "perso" / "b.vcf").exists())
            self.assertEqual(d.fusionner_contacts(False), [])
