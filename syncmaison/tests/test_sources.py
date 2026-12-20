"""Tests des apps hors Ubuntu (dépôts tiers et .deb)."""
import json
import subprocess
from pathlib import Path

from tests.test_fichiers import Banc
from syncmaison import sources

POLICY_DEPOT = """zoom:
  Installed: 6.2.0
  Candidate: 6.2.0
  Version table:
 *** 6.2.0 500
        500 https://repo.exemple.com/debian stable/main amd64 Packages
        100 /var/lib/dpkg/status
"""
POLICY_DEB = """wifiman-desktop:
  Installed: 1.1.3
  Candidate: 1.1.3
  Version table:
 *** 1.1.3 100
        100 /var/lib/dpkg/status
"""
POLICY_UBUNTU = """vlc:
  Installed: 3.0.20-3build6
  Candidate: 3.0.20-3build6
  Version table:
 *** 3.0.20-3build6 500
        500 http://ca.archive.ubuntu.com/ubuntu noble/universe amd64 Packages
        100 /var/lib/dpkg/status
"""


def faux_lancer(sorties):
    def lancer(cmd, **kw):
        cle = cmd[-1]
        return subprocess.CompletedProcess(cmd, 0, sorties.get(cle, ""), "")
    return lancer


class TestOrigine(Banc):
    def test_origines(self):
        orig = sources._lancer
        sources._lancer = faux_lancer({"zoom": POLICY_DEPOT, "wifiman-desktop": POLICY_DEB, "vlc": POLICY_UBUNTU})
        try:
            self.assertEqual(sources.origine("zoom"), {"type": "depot", "url": "https://repo.exemple.com/debian", "version": "6.2.0"})
            self.assertEqual(sources.origine("wifiman-desktop"), {"type": "deb", "version": "1.1.3"})
            self.assertEqual(sources.origine("vlc")["type"], "ubuntu")
        finally:
            sources._lancer = orig

    def test_deb_partage_puis_plan(self):
        t = Path(self.tmp.name)
        deb = t / "wifiman.deb"
        deb.write_bytes(b"faux contenu deb")
        a, b = self.pc["bureau"][0].api, self.pc["portable"][0].api
        orig = (sources.origine, sources.trouver_deb, sources.dans_depots)
        sources.origine = lambda p: {"type": "deb", "version": "1.1.3"}
        sources.trouver_deb = lambda p, v: deb if v else (deb if p == 'zoom' else None)
        sources.dans_depots = lambda p: False
        try:
            deja = {}
            info = sources.publier(a, "wifiman-desktop", deja)
            self.assertEqual(info["type"], "deb")
            self.assertIsNone(sources.publier(a, "wifiman-desktop", deja))  # pas deux fois
            plans = sources.planifier(b, [{"source": "apt-app", "nom": "wifiman-desktop", "appareil": "bureau"},
                                          {"source": "apt-app", "nom": "inconnu", "appareil": "bureau"},
                                          {"source": "apt-app", "nom": "zoom", "appareil": "bureau"}])
            self.assertEqual([p["plan"] for p in plans], ["deb", "introuvable", "deb_local"])
            dossier = t / "prep"
            dossier.mkdir()
            args, erreurs = sources.preparer(b, plans, dossier)
            self.assertEqual(len(args), 2)
            self.assertTrue(args[0].startswith("deb:") and args[0].endswith(".deb"))
            self.assertTrue(args[1].startswith(f"deb:{dossier}"))  # copie du .deb local
            self.assertEqual(Path(args[0][4:]).read_bytes(), b"faux contenu deb")
            self.assertEqual(len(erreurs), 1)
        finally:
            sources.origine, sources.trouver_deb, sources.dans_depots = orig

    def test_depot_prepare_avec_cle(self):
        t = Path(self.tmp.name)
        b = self.pc["portable"][0].api
        info = {"type": "depot", "url": "https://repo.exemple.com/debian", "version": "1",
                "fichiers": [{"nom": "exemple.list", "contenu": "deb [signed-by=/etc/apt/keyrings/exemple.gpg] https://repo.exemple.com/debian stable main\n"},
                             {"nom": "../../etc/passwd", "contenu": "piège"}],
                "cles": [{"chemin": "/etc/apt/keyrings/exemple.gpg", "contenu": "Q0xF"},
                         {"chemin": "/etc/sudoers.d/x", "contenu": "Q0xF"}]}
        a = self.pc["bureau"][0].api
        a.ecrire_objet("apps-sources", "zoom", 0, json.dumps(info).encode())
        orig = sources.dans_depots
        sources.dans_depots = lambda p: False
        try:
            plans = sources.planifier(b, [{"source": "apt-app", "nom": "zoom", "appareil": "bureau"}])
            self.assertEqual(plans[0]["plan"], "depot")
            self.assertEqual(plans[0]["url"], "https://repo.exemple.com/debian")
            dossier = t / "prep2"
            dossier.mkdir()
            args, erreurs = sources.preparer(b, plans, dossier)
            self.assertEqual(args, [f"depot:{dossier / 'depot0'}", "apt:zoom"])
            manifeste = (dossier / "depot0" / "manifeste").read_text()
            self.assertEqual(manifeste, "source exemple.list\ncle /etc/apt/keyrings/exemple.gpg cle0\n")
        finally:
            sources.dans_depots = orig

    def test_cles_seulement_dans_dossiers_apt(self):
        self.assertEqual(sources._cles("deb [arch=amd64 signed-by=/usr/share/keyrings/a.gpg] https://x y z\n"
                                       "Signed-By: /home/x/cle.gpg\n"), ["/usr/share/keyrings/a.gpg"])


class TestDependances(Banc):
    def test_dependances_deb_recursives(self):
        orig = (sources._lancer, sources.origine)
        deps = {"coolercontrol": "coolercontrold (= 5.1.1), libc6 (>= 2.34), , ",
                "coolercontrold": "liquidctl | python3-liquidctl, libc6",
                "liquidctl": ""}
        types = {"coolercontrold": "deb", "libc6": "ubuntu", "liquidctl": "absent",
                 "python3-liquidctl": "deb"}
        sources._lancer = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, deps.get(cmd[-1], ""), "")
        sources.origine = lambda p: {"type": types.get(p, "ubuntu"), "version": "1"}
        try:
            self.assertEqual(sources.dependances_hors_depots("coolercontrol"),
                             ["coolercontrold", "python3-liquidctl"])
        finally:
            sources._lancer, sources.origine = orig

    def test_deb_avec_dependances_prepare(self):
        t = Path(self.tmp.name)
        a, b = self.pc["bureau"][0].api, self.pc["portable"][0].api
        for nom in ("cc_5.1.1.deb", "ccd_5.1.1.deb"):
            f = t / nom
            f.write_bytes(nom.encode())
            a.envoyer("paquets", nom, f, 0, __import__("syncmaison.fichiers").fichiers.empreinte(f), 1.0)
        a.ecrire_objet("apps-sources", "coolercontrol", 0, json.dumps(
            {"type": "deb", "chemin": "cc_5.1.1.deb", "dependances": ["ccd_5.1.1.deb"], "version": "5.1.1"}).encode())
        orig = (sources.dans_depots, sources.trouver_deb)
        sources.dans_depots = lambda p: False
        sources.trouver_deb = lambda p, v: None
        try:
            plans = sources.planifier(b, [{"source": "apt-app", "nom": "coolercontrol", "appareil": "bureau"}])
            dossier = t / "prep3"
            dossier.mkdir()
            args, erreurs = sources.preparer(b, plans, dossier)
            self.assertEqual(args, [f"deb:{dossier / 'cc_5.1.1.deb'}", f"deb:{dossier / 'ccd_5.1.1.deb'}"])
            self.assertEqual(erreurs, [])
        finally:
            sources.dans_depots, sources.trouver_deb = orig

    def test_reecriture_signed_by(self):
        import re
        chemin = "/etc/apt/keyrings/syncmaison-x.gpg"
        texte = "deb https://a/x stable main\ndeb [arch=amd64] https://a/x stable main\n# deb https://a/x\n"
        texte = re.sub(r"^(\s*deb(?:-src)?)\s+(?!\[)", rf"\1 [signed-by={chemin}] ", texte, flags=re.M)
        texte = re.sub(r"^(\s*deb(?:-src)?)\s+\[(?![^\]]*signed-by)", rf"\1 [signed-by={chemin} ", texte, flags=re.M)
        self.assertEqual(texte, f"deb [signed-by={chemin}] https://a/x stable main\n"
                                f"deb [signed-by={chemin} arch=amd64] https://a/x stable main\n# deb https://a/x\n")
