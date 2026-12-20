"""Internet du téléphone : protocole (Python <-> Java), SDP, NetworkManager, extension GNOME."""
import base64
import json
import os
import secrets
import socket
import subprocess
import struct
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from unittest import mock

from syncmaison import majs, partage

CLASSES = os.environ.get("CLASSES_ANDROID")
ANDROID_JAR = os.environ.get("ANDROID_JAR", "")
CLIENT = Path(__file__).resolve().parents[1] / "client"


def servir_python(s, cle, reponse):
    """Le côté téléphone, réécrit en Python pour tester le client Java."""
    hasard = secrets.token_hex(16)
    s.sendall(f"{partage.ENTETE} {hasard}\n".encode())
    cmd, sig = partage._lire_ligne(s).split(" ")
    if sig != partage.signer(cle, hasard, cmd):
        s.sendall(b"ERREUR mauvaise phrase\n")
        return
    from cryptography.fernet import Fernet
    jeton = Fernet(base64.urlsafe_b64encode(cle)).encrypt(json.dumps({**reponse, "commande": cmd}).encode())
    s.sendall(b"OK " + jeton + b"\n")


class TestProtocole(unittest.TestCase):
    def test_python_contre_python(self):
        cle = os.urandom(32)
        a, b = socket.socketpair()
        t = threading.Thread(target=servir_python, args=(a, cle, {"ssid": "Pixel", "mdp": "abc", "actif": True}))
        t.start()
        r = partage.demander(b, cle, "ALLUMER")
        t.join()
        self.assertEqual((r["ssid"], r["mdp"], r["commande"]), ("Pixel", "abc", "ALLUMER"))

    def test_mauvaise_cle(self):
        a, b = socket.socketpair()
        t = threading.Thread(target=servir_python, args=(a, os.urandom(32), {}))
        t.start()
        with self.assertRaises(partage.ErreurPartage):
            partage.demander(b, os.urandom(32), "ALLUMER")
        t.join()


@unittest.skipUnless(CLASSES, "CLASSES_ANDROID non défini")
class TestProtocoleJava(unittest.TestCase):
    def java(self, *args, attendre=True):
        env = {**os.environ, "JAVA_TOOL_OPTIONS": "", "_JAVA_OPTIONS": ""}
        p = subprocess.Popen(["java", "-cp", f"{CLASSES}:{ANDROID_JAR}", "OutilPartage", *args],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
        return p

    def port(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        p = s.getsockname()[1]
        s.close()
        return p

    def test_telephone_java_pc_python(self):
        cle, port = os.urandom(32), self.port()
        p = self.java("serveur", str(port), base64.b64encode(cle).decode(),
                      json.dumps({"ssid": "Téléphone de Marie", "mdp": "mot passe", "actif": True}))
        self.assertEqual(p.stdout.readline().strip(), "pret", p.stderr.read() if p.poll() else "")
        s = socket.create_connection(("127.0.0.1", port))
        r = partage.demander(s, cle, "ALLUMER")
        s.close()
        p.wait(30)
        self.assertEqual((r["ssid"], r["mdp"], r["commande"]), ("Téléphone de Marie", "mot passe", "ALLUMER"))

    def test_telephone_java_mauvaise_phrase_et_panne(self):
        cle, port = os.urandom(32), self.port()
        p = self.java("serveur", str(port), base64.b64encode(cle).decode(), "{}")
        p.stdout.readline()
        s = socket.create_connection(("127.0.0.1", port))
        with self.assertRaisesRegex(partage.ErreurPartage, "phrase secrète"):
            partage.demander(s, os.urandom(32), "ALLUMER")
        s.close()
        p.wait(30)
        port = self.port()
        p = self.java("serveur", str(port), base64.b64encode(cle).decode(), "panne")
        p.stdout.readline()
        s = socket.create_connection(("127.0.0.1", port))
        with self.assertRaisesRegex(partage.ErreurPartage, "Shizuku est arrêté"):
            partage.demander(s, cle, "ALLUMER")
        s.close()
        p.wait(30)

    def test_tablette_java_telephone_python(self):
        cle = os.urandom(32)
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)

        def un():
            c, _ = srv.accept()
            servir_python(c, cle, {"ssid": "Pixel", "mdp": "x", "actif": True})
            c.close()
        t = threading.Thread(target=un)
        t.start()
        p = self.java("client", str(srv.getsockname()[1]), base64.b64encode(cle).decode(), "INFO")
        sortie, err = p.communicate(timeout=30)
        t.join()
        srv.close()
        r = json.loads(sortie)
        self.assertEqual((r["ssid"], r["commande"]), ("Pixel", "INFO"), err)


class TestSdp(unittest.TestCase):
    def test_requete(self):
        r = partage.requete_sdp(partage.SERVICE)
        self.assertEqual(r[0], 0x06)
        self.assertEqual(struct.unpack(">H", r[3:5])[0], len(r) - 5)
        self.assertIn(partage.SERVICE.bytes, r)

    def test_canal_reponse_android(self):
        # [[0x0004, [[L2CAP], [RFCOMM, 12]]]] comme Android le répond
        proto = (b"\x35\x0c" + b"\x35\x03\x19\x01\x00" + b"\x35\x05\x19\x00\x03\x08\x0c")
        attr = b"\x09\x00\x04" + proto
        un = b"\x35" + bytes([len(attr)]) + attr
        listes = b"\x35" + bytes([len(un)]) + un
        self.assertEqual(partage.canal_de_reponses(listes), 12)
        self.assertIsNone(partage.canal_de_reponses(b"\x35\x00"))

    def test_trouver_telephone(self):
        jumeles = {"AA:00:00:00:00:01": {"mac": "AA:00:00:00:00:01", "nom": "Casque", "icone": "audio-headset"},
                   "AA:00:00:00:00:02": {"mac": "AA:00:00:00:00:02", "nom": "Tablette", "icone": "computer"},
                   "AA:00:00:00:00:03": {"mac": "AA:00:00:00:00:03", "nom": "Pixel", "icone": "phone"}}
        vus = []

        def canal(mac, *_):
            vus.append(mac)
            if mac.endswith("03"):
                return 5
            raise OSError("pas de service")
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(partage, "FICHIER_ETAT", Path(d) / "p.json"), \
                mock.patch.object(partage, "canal_rfcomm", canal):
            self.assertEqual(partage.trouver_telephone(jumeles), ("AA:00:00:00:00:03", "Pixel", 5))
            self.assertEqual(vus[0], "AA:00:00:00:00:03")  # le téléphone d'abord
            self.assertNotIn("AA:00:00:00:00:01", vus)  # jamais le casque
            self.assertEqual(json.loads((Path(d) / "p.json").read_text())["nom"], "Pixel")


class TestSignalSeul(unittest.TestCase):
    def test_bascule_sans_connexion_wifi(self):
        cle = os.urandom(32)

        def rfcomm(*_):
            a, b = socket.socketpair()
            threading.Thread(target=servir_python, args=(a, cle, {"ssid": "", "mdp": ""}), daemon=True).start()
            return b
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(partage, "FICHIER_ETAT", Path(d) / "p.json"), \
                mock.patch.object(partage, "trouver_telephone", lambda: ("AA:00:00:00:00:03", "S26", 5)), \
                mock.patch.object(partage, "ouvrir_rfcomm", rfcomm), \
                mock.patch.object(partage, "deriver", lambda _p: cle), \
                mock.patch.object(partage.socket, "AF_BLUETOOTH", 31, create=True), \
                mock.patch.object(partage, "connecter_wifi", side_effect=AssertionError("pas de Wi-Fi")):
            self.assertIn("allume", partage.executer("phrase", "ALLUMER", lambda _t: None))
            self.assertTrue(partage._etat()["actif"])
            self.assertIn("éteint", partage.executer("phrase", "ETEINDRE", lambda _t: None))
            self.assertFalse(partage._etat()["actif"])


class TestNetworkManager(unittest.TestCase):
    def test_connexion(self):
        with tempfile.TemporaryDirectory() as d:
            journal = Path(d) / "journal"
            faux = Path(d) / "nmcli"
            faux.write_text(f'#!/bin/sh\necho "$@" >> {journal}\n'
                            'case "$*" in *"connection up"*) [ -f %s/ok ] || {{ touch %s/ok; exit 4; }};; esac\nexit 0\n'
                            .replace("{{", "{").replace("}}", "}") % (d, d))
            faux.chmod(0o755)
            with mock.patch.dict(os.environ, {"PATH": f"{d}:{os.environ['PATH']}"}), \
                    mock.patch.object(partage.time, "sleep"):
                partage.connecter_wifi("Pixel de Marie", "secret", "sae", attente=30)
            lignes = journal.read_text().splitlines()
            ajout = [l for l in lignes if l.startswith("connection add")][0]
            self.assertIn("ssid Pixel de Marie", ajout)
            self.assertIn("wifi-sec.key-mgmt sae", ajout)
            self.assertEqual(sum(l.startswith("connection up") for l in lignes), 2)


class TestExtension(unittest.TestCase):
    def test_installation_et_activation(self):
        with tempfile.TemporaryDirectory() as d:
            home, bin_ = Path(d) / "home", Path(d) / "bin"
            bin_.mkdir()
            journal = Path(d) / "journal"
            (bin_ / "gsettings").write_text(
                f'#!/bin/sh\necho "$@" >> {journal}\n[ "$1" = get ] && echo "[\'autre@exemple\']"\nexit 0\n')
            (bin_ / "gnome-extensions").write_text("#!/bin/sh\nexit 0\n")
            for f in bin_.iterdir():
                f.chmod(0o755)
            with mock.patch.dict(os.environ, {"PATH": f"{bin_}:{os.environ['PATH']}"}):
                self.assertTrue(majs.installer_extension(CLIENT, home))
            ext = home / ".local/share/gnome-shell/extensions" / majs.EXTENSION
            self.assertTrue((ext / "extension.js").exists())
            self.assertEqual(json.loads((ext / "metadata.json").read_text())["uuid"], majs.EXTENSION)
            self.assertIn("set org.gnome.shell enabled-extensions ['autre@exemple', 'internet-telephone@syncmaison']",
                          journal.read_text())


if __name__ == "__main__":
    unittest.main()
