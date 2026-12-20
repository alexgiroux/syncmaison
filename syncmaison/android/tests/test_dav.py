"""Contacts et agendas : le client CardDAV/CalDAV de l'app Android (Java, sur la JVM) contre un vrai Radicale."""
import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from base64 import b64encode
from pathlib import Path

CLASSES = os.environ.get("CLASSES_ANDROID")
ANDROID_JAR = os.environ.get("ANDROID_JAR", "")
UTIL, MDP = "principal", "motdepasse-test"

VCARD = ("BEGIN:VCARD\r\nVERSION:3.0\r\nUID:{uid}\r\nFN:{nom}\r\nN:{nom};;;;\r\nTEL;TYPE=CELL:514 555-0001\r\n"
         "X-GARDE-MOI:oui\r\nEND:VCARD\r\n")
ICS = """BEGIN:VCALENDAR\r
VERSION:2.0\r
PRODID:-//Test//FR\r
BEGIN:VTIMEZONE\r
TZID:America/Toronto\r
BEGIN:DAYLIGHT\r
TZOFFSETFROM:-0500\r
TZOFFSETTO:-0400\r
DTSTART:19700308T020000\r
RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=2SU\r
END:DAYLIGHT\r
BEGIN:STANDARD\r
TZOFFSETFROM:-0400\r
TZOFFSETTO:-0500\r
DTSTART:19701101T020000\r
RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=1SU\r
END:STANDARD\r
END:VTIMEZONE\r
BEGIN:VEVENT\r
UID:evt-1\r
DTSTAMP:20261201T120000Z\r
SUMMARY:Hockey\r
LOCATION:Aréna\r
DTSTART;TZID=America/Toronto:20261205T190000\r
DTEND;TZID=America/Toronto:20261205T203000\r
RRULE:FREQ=WEEKLY;BYDAY=SA\r
EXDATE;TZID=America/Toronto:20261212T190000\r
ATTENDEE;CN=Marc:mailto:marc@exemple.ca\r
BEGIN:VALARM\r
ACTION:DISPLAY\r
DESCRIPTION:Hockey\r
TRIGGER:-PT30M\r
END:VALARM\r
END:VEVENT\r
END:VCALENDAR\r
"""


def port_libre():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


try:
    import radicale  # noqa: F401
except ImportError:
    radicale = None


@unittest.skipUnless(CLASSES and radicale, "CLASSES_ANDROID non défini ou Radicale absent (pip install radicale)")
class TestDav(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        t = Path(cls.tmp.name)
        (t / "users").write_text(f"{UTIL}:{MDP}\n")
        cls.port = port_libre()
        (t / "config").write_text(f"""[server]
hosts = 127.0.0.1:{cls.port}
[auth]
type = htpasswd
htpasswd_filename = {t / 'users'}
htpasswd_encryption = plain
[rights]
type = owner_only
[storage]
filesystem_folder = {t / 'stockage'}
""")
        cls.proc = subprocess.Popen([sys.executable, "-m", "radicale", "--config", str(t / "config")],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", cls.port), 0.2).close()
                break
            except OSError:
                time.sleep(0.1)
        cls.url = f"http://127.0.0.1:{cls.port}/"
        cls.prefixe = f"/{UTIL}/"
        cls.util, cls.mdp = UTIL, MDP
        cls.creer_collections()

    @classmethod
    def creer_collections(cls):
        cls.req("MKCOL", f"{cls.prefixe}contacts/", """<?xml version="1.0"?><d:mkcol xmlns:d="DAV:"
            xmlns:c="urn:ietf:params:xml:ns:carddav"><d:set><d:prop><d:resourcetype><d:collection/>
            <c:addressbook/></d:resourcetype><d:displayname>Mes contacts</d:displayname></d:prop></d:set></d:mkcol>""")
        cls.req("MKCALENDAR", f"{cls.prefixe}agenda/", """<?xml version="1.0"?><c:mkcalendar xmlns:d="DAV:"
            xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:i="http://apple.com/ns/ical/"><d:set><d:prop>
            <d:displayname>Perso</d:displayname><i:calendar-color>#E66100FF</i:calendar-color></d:prop></d:set>
            </c:mkcalendar>""")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait()
        cls.tmp.cleanup()

    @classmethod
    def req(cls, methode, chemin, corps=None, entetes=None):
        c = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=10)
        h = {"Authorization": "Basic " + b64encode(f"{cls.util}:{cls.mdp}".encode()).decode(), **(entetes or {})}
        c.request(methode, chemin, body=corps.encode() if isinstance(corps, str) else corps, headers=h)
        r = c.getresponse()
        d = r.read()
        c.close()
        assert r.status < 300 or methode == "GET", (methode, chemin, r.status, d[:300])
        return r.status, dict(r.getheaders()), d.decode("utf-8", "replace")

    def java(self, *args):
        env = {**os.environ, "JAVA_TOOL_OPTIONS": "-Dfile.encoding=UTF-8 -Dstdout.encoding=UTF-8",
               "_JAVA_OPTIONS": ""}
        r = subprocess.run(["java", "-cp", f"{CLASSES}:{ANDROID_JAR}", "OutilDav", *args],
                           capture_output=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        return r.stdout.decode("utf-8")

    def test_import_evenements(self):
        o = json.loads(self.java("import", "1796515200000", "1796518800000", "FREQ=WEEKLY", "0"))
        self.assertEqual((o["calendar_id"], o["title"], o["rrule"], o["duration"]), (9, "Souper", "FREQ=WEEKLY", "P3600S"))
        self.assertNotIn("dtend", o)
        self.assertNotIn("hasAlarm", o)
        o = json.loads(self.java("import", "1796515200000", "", "", "1"))
        self.assertEqual(o["dtend"], 1796515200000 + 86400000)
        self.assertNotIn("duration", o)
        self.assertEqual(o["cle_tel"], "vnd.android.cursor.item/phone_v25145551234")

    def test_decouverte(self):
        c = json.loads(self.java("collections", self.url, self.util, self.mdp))
        par = {x["genre"]: x for x in c}
        self.assertEqual(par["CONTACTS"]["nom"], "Mes contacts")
        self.assertEqual(par["AGENDA"]["nom"], "Perso")
        self.assertTrue(par["AGENDA"]["url"].endswith(self.prefixe + "agenda/"))
        self.assertTrue(par["AGENDA"]["evenements"])
        # Mauvais mot de passe : message clair.
        env = {**os.environ, "JAVA_TOOL_OPTIONS": "", "_JAVA_OPTIONS": ""}
        r = subprocess.run(["java", "-cp", f"{CLASSES}:{ANDROID_JAR}", "OutilDav", "collections", self.url, self.util,
                            "mauvais"], capture_output=True, text=True, env=env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("refusé", r.stderr)
        self.assertEqual(len(c), 2)

    def test_synchro_contacts_dans_les_deux_sens(self):
        carnet = f"http://127.0.0.1:{self.port}{self.prefixe}contacts/"
        etat = Path(self.tmp.name) / "tel.json"
        etat.write_text("")
        self.req("PUT", f"{self.prefixe}contacts/a.vcf", VCARD.format(uid="a", nom="Alice"),
                 {"Content-Type": "text/vcard"})

        def sync():
            return json.loads(self.java("synchro", self.url, self.util, self.mdp, carnet, "CONTACTS", str(etat)))

        b = sync()
        self.assertEqual((b["recues"], b["erreurs"]), (1, 0), b)
        e = json.loads(etat.read_text())
        self.assertEqual([f["donnees"].count("Alice") > 0 for f in e["fiches"].values()], [True])
        # Rien n'a changé : rien n'est retéléchargé.
        self.assertEqual(sync()["recues"], 0)
        # Sur l'appareil : Alice modifiée, Bruno créé.
        fa = next(iter(e["fiches"].values()))
        fa["donnees"] = fa["donnees"].replace("514 555-0001", "418 555-9999")
        fa["modifiee"] = True
        e["fiches"]["99"] = {"donnees": VCARD.format(uid="b", nom="Bruno")}
        etat.write_text(json.dumps(e))
        b = sync()
        self.assertEqual((b["envoyees"], b["erreurs"]), (2, 0), b)
        _, _, a = self.req("GET", f"{self.prefixe}contacts/a.vcf")
        self.assertIn("418 555-9999", a)
        self.assertIn("X-GARDE-MOI", a)
        _, _, liste = self.req("PROPFIND", f"{self.prefixe}contacts/", None, {"Depth": "1"})
        self.assertEqual(liste.count(".vcf</"), 2)
        # Supprimée sur le serveur (ex. depuis un PC) -> disparaît de l'appareil.
        self.req("DELETE", f"{self.prefixe}contacts/a.vcf")
        b = sync()
        self.assertEqual(b["effacees"], 1, b)
        e = json.loads(etat.read_text())
        self.assertEqual(len(e["fiches"]), 1)
        # Conflit : Bruno modifié des deux côtés -> la version du serveur gagne, rien n'est perdu côté serveur.
        fb_id, fb = next(iter(e["fiches"].items()))
        chemin = fb["url"].replace(f"http://127.0.0.1:{self.port}", "")
        _, h, _ = self.req("GET", chemin)
        self.req("PUT", chemin, VCARD.format(uid="b", nom="Bruno-serveur"), {"Content-Type": "text/vcard"})
        fb["donnees"] = fb["donnees"].replace("Bruno", "Bruno-telephone")
        fb["modifiee"] = True
        etat.write_text(json.dumps(e))
        b = sync()
        self.assertEqual(b["conflits"], 1, b)
        e = json.loads(etat.read_text())
        self.assertIn("Bruno-serveur", next(iter(e["fiches"].values()))["donnees"])
        # Supprimé sur l'appareil -> supprimé sur le serveur.
        f = next(iter(e["fiches"].values()))
        f["supprimee"] = True
        etat.write_text(json.dumps(e))
        b = sync()
        self.assertEqual(b["effacees"], 1, b)
        _, _, liste = self.req("PROPFIND", f"{self.prefixe}contacts/", None, {"Depth": "1"})
        self.assertEqual(liste.count(".vcf</"), 0)

    def test_evenement_repetitif_aller_retour(self):
        f = Path(self.tmp.name) / "e.ics"
        f.write_text(ICS)
        r = json.loads(self.java("ics", str(f), "Hockey du samedi"))
        col = r["colonnes"]
        self.assertEqual(col["eventTimezone"], "America/Toronto")
        self.assertEqual(col["rrule"], "FREQ=WEEKLY;BYDAY=SA")
        self.assertEqual(col["duration"], "P5400S")
        self.assertEqual(col["exdate"], "20261213T000000Z")  # 19 h à Toronto = minuit UTC
        self.assertEqual(col["dtstart"], 1796515200000)  # 2026-12-05 19:00 -05:00
        self.assertEqual(r["rappels"], [30])
        ics = r["ics"]
        self.assertIn("SUMMARY:Hockey du samedi", ics)
        self.assertIn("ATTENDEE;CN=Marc:mailto:marc@exemple.ca", ics)  # gardé
        self.assertIn("DTSTART;TZID=America/Toronto:20261205T190000", ics)
        self.assertIn("EXDATE;TZID=America/Toronto:20261212T190000", ics)
        self.assertIn("TRIGGER:-PT30M", ics)
        self.assertIn("SEQUENCE:0", ics)
        # Radicale l'accepte.
        self.req("PUT", f"{self.prefixe}agenda/evt-1.ics", ics, {"Content-Type": "text/calendar"})

    def test_evenement_cree_sur_l_appareil(self):
        ics = self.java("ics-neuf", "America/Toronto", "1796515200000", "1796520600000", "FREQ=DAILY;COUNT=3",
                        "Rendez-vous")
        self.assertIn("BEGIN:VTIMEZONE", ics)
        self.assertIn("TZID:America/Toronto", ics)
        self.assertIn("RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=2SU", ics)
        self.assertIn("RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=1SU", ics)
        self.assertIn("TRIGGER:-PT10M", ics)
        self.req("PUT", f"{self.prefixe}agenda/neuf.ics", ics, {"Content-Type": "text/calendar"})
        # vobject (utilisé par Radicale) relit le fuseau généré correctement.
        import vobject
        ev = vobject.readOne(ics).vevent
        self.assertEqual(ev.dtstart.value.utcoffset().total_seconds(), -5 * 3600)
        self.assertEqual(ev.dtstart.value.isoformat(), "2026-12-05T19:00:00-05:00")


@unittest.skipUnless(CLASSES, "CLASSES_ANDROID non défini")
class TestDavSyncMaison(TestDav):
    """Les mêmes essais contre le serveur SyncMaison du Pi (qui remplace Radicale)."""

    @classmethod
    def setUpClass(cls):
        import threading
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "serveur"))
        import syncmaison_serveur as srv
        cls.srv = srv
        cls.tmp = tempfile.TemporaryDirectory()
        t = Path(cls.tmp.name)
        cfg = srv.Config(None)
        cfg.adresse, cfg.port = "127.0.0.1", 0
        cfg.stockage = t / "nas" / "ancien dossier"
        cfg.base = t / "pi" / "etat.db"
        cfg.appareils = t / "pi" / "appareils.json"
        cls.cfg = cfg
        cls.util, cls.mdp = "telephone", srv.ajouter_appareil(cfg, "telephone")
        cls.serveur = srv.creer_serveur(cfg)
        threading.Thread(target=cls.serveur.serve_forever, daemon=True).start()
        cls.port = cls.serveur.server_address[1]
        cls.url = f"http://127.0.0.1:{cls.port}/dav/"
        cls.prefixe = "/dav/"
        cls.creer_collections()

    @classmethod
    def tearDownClass(cls):
        cls.serveur.shutdown()
        cls.serveur.server_close()
        cls.tmp.cleanup()

    def test_supprimee_gardee_un_an(self):
        self.req("PUT", "/dav/contacts/garde.vcf", VCARD.format(uid="g", nom="Gardé"), {"Content-Type": "text/vcard"})
        self.req("PUT", "/dav/contacts/garde.vcf", VCARD.format(uid="g", nom="Gardé 2"), {"Content-Type": "text/vcard"})
        self.req("DELETE", "/dav/contacts/garde.vcf")
        st = self.cfg.stockage
        self.assertTrue((st / "Fichiers supprimés" / "Contacts et calendriers" / "contacts" / "garde.vcf").exists())
        self.assertEqual(len(list((st / "versions" / "Contacts et calendriers" / "contacts").glob("garde.vcf.*"))), 1)
        # Sans jeton : refusé.
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("PROPFIND", "/dav/", headers={"Depth": "0"})
        self.assertEqual(c.getresponse().status, 401)

    def test_comme_evolution(self):
        """Requêtes faites par Evolution Data Server (GNOME Agenda/Contacts)."""
        st, h, _ = self.req("OPTIONS", "/dav/")
        self.assertIn("calendar-access", h.get("DAV", ""))
        self.req("PUT", "/dav/agenda/evo.ics", ICS.replace("evt-1", "evo"), {"Content-Type": "text/calendar",
                                                                           "If-None-Match": "*"})
        st, _, x = self.req("REPORT", "/dav/agenda/", """<?xml version="1.0"?><C:calendar-query xmlns:D="DAV:"
            xmlns:C="urn:ietf:params:xml:ns:caldav"><D:prop><D:getetag/><C:calendar-data/></D:prop><C:filter>
            <C:comp-filter name="VCALENDAR"><C:comp-filter name="VEVENT"><C:time-range start="20261201T000000Z"
            end="20270101T000000Z"/></C:comp-filter></C:comp-filter></C:filter></C:calendar-query>""",
                            {"Depth": "1"})
        self.assertEqual(st, 207)
        self.assertIn("evo.ics", x)
        self.assertIn("BEGIN:VCALENDAR", x)
        st, _, x = self.req("PROPFIND", "/dav/", """<?xml version="1.0"?><D:propfind xmlns:D="DAV:"
            xmlns:C="urn:ietf:params:xml:ns:caldav"><D:prop><D:current-user-principal/><C:calendar-home-set/>
            <D:current-user-privilege-set/><C:calendar-description/></D:prop></D:propfind>""", {"Depth": "0"})
        self.assertIn("/dav/</", x)
        self.assertIn("404", x)  # propriété inconnue signalée proprement
        self.req("DELETE", "/dav/agenda/evo.ics")

    def test_import_radicale(self):
        t = Path(self.tmp.name) / "radicale" / "collection-root" / "principal"
        (t / "abc123").mkdir(parents=True)
        (t / "abc123" / ".Radicale.props").write_text(json.dumps({"tag": "VADDRESSBOOK", "D:displayname": "Famille"}))
        (t / "abc123" / "x.vcf").write_text(VCARD.format(uid="x", nom="Xavier"))
        (t / "abc123" / ".Radicale.cache").mkdir()
        (t / "cal1").mkdir()
        (t / "cal1" / ".Radicale.props").write_text(json.dumps({"tag": "VCALENDAR", "D:displayname": "Travail",
                                                               "ICAL:calendar-color": "#26A269FF"}))
        (t / "cal1" / "evt-1.ics").write_text(ICS)
        d = self.srv.DepotDav(self.cfg)
        bilan = d.importer_radicale(t.parents[1])
        self.assertEqual(len(bilan), 2, bilan)
        self.assertEqual(d.importer_radicale(t.parents[1])[0].count(" 0 fiches"), 1)  # relancer : pas de doublon
        c = {x["nom"]: x for x in json.loads(self.java("collections", self.url, self.util, self.mdp))}
        self.assertIn("Famille", c)
        self.assertEqual(c["Travail"]["couleur"], "#26A269FF")
        self.assertEqual(self.req("GET", "/dav/abc123/x.vcf")[2].count("Xavier"), 2)


if __name__ == "__main__":
    unittest.main()
