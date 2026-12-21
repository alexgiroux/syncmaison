"""Tests de la Console Pi : python3 -m unittest tests.test_piadmin (dans le dossier piadmin).

Variable SYNCMAISON_SERVEUR : chemin de syncmaison_serveur.py (par défaut ../syncmaison/serveur/).
"""
import http.client
import shutil
import json
import os
import stat
import sys
import tempfile
import threading
import time
import tomllib
import unittest
from pathlib import Path

ICI = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ICI))
import piadmin  # noqa: E402

SM = os.environ.get("SYNCMAISON_SERVEUR", str(ICI.parent / "syncmaison" / "serveur" / "syncmaison_serveur.py"))

FAUX_HTPASSWD = """#!/bin/sh
# Faux htpasswd : -i (mot de passe sur stdin) [-B] [-c] FICHIER NOM, ou -D FICHIER NOM
if [ "$1" = "-D" ]; then grep -v "^$3:" "$2" > "$2.n"; mv "$2.n" "$2"; exit 0; fi
shift; shift
[ "$1" = "-c" ] && { shift; : > "$1"; }
read mdp
grep -v "^$2:" "$1" > "$1.n" 2>/dev/null; echo "$2:\\$2y\\$faux$mdp" >> "$1.n"; mv "$1.n" "$1"
"""


class TestConsole(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        t = cls.tmp
        (t / "bin").mkdir()
        (t / "bin" / "htpasswd").write_text(FAUX_HTPASSWD)
        (t / "bin" / "htpasswd").chmod(0o755)
        os.environ["PATH"] = f"{t / 'bin'}:{os.environ['PATH']}"
        # SyncMaison
        (t / "sm").mkdir()
        (t / "sm" / "serveur.toml").write_text(
            f'adresse = "127.0.0.1"\nport = 8770\nstockage = "{t}/nas"\n'
            f'appareils = "{t}/sm/appareils.json"\nbase = "{t}/sm/etat.db"\ntri = true\n'
            f'racine = "{t}/synchronisation"\n')
        (t / "sm" / "appareils.json").write_text(json.dumps({"abc": "pc-bureau"}))
        # Radicale
        (t / "rad" / "collection-root" / "principal" / "cal").mkdir(parents=True)
        (t / "rad" / "collection-root" / "principal" / "cal" / ".Radicale.props").write_text(
            json.dumps({"tag": "VCALENDAR", "D:displayname": "Perso", "ICAL:calendar-color": "#ff0000ff"}))
        (t / "rad" / "collection-root" / "principal" / "cal" / "a.ics").write_text("x")
        (t / "users").write_text("principal:$2y$abc\n")
        (t / "radicale.conf").write_text(
            f"[server]\nhosts = 0.0.0.0:5232, [::]:5232\n[auth]\ntype = htpasswd\nhtpasswd_filename = {t}/users\n"
            f"htpasswd_encryption = bcrypt\n[storage]\nfilesystem_folder = {t}/rad\n")
        (t / "config.toml").write_text(
            f'adresse = "127.0.0.1"\nport = 0\nproxys = []\nmotdepasse = "{t}/mdp.json"\n'
            f'radicale_config = "{t}/radicale.conf"\nsyncmaison_config = "{t}/sm/serveur.toml"\n'
            f'syncmaison_code = "{SM}"\ndocker = "{t}/rien.sock"\nplex_url = "http://127.0.0.1:1"\n'
            f'syncmaison_service = "service-qui-n-existe-pas"\ntotp = "{t}/totp.json"\n'
            'domaine = "maison.example.org"\nip_locale = "192.168.1.10"\n')
        piadmin.ecrire_mdp(t / "mdp.json", "motdepasse-test")
        cls.config = piadmin.Config(str(t / "config.toml"))
        cls.serveur = piadmin.creer_serveur(cls.config)
        cls.port = cls.serveur.server_address[1]
        threading.Thread(target=cls.serveur.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.serveur.shutdown()

    def req(self, methode, chemin, corps=None, cookie=None, csrf=None, entetes=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = dict(entetes or {})
        if cookie:
            h["Cookie"] = cookie
        if csrf:
            h["X-CSRF"] = csrf
        donnees = json.dumps(corps).encode() if corps is not None else None
        if donnees is not None:
            h["Content-Type"] = "application/json"
        c.request(methode, chemin, body=donnees, headers=h)
        r = c.getresponse()
        brut = r.read()
        c.close()
        try:
            return r.status, json.loads(brut), r.getheader("Set-Cookie")
        except ValueError:
            return r.status, brut, r.getheader("Set-Cookie")

    def connecter(self):
        s, d, ck = self.req("POST", "/api/connexion", {"motdepasse": "motdepasse-test"})
        self.assertEqual(s, 200)
        return ck.split(";")[0], d["csrf"]

    def test_page_et_fichiers(self):
        for chemin in ("/", "/app.js", "/style.css", "/icone.svg"):
            s, _, _ = self.req("GET", chemin)
            self.assertEqual(s, 200, chemin)

    def test_connexion_requise_et_csrf(self):
        self.assertEqual(self.req("GET", "/api/systeme")[0], 401)
        s, d, _ = self.req("POST", "/api/connexion", {"motdepasse": "mauvais"})
        self.assertEqual(s, 401)
        ck, csrf = self.connecter()
        self.assertEqual(self.req("GET", "/api/systeme", cookie=ck)[0], 200)
        # POST sans le jeton CSRF : refusé
        self.assertEqual(self.req("POST", "/api/syncmaison/ajouter", {"nom": "x"}, cookie=ck)[0], 403)

    def test_hors_maison_refuse(self):
        self.config.proxys = {"127.0.0.1"}
        try:
            s, _, _ = self.req("GET", "/", entetes={"X-Forwarded-For": "8.8.8.8"})
            self.assertEqual(s, 403)
            s, _, _ = self.req("GET", "/", entetes={"X-Forwarded-For": "192.168.1.50"})
            self.assertEqual(s, 200)
        finally:
            self.config.proxys = set()

    def test_syncmaison(self):
        ck, csrf = self.connecter()
        s, d, _ = self.req("POST", "/api/syncmaison/ajouter", {"nom": "portable", "type": "pc"}, ck, csrf)
        self.assertEqual(s, 200, d)
        # PC aussi : un code à usage unique + code QR, plus de clé affichée
        self.assertNotIn("jeton", d)
        self.assertRegex(d["code"], r"^[A-Z0-9]{4}-[A-Z0-9]{4}$")
        self.assertTrue(d["qr"].startswith("<svg"))
        self.assertIn("/relier#c=" + d["code"], d["lien"])
        sm = piadmin.module_syncmaison(self.config)
        smc = sm.Config(str(self.tmp / "sm" / "serveur.toml"))
        jeton = sm.Appairage(smc).utiliser(d["code"])[1]["jeton"]
        appareils = json.loads((self.tmp / "sm" / "appareils.json").read_text())
        self.assertIn("portable", appareils.values())
        self.assertEqual(stat.S_IMODE((self.tmp / "sm" / "appareils.json").stat().st_mode), 0o600)
        # nom déjà pris
        self.assertEqual(self.req("POST", "/api/syncmaison/ajouter", {"nom": "portable"}, ck, csrf)[0], 409)
        self.assertEqual(self.req("POST", "/api/syncmaison/ajouter", {"nom": "a/b"}, ck, csrf)[0], 400)
        # code Android
        s, d, _ = self.req("POST", "/api/syncmaison/ajouter", {"nom": "telephone", "type": "android"}, ck, csrf)
        self.assertRegex(d["code"], r"^[A-Z0-9]{4}-[A-Z0-9]{4}$")
        s, etat, _ = self.req("GET", "/api/syncmaison", cookie=ck)
        self.assertEqual([c["nom"] for c in etat["codes"]], ["telephone"])
        self.assertEqual(etat["adresse_publique"], "http://maison.example.org:8770")
        self.req("POST", "/api/syncmaison/annuler-code", {"nom": "telephone"}, ck, csrf)
        self.assertEqual(self.req("GET", "/api/syncmaison", cookie=ck)[1]["codes"], [])
        # nouvelle clé : l'ancienne ne marche plus
        avant = set(json.loads((self.tmp / "sm" / "appareils.json").read_text()))
        s, d, _ = self.req("POST", "/api/syncmaison/nouveau-jeton", {"nom": "portable"}, ck, csrf)
        self.assertIn(piadmin.hashlib.sha256(jeton.encode()).hexdigest(), avant)  # pas encore remplacée
        nouveau = sm.Appairage(smc).utiliser(d["code"])[1]["jeton"]
        apres = json.loads((self.tmp / "sm" / "appareils.json").read_text())
        self.assertEqual(len(apres), len(avant))
        self.assertIn(piadmin.hashlib.sha256(nouveau.encode()).hexdigest(), apres)
        self.assertNotIn(piadmin.hashlib.sha256(jeton.encode()).hexdigest(), apres)
        # retirer
        self.req("POST", "/api/syncmaison/retirer", {"nom": "portable"}, ck, csrf)
        self.assertNotIn("portable", json.loads((self.tmp / "sm" / "appareils.json").read_text()).values())
        self.assertEqual(self.req("POST", "/api/syncmaison/retirer", {"nom": "portable"}, ck, csrf)[0], 404)

    def test_syncmaison_partages(self):
        ck, csrf = self.connecter()
        (self.tmp / "nas").mkdir(exist_ok=True)
        s, d, _ = self.req("POST", "/api/syncmaison/partage/creer", {"nom": "Famille", "membres": ["principal"]}, ck, csrf)
        self.assertEqual(s, 200, d)
        ident = d["id"]
        self.assertTrue((self.tmp / "synchronisation" / "Dossiers partagés" / "Famille").is_dir())
        etat = self.req("GET", "/api/syncmaison", cookie=ck)[1]
        self.assertTrue(etat["partages_possibles"])
        self.assertEqual([(p["nom"], p["membres"]) for p in etat["partages"]], [("Famille", ["principal"])])
        self.assertEqual(self.req("POST", "/api/syncmaison/partage/creer", {"nom": "a/b", "membres": []}, ck, csrf)[0], 409)
        self.assertEqual(self.req("POST", "/api/syncmaison/partage/creer", {"nom": "X", "membres": "principal"}, ck, csrf)[0], 400)
        s, d, _ = self.req("POST", "/api/syncmaison/partage/membres", {"id": ident, "membres": []}, ck, csrf)
        self.assertEqual(s, 200, d)
        self.assertEqual(d["partages"][0]["membres"], [])
        self.assertEqual(self.req("POST", "/api/syncmaison/partage/membres", {"id": ident, "membres": ["inconnu"]}, ck, csrf)[0], 409)
        self.assertEqual(self.req("POST", "/api/syncmaison/partage/retirer", {"id": ident}, ck, csrf)[0], 200)
        self.assertEqual(self.req("POST", "/api/syncmaison/partage/retirer", {"id": ident}, ck, csrf)[0], 404)
        self.assertTrue((self.tmp / "synchronisation" / "Dossiers partagés" / "Famille").is_dir())  # rien d'effacé
        self.assertEqual(self.req("POST", "/api/syncmaison/partage/autre", {}, ck, csrf)[0], 404)

    def test_syncmaison_chiffrement(self):
        ck, csrf = self.connecter()
        s, d, _ = self.req("GET", "/api/syncmaison/chiffrement", cookie=ck)
        self.assertEqual(s, 200, d)
        self.assertEqual(d, {"disponible": False})  # pas de chiffrer-nas.sh dans ce faux /opt/syncmaison
        self.assertEqual(self.req("POST", "/api/syncmaison/chiffrer-nas", {}, ck, csrf)[0], 409)
        maitre = self.tmp / "sm" / "nas-cle-maitre.txt"
        maitre.write_text("abcd-1234\n")
        self.assertEqual(self.req("POST", "/api/syncmaison/cle-notee", {}, ck, csrf)[0], 200)
        self.assertFalse(maitre.exists())

    def test_syncmaison_utilisateurs(self):
        ck, csrf = self.connecter()
        (self.tmp / "nas").mkdir(exist_ok=True)
        s, d, _ = self.req("POST", "/api/syncmaison/ajouter-utilisateur", {"nom": "marie"}, ck, csrf)
        self.assertEqual(s, 200, d)
        self.assertTrue((self.tmp / "synchronisation" / "marie").is_dir())
        self.assertEqual(self.req("POST", "/api/syncmaison/ajouter-utilisateur", {"nom": "marie"}, ck, csrf)[0], 409)
        s, d, _ = self.req("POST", "/api/syncmaison/ajouter",
                           {"nom": "pc-marie", "type": "pc", "utilisateur": "marie"}, ck, csrf)
        self.assertEqual(s, 200, d)
        sm = piadmin.module_syncmaison(self.config)
        r = sm.Appairage(sm.Config(str(self.tmp / "sm" / "serveur.toml"))).utiliser(d["code"])[1]
        self.assertEqual(r["utilisateur"], "marie")
        s, d, _ = self.req("POST", "/api/syncmaison/ajouter",
                           {"nom": "tel-marie", "type": "android", "utilisateur": "marie"}, ck, csrf)
        s, etat, _ = self.req("GET", "/api/syncmaison", cookie=ck)
        self.assertEqual([u["nom"] for u in etat["utilisateurs"]], ["principal", "marie"])
        self.assertEqual({a["nom"]: a["utilisateur"] for a in etat["appareils"]}["pc-marie"], "marie")
        self.assertEqual({c["nom"]: c["utilisateur"] for c in etat["codes"]}["tel-marie"], "marie")
        self.assertEqual(etat["demenager"]["vers"], str(self.tmp / "synchronisation" / "principal"))
        # renommer : la clé reste, l'appareil reste à Marie
        s, d, _ = self.req("POST", "/api/syncmaison/renommer", {"nom": "pc-marie", "nouveau": "portable-marie"}, ck, csrf)
        self.assertEqual(s, 200, d)
        self.assertEqual(self.req("POST", "/api/syncmaison/renommer", {"nom": "portable-marie", "nouveau": "pc-bureau"},
                                  ck, csrf)[0], 409)
        self.assertEqual(self.req("POST", "/api/syncmaison/renommer", {"nom": "x", "nouveau": "y"}, ck, csrf)[0], 404)
        self.assertEqual(self.req("POST", "/api/syncmaison/renommer", {"nom": "portable-marie", "nouveau": "a/b"},
                                  ck, csrf)[0], 400)
        smc = sm.Config(str(self.tmp / "sm" / "serveur.toml"))
        self.assertEqual(sm.lire_appareils(smc.appareils)[sm.hacher_jeton(r["jeton"])], "portable-marie")
        self.assertEqual(sm.utilisateur_de(smc, "portable-marie"), "marie")
        s, d, _ = self.req("POST", "/api/syncmaison/renommer", {"nom": "portable-marie", "nouveau": "téléphone de Marie"},
                           ck, csrf)
        self.assertEqual(s, 200, d)
        self.req("POST", "/api/syncmaison/renommer", {"nom": "téléphone de Marie", "nouveau": "pc-marie"}, ck, csrf)
        # déplacer le dossier de Marie (puis tout remettre pour les autres tests)
        conf_sm, conf_pa = self.tmp / "sm" / "serveur.toml", self.tmp / "config.toml"
        textes = conf_sm.read_text(), conf_pa.read_text()
        maj = list(self.config.mises_a_jour)
        try:
            s, d, _ = self.req("POST", "/api/syncmaison/demenager", {}, ck, csrf)
            self.assertEqual(s, 200, d)
            self.assertTrue((self.tmp / "synchronisation" / "principal").is_dir())
            self.assertIsNone(self.req("GET", "/api/syncmaison", cookie=ck)[1]["demenager"])
        finally:
            (self.tmp / "synchronisation" / "principal").rename(self.tmp / "nas")
            conf_sm.write_text(textes[0])
            conf_pa.write_text(textes[1])
            self.config.mises_a_jour = maj
        self.req("POST", "/api/syncmaison/retirer", {"nom": "pc-marie"}, ck, csrf)
        self.req("POST", "/api/syncmaison/annuler-code", {"nom": "tel-marie"}, ck, csrf)

    def test_qr(self):
        g = piadmin.qr_matrice("https://maison.example.org:8770/relier#c=ABCD-EFGH&l=192.168.1.10")
        self.assertEqual(len(g), 37)  # version 5
        self.assertTrue(all(g[r][c] for r, c in ((0, 0), (6, 6), (0, 36), (36, 0))))  # repères

    def test_contacts_syncmaison(self):
        ck, _ = self.connecter()
        col = self.tmp / "nas" / "Contacts et calendriers" / "agenda"
        col.mkdir(parents=True, exist_ok=True)
        (col / ".collection.json").write_text(json.dumps({"type": "agenda", "nom": "Perso", "couleur": "#ff0000"}))
        (col / "a.ics").write_text("x")
        s, d, _ = self.req("GET", "/api/contacts", cookie=ck)
        self.assertEqual(s, 200, d)
        self.assertEqual(d["adresse"], "http://maison.example.org:8770/dav/")
        self.assertEqual(d["utilisateurs"][0]["collections"],
                         [{"nom": "Perso", "type": "calendrier", "couleur": "#ff0000", "elements": 1}])

    def test_syncmaison_reglages(self):
        ck, csrf = self.connecter()
        s, d, _ = self.req("POST", "/api/syncmaison/reglages", {"tri": False, "jours_versions": 90}, ck, csrf)
        self.assertEqual(s, 200, d)
        conf = tomllib.loads((self.tmp / "sm" / "serveur.toml").read_text())
        self.assertEqual((conf["tri"], conf["jours_versions"], conf["port"]), (False, 90, 8770))
        self.assertEqual(self.req("POST", "/api/syncmaison/reglages", {"jours_versions": 0}, ck, csrf)[0], 400)
        self.req("POST", "/api/syncmaison/reglages", {"tri": True}, ck, csrf)

    def test_radicale(self):
        ck, csrf = self.connecter()
        s, r, _ = self.req("GET", "/api/radicale", cookie=ck)
        self.assertEqual(r["utilisateurs"], ["principal"])
        self.assertEqual(r["collections"][0]["nom"], "Perso")
        self.assertEqual(r["collections"][0]["elements"], 1)
        self.assertEqual(r["adresse_publique"], "https://maison.example.org/")
        self.assertEqual(self.req("POST", "/api/radicale/motdepasse", {"nom": "maman", "motdepasse": "court"}, ck, csrf)[0], 400)
        s, d, _ = self.req("POST", "/api/radicale/motdepasse", {"nom": "maman", "motdepasse": "assez-long-1"}, ck, csrf)
        self.assertEqual(s, 200, d)
        self.assertIn("maman", self.req("GET", "/api/radicale", cookie=ck)[1]["utilisateurs"])
        self.req("POST", "/api/radicale/supprimer", {"nom": "maman"}, ck, csrf)
        self.assertEqual(self.req("GET", "/api/radicale", cookie=ck)[1]["utilisateurs"], ["principal"])

    def test_erreurs_propres(self):
        ck, csrf = self.connecter()
        s, d, _ = self.req("GET", "/api/docker", cookie=ck)
        self.assertEqual(s, 503)
        self.assertIn("Docker", d["erreur"])
        self.assertEqual(self.req("GET", "/api/plex", cookie=ck)[0], 503)
        self.assertEqual(self.req("POST", "/api/services/rm/restart", {}, ck, csrf)[0], 404)

    def test_outils(self):
        trame = b"\x01\0\0\0\0\0\0\x05salut" + b"\x02\0\0\0\0\0\0\x03 ok"
        self.assertEqual(piadmin.demultiplexer(trame), "salut ok")
        self.assertEqual(piadmin.demultiplexer(b"texte brut"), "texte brut")
        t = piadmin.modifier_toml('port = 1\n[section]\ntri = "x"\n', "tri", "false")
        self.assertEqual(tomllib.loads(t), {"port": 1, "tri": False, "section": {"tri": "x"}})
        self.assertTrue(piadmin.verifier_mdp(self.tmp / "mdp.json", "motdepasse-test"))

    def test_totp(self):
        # Vecteur officiel de la RFC 6238 (T = 59 s)
        self.assertEqual(piadmin.totp_code("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", 1), "287082")
        f = self.tmp / "totp-test.json"
        secret, uri = piadmin.creer_totp(f, "exemple.org")
        self.assertIn(secret, uri)
        da = piadmin.DoubleAuth(f)
        code = piadmin.totp_code(secret, int(time.time() // 30))
        self.assertFalse(da.verifier("000000") and code != "000000")
        self.assertTrue(da.verifier(code))
        self.assertFalse(da.verifier(code))  # un code ne sert qu'une fois

    def test_connexion_avec_code(self):
        secret, _ = piadmin.creer_totp(self.config.totp, "exemple.org")
        ancien = self.serveur.RequestHandlerClass.double_auth
        self.serveur.RequestHandlerClass.double_auth = piadmin.DoubleAuth(self.config.totp)
        try:
            self.assertTrue(self.req("GET", "/api/infos-connexion")[1]["double_auth"])
            s, _, _ = self.req("POST", "/api/connexion", {"motdepasse": "motdepasse-test"})
            self.assertEqual(s, 401)
            code = piadmin.totp_code(secret, int(time.time() // 30) + 1)
            s, _, _ = self.req("POST", "/api/connexion", {"motdepasse": "motdepasse-test", "code": code})
            self.assertEqual(s, 200)
        finally:
            self.config.totp.unlink()
            self.serveur.RequestHandlerClass.double_auth = ancien
            self.serveur.RequestHandlerClass.sessions.echecs.clear()

    def _zip(self, chemin, fichiers):
        import zipfile
        with zipfile.ZipFile(chemin, "w") as z:
            for n, c in fichiers.items():
                z.writestr(n, c)

    def test_mises_a_jour(self):
        t = self.tmp
        maj, tel = t / "nas" / "fichiers" / "documents" / "Mises à jour Pi", t / "tel"
        (t / "nas" / "fichiers" / "documents").mkdir(parents=True, exist_ok=True)
        tel.mkdir(exist_ok=True)
        console, sm = t / "opt-piadmin", t / "opt-syncmaison"
        shutil.copytree(ICI, console, ignore=shutil.ignore_patterns("tests", "__pycache__"))
        sm.mkdir(exist_ok=True)
        (sm / "syncmaison_serveur.py").write_text("ANCIEN = 1\n")
        self.config.mises_a_jour, self.config.dossier_console, self.config.dossier_syncmaison = [maj, tel], console, sm
        ck, csrf = self.connecter()
        m = self.req("GET", "/api/mises-a-jour", cookie=ck)[1]
        self.assertTrue(maj.is_dir())  # le dossier est créé tout seul
        self.assertFalse(m["console"]["nouvelle"])
        self.assertIsNone(m["syncmaison"]["zip"])
        # zips : une vieille et une nouvelle console, un SyncMaison, un zip piégé
        base = {f"piadmin/{n}": (ICI / n).read_bytes() for n in piadmin.FICHIERS_CONSOLE}
        self._zip(tel / "piadmin.zip", {**base, "piadmin/piadmin.py": 'VERSION = "1.0.0"\n'})
        self._zip(maj / "piadmin(1).zip", {**base, "piadmin/piadmin.py": 'VERSION = "9.9.0"\nprint(1)\n'})
        self._zip(tel / "syncmaison.zip", {
            "syncmaison/serveur/syncmaison_serveur.py": "NOUVEAU = 1\n", "syncmaison/serveur/tri.py": "x = 1\n",
            "syncmaison/serveur/donnees/pays.json": "{}", "syncmaison/serveur/../../evil.py": "mal",
            "syncmaison/client/syncmaison/__init__.py": '__version__ = "1.8.0"\n',
            "syncmaison/android/AndroidManifest.xml": 'android:versionName="1.8.0"'})
        m = self.req("GET", "/api/mises-a-jour", cookie=ck)[1]
        self.assertEqual(m["console"]["zip"]["version"], "9.9.0")
        self.assertTrue(m["console"]["nouvelle"])
        self.assertEqual((m["syncmaison"]["zip"]["version"], m["syncmaison"]["zip"]["android"]), ("1.8.0", "1.8.0"))
        self.assertTrue(m["syncmaison"]["nouvelle"])
        # un chemin qui n'est pas dans les dossiers de mises à jour est refusé
        s, _, _ = self.req("POST", "/api/mises-a-jour/installer", {"type": "console", "fichier": "/etc/passwd"}, ck, csrf)
        self.assertEqual(s, 404)
        # console : fichiers copiés + copie de secours (ici, pas de systemd-run : erreur de redémarrage attendue)
        s, d, _ = self.req("POST", "/api/mises-a-jour/installer",
                           {"type": "console", "fichier": m["console"]["zip"]["fichier"]}, ck, csrf)
        self.assertIn('VERSION = "9.9.0"', (console / "piadmin.py").read_text())
        self.assertIn('VERSION = "1.12.2"', (t / "opt-piadmin.ancien" / "piadmin.py").read_text())
        # SyncMaison : le service ne démarre pas ici, donc l'ancienne version doit revenir
        s, d, _ = self.req("POST", "/api/mises-a-jour/installer",
                           {"type": "syncmaison", "fichier": m["syncmaison"]["zip"]["fichier"]}, ck, csrf)
        self.assertEqual(s, 500)
        self.assertIn("ancienne a été remise", d["erreur"])
        self.assertEqual((sm / "syncmaison_serveur.py").read_text(), "ANCIEN = 1\n")
        self.assertFalse((t / "evil.py").exists())

    def test_unite_systemd(self):
        self.assertEqual(piadmin.TEXTE_UNITE, (ICI / "piadmin.service").read_text())
        self.assertNotIn("\nProtectHome=", piadmin.TEXTE_UNITE)

    def test_apt_liste(self):
        ancien = piadmin.lancer
        piadmin.lancer = lambda *a, **k: (0, "En train de lister...\n"
                                          "bash/stable 5.2.37-2+b5 arm64 [upgradable from: 5.2.37-2]\n"
                                          "curl/stable-security 8.14.1-2+deb13u2 arm64 [pouvant être mis à jour depuis : 8.14.1-2]\n")
        try:
            self.assertEqual(piadmin.apt_liste(), [
                {"nom": "bash", "nouvelle": "5.2.37-2+b5", "actuelle": "5.2.37-2"},
                {"nom": "curl", "nouvelle": "8.14.1-2+deb13u2", "actuelle": "8.14.1-2"}])
        finally:
            piadmin.lancer = ancien

    def test_memoire(self):
        ck, _ = self.connecter()
        s, m, _ = self.req("GET", "/api/memoire", cookie=ck)
        self.assertEqual(s, 200)
        self.assertGreater(m["total"], 0)
        self.assertTrue(m["apps"])

    def test_fichiers(self):
        t = self.tmp
        zone = t / "zone"
        (zone / "vieux" / "sous").mkdir(parents=True)
        (zone / "vieux" / "sous" / "a.log").write_text("x" * 100)
        (zone / "garder.txt").write_text("important")
        (zone / "lien").symlink_to(zone / "garder.txt")
        (t / "nas" / "fichiers" / "documents").mkdir(parents=True, exist_ok=True)
        (t / "nas" / "fichiers" / "documents" / "doc.txt").write_text("x")
        self.config.zones_suppression = [zone, t / "nas"]
        ck, csrf = self.connecter()
        s, l, _ = self.req("GET", "/api/fichiers?chemin=" + piadmin.urllib.parse.quote(str(zone)), cookie=ck)
        self.assertEqual([e["nom"] for e in l["entrees"]], ["vieux", "garder.txt", "lien"])
        self.assertTrue(all(e["refus"] is None for e in l["entrees"]))
        s, ta, _ = self.req("GET", "/api/fichiers/tailles?chemin=" + piadmin.urllib.parse.quote(str(zone)), cookie=ck)
        self.assertGreaterEqual(ta["tailles"]["vieux"], 100)
        # supprimer un lien n'efface pas sa cible ; un dossier part avec son contenu
        s, d, _ = self.req("POST", "/api/fichiers/supprimer", {"chemins": [str(zone / "lien"), str(zone / "vieux")]}, ck, csrf)
        self.assertEqual((s, d["supprimes"]), (200, 2), d)
        self.assertTrue((zone / "garder.txt").exists())
        self.assertFalse((zone / "vieux").exists())
        # refus : hors des zones, la zone elle-même, les fichiers gérés par SyncMaison, « .. »
        for chemin in ("/etc/hostname", str(zone), str(t / "nas" / "fichiers" / "documents" / "doc.txt"),
                       str(zone / ".." / "users")):
            s, d, _ = self.req("POST", "/api/fichiers/supprimer", {"chemins": [chemin]}, ck, csrf)
            self.assertEqual(s, 403, chemin)
        self.assertTrue((t / "nas" / "fichiers" / "documents" / "doc.txt").exists())
        self.assertTrue((t / "users").exists())

    def test_maj_docker(self):
        f = self.tmp / "compose dir" / "docker-compose.yml"
        f.parent.mkdir(exist_ok=True)
        f.write_text("services: {}\n")
        faux = [{"nom": "tinymediamanager", "projet": "tmm", "dossier_compose": str(f.parent),
                 "fichiers_compose": str(f)},
                {"nom": "seul", "projet": "", "dossier_compose": "", "fichiers_compose": ""}]
        appels = []
        anciens = piadmin.conteneurs, piadmin.lancer, piadmin.JOURNAUX_TACHES
        piadmin.conteneurs = lambda c: faux
        piadmin.lancer = lambda cmd, **k: (appels.append(cmd), (1 if cmd[:2] == ["systemctl", "is-active"] else 0, ""))[1]
        piadmin.JOURNAUX_TACHES = self.tmp / "journaux"
        try:
            self.assertEqual(piadmin.maj_projet_docker(self.config, "tmm"), {"lance": True})
            run = [a for a in appels if a[0] == "systemd-run"][0]
            self.assertIn("piadmin-docker-tmm", run)
            script = run[-1]
            self.assertIn(f"cd '{f.parent}'", script)
            self.assertIn(f"docker compose -p tmm -f '{f}' pull", script)
            self.assertIn("up -d", script)
            with self.assertRaises(piadmin.Erreur):
                piadmin.maj_projet_docker(self.config, "")
            with self.assertRaises(piadmin.Erreur):
                piadmin.maj_projet_docker(self.config, "inconnu")
        finally:
            piadmin.conteneurs, piadmin.lancer, piadmin.JOURNAUX_TACHES = anciens

    def _faux_docker(self, demarre_bien=True):
        """Petit faux démon Docker (socket Unix) pour tester versions et recréation."""
        import socketserver
        import http.server
        etat = {
            "conteneurs": {"c1": {"Id": "c1" * 6, "Name": "/obsidian-couchdb", "Image": "img1",
                                  "Config": {"Image": "couchdb:3", "Env": ["COUCHDB_USER=principal", "COUCHDB_VERSION=3.4.2", "PATH=/bin"],
                                             "Labels": {}, "Cmd": ["couchdb"], "Hostname": "c1c1c1c1c1c1"},
                                  "HostConfig": {"Binds": ["/srv/couch:/opt/couchdb/data"], "PortBindings": {"5984/tcp": [{"HostIp": "127.0.0.1", "HostPort": "5984"}]},
                                                 "RestartPolicy": {"Name": "unless-stopped"}},
                                  "NetworkSettings": {"Networks": {"bridge": {"Aliases": None, "IPAddress": "172.17.0.2"}}},
                                  "State": {"Running": True}}},
            "images": {"img1": {"Id": "img1", "RepoDigests": ["couchdb@sha256:vieux"],
                                "Config": {"Env": ["COUCHDB_VERSION=3.4.2", "PATH=/bin"], "Cmd": ["couchdb"], "Labels": {}}}},
            "tags": {"couchdb:3": "img1"}, "cree": None, "supprimes": [], "demarre_bien": demarre_bien,
        }
        test = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def rep(self, code, obj=None, brut=None):
                b = brut if brut is not None else json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def trouver(self, n):
                for i, c in etat["conteneurs"].items():
                    if n in (i, c["Id"], c["Name"].lstrip("/")):
                        return i, c
                return None, None

            def corps(self):
                n = int(self.headers.get("Content-Length") or 0)
                return json.loads(self.rfile.read(n) or b"{}") if n else {}

            def do_GET(self):
                u = piadmin.urllib.parse.urlparse(self.path)
                p = [piadmin.urllib.parse.unquote(x) for x in u.path.strip("/").split("/")]
                if p == ["containers", "json"]:
                    return self.rep(200, [{"Id": c["Id"], "Names": [c["Name"]], "Image": c["Config"]["Image"], "ImageID": c["Image"],
                                           "State": "running" if c["State"]["Running"] else "exited", "Status": "Up", "Ports": [], "Labels": c["Config"]["Labels"]}
                                          for c in etat["conteneurs"].values()])
                if p[0] == "containers":
                    i, c = self.trouver(p[1])
                    return self.rep(200, c) if c else self.rep(404, {"message": "no"})
                if p[0] == "images":
                    ref = "/".join(p[1:-1])
                    img = etat["images"].get(etat["tags"].get(ref, ref))
                    return self.rep(200, img) if img else self.rep(404, {"message": "no"})
                if p[0] == "distribution":
                    return self.rep(200, {"Descriptor": {"digest": "sha256:nouveau"}})
                self.rep(404, {"message": "?"})

            def do_DELETE(self):
                p = self.path.split("?")[0].strip("/").split("/")
                i, c = self.trouver(p[1])
                etat["conteneurs"].pop(i, None)
                etat["supprimes"].append(i)
                self.rep(204, brut=b"")

            def do_POST(self):
                u = piadmin.urllib.parse.urlparse(self.path)
                q = {k: v[0] for k, v in piadmin.urllib.parse.parse_qs(u.query).items()}
                p = u.path.strip("/").split("/")
                b = self.corps()
                if p == ["images", "create"]:
                    etat["images"]["img2"] = {"Id": "img2", "RepoDigests": ["couchdb@sha256:nouveau"],
                                              "Config": {"Env": ["COUCHDB_VERSION=3.5.0", "PATH=/bin"], "Cmd": ["couchdb"], "Labels": {}}}
                    etat["tags"][f"{q['fromImage']}:{q['tag']}"] = "img2"
                    return self.rep(200, brut=b'{"status":"Pulling"}\n{"status":"Downloaded newer image"}\n')
                if p == ["images", "prune"]:
                    return self.rep(200, {})
                if p == ["containers", "create"]:
                    etat["cree"] = b
                    etat["conteneurs"]["c2"] = {"Id": "c2" * 6, "Name": "/" + q["name"], "Image": etat["tags"][b["Image"]],
                                                "Config": {**b, "Labels": b.get("Labels", {})}, "HostConfig": b["HostConfig"],
                                                "NetworkSettings": {"Networks": {}}, "State": {"Running": False}}
                    return self.rep(201, {"Id": "c2" * 6})
                if p[0] == "containers":
                    i, c = self.trouver(p[1])
                    if p[2] == "stop":
                        c["State"]["Running"] = False
                    elif p[2] == "start":
                        c["State"]["Running"] = etat["demarre_bien"] or i == "c1"
                    elif p[2] == "rename":
                        c["Name"] = "/" + q["name"]
                    return self.rep(204, brut=b"")
                self.rep(404, {"message": "?"})

        sock = str(self.tmp / f"docker-{time.time()}.sock")
        srv = socketserver.ThreadingUnixStreamServer(sock, H)
        srv.get_request = lambda: (srv.socket.accept()[0], ("local", 0))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return sock, etat, srv

    def test_versions_et_recreation(self):
        sock, etat, srv = self._faux_docker()
        ancien_sock, ancien_sleep = self.config.docker, piadmin.time.sleep
        self.config.docker = sock
        piadmin._images.clear(); piadmin._distant.clear()
        piadmin.time.sleep = lambda x: None
        try:
            v = piadmin.versions_conteneurs(self.config, attendre=True)["obsidian-couchdb"]
            self.assertEqual((v["version"], v["maj"], v["ref"]), ("3.4.2", True, "couchdb:3"))
            self.assertEqual(piadmin.recreer_conteneur(self.config, "obsidian-couchdb"), 0)
            cree = etat["cree"]
            self.assertEqual(cree["Env"], ["COUCHDB_USER=principal"])  # les valeurs de l'ancienne image ne sont pas recopiées
            self.assertNotIn("Cmd", cree)
            self.assertEqual(cree["HostConfig"]["Binds"], ["/srv/couch:/opt/couchdb/data"])
            self.assertEqual(list(etat["conteneurs"]), ["c2"])
            self.assertEqual(etat["conteneurs"]["c2"]["Name"], "/obsidian-couchdb")
            self.assertTrue(etat["conteneurs"]["c2"]["State"]["Running"])
            v = piadmin.versions_conteneurs(self.config, attendre=True)["obsidian-couchdb"]
            self.assertEqual((v["version"], v["maj"]), ("3.5.0", False))
        finally:
            self.config.docker, piadmin.time.sleep = ancien_sock, ancien_sleep
            srv.shutdown()

    def test_recreation_ratee_remet_l_ancien(self):
        sock, etat, srv = self._faux_docker(demarre_bien=False)
        ancien_sock, ancien_sleep = self.config.docker, piadmin.time.sleep
        self.config.docker = sock
        piadmin.time.sleep = lambda x: None
        try:
            self.assertEqual(piadmin.recreer_conteneur(self.config, "obsidian-couchdb"), 1)
            self.assertEqual(list(etat["conteneurs"]), ["c1"])
            self.assertEqual(etat["conteneurs"]["c1"]["Name"], "/obsidian-couchdb")
            self.assertTrue(etat["conteneurs"]["c1"]["State"]["Running"])
        finally:
            self.config.docker, piadmin.time.sleep = ancien_sock, ancien_sleep
            srv.shutdown()

    def test_trop_d_essais(self):
        s = piadmin.Sessions()
        for _ in range(5):
            s.echec("1.2.3.4")
        self.assertTrue(s.bloque("1.2.3.4"))
        self.assertFalse(s.bloque("1.2.3.5"))
        for i in range(30):  # attaque répartie sur beaucoup d'adresses
            s.echec(f"5.6.7.{i}")
        self.assertTrue(s.bloque("9.9.9.9"))


if __name__ == "__main__":
    unittest.main()
