"""Tri automatique sur le Pi + déplacement local (sans retéléchargement) sur les PC."""
import time
from pathlib import Path

from tests.test_fichiers import Banc
import tri  # noqa: E402  (serveur/ est dans sys.path grâce à test_fichiers)
from syncmaison import fichiers


class TestTri(Banc):
    def setUp(self):
        super().setUp()
        t = Path(self.tmp.name)
        # Chaque PC synchronise images, videos et telechargements.
        self.racines = {}
        self.sd = {}
        for n in ("bureau", "portable"):
            api = self.pc[n][0].api
            etat = self.pc[n][0].etat
            self.racines[n] = {d: t / n / d for d in ("images", "videos", "telechargements")}
            for r in self.racines[n].values():
                r.mkdir(parents=True)
            self.sd[n] = (api, etat)
        positions = {}
        self.positions = positions
        lieux = tri.Lieux()

        def faux_exiftool(exe, chemins):
            return {str(c): positions.get(Path(c).name) for c in chemins}
        tri.lire_positions = faux_exiftool
        self.trieur = tri.Trieur(self.serveur.depot, exiftool="exiftool", lieux=lieux, attente=0)

    def tout(self, n):
        api, etat = self.sd[n]
        fichiers.synchroniser_tous(api, etat, self.racines[n], n)

    def test_par_pays_puis_region_puis_non(self):
        b, p = self.racines["bureau"], self.racines["portable"]
        self.assertEqual(self.trieur.mode(), "pays")  # par défaut
        self.toucher(b["images"] / "Appareil photo telephone" / "IMG_1.jpg", "photo montréal")
        self.toucher(b["images"] / "IMG_4.jpg", "photo de paris")
        self.toucher(b["images"] / "Vacances" / "IMG_3.jpg", "rangée par moi")
        self.toucher(b["images"] / "France" / "IMG_5.jpg", "dossier à moi, mauvais pays")
        self.positions.update({"IMG_1.jpg": (45.50, -73.57), "IMG_3.jpg": (48.85, 2.35),
                               "IMG_4.jpg": (48.85, 2.35), "IMG_5.jpg": (45.50, -73.57)})
        self.tout("bureau")
        self.assertEqual(self.trieur.un_tour(), 2)
        self.tout("portable")
        self.assertTrue((p["images"] / "Appareil photo telephone" / "Canada" / "IMG_1.jpg").exists())
        self.assertTrue((p["images"] / "France" / "IMG_4.jpg").exists())
        self.assertEqual(self.trieur.un_tour(), 0)
        # L'utilisateur choisit « par région » dans l'app : les photos rangées par le tri suivent
        self.serveur.depot.regler("tri", "region")
        self.assertEqual(self.trieur.un_tour(), 2)
        self.tout("portable")
        self.assertTrue((p["images"] / "Appareil photo telephone" / "Canada" / "Québec" / "IMG_1.jpg").exists())
        self.assertTrue((p["images"] / "France" / "Île-de-France" / "IMG_4.jpg").exists())
        self.assertTrue((p["images"] / "Vacances" / "IMG_3.jpg").exists())
        self.assertTrue((p["images"] / "France" / "IMG_5.jpg").exists())
        # Retour « par pays », puis « non » : plus rien ne bouge
        self.serveur.depot.regler("tri", "pays")
        self.assertEqual(self.trieur.un_tour(), 2)
        self.serveur.depot.regler("tri", "non")
        self.toucher(b["telechargements"] / "film.mp4", "vidéo")
        self.tout("bureau")
        self.assertEqual(self.trieur.un_tour(), 0)

    def test_tri_videos_et_photos(self):
        self.serveur.depot.regler("tri", "region")
        b = self.racines["bureau"]
        self.toucher(b["telechargements"] / "film.mp4", "vidéo")
        self.toucher(b["images"] / "Appareil photo telephone" / "IMG_1.jpg", "photo montréal")
        self.toucher(b["images"] / "Appareil photo telephone" / "IMG_2.jpg", "photo sans gps")
        self.toucher(b["images"] / "Vacances" / "IMG_3.jpg", "rangée par moi")
        self.toucher(b["telechargements"] / "IMG_4.jpg", "photo de paris")
        self.positions.update({"IMG_1.jpg": (45.50, -73.57), "IMG_3.jpg": (48.85, 2.35), "IMG_4.jpg": (48.85, 2.35)})
        self.tout("bureau")
        self.tout("portable")
        self.assertEqual(self.trieur.un_tour(), 3)
        # Le portable : déplacé chez lui sans retéléchargement.
        api, etat = self.sd["portable"]
        appels = []
        vrai = api.telecharger
        api.telecharger = lambda *a, **k: appels.append(a) or vrai(*a, **k)
        self.tout("portable")
        p = self.racines["portable"]
        self.assertEqual((p["videos"] / "film.mp4").read_text(), "vidéo")
        self.assertEqual((p["images"] / "Appareil photo telephone" / "Canada" / "Québec" / "IMG_1.jpg").read_text(), "photo montréal")
        self.assertFalse((p["telechargements"] / "film.mp4").exists())
        self.assertTrue((p["images"] / "France" / "Île-de-France" / "IMG_4.jpg").exists())
        self.assertTrue((p["images"] / "Appareil photo telephone" / "IMG_2.jpg").exists())
        self.assertTrue((p["images"] / "Vacances" / "IMG_3.jpg").exists())
        self.assertEqual(appels, [])
        # Le bureau aussi, puis plus rien ne bouge.
        self.tout("bureau")
        self.assertTrue((b["images"] / "Appareil photo telephone" / "Canada" / "Québec" / "IMG_1.jpg").exists())
        self.assertFalse((b["images"] / "Appareil photo telephone" / "IMG_1.jpg").exists())
        self.assertEqual(self.trieur.un_tour(), 0)
        self.tout("bureau")
        self.tout("portable")
        self.assertTrue((p["images"] / "Appareil photo telephone" / "Canada" / "Québec" / "IMG_1.jpg").exists())
        # Même nom déjà présent : pas d'écrasement.
        self.toucher(b["telechargements"] / "film.mp4", "autre vidéo")
        self.tout("bureau")
        self.trieur.un_tour()
        self.tout("bureau")
        self.assertEqual((b["videos"] / "film (2).mp4").read_text(), "autre vidéo")
        self.assertEqual((b["videos"] / "film.mp4").read_text(), "vidéo")
