"""Fonctions Windows/Mac (client 1.19) : apps winget/Homebrew, Wi-Fi, mises à jour GitHub (sans vrai Windows ni Mac)."""
import unittest
from pathlib import Path
from unittest import mock

from tests.test_fichiers import Banc
from syncmaison import autres
from syncmaison.apps import SyncApps


class TestAppsAutres(Banc):
    def test_windows_mac_linux_et_telephone(self):
        t = Path(self.tmp.name)
        api_win = self.pc["bureau"][0].api
        api_linux = self.pc["portable"][0].api
        with mock.patch.object(autres, "SYSTEME", "windows"):
            w = autres.SyncAppsAutres(api_win, "bureau", t / "w.json")
            self.assertEqual(w.synchroniser(set()), 0)  # 1er tour : rien d'annoncé
            linux = SyncApps(api_linux, "portable", t / "l.json")
            linux.outils = {"flatpak"}
            linux.synchroniser(set())
            # Le PC Linux installe Spotify (Flatpak), le téléphone Discord, un autre GIMP (pas dans le tableau).
            api_linux.annoncer_apps([{"source": "flatpak", "nom": "com.spotify.Client"},
                                     {"source": "android", "nom": "com.discord"},
                                     {"source": "flatpak", "nom": "org.gimp.GIMP"}])
            self.assertEqual(w.synchroniser({"winget:Discord.Discord"}), 1)
            self.assertEqual([(p["cle"], p["nom"]) for p in w.etat["en_attente"]], [("winget:Spotify.Spotify", "Spotify")])
            w.refuser("winget:Spotify.Spotify")
            self.assertEqual(w.etat["en_attente"], [])
            # Windows installe VLC : le PC Linux se le fait proposer en Flatpak.
            w.etat["quand"] = 0
            w.synchroniser({"winget:Discord.Discord", "winget:VideoLAN.VLC"})
        vues = []
        linux.synchroniser(set(), demander_fn=lambda p: vues.extend(p) or None)
        self.assertIn(("flatpak", "org.videolan.VLC", "bureau"), [(p["source"], p["nom"], p["appareil"]) for p in vues])

    def test_cle_ici(self):
        with mock.patch.object(autres, "SYSTEME", "mac"):
            self.assertEqual(autres.cle_ici("android:org.videolan.vlc"), "brew:vlc")
            self.assertEqual(autres.cle_ici("snap:spotify"), "brew:spotify")
            self.assertIsNone(autres.cle_ici("android:com.whatsapp"))
            self.assertEqual(autres.cle_ici("brew:htop"), "brew:htop")

    def test_installer_refuse_les_noms_bizarres(self):
        with self.assertRaises(RuntimeError):
            autres.installer_app('winget:Mozilla.Firefox" & calc')
        with self.assertRaises(RuntimeError):
            autres.installer_app("brew:vlc; rm -rf ~")


class TestWifiAutres(unittest.TestCase):
    def test_profil_windows(self):
        x = autres.profil_wifi_windows({"ssid": "Maison <5G> & co", "mdp": "a\"b<c", "securite": "wpa-psk"})
        self.assertIn("<name>Maison &lt;5G&gt; &amp; co</name>", x)
        self.assertIn("<keyMaterial>a\"b&lt;c</keyMaterial>", x)
        self.assertIn("WPA2PSK", x)
        self.assertEqual(autres._xml_texte(x, "keyMaterial"), 'a"b<c')
        self.assertIn("<authentication>open</authentication>",
                      autres.profil_wifi_windows({"ssid": "Café", "mdp": "", "securite": ""}))

    def test_lecture_export_windows(self):
        xml = autres.profil_wifi_windows({"ssid": "Chalet", "mdp": "secret123", "securite": "sae"})

        def faux_netsh(cmd, timeout=120):
            dossier = Path(cmd[-1].split("=", 1)[1])
            (dossier / "Wi-Fi-Chalet.xml").write_text(xml, encoding="utf-8")
            (dossier / "Wi-Fi-Bureau.xml").write_text(xml.replace("WPA3SAE", "WPA2").replace("Chalet", "Bureau"),
                                                       encoding="utf-8")  # entreprise : ignoré
            return mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(autres, "SYSTEME", "windows"), mock.patch.object(autres, "_lancer", faux_netsh):
            self.assertEqual(autres.wifi_locaux(), {"Chalet": {"ssid": "Chalet", "securite": "sae", "mdp": "secret123"}})


class TestMajGithub(unittest.TestCase):
    def session(self, version_pc, noms):
        s = mock.Mock()

        def get(url, **_):
            r = mock.Mock()
            r.raise_for_status = lambda: None
            if url.endswith("/releases/latest"):
                r.json = lambda: {"assets": [{"name": n, "browser_download_url": "https://x/" + n} for n in noms]}
            else:
                r.json = lambda: {"pc": version_pc}
            return r
        s.get = get
        return s

    def test_versions(self):
        with mock.patch.object(autres, "SYSTEME", "windows"), mock.patch.object(autres, "__version__", "1.18.3"):
            tous = ["versions.json", "SyncMaison-Windows.exe", "SHA256SUMS-applis.txt"]
            info = autres.verifier_maj(self.session("1.19.0", tous))
            self.assertEqual(info["version"], "1.19.0")
            self.assertTrue(info["url"].endswith("SyncMaison-Windows.exe"))
            self.assertIsNone(autres.verifier_maj(self.session("1.18.3", tous)))
            self.assertIsNone(autres.verifier_maj(self.session("1.19.0", ["SyncMaison-Windows.exe"])))
        self.assertEqual(autres.comparer("1.10.0", "1.9.9"), 1)


if __name__ == "__main__":
    unittest.main()
