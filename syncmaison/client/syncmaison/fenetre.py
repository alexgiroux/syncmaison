"""Application graphique SyncMaison (GTK 4 + libadwaita, style GNOME).

  syncmaison fenetre                     fenêtre principale (ou assistant au premier lancement)
  python3 -m syncmaison.fenetre --question-apps   (utilisé par le service) : « Installer ces apps ? »
"""
from __future__ import annotations
from .langue import T

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import __version__  # noqa: E402
from .config import (ADRESSE_LOCALE_DEFAUT, nom_ordinateur, DOSSIER_DONNEES, DOSSIERS_XDG, FICHIER_CONFIG,  # noqa: E402
                     Config, resoudre_dossiers, sauver)

ID_APP = "io.github.syncmaison.SyncMaison"
FICHIER_STATUT = DOSSIER_DONNEES / "statut.json"
FICHIER_APPS = DOSSIER_DONNEES / "apps.json"
FICHIER_BT = DOSSIER_DONNEES / "bluetooth.json"

DOSSIERS = {  # identifiant -> (titre, icône)
    "bureau": (T("Bureau"), "user-desktop-symbolic"),
    "documents": (T("Documents"), "folder-documents-symbolic"),
    "musique": (T("Musique"), "folder-music-symbolic"),
    "images": (T("Images"), "folder-pictures-symbolic"),
    "videos": (T("Vidéos"), "folder-videos-symbolic"),
    "telechargements": (T("Téléchargements"), "folder-download-symbolic"),
}
SOURCES = {"apt": T("Paquet Ubuntu"), "apt-app": T("Application Ubuntu"), "snap": "Snap", "flatpak": "Flatpak"}

# Accueil (1.20) : identifiant, icône, titre, description (textes traduits à l'affichage).
TUILES = [
    ("dossiers", "folder-symbolic", "Mes dossiers", "Ce qui est copié sur ton serveur"),
    ("apps", "view-app-grid-symbolic", "Applications", "Celles de tes autres appareils"),
    ("reseau", "network-wireless-symbolic", "Wi-Fi et Bluetooth", "Réseaux, appareils, Internet mobile"),
    ("copier", "edit-paste-symbolic", "Copier-coller", "Entre tes appareils"),
    ("contacts", "x-office-address-book-symbolic", "Contacts et agendas", "Les mêmes partout"),
    ("securite", "channel-secure-symbolic", "Sécurité", "Chiffrement et coffres"),
    ("partager", "emblem-shared-symbolic", "Partager", "Liens et édition à plusieurs"),
    ("plus", "emblem-system-symbolic", "Plus", "Mises à jour, langue, bureau, connexion"),
]

CSS = b"""
.sm-bandeau { border-radius: 18px; padding: 16px 20px; color: white; }
.sm-bandeau.sm-ok { background: #1a7f44; }
.sm-bandeau.sm-attention { background: #b45309; }
.sm-bandeau.sm-info { background: #1d5bc7; }
.sm-etat { font-size: 1.35em; font-weight: 700; }
.sm-maintenant { color: white; background: rgba(255,255,255,0.18); border-radius: 999px; padding: 6px 16px; }
.sm-tuile { border-radius: 18px; padding: 16px; min-height: 96px; background: alpha(@window_fg_color, 0.06); }
.sm-tuile:hover { background: alpha(@accent_bg_color, 0.14); }
.sm-titre { font-size: 1.15em; font-weight: 700; }
.sm-badge { color: #1a7f44; font-weight: 600; }
.sm-badge.sm-avertir { color: #b45309; }
"""


def installer_css():
    fournisseur = Gtk.CssProvider()
    fournisseur.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), fournisseur,
                                              Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


def systemctl(*args):
    subprocess.run(["systemctl", "--user", *args], check=False, capture_output=True)


def lire_json(chemin: Path) -> dict:
    try:
        return json.loads(chemin.read_text())
    except (OSError, ValueError):
        return {}


def heure(t: float) -> str:
    return time.strftime("%H h %M", time.localtime(t))


def diagnostiquer(config: Config, erreur: Exception) -> str:
    """Transforme une erreur de connexion en conseil compréhensible."""
    import requests
    from urllib.parse import urlsplit
    texte = str(erreur)
    if "code invalide" in texte or "expiré" in texte:
        return T("Ce code ne marche pas ou il a expiré (15 minutes, une seule fois). Crée-en un nouveau dans la Console Pi.")
    if "trop d'essais" in texte:
        return T("Trop d'essais ratés : attends 10 minutes, puis crée un nouveau code dans la Console Pi.")
    if "jeton invalide" in texte or "401" in texte:
        return T("Le serveur répond, mais refuse ce jeton. Vérifie-le, ou crée-en un nouveau sur le Pi.")
    u = urlsplit(config.serveur)
    if u.scheme == "https" and config.adresse_locale:
        hote = config.adresse_locale if ":" in config.adresse_locale else f"{config.adresse_locale}:{u.port or 8770}"
        try:
            requests.get(f"http://{hote}/", timeout=3)
            return (T("Le serveur répond, mais il n'a pas encore le HTTPS.\n\n"
                    f"Mets « http://{hote} » comme adresse publique pour l'instant, "
                    "puis lance « sudo ./activer-https.sh » sur le Pi pour la synchro hors de la maison."))
        except requests.RequestException:
            pass
    return T(f"Vérifie l'adresse et que le serveur tourne sur le Pi.\n\nDétail : {texte[:300]}")


# --------------------------------------------------------------------------
# Assistant de premier lancement
# --------------------------------------------------------------------------
class Assistant(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="SyncMaison", default_width=520, default_height=640)
        self.toasts = Adw.ToastOverlay()
        self.nav = Adw.NavigationView()
        self.toasts.set_child(self.nav)
        self.set_content(self.toasts)
        self.nav.add(self._page_bienvenue())
        self.nav.add(self._page_connexion())

    def _page_bienvenue(self):
        statut = Adw.StatusPage(
            icon_name="emblem-synchronizing-symbolic", title=T("Bienvenue dans SyncMaison"),
            description=T("Tes dossiers, tes applications, tes réglages et tes Wi-Fi, "
                        "pareils sur tous tes ordinateurs, et gardés en sécurité sur ton NAS."))
        bouton = Gtk.Button(label=T("Commencer"), halign=Gtk.Align.CENTER)
        bouton.add_css_class("suggested-action")
        bouton.add_css_class("pill")
        bouton.connect("clicked", lambda *_: self.nav.push_by_tag("connexion"))
        statut.set_child(bouton)
        vue = Adw.ToolbarView()
        vue.add_top_bar(Adw.HeaderBar(show_title=False))
        vue.set_content(statut)
        return Adw.NavigationPage(child=vue, title=T("Bienvenue"), tag="bienvenue")

    def _page_connexion(self):
        page = Adw.PreferencesPage()
        groupe = Adw.PreferencesGroup(
            title=T("Ton serveur"),
            description=T("Dans la Console Pi › SyncMaison › « Relier un nouvel appareil », choisis "
                        "« PC Ubuntu ». Entre le code affiché (15 minutes, une seule fois) ou colle "
                        "l'adresse de la page ouverte par le code QR."))
        self.e_jeton = Adw.EntryRow(title=T("Code de jumelage (ex. ABCD-EFGH) ou lien"))
        self.e_jeton.connect("changed", self._code_change)
        self.e_serveur = Adw.EntryRow(title=T("Adresse publique (ex. https://maison.duckdns.org:8770)"))
        self.e_locale = Adw.EntryRow(title=T("Adresse du Pi à la maison"), text=ADRESSE_LOCALE_DEFAUT)
        self.l_trouve = Adw.ActionRow(title=T("Recherche du serveur à la maison…"))
        self.l_trouve.add_prefix(Gtk.Image(icon_name="network-workgroup-symbolic"))
        for r in (self.l_trouve, self.e_jeton, self.e_serveur, self.e_locale):
            groupe.add(r)
        page.add(groupe)
        self._chercher_serveur()
        wifi = Adw.PreferencesGroup(
            title=T("Phrase secrète"),
            description=T("Elle chiffre tes mots de passe Wi-Fi et ton presse-papier. Mets la même sur tous "
                        "tes appareils (chaque utilisateur a la sienne). Le Pi et le NAS ne la connaissent jamais."))
        self.e_phrase = Adw.PasswordEntryRow(title=T("Phrase secrète"))
        wifi.add(self.e_phrase)
        page.add(wifi)

        self.bouton = Gtk.Button(label=T("Se connecter"), halign=Gtk.Align.CENTER, margin_top=12)
        self.bouton.add_css_class("suggested-action")
        self.bouton.add_css_class("pill")
        self.bouton.connect("clicked", self._connecter)
        g = Adw.PreferencesGroup()
        g.add(self.bouton)
        page.add(g)
        vue = Adw.ToolbarView()
        vue.add_top_bar(Adw.HeaderBar())
        vue.set_content(page)
        return Adw.NavigationPage(child=vue, title=T("Connexion"), tag="connexion")

    def _chercher_serveur(self):
        """1.21 : le serveur répond sur le réseau de la maison ; il ne reste que le code à entrer."""
        from .api import decouvrir

        def fini(trouves):
            if trouves:
                t = trouves[0]
                if not self.e_serveur.get_text().strip():
                    self.e_serveur.set_text(t["serveur"])
                    self.e_locale.set_text(t["locale"])
                    self.empreinte_lien = t["empreinte"]
                self.l_trouve.set_title(T("✓ Serveur trouvé : ") + (t["nom"] or t["locale"]))
                self.l_trouve.set_subtitle(T("Il ne reste qu'à entrer le code de jumelage."))
            else:
                self.l_trouve.set_title(T("Serveur pas trouvé automatiquement"))
                self.l_trouve.set_subtitle(T("Entre son adresse ci-dessous, ou colle le lien du code QR."))
            return False
        threading.Thread(target=lambda: GLib.idle_add(fini, decouvrir(3.0)), daemon=True).start()

    def _code_change(self, *_):
        """Lien collé : on remplit l'adresse et on ne garde que le code."""
        from .api import analyser_lien
        texte = self.e_jeton.get_text()
        lien = analyser_lien(texte)
        code, serveur, locale = lien["code"], lien["serveur"], lien["locale"]
        if serveur and code:
            self.empreinte_lien = lien["empreinte"]  # vérifiée au jumelage
            self.e_serveur.set_text(serveur)
            if locale:
                self.e_locale.set_text(locale)
            GLib.idle_add(self.e_jeton.set_text, code)

    def _connecter(self, *_):
        from .api import est_code
        saisie = self.e_jeton.get_text().strip()
        config = Config(
            serveur=self.e_serveur.get_text().strip().rstrip("/"),
            jeton=saisie,
            nom_appareil=nom_ordinateur(),
            adresse_locale=self.e_locale.get_text().strip(),
            phrase_wifi=self.e_phrase.get_text(),
        )
        if not config.serveur.startswith(("https://", "http://")) or not saisie:
            self.toasts.add_toast(Adw.Toast(title=T("Il manque le code ou l'adresse (https://…)")))
            return
        if not config.phrase_wifi:
            self.toasts.add_toast(Adw.Toast(title=T("Entre la phrase secrète (la même que sur tes autres appareils)")))
            return
        self.bouton.set_sensitive(False)
        self.bouton.set_label(T("Connexion…"))

        def essai():
            from .api import Api
            from .config import enregistrer_ca
            from .principal import creer_api
            try:
                api = creer_api(config, 15)
                if est_code(saisie):  # code de jumelage : la clé arrive directement du Pi
                    api = Api(config.serveur, "", 15, config.adresse_locale,
                              empreinte_attendue=getattr(self, "empreinte_lien", ""))
                    d = api.appairer(saisie)
                    config.jeton = d["jeton"]
                    config.nom_appareil = d.get("appareil") or config.nom_appareil
                    enregistrer_ca(config, api.ca_pem)
                    api = creer_api(config, 15)
                mode = api.choisir()
                GLib.idle_add(self._reussi, config, mode)
            except Exception as e:
                GLib.idle_add(self._echec, diagnostiquer(config, e))
        threading.Thread(target=essai, daemon=True).start()

    def _echec(self, message):
        self.bouton.set_sensitive(True)
        self.bouton.set_label(T("Se connecter"))
        dialogue = Adw.AlertDialog(heading=T("Connexion impossible"), body=message)
        dialogue.add_response("ok", "OK")
        dialogue.present(self)

    def _reussi(self, config, mode):
        sauver(config)
        systemctl("enable", "syncmaison.service")
        systemctl("restart", "syncmaison.service")  # relit la nouvelle configuration
        app = self.get_application()
        FenetrePrincipale(app).present()
        self.close()


# --------------------------------------------------------------------------
# Fenêtre principale
# --------------------------------------------------------------------------
class FenetrePrincipale(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="SyncMaison", default_width=560, default_height=760)
        self.config = Config.charger()
        self.toasts = Adw.ToastOverlay()

        entete = Adw.HeaderBar(title_widget=Adw.WindowTitle(title="SyncMaison", subtitle=f"{self.config.nom_appareil} · version {__version__}"))
        rafraichir = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text=T("Synchroniser maintenant"))
        rafraichir.connect("clicked", self._maintenant)
        self.b_retour = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text=T("Retour"), visible=False)
        self.b_retour.connect("clicked", lambda *_: self.navigation.pop())
        entete.pack_start(self.b_retour)
        entete.pack_start(rafraichir)
        menu = Gio.Menu()
        menu.append(T("Reconfigurer ce PC"), "app.reconfigurer")
        menu.append(T("À propos de SyncMaison"), "app.apropos")
        entete.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text=T("Menu")))

        # 1.20 : accueil en grandes tuiles ; chaque tuile ouvre une page de réglages.
        self.pages = {ident: Adw.PreferencesPage() for ident, *_ in TUILES}
        self.pages_nav = {}
        self._sur("plus")
        self._groupe_etat()
        self._sur("apps")
        self._groupe_apps()
        self._sur("reseau")
        self._groupe_bluetooth()
        self._sur("dossiers")
        self._groupe_dossiers()
        self._groupe_partages()
        self._groupe_a_la_demande()
        self._groupe_restaurer()
        self._sur("securite")
        self._groupe_chiffrement()
        self._groupe_coffres()
        self._sur("partager")
        self._groupe_liens()
        self._groupe_options()
        self._sur("plus")
        self._groupe_connexion()

        self.navigation = Adw.NavigationView()
        self.navigation.add(Adw.NavigationPage(title="SyncMaison", tag="accueil", child=self._accueil()))
        vue = Adw.ToolbarView()
        vue.add_top_bar(entete)
        self.banniere = Adw.Banner(title=T("Le serveur est injoignable. Nouvel essai bientôt."))
        vue.add_top_bar(self.banniere)
        vue.set_content(self.navigation)
        self.toasts.set_child(vue)
        self.set_content(self.toasts)
        self.navigation.connect("notify::visible-page", self._page_changee)

        self._rafraichir()
        GLib.timeout_add_seconds(2, self._rafraichir)

    # -- accueil en tuiles (1.20) ------------------------------------------------
    def _sur(self, ident):
        """Les groupes créés ensuite vont dans la page de cette tuile."""
        self.page = self.pages[ident]

    def _accueil(self):
        installer_css()
        defil = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        clamp = Adw.Clamp(maximum_size=820)
        boite = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14,
                        margin_top=18, margin_bottom=24, margin_start=18, margin_end=18)
        # Bandeau d'état
        self.bandeau = Gtk.Box(spacing=14)
        self.bandeau.add_css_class("sm-bandeau")
        self.icone_etat = Gtk.Image(icon_name="emblem-synchronizing-symbolic", pixel_size=32)
        textes = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        self.t_etat = Gtk.Label(label=T("Chargement…"), xalign=0, wrap=True)
        self.t_etat.add_css_class("sm-etat")
        self.t_etat_detail = Gtk.Label(xalign=0, wrap=True)
        textes.append(self.t_etat)
        textes.append(self.t_etat_detail)
        maintenant = Gtk.Button(label=T("Synchroniser maintenant"), valign=Gtk.Align.CENTER)
        maintenant.add_css_class("sm-maintenant")
        maintenant.connect("clicked", self._maintenant)
        self.bandeau.append(self.icone_etat)
        self.bandeau.append(textes)
        self.bandeau.append(maintenant)
        boite.append(self.bandeau)
        aide = Gtk.Label(label=T("Clique sur une tuile pour voir ou changer ce qui se passe."), xalign=0, wrap=True)
        aide.add_css_class("dim-label")
        boite.append(aide)
        grille = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                             min_children_per_line=2, max_children_per_line=4,
                             column_spacing=12, row_spacing=12)
        self.badges = {}
        for ident, icone, titre, detail in TUILES:
            b = Gtk.Button()
            b.add_css_class("sm-tuile")
            c = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            c.append(Gtk.Image(icon_name=icone, pixel_size=32, halign=Gtk.Align.START))
            t = Gtk.Label(label=T(titre), xalign=0, wrap=True)
            t.add_css_class("sm-titre")
            c.append(t)
            d = Gtk.Label(label=T(detail), xalign=0, wrap=True)
            d.add_css_class("dim-label")
            c.append(d)
            badge = Gtk.Label(xalign=0, visible=False)
            badge.add_css_class("sm-badge")
            c.append(badge)
            self.badges[ident] = badge
            b.set_child(c)
            b.connect("clicked", self._ouvrir, ident)
            grille.append(b)
        boite.append(grille)
        clamp.set_child(boite)
        defil.set_child(clamp)
        return defil

    def _ouvrir(self, _b, ident):
        if ident not in self.pages_nav:
            titre = next(T(t) for i, _ic, t, _d in TUILES if i == ident)
            self.pages_nav[ident] = Adw.NavigationPage(title=titre, tag=ident, child=self.pages[ident])
        self.navigation.push(self.pages_nav[ident])

    def _page_changee(self, *_):
        page = self.navigation.get_visible_page()
        self.b_retour.set_visible(page is not None and page.get_tag() != "accueil")

    def _badge(self, ident, texte):
        b = self.badges.get(ident)
        if b is None:
            return
        b.set_label(texte or "")
        b.set_visible(bool(texte))
        if texte and texte.startswith("⚠"):
            b.add_css_class("sm-avertir")
        else:
            b.remove_css_class("sm-avertir")

    # -- groupes ---------------------------------------------------------------
    def _groupe_etat(self):
        g = Adw.PreferencesGroup(title=T("Activité"))
        self.activite = Adw.ExpanderRow(title=T("Activité récente"), subtitle=T("Rien pour l'instant"))
        self.lignes_activite: list[Gtk.Widget] = []
        g.add(self.activite)
        self.page.add(g)

    def _groupe_apps(self):
        self.g_apps = Adw.PreferencesGroup(
            title=T("Applications proposées"),
            description=T("Installées sur tes autres ordinateurs. Rien ne s'installe sans ton accord."))
        self.lignes_apps: list[Gtk.Widget] = []
        self.cle_apps = None
        self.propositions: list[dict] = []
        boite = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        tout_ignorer = Gtk.Button(label=T("Tout ignorer"))
        tout_ignorer.add_css_class("flat")
        tout_ignorer.connect("clicked", self._tout_ignorer)
        self.b_tout_installer = Gtk.Button(label=T("Tout installer"))
        self.b_tout_installer.add_css_class("suggested-action")
        self.b_tout_installer.connect("clicked", lambda *_: self._installer_liste(list(self.propositions)))
        boite.append(tout_ignorer)
        boite.append(self.b_tout_installer)
        self.g_apps.set_header_suffix(boite)
        self.page.add(self.g_apps)

    def _groupe_bluetooth(self):
        self.g_bt = Adw.PreferencesGroup(
            title=T("Appareils Bluetooth à jumeler"),
            description=T("Déjà jumelés sur ton autre PC. Mets l'appareil en mode jumelage, puis clique « Jumeler »."))
        self.lignes_bt: list[Gtk.Widget] = []
        self.cle_bt = None
        self.g_bt.set_visible(False)
        self.page.add(self.g_bt)

    def _jumeler(self, bouton, appareil):
        from .bluetooth import jumeler
        bouton.set_sensitive(False)
        bouton.set_label(T("Recherche…"))

        def travail():
            ok, message = jumeler(appareil["mac"])
            GLib.idle_add(self._apres_jumelage, bouton, appareil, ok, message)
        threading.Thread(target=travail, daemon=True).start()

    def _apres_jumelage(self, bouton, appareil, ok, message):
        if ok:
            self.toasts.add_toast(Adw.Toast(title=T(f"{appareil['nom']} est jumelé")))
            self._retirer_bt(appareil, refuser=False)
            self._maintenant()
        else:
            bouton.set_sensitive(True)
            bouton.set_label(T("Réessayer"))
            dialogue = Adw.AlertDialog(heading=T(f"Jumelage de {appareil['nom']} impossible"), body=message)
            dialogue.add_response("ok", "OK")
            dialogue.present(self)

    def _retirer_bt(self, appareil, refuser=True):
        etat = lire_json(FICHIER_BT)
        etat["en_attente"] = [a for a in etat.get("en_attente", []) if a["ident"] != appareil["ident"]]
        if refuser:
            etat.setdefault("refuses", []).append(appareil["ident"])
        tmp = FICHIER_BT.with_suffix(".tmp")
        tmp.write_text(json.dumps(etat, indent=1))
        os.chmod(tmp, 0o600)
        os.replace(tmp, FICHIER_BT)
        self._rafraichir()

    def _rafraichir_bt(self):
        attente = lire_json(FICHIER_BT).get("en_attente", [])
        cle = json.dumps(attente, sort_keys=True)
        if cle == self.cle_bt:
            return
        self.cle_bt = cle
        for w in self.lignes_bt:
            self.g_bt.remove(w)
        self.lignes_bt = []
        for a in attente:
            r = Adw.ActionRow(title=GLib.markup_escape_text(a["nom"]), subtitle=T(f"Jumelé sur {a['appareil']}"))
            icone = f"{a['icone']}-symbolic" if a.get("icone") else "bluetooth-active-symbolic"
            r.add_prefix(Gtk.Image(icon_name=icone))
            ignorer = Gtk.Button(label=T("Ignorer"), valign=Gtk.Align.CENTER)
            ignorer.add_css_class("flat")
            ignorer.connect("clicked", lambda _b, a=a: self._retirer_bt(a))
            bouton = Gtk.Button(label=T("Jumeler"), valign=Gtk.Align.CENTER)
            bouton.add_css_class("suggested-action")
            bouton.connect("clicked", self._jumeler, a)
            r.add_suffix(ignorer)
            r.add_suffix(bouton)
            self.g_bt.add(r)
            self.lignes_bt.append(r)
        self.g_bt.set_visible(bool(attente))

    def _groupe_dossiers(self):
        g = Adw.PreferencesGroup(title=T("Dossiers synchronisés"))
        tous = resoudre_dossiers({i: "auto" for i in DOSSIERS_XDG})
        for ident, (titre, icone) in DOSSIERS.items():
            reglage = self.config.reglages_dossiers.get(ident, "auto")
            chemin = self.config.dossiers.get(ident) or tous.get(ident)
            row = Adw.SwitchRow(title=titre, subtitle=str(chemin or T("introuvable sur ce PC")),
                                active=reglage != "non")
            row.add_prefix(Gtk.Image(icon_name=icone))
            row.connect("notify::active", self._changer_dossier, ident, reglage)
            g.add(row)
        self.page.add(g)

    # -- dossiers partagés, fichiers à la demande, coffres, liens (1.17) ----------
    def _api(self):
        from .principal import creer_api
        api = creer_api(self.config, 30)
        api.choisir()
        return api

    def _en_fond(self, travail, fini):
        """Fait « travail » hors de la fenêtre, puis fini(résultat, erreur) dans la fenêtre."""
        def tache():
            try:
                r, e = travail(), None
            except BaseException as x:  # noqa: BLE001 (SystemExit compris : message pour la personne)
                r, e = None, str(x) or x.__class__.__name__
            GLib.idle_add(lambda: fini(r, e) and False)
        threading.Thread(target=tache, daemon=True).start()

    def _alerte(self, titre, texte):
        d = Adw.AlertDialog(heading=titre, body=texte)
        d.add_response("ok", "OK")
        d.present(self)

    # -- remettre comme avant (1.20) ------------------------------------------------------
    def _groupe_restaurer(self):
        from .espaces import moments_restaurer
        g = Adw.PreferencesGroup(
            title=T("Remettre comme avant"),
            description=T("Un virus ou une fausse manœuvre a abîmé tes fichiers ? Remets un dossier comme il "
                          "était. Rien n'est effacé : la version d'aujourd'hui reste gardée sur le NAS."))
        self.r_ids = list(DOSSIERS)
        self.r_dossier = Adw.ComboRow(title=T("Dossier"), model=Gtk.StringList.new([DOSSIERS[i][0] for i in self.r_ids]),
                                      selected=self.r_ids.index("documents"))
        self.r_moments = moments_restaurer()
        self.r_moment = Adw.ComboRow(title=T("Comme il était"),
                                     model=Gtk.StringList.new([m[0] for m in self.r_moments]), selected=2)
        self.r_retirer = Adw.SwitchRow(title=T("Retirer aussi les fichiers créés depuis"),
                                       subtitle=T("Ils vont dans « Fichiers supprimés » (gardés 1 an)"))
        ligne = Adw.ActionRow(title=T("Voir ce qui changerait"))
        ligne.add_prefix(Gtk.Image(icon_name="document-revert-symbolic"))
        b = Gtk.Button(label=T("Continuer…"), valign=Gtk.Align.CENTER)
        b.connect("clicked", self._essai_restaurer)
        ligne.add_suffix(b)
        for w in (self.r_dossier, self.r_moment, self.r_retirer, ligne):
            g.add(w)
        self.page.add(g)

    def _essai_restaurer(self, bouton):
        from .espaces import texte_essai
        dossier = self.r_ids[self.r_dossier.get_selected()]
        texte_moment, secondes = self.r_moments[self.r_moment.get_selected()]
        quand = time.time() - secondes
        retirer = self.r_retirer.get_active()
        bouton.set_sensitive(False)

        def fini(essai, e):
            bouton.set_sensitive(True)
            if e:
                return self._alerte(T("Remettre comme avant"), e)
            if not essai.get("a_remettre") and not (retirer and essai.get("nouveaux")):
                return self._alerte(T("Remettre comme avant"),
                                    T("Rien à changer : ce dossier est déjà comme il était à ce moment-là."))
            d = Adw.AlertDialog(heading=T(f"{DOSSIERS[dossier][0]} : {texte_moment.lower()} ?"),
                                body=texte_essai(essai, retirer))
            d.add_response("non", T("Annuler"))
            d.add_response("oui", T("Remettre comme avant"))
            d.set_response_appearance("oui", Adw.ResponseAppearance.SUGGESTED)

            def reponse(_d, r):
                if r != "oui":
                    return
                self.toasts.add_toast(Adw.Toast(title=T("Remise en état en cours…"), timeout=5))
                self._en_fond(lambda: self._api().restaurer(dossier, quand, retirer),
                              lambda bilan, e2: (self._alerte(T("Remettre comme avant"), e2 or T(
                                  f"C'est fait : {bilan.get('remis', 0)} fichier(s) remis comme avant. "
                                  "Tes appareils les reçoivent à la prochaine synchro.")), self._maintenant()))
            d.connect("response", reponse)
            d.present(self)
        self._en_fond(lambda: self._api().restauration_essai(dossier, quand), fini)

    def _groupe_partages(self):
        from .espaces import partages, nom_sur
        g = Adw.PreferencesGroup(title=T("Dossiers partagés"),
                                 description=T("Créés sur le serveur (Console Pi) pour partager avec ta famille."))
        row = Adw.SwitchRow(title=T("Synchroniser les dossiers partagés"),
                            subtitle=str(self.config.dossier_partages), active=self.config.sync_partages)
        row.add_prefix(Gtk.Image(icon_name="folder-publicshare-symbolic"))
        row.connect("notify::active", self._changer_option, "sync_partages")
        g.add(row)
        for p in partages(None, rafraichir=False):
            r = Adw.ActionRow(title=GLib.markup_escape_text(p["nom"]),
                              subtitle=GLib.markup_escape_text(T("Avec : ") + ", ".join(p.get("membres", []))))
            r.add_prefix(Gtk.Image(icon_name="folder-symbolic"))
            chemin = self.config.dossier_partages / nom_sur(p["nom"])
            b = Gtk.Button(icon_name="folder-open-symbolic", valign=Gtk.Align.CENTER, tooltip_text=T("Ouvrir"))
            b.add_css_class("flat")
            b.connect("clicked", lambda _b, c=chemin: Gio.AppInfo.launch_default_for_uri(c.as_uri(), None))
            r.add_suffix(b)
            g.add(r)
        self.page.add(g)

    def _groupe_a_la_demande(self):
        from .espaces import partages
        g = Adw.PreferencesGroup(
            title=T("Fichiers à la demande"),
            description=T("Les fichiers de ces dossiers restent sur le serveur : un petit fichier « .enligne » les "
                          "remplace. Double-clic pour l'ouvrir. Clic droit › Scripts › « Libérer de l'espace » "
                          "pour renvoyer un fichier sur le serveur."))
        choix = [(i, DOSSIERS[i][0]) for i in DOSSIERS if i in self.config.dossiers]
        choix += [(p["id"], p["nom"]) for p in partages(None, rafraichir=False)] if self.config.sync_partages else []
        for ident, titre in choix:
            row = Adw.SwitchRow(title=GLib.markup_escape_text(titre), active=ident in self.config.a_la_demande)
            row.add_prefix(Gtk.Image(icon_name="weather-overcast-symbolic"))
            row.connect("notify::active", self._changer_a_la_demande, ident)
            g.add(row)
        self.page.add(g)

    def _changer_a_la_demande(self, row, _pspec, ident):
        ids = set(self.config.a_la_demande)
        (ids.add if row.get_active() else ids.discard)(ident)
        self.config.a_la_demande = sorted(ids)
        self._enregistrer(T("Les nouveaux fichiers resteront sur le serveur") if row.get_active() else None)

    # -- chiffrement complet (1.18) -----------------------------------------------
    def _groupe_chiffrement(self):
        self.g_chiffre = Adw.PreferencesGroup(
            title=T("Chiffrement complet"),
            description=T("Tes fichiers sont chiffrés sur tes appareils avant d'être envoyés. Le serveur et le "
                          "disque de stockage ne voient que du charabia. Seuls tes appareils approuvés peuvent les lire."))
        self.lignes_chiffre: list = []
        self.page.add(self.g_chiffre)
        self._charger_chiffrement()

    def _ligne_chiffre(self, titre, sous_titre="", icone=None, boutons=()):
        r = Adw.ActionRow(title=GLib.markup_escape_text(titre), subtitle=GLib.markup_escape_text(sous_titre))
        if icone:
            r.add_prefix(Gtk.Image(icon_name=icone))
        for texte, action, style in boutons:
            b = Gtk.Button(label=texte, valign=Gtk.Align.CENTER)
            if style:
                b.add_css_class(style)
            b.connect("clicked", lambda _b, a=action: a())
            r.add_suffix(b)
        self.g_chiffre.add(r)
        self.lignes_chiffre.append(r)

    def _charger_chiffrement(self):
        from .espaces import resume_chiffrement

        def fini(e, erreur):
            for r in self.lignes_chiffre:
                self.g_chiffre.remove(r)
            self.lignes_chiffre = []
            if erreur:
                return self._ligne_chiffre(T("État du chiffrement indisponible"), erreur, "dialog-warning-symbolic")
            if e["ancien"]:
                return self._ligne_chiffre(T("Le serveur doit être mis à jour (version 1.19 ou plus)"),
                                           icone="dialog-information-symbolic")
            if not e["actif"]:
                self._ligne_chiffre(T("Désactivé"), T("Tes fichiers sont envoyés tels quels au serveur."),
                                    "changes-allow-symbolic",
                                    [(T("Activer…"), self._dialogue_activer_chiffrement, "suggested-action")])
            elif e["refuse"]:
                self._ligne_chiffre(T("Accès refusé à ce PC"),
                                    T("Un de tes appareils a refusé. Utilise ta clé de secours si c'était bien toi."),
                                    "dialog-error-symbolic",
                                    [(T("Clé de secours…"), self._dialogue_secours_chiffrement, None)])
            elif not e["a_cle"]:
                self._ligne_chiffre(T("Ce PC attend d'être approuvé"),
                                    T(f"Sur un de tes appareils déjà approuvés, vérifie ce code : {e['code']}. "
                                      "Tes dossiers sont en pause d'ici là."),
                                    "dialog-password-symbolic",
                                    [(T("Clé de secours…"), self._dialogue_secours_chiffrement, None)])
            else:
                self._ligne_chiffre(T("Activé"), T("Ce PC a la clé. Tes fichiers sont chiffrés avant l'envoi."),
                                    "channel-secure-symbolic",
                                    [(T("Effacer l'ancien…"), self._dialogue_effacer_clair, None),
                                     (T("Désactiver…"), self._dialogue_desactiver_chiffrement, None)])
                self._ligne_chiffre(T("Clé de secours"), T("Perdue ou jamais notée ? Crée-en une nouvelle."),
                                    "dialog-password-symbolic",
                                    [(T("Nouvelle clé de secours…"), self._nouvelle_secours, None)])
            for dm in e["demandes"]:
                self._ligne_chiffre(T(f"« {dm['appareil']} » demande l'accès"),
                                    T(f"Code : {dm['code']}. Approuve seulement si le même code est affiché sur cet appareil."),
                                    "dialog-question-symbolic",
                                    [(T("Refuser"), lambda d=dm: self._repondre_demande(d, False), "destructive-action"),
                                     (T("Approuver"), lambda d=dm: self._repondre_demande(d, True), "suggested-action")])
        self._en_fond(lambda: resume_chiffrement(self.config, self._api()), fini)

    def _repondre_demande(self, demande, accepter):
        from .espaces import repondre_demande
        self._en_fond(lambda: repondre_demande(self.config, self._api(), demande, accepter),
                      lambda _r, e: self._alerte(T("Erreur"), e) if e else (
                          self.toasts.add_toast(Adw.Toast(title=T("Appareil approuvé") if accepter
                                                          else T("Appareil refusé"))),
                          self._charger_chiffrement()))

    def _dialogue_activer_chiffrement(self):
        d = Adw.AlertDialog(
            heading=T("Chiffrer tous tes fichiers ?"),
            body=T("Tes fichiers sur le serveur sont recopiés chiffrés (ça peut être long). Les copies non chiffrées "
                   "restent jusqu'à ce que tu choisisses « Effacer l'ancien ». Tu recevras une clé de secours de "
                   "64 lettres et chiffres à noter sur papier.\n\nÀ savoir : l'édition dans le navigateur et "
                   "l'app iPhone ne pourront plus ouvrir ces fichiers. Le tri des photos se fait sur le téléphone."))
        d.add_response("non", T("Annuler"))
        d.add_response("oui", T("Activer"))
        d.set_response_appearance("oui", Adw.ResponseAppearance.SUGGESTED)

        def reponse(_d, r):
            if r != "oui":
                return
            from .espaces import activer_chiffrement
            self.toasts.add_toast(Adw.Toast(title=T("Chiffrement en cours… ne ferme pas la fenêtre"), timeout=5))
            self._en_fond(lambda: activer_chiffrement(self.config, self._api()), self._chiffrement_active)
        d.connect("response", reponse)
        d.present(self)

    def _rapport(self, rapport):
        return "\n".join(f"{d} : {r['copies']} " + T("copié(s)") +
                         (f", {r['restants']} " + T("à reprendre") if r["restants"] else "") +
                         (f" ({r['erreur']})" if r.get("erreur") else "")
                         for d, r in rapport.items())

    def _chiffrement_active(self, r, erreur):
        if erreur:
            return self._alerte(T("Chiffrement non activé"), erreur)
        secours, rapport, probleme = r
        systemctl("restart", "syncmaison.service")
        self._charger_chiffrement()
        detail = self._rapport(rapport) + ("\n" + T("Erreur : {}").replace("{}", probleme) if probleme else "")
        if not secours:
            return self._alerte(T("Chiffrement activé"), detail)
        self._montrer_cle(secours, detail)

    def _nouvelle_secours(self):
        from .espaces import nouvelle_secours
        self._en_fond(lambda: nouvelle_secours(self._api()),
                      lambda s, e: self._alerte(T("Erreur"), e) if e else self._montrer_cle(
                          s, T("L'ancienne clé de secours ne marche plus.")))

    def _montrer_cle(self, secours, detail):
        from .profil import afficher_secours
        texte = afficher_secours(secours)
        d = Adw.AlertDialog(
            heading=T("Note ta clé de secours"),
            body=T("Si tous tes appareils sont perdus, c'est le SEUL moyen de relire tes fichiers. "
                   "Écris-la sur papier et range-la en lieu sûr. Elle ne sera plus jamais affichée.") +
            "\n\n" + detail)
        code = Gtk.Label(label=texte, selectable=True, wrap=True)
        code.add_css_class("title-4")
        code.add_css_class("monospace")
        d.set_extra_child(code)
        d.add_response("copier", T("Copier"))
        d.add_response("ok", T("Je l'ai noté"))
        d.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        d.set_close_response("ok")
        d.connect("response", lambda _d, rep: rep == "copier" and self.get_clipboard().set(texte))
        d.present(self)

    def _dialogue_desactiver_chiffrement(self):
        d = Adw.AlertDialog(heading=T("Désactiver le chiffrement ?"),
                            body=T("Tes fichiers sont recopiés non chiffrés sur le serveur. Ta clé reste sur tes "
                                   "appareils (pour réactiver plus tard)."))
        d.add_response("non", T("Annuler"))
        d.add_response("oui", T("Désactiver"))
        d.set_response_appearance("oui", Adw.ResponseAppearance.DESTRUCTIVE)

        def reponse(_d, r):
            if r != "oui":
                return
            from .espaces import desactiver_chiffrement
            self.toasts.add_toast(Adw.Toast(title=T("Recopie en cours…"), timeout=5))
            self._en_fond(lambda: desactiver_chiffrement(self.config, self._api()),
                          lambda rap, e: (self._alerte(T("Chiffrement"), e or self._rapport(rap)),
                                          systemctl("restart", "syncmaison.service"),
                                          self._charger_chiffrement()))
        d.connect("response", reponse)
        d.present(self)

    def _dialogue_effacer_clair(self):
        d = Adw.AlertDialog(
            heading=T("Effacer les copies de l'ancien mode ?"),
            body=T("Vérifie d'abord que tes fichiers s'ouvrent bien sur tes appareils. Les copies non chiffrées "
                   "(fichiers, anciennes versions, fichiers supprimés) seront effacées du serveur pour de bon. "
                   "Rien n'est effacé si un seul fichier n'a pas encore sa copie chiffrée."))
        d.add_response("non", T("Annuler"))
        d.add_response("oui", T("Effacer"))
        d.set_response_appearance("oui", Adw.ResponseAppearance.DESTRUCTIVE)

        def reponse(_d, r):
            if r != "oui":
                return
            from .espaces import effacer_ancien_mode
            self._en_fond(lambda: effacer_ancien_mode(self.config, self._api()),
                          lambda rap, e: self._alerte(T("Effacement"), e or "\n".join(
                              f"{k} : {n} " + T("fichier(s) effacés") for k, n in rap.items())))
        d.connect("response", reponse)
        d.present(self)

    def _dialogue_secours_chiffrement(self):
        d = Adw.AlertDialog(heading=T("Clé de secours"),
                            body=T("Entre ta clé de secours (les tirets et espaces ne comptent pas)."))
        boite = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        boite.add_css_class("boxed-list")
        champ = Adw.PasswordEntryRow(title=T("Clé de secours"))
        boite.append(champ)
        d.set_extra_child(boite)
        d.add_response("non", T("Annuler"))
        d.add_response("oui", T("Valider"))
        d.set_response_appearance("oui", Adw.ResponseAppearance.SUGGESTED)

        def reponse(_d, r):
            if r != "oui":
                return
            from .espaces import secours_chiffrement
            texte = champ.get_text()
            self._en_fond(lambda: secours_chiffrement(self._api(), texte),
                          lambda _r, e: self._alerte(T("Clé refusée"), e) if e else (
                              systemctl("restart", "syncmaison.service"),
                              self.toasts.add_toast(Adw.Toast(title=T("Clé retrouvée : ce PC peut lire tes fichiers"))),
                              self._charger_chiffrement()))
        d.connect("response", reponse)
        d.present(self)

    def _groupe_coffres(self):
        self.g_coffres = Adw.PreferencesGroup(
            title=T("Coffres chiffrés"),
            description=T("Chiffrés sur tes appareils avant l'envoi : ni le serveur ni le NAS ne peuvent lire "
                          "les noms ou le contenu. Sans la phrase NI le code de secours, personne ne peut les ouvrir."))
        b = Gtk.Button(label=T("Créer un coffre…"), valign=Gtk.Align.CENTER)
        b.connect("clicked", self._dialogue_creer_coffre)
        self.g_coffres.set_header_suffix(b)
        self.lignes_coffres: list = []
        self.page.add(self.g_coffres)
        self._charger_coffres()

    def _charger_coffres(self):
        from . import coffre
        from .espaces import coffres_du_serveur

        def travail():
            liste = []
            for ident, objet in coffres_du_serveur(self._api()).items():
                k = coffre.lire_cle(ident)
                liste.append((ident, coffre.nom_coffre(ident, objet, k) if k else None, objet))
            return liste

        def fini(liste, erreur):
            for r in self.lignes_coffres:
                self.g_coffres.remove(r)
            self.lignes_coffres = []
            for ident, nom, _objet in (liste or []):
                ouvert = nom is not None and ident in self.config.coffres
                r = Adw.ActionRow(title=GLib.markup_escape_text(nom or T("Coffre verrouillé")),
                                  subtitle=GLib.markup_escape_text(str(self.config.coffres[ident]) if ouvert
                                                                   else T("Verrouillé sur ce PC")))
                r.add_prefix(Gtk.Image(icon_name="changes-allow-symbolic" if ouvert else "changes-prevent-symbolic"))
                b = Gtk.Button(label=T("Verrouiller") if ouvert else T("Ouvrir…"), valign=Gtk.Align.CENTER)
                b.connect("clicked", self._verrouiller_coffre if ouvert else self._dialogue_ouvrir_coffre, ident)
                r.add_suffix(b)
                self.g_coffres.add(r)
                self.lignes_coffres.append(r)
            if erreur:
                r = Adw.ActionRow(title=T("Liste des coffres indisponible"), subtitle=GLib.markup_escape_text(erreur))
                self.g_coffres.add(r)
                self.lignes_coffres.append(r)
        self._en_fond(travail, fini)

    def _dialogue_creer_coffre(self, *_):
        d = Adw.AlertDialog(heading=T("Nouveau coffre chiffré"),
                            body=T("Choisis une phrase longue que tu n'utilises nulle part ailleurs (10 caractères ou plus)."))
        boite = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        boite.add_css_class("boxed-list")
        nom = Adw.EntryRow(title=T("Nom du coffre (ex. Papiers importants)"))
        p1 = Adw.PasswordEntryRow(title=T("Phrase du coffre"))
        p2 = Adw.PasswordEntryRow(title=T("Encore une fois"))
        for w in (nom, p1, p2):
            boite.append(w)
        d.set_extra_child(boite)
        d.add_response("non", T("Annuler"))
        d.add_response("oui", T("Créer"))
        d.set_response_appearance("oui", Adw.ResponseAppearance.SUGGESTED)

        def reponse(_d, r):
            if r != "oui":
                return
            if p1.get_text() != p2.get_text():
                return self._alerte(T("Coffre non créé"), T("Les deux phrases sont différentes."))
            if not nom.get_text().strip():
                return self._alerte(T("Coffre non créé"), T("Donne un nom au coffre."))
            from .espaces import creer_coffre
            self.toasts.add_toast(Adw.Toast(title=T("Création du coffre…"), timeout=2))
            self._en_fond(lambda: creer_coffre(self.config, self._api(), nom.get_text().strip(), p1.get_text()),
                          self._coffre_cree)
        d.connect("response", reponse)
        d.present(self)

    def _coffre_cree(self, r, erreur):
        if erreur:
            return self._alerte(T("Coffre non créé"), erreur)
        ident, secours = r
        d = Adw.AlertDialog(
            heading=T("Note ton code de secours"),
            body=T("Si tu oublies la phrase, ce code est le SEUL moyen d'ouvrir le coffre. "
                   "Écris-le sur papier et range-le en lieu sûr. Il ne sera plus affiché."))
        code = Gtk.Label(label=secours, selectable=True, wrap=True)
        code.add_css_class("title-3")
        code.add_css_class("monospace")
        d.set_extra_child(code)
        d.add_response("copier", T("Copier et fermer"))
        d.add_response("ok", T("Je l'ai noté"))
        d.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        d.set_close_response("ok")
        d.connect("response", lambda _d, rep: rep == "copier" and self.get_clipboard().set(secours))
        d.present(self)
        systemctl("restart", "syncmaison.service")
        self._charger_coffres()

    def _dialogue_ouvrir_coffre(self, _b, ident):
        d = Adw.AlertDialog(heading=T("Ouvrir le coffre sur ce PC"),
                            body=T("Entre la phrase du coffre, ou ton code de secours."))
        boite = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        boite.add_css_class("boxed-list")
        phrase = Adw.PasswordEntryRow(title=T("Phrase du coffre"))
        secours = Adw.EntryRow(title=T("ou code de secours (XXXX-XXXX-…)"))
        boite.append(phrase)
        boite.append(secours)
        d.set_extra_child(boite)
        d.add_response("non", T("Annuler"))
        d.add_response("oui", T("Ouvrir"))
        d.set_response_appearance("oui", Adw.ResponseAppearance.SUGGESTED)

        def reponse(_d, r):
            if r != "oui":
                return
            from .espaces import ouvrir_coffre
            s = secours.get_text().strip()
            self._en_fond(lambda: ouvrir_coffre(self.config, self._api(), ident,
                                                phrase=None if s else phrase.get_text(), secours=s or None),
                          lambda nom, e: self._alerte(T("Coffre non ouvert"), e) if e else (
                              systemctl("restart", "syncmaison.service"),
                              self.toasts.add_toast(Adw.Toast(title=T(f"Coffre « {nom} » ouvert"))),
                              self._charger_coffres()))
        d.connect("response", reponse)
        d.present(self)

    def _verrouiller_coffre(self, _b, ident):
        from .espaces import verrouiller_coffre
        verrouiller_coffre(self.config, ident)
        systemctl("restart", "syncmaison.service")
        self.toasts.add_toast(Adw.Toast(title=T("Coffre verrouillé sur ce PC (tes fichiers restent ici)")))
        self._charger_coffres()

    def _groupe_liens(self):
        self.g_liens = Adw.PreferencesGroup(
            title=T("Liens de partage"),
            description=T("Pour envoyer un fichier à quelqu'un sans compte. Clic droit dans Fichiers › Scripts › "
                          "« SyncMaison - Lien de partage », ou ce bouton."))
        boite = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        b = Gtk.Button(label=T("Créer un lien…"))
        b.connect("clicked", self._choisir_fichier_lien)
        e = Gtk.Button(label=T("Modifier à plusieurs…"),
                       tooltip_text=T("Ouvre un fichier texte dans le navigateur : tes appareils le modifient en même temps"))
        e.connect("clicked", self._choisir_fichier_editer)
        boite.append(b)
        boite.append(e)
        self.g_liens.set_header_suffix(boite)
        self.lignes_liens: list = []
        self.page.add(self.g_liens)
        self._charger_liens()

    def _charger_liens(self):
        def fini(liste, erreur):
            for r in self.lignes_liens:
                self.g_liens.remove(r)
            self.lignes_liens = []
            for lien in (liste or []):
                fin = time.strftime("%Y-%m-%d", time.localtime(lien["expire"]))
                r = Adw.ActionRow(
                    title=GLib.markup_escape_text(T("🔐 Fichier d'un coffre") if lien["chiffre"]
                                                  else (lien["chemin"] or lien["dossier"])),
                    subtitle=GLib.markup_escape_text(T(f"Jusqu'au {fin}") + (" · 🔒" if lien["mot_de_passe"] else "")
                                                     + f" · {lien['nb']}" + (f"/{lien['max']}" if lien["max"] else "")
                                                     + " " + T("téléchargement(s)")))
                b = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER, tooltip_text=T("Désactiver"))
                b.add_css_class("flat")
                b.connect("clicked", self._retirer_lien, lien["id"])
                r.add_suffix(b)
                self.g_liens.add(r)
                self.lignes_liens.append(r)
        self._en_fond(lambda: self._api().liens(), fini)

    def _retirer_lien(self, _b, ident):
        self._en_fond(lambda: self._api().retirer_lien(ident), lambda _r, _e: self._charger_liens())

    def _choisir_fichier_editer(self, *_):
        dialogue = Gtk.FileDialog(title=T("Fichier texte à modifier à plusieurs"))
        dialogue.open(self, None, self._fichier_editer_choisi)

    def _fichier_editer_choisi(self, dialogue, resultat):
        try:
            f = dialogue.open_finish(resultat)
        except GLib.Error:
            return
        from .espaces import editer
        chemin = Path(f.get_path())

        def fini(_url, erreur):
            if erreur:
                return self._alerte(T("Modifier à plusieurs"), erreur)
            self.toasts.add_toast(Adw.Toast(title=T("Ouvert dans ton navigateur")))
        self._en_fond(lambda: editer(self.config, self._api(), chemin), fini)

    def _choisir_fichier_lien(self, *_):
        dialogue = Gtk.FileDialog(title=T("Fichier à partager"))
        dialogue.open(self, None, self._fichier_choisi)

    def _fichier_choisi(self, dialogue, resultat):
        try:
            f = dialogue.open_finish(resultat)
        except GLib.Error:
            return
        chemin = Path(f.get_path())
        d = Adw.AlertDialog(heading=T("Lien de partage"), body=GLib.markup_escape_text(chemin.name))
        boite = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        boite.add_css_class("boxed-list")
        jours = Adw.SpinRow.new_with_range(1, 365, 1)
        jours.set_title(T("Valable (jours)"))
        jours.set_value(7)
        mdp = Adw.PasswordEntryRow(title=T("Mot de passe (facultatif)"))
        boite.append(jours)
        boite.append(mdp)
        d.set_extra_child(boite)
        d.add_response("non", T("Annuler"))
        d.add_response("oui", T("Créer le lien"))
        d.set_response_appearance("oui", Adw.ResponseAppearance.SUGGESTED)

        def reponse(_d, r):
            if r != "oui":
                return
            from .espaces import creer_lien

            def fini(lien, erreur):
                if erreur:
                    return self._alerte(T("Lien non créé"), erreur)
                self.get_clipboard().set(lien["url"])
                self.toasts.add_toast(Adw.Toast(title=T("Lien copié : colle-le dans un courriel ou un message")))
                self._charger_liens()
            self._en_fond(lambda: creer_lien(self.config, self._api(), chemin, int(jours.get_value()),
                                             mdp.get_text() or None), fini)
        d.connect("response", reponse)
        d.present(self)

    def _groupe_options(self):
        options = [
            ("sync_apps", T("Applications"), T("Te proposer les apps installées sur tes autres PC et ton téléphone"), "view-app-grid-symbolic"),
            ("sync_parametres", T("Réglages GNOME"), T("Thème, fond d'écran, dock, raccourcis…"), "preferences-desktop-appearance-symbolic"),
            ("sync_wifi", T("Réseaux Wi-Fi"), T("Mots de passe chiffrés avec ta phrase secrète"), "network-wireless-symbolic"),
            ("sync_bluetooth", T("Appareils Bluetooth"), T("Te proposer de jumeler ceux de tes autres PC"), "bluetooth-active-symbolic"),
            ("sync_presse_papier", T("Presse-papier"), T("Copier ici, coller sur tes autres appareils (chiffré)"),
             "edit-paste-symbolic"),
            ("sync_contacts", T("Contacts et calendriers"), T("Dans Agenda et Contacts de GNOME (gardés sur ton NAS)"),
             "x-office-calendar-symbolic"),
            ("touches_f_locales", T("Garder les touches F1 à F12 propres à ce PC"),
             T("Les raccourcis avec F1…F12 ne sont pas copiés entre tes PC"), "input-keyboard-symbolic"),
        ]
        ou = {"sync_apps": "apps", "sync_parametres": "plus", "sync_wifi": "reseau", "sync_bluetooth": "reseau",
              "sync_presse_papier": "copier", "sync_contacts": "contacts", "touches_f_locales": "plus"}
        titres = {"apps": T("Applications"), "plus": T("Réglages du bureau"), "reseau": T("Wi-Fi et Bluetooth"),
                  "copier": T("Copier-coller"), "contacts": T("Contacts et calendriers")}
        groupes = {}
        for attr, titre, sous_titre, icone in options:
            cible = ou[attr]
            if cible not in groupes:
                groupes[cible] = Adw.PreferencesGroup(title=titres[cible])
                self.pages[cible].add(groupes[cible])
            row = Adw.SwitchRow(title=titre, subtitle=sous_titre, active=getattr(self.config, attr))
            row.add_prefix(Gtk.Image(icon_name=icone))
            row.connect("notify::active", self._changer_option, attr)
            groupes[cible].add(row)
            if attr == "sync_wifi":
                self.ligne_wifi = row
        g = groupes["plus"]
        # Mises à jour (zip déposé sur le NAS).
        self.ligne_maj = Adw.ActionRow(title=T("Mises à jour"), subtitle=T(f"Version {__version__} installée"))
        self.ligne_maj.add_prefix(Gtk.Image(icon_name="software-update-available-symbolic"))
        self.b_maj = Gtk.Button(label=T("Vérifier"), valign=Gtk.Align.CENTER)
        self.b_maj.connect("clicked", self._verifier_maj)
        self.ligne_maj.add_suffix(self.b_maj)
        self.maj_dispo = None
        g.add(self.ligne_maj)
        # Langue de l'application
        from . import langue
        self.codes_langues = [""] + list(langue.disponibles())
        noms = [T("Langue du système")] + list(langue.disponibles().values())
        ligne_langue = Adw.ComboRow(title=T("Langue"), model=Gtk.StringList.new(noms),
                                    selected=self.codes_langues.index(self.config.langue)
                                    if self.config.langue in self.codes_langues else 0)
        ligne_langue.add_prefix(Gtk.Image(icon_name="preferences-desktop-locale-symbolic"))
        ligne_langue.connect("notify::selected", self._changer_langue)
        g.add(ligne_langue)
        # Internet mobile (aussi dans le menu Wi-Fi de la barre du haut).
        self.ligne_tel = Adw.ActionRow(title=T("Internet mobile"),
                                       subtitle=T("Allume le partage du téléphone par Bluetooth et s'y connecte"))
        self.ligne_tel.add_prefix(Gtk.Image(icon_name="network-wireless-hotspot-symbolic"))
        self.b_tel = Gtk.Button(label=T("Connecter"), valign=Gtk.Align.CENTER)
        self.b_tel.connect("clicked", self._internet_telephone)
        self.ligne_tel.add_suffix(self.b_tel)
        groupes["reseau"].add(self.ligne_tel)
        # Phrase secrète Wi-Fi : sans elle, le Wi-Fi n'est pas synchronisé.
        self.e_phrase = Adw.PasswordEntryRow(title=T("Phrase secrète Wi-Fi (la même sur tous tes PC)"),
                                             show_apply_button=True)
        self.e_phrase.connect("apply", self._changer_phrase)
        groupes["reseau"].add(self.e_phrase)
        self._afficher_etat_phrase()

    def _montrer_maj(self, version):
        self.maj_dispo = version
        self.b_maj.set_sensitive(True)
        if version:
            self.ligne_maj.set_subtitle(T(f"Version {version} disponible (tu as la {__version__})"))
            self.b_maj.set_label(T("Installer"))
            self.b_maj.add_css_class("suggested-action")
        else:
            self.ligne_maj.set_subtitle(T(f"Version {__version__} installée · à jour"))
            self.b_maj.set_label(T("Vérifier"))
            self.b_maj.remove_css_class("suggested-action")

    def _verifier_maj(self, *_):
        from .majs import nouvelle_version, telecharger_et_installer
        from .principal import creer_api
        api = creer_api(self.config, 30)
        self.b_maj.set_sensitive(False)
        installer = self.maj_dispo is not None
        self.ligne_maj.set_subtitle(T("Installation…") if installer else T("Vérification…"))

        def travail():
            try:
                api.choisir()
                if installer:
                    v = telecharger_et_installer(api)
                    GLib.idle_add(self._maj_installee, v)
                else:
                    GLib.idle_add(self._montrer_maj, nouvelle_version(api))
            except Exception as e:
                GLib.idle_add(self._maj_erreur, str(e))
        threading.Thread(target=travail, daemon=True).start()

    def _internet_telephone(self, *_):
        from .partage import ErreurPartage, _etat, executer
        self.b_tel.set_sensitive(False)
        phrase = self.config.phrase_wifi
        commande = "ETEINDRE" if _etat().get("actif") else "ALLUMER"

        def etape(t):
            GLib.idle_add(self.ligne_tel.set_subtitle, t)

        def travail():
            try:
                m = executer(phrase, commande, etape)
            except (ErreurPartage, OSError, subprocess.TimeoutExpired) as e:
                m = str(e) or e.__class__.__name__
            GLib.idle_add(self.ligne_tel.set_subtitle, m)
            GLib.idle_add(self.b_tel.set_label, T("Couper") if _etat().get("actif") else T("Connecter"))
            GLib.idle_add(self.b_tel.set_sensitive, True)
        threading.Thread(target=travail, daemon=True).start()

    def _maj_erreur(self, message):
        self._montrer_maj(self.maj_dispo)
        dialogue = Adw.AlertDialog(heading=T("Mise à jour impossible"), body=message)
        dialogue.add_response("ok", "OK")
        dialogue.present(self)

    def _maj_installee(self, version):
        dialogue = Adw.AlertDialog(heading=T(f"SyncMaison {version} est installé"),
                                   body=T("L'application va redémarrer."))
        dialogue.add_response("ok", T("Redémarrer"))
        dialogue.connect("response", lambda *_: os.execv(str(Path.home() / ".local/bin/syncmaison"),
                                                         ["syncmaison", "fenetre"]))
        dialogue.present(self)

    def _afficher_etat_phrase(self):
        if self.config.phrase_wifi:
            self.ligne_wifi.set_subtitle(T("Mots de passe chiffrés avec ta phrase secrète"))
            self.e_phrase.set_title(T("Phrase secrète Wi-Fi : enregistrée (tape-la pour la changer)"))
            self.e_phrase.remove_css_class("warning")
        else:
            self.ligne_wifi.set_subtitle(T("⚠ Inactif : entre ta phrase secrète ci-dessous"))
            self.e_phrase.set_title(T("Phrase secrète Wi-Fi (la même sur tous tes PC)"))
            self.e_phrase.add_css_class("warning")

    def _changer_phrase(self, row):
        phrase = row.get_text()
        if not phrase:
            return
        self.config.phrase_wifi = phrase
        row.set_text("")
        self._afficher_etat_phrase()
        self._enregistrer(T("Phrase secrète enregistrée, Wi-Fi activé"))

    def _groupe_connexion(self):
        g = Adw.PreferencesGroup(title=T("Connexion"))
        for attr, titre in (("serveur", T("Adresse publique")), ("adresse_locale", T("Adresse du Pi à la maison"))):
            row = Adw.EntryRow(title=titre, text=getattr(self.config, attr), show_apply_button=True)
            row.connect("apply", self._changer_adresse, attr)
            g.add(row)
        code = Adw.EntryRow(title=T("Nouvelle clé : code de jumelage (Console Pi › Nouvelle clé)"),
                            show_apply_button=True)
        code.connect("apply", self._nouvelle_cle)
        g.add(code)
        for titre, valeur in ((T("Ce PC"), self.config.nom_appareil),
                              (T("Anciennes versions"), T("Gardées 60 jours sur le NAS, dans « versions »"))):
            row = Adw.ActionRow(title=titre, subtitle=valeur)
            row.add_css_class("property")
            g.add(row)
        self.page.add(g)

    def _nouvelle_cle(self, row):
        from .api import Api, analyser_jumelage, est_code
        saisie, _, _ = analyser_jumelage(row.get_text())
        if not est_code(saisie):
            self.toasts.add_toast(Adw.Toast(title=T("Entre le code à 8 caractères de la Console Pi")))
            return
        row.set_sensitive(False)

        def essai():
            try:
                d = Api(self.config.serveur, "", 15, self.config.adresse_locale, ca=self.config.ca).appairer(saisie)
                GLib.idle_add(fini, d, None)
            except Exception as e:
                GLib.idle_add(fini, None, diagnostiquer(self.config, e))

        def fini(d, erreur):
            row.set_sensitive(True)
            row.set_text("")
            if erreur:
                self.toasts.add_toast(Adw.Toast(title=erreur[:120], timeout=6))
                return
            self.config.jeton = d["jeton"]
            try:  # le compte GNOME garde l'ancienne clé : il sera recréé avec la nouvelle
                from . import goa
                for chemin in goa.comptes():
                    goa.retirer(chemin)
            except Exception:
                pass
            self._enregistrer(T("Nouvelle clé enregistrée"))
        threading.Thread(target=essai, daemon=True).start()

    def _changer_adresse(self, row, attr):
        valeur = row.get_text().strip().rstrip("/")
        if attr == "serveur" and not valeur.startswith(("https://", "http://")):
            self.toasts.add_toast(Adw.Toast(title=T("L'adresse doit commencer par https://")))
            return
        setattr(self.config, attr, valeur)
        self._enregistrer(T("Adresse enregistrée"))

    # -- actions -----------------------------------------------------------
    def _enregistrer(self, message=None):
        sauver(self.config)
        systemctl("restart", "syncmaison.service")
        self.toasts.add_toast(Adw.Toast(title=message or T("Réglage enregistré"), timeout=2))

    def _changer_dossier(self, row, _pspec, ident, ancien):
        if row.get_active():
            self.config.reglages_dossiers[ident] = "auto" if ancien == "non" else ancien
        else:
            self.config.reglages_dossiers[ident] = "non"
        self._enregistrer()

    def _changer_option(self, row, _pspec, attr):
        setattr(self.config, attr, row.get_active())
        self._enregistrer()

    def _changer_langue(self, row, _pspec):
        code = self.codes_langues[row.get_selected()]
        if code == self.config.langue:
            return
        self.config.langue = code
        self._enregistrer()
        systemctl("restart", "syncmaison.service")
        from . import langue
        langue.choisir(code)
        dialogue = Adw.AlertDialog(heading=T("Langue changée"), body=T("L'application va redémarrer."))
        dialogue.add_response("ok", T("Redémarrer"))
        dialogue.connect("response", lambda *_: os.execv(str(Path.home() / ".local/bin/syncmaison"),
                                                         ["syncmaison", "fenetre"]))
        dialogue.present(self)

    def _maintenant(self, *_):
        systemctl("kill", "-s", "USR1", "syncmaison.service")
        self.toasts.add_toast(Adw.Toast(title=T("Synchronisation lancée"), timeout=2))

    def _installer(self, _bouton, proposition):
        self._installer_liste([proposition])

    def _installer_liste(self, propositions):
        if not propositions:
            return
        self.g_apps.set_sensitive(False)  # une installation à la fois
        self.toasts.add_toast(Adw.Toast(title=T("Préparation de l'installation…"), timeout=2))

        def preparer():
            from .principal import creer_api
            from .sources import planifier
            try:
                api = creer_api(self.config, 30)
                api.choisir()
                plans = planifier(api, propositions)
            except Exception as e:
                GLib.idle_add(self._apres_installation, propositions, False, T(f"Serveur injoignable : {e}"))
                return
            GLib.idle_add(self._confirmer_depots, propositions, plans, api)
        threading.Thread(target=preparer, daemon=True).start()

    def _confirmer_depots(self, propositions, plans, api):
        depots = [p for p in plans if p["plan"] == "depot"]
        if not depots:
            self._lancer_installation(propositions, api, False)
            return
        liste = "\n".join(f"• {p['nom']} : {p['url']}" for p in depots)
        dialogue = Adw.AlertDialog(
            heading=T("Ajouter des dépôts de logiciels ?"),
            body=T("Ces apps viennent de dépôts qui ne sont pas ceux d'Ubuntu. Pour les installer, "
                 f"ces dépôts seront ajoutés à ce PC (comme sur ton autre PC) :\n\n{liste}\n\n"
                 "N'accepte que si tu reconnais ces adresses."))
        dialogue.add_response("non", T("Sans les dépôts"))
        dialogue.add_response("oui", T("Ajouter et installer"))
        dialogue.set_response_appearance("oui", Adw.ResponseAppearance.SUGGESTED)
        dialogue.set_default_response("non")
        dialogue.connect("response", lambda _d, r: self._lancer_installation(propositions, api, r == "oui"))
        dialogue.present(self)

    def _lancer_installation(self, propositions, api, depots_ok):
        noms = ", ".join(p["nom"] for p in propositions)
        self.toasts.add_toast(Adw.Toast(title=T(f"Installation : {noms}… (ça peut prendre quelques minutes)"), timeout=4))

        def travail():
            from .apps import installer_detail
            ok, detail = installer_detail(propositions, api, depots_ok)
            GLib.idle_add(self._apres_installation, propositions, ok, detail)
        threading.Thread(target=travail, daemon=True).start()

    def _apres_installation(self, propositions, ok, detail):
        self.g_apps.set_sensitive(True)
        from .apps import SyncApps
        restantes = [p for p in propositions
                     if not SyncApps._installee(f"{p['source']}:{p['nom']}", set())]
        for p in propositions:
            if p not in restantes:
                self._retirer_proposition(p, refuser=False)
        if ok:
            self.toasts.add_toast(Adw.Toast(title=T("Installation terminée")))
            return
        dialogue = Adw.AlertDialog(
            heading=T("Installation incomplète"),
            body=(T(f"Pas installée(s) : {', '.join(p['nom'] for p in restantes)}\n\n") if restantes else "")
                 + (detail or ""))
        dialogue.add_response("ok", "OK")
        dialogue.present(self)

    def _tout_ignorer(self, *_):
        for p in list(self.propositions):
            self._retirer_proposition(p, recharger=False)
        self._rafraichir()

    def _retirer_proposition(self, proposition, refuser=True, recharger=True):
        etat = lire_json(FICHIER_APPS)
        cle = f"{proposition['source']}:{proposition['nom']}"
        etat["en_attente"] = [p for p in etat.get("en_attente", []) if f"{p['source']}:{p['nom']}" != cle]
        if refuser:
            etat.setdefault("refusees", []).append(cle)
        tmp = FICHIER_APPS.with_suffix(".tmp")
        tmp.write_text(json.dumps(etat, indent=1))
        os.replace(tmp, FICHIER_APPS)
        if recharger:
            self._rafraichir()

    # -- mise à jour de l'affichage ---------------------------------------
    def _etat(self, titre, detail, icone, ton):
        self.t_etat.set_label(titre)
        self.t_etat_detail.set_label(detail)
        self.icone_etat.set_from_icon_name(icone)
        for t in ("ok", "attention", "info"):
            if t == ton:
                self.bandeau.add_css_class("sm-" + t)
            else:
                self.bandeau.remove_css_class("sm-" + t)

    def _remplir_activite(self, journal):
        for w in self.lignes_activite:
            self.activite.remove(w)
        self.lignes_activite = []
        self.activite.set_subtitle(journal[-1] if journal else T("Rien pour l'instant"))
        for ligne in reversed(journal[-12:]):
            r = Adw.ActionRow(title=GLib.markup_escape_text(ligne))
            self.activite.add_row(r)
            self.lignes_activite.append(r)

    def _rafraichir(self):
        s = lire_json(FICHIER_STATUT)
        etat = s.get("etat")
        connexion = {"maison": T("à la maison"), "distance": T("à distance (DuckDNS)"), "direct": T("connecté")}.get(
            s.get("connexion"), "")
        if etat == "a_jour":
            self._etat(T("Tout est à jour"), T(f"Dernière synchro à {heure(s['derniere'])} · {connexion}"),
                       "emblem-ok-symbolic", "ok")
        elif etat == "synchronisation":
            self._etat(T("Synchronisation en cours…"), connexion or T("Recherche du serveur"),
                       "emblem-synchronizing-symbolic", "ok")
        elif etat == "hors_ligne":
            self._etat(T("Hors ligne"), T("Tes fichiers seront envoyés dès le retour de la connexion"),
                       "network-offline-symbolic", "attention")
        else:
            self._etat(T("En attente du service"), T("SyncMaison démarre…"), "emblem-synchronizing-symbolic", "info")
        actifs = sum(1 for i in DOSSIERS if self.config.reglages_dossiers.get(i, "auto") != "non")
        self._badge("dossiers", T(f"✓ {actifs} activé(s)"))
        self._badge("copier", "✓ " + T("Activé") if self.config.sync_presse_papier else "")
        self._badge("contacts", "✓ " + T("Activé") if self.config.sync_contacts else "")
        self._badge("reseau", ("✓ " + T("Activé")) if self.config.sync_wifi and self.config.phrase_wifi
                    else ("⚠ " + T("Phrase secrète à entrer")) if self.config.sync_wifi else "")
        version_service = s.get("version")
        if etat == "hors_ligne":
            self.banniere.set_title(T("Le serveur est injoignable. Nouvel essai bientôt."))
            self.banniere.set_revealed(True)
        elif version_service and version_service != __version__:
            self.banniere.set_title(T(f"Le service tourne encore en version {version_service}. "
                                    "Tape « systemctl --user restart syncmaison »."))
            self.banniere.set_revealed(True)
        else:
            self.banniere.set_revealed(False)

        if s.get("maj") and s.get("maj") != self.maj_dispo and self.b_maj.get_sensitive():
            from .majs import version_tuple
            if version_tuple(s["maj"]) > version_tuple(__version__):
                self._montrer_maj(s["maj"])
        journal = s.get("journal", [])
        if journal != getattr(self, "dernier_journal", None):
            self.dernier_journal = journal
            self._remplir_activite(journal)

        propositions = lire_json(FICHIER_APPS).get("en_attente", [])
        self.propositions = propositions
        cle = json.dumps(propositions, sort_keys=True)
        if cle != self.cle_apps:  # on ne reconstruit que si la liste a changé
            self.cle_apps = cle
            for w in self.lignes_apps:
                self.g_apps.remove(w)
            self.lignes_apps = []
            for p in propositions:
                r = Adw.ActionRow(title=GLib.markup_escape_text(p["nom"]),
                                  subtitle=T(f"{SOURCES.get(p['source'], p['source'])} · sur {p['appareil']}"))
                r.add_prefix(Gtk.Image(icon_name="application-x-executable-symbolic"))
                ignorer = Gtk.Button(label=T("Ignorer"), valign=Gtk.Align.CENTER)
                ignorer.add_css_class("flat")
                ignorer.connect("clicked", lambda _b, p=p: self._retirer_proposition(p))
                installer = Gtk.Button(label=T("Installer"), valign=Gtk.Align.CENTER)
                installer.add_css_class("suggested-action")
                installer.connect("clicked", self._installer, p)
                r.add_suffix(ignorer)
                r.add_suffix(installer)
                self.g_apps.add(r)
                self.lignes_apps.append(r)
            self.g_apps.set_visible(bool(propositions))
            self._badge("apps", T(f"{len(propositions)} à installer") if propositions else "")
        self._rafraichir_bt()
        return True


# --------------------------------------------------------------------------
# Question « Installer ces apps ? » (ouverte par le service)
# --------------------------------------------------------------------------
class QuestionApps(Adw.ApplicationWindow):
    def __init__(self, app, propositions):
        super().__init__(application=app, title=T("Nouvelles applications"), default_width=460, default_height=520)
        self.propositions = propositions
        self.cases = []
        page = Adw.PreferencesPage()
        g = Adw.PreferencesGroup(
            title=T("Installer ici aussi ?"),
            description=T("Ces applications ont été installées sur tes autres ordinateurs. "
                        "Celles que tu décoches ne seront plus proposées."))
        for p in propositions:
            case = Gtk.CheckButton(active=True, valign=Gtk.Align.CENTER)
            r = Adw.ActionRow(title=GLib.markup_escape_text(p["nom"]),
                              subtitle=T(f"{SOURCES.get(p['source'], p['source'])} · sur {p['appareil']}"),
                              activatable_widget=case)
            r.add_prefix(case)
            g.add(r)
            self.cases.append(case)
        page.add(g)

        plus_tard = Gtk.Button(label=T("Plus tard"))
        plus_tard.connect("clicked", lambda *_: self._terminer(None))
        installer = Gtk.Button(label=T("Installer"))
        installer.add_css_class("suggested-action")
        installer.connect("clicked", lambda *_: self._terminer(
            [p["nom"] for p, c in zip(self.propositions, self.cases) if c.get_active()]))
        boutons = Gtk.Box(spacing=12, halign=Gtk.Align.END, margin_top=12, margin_bottom=12,
                          margin_start=12, margin_end=12)
        boutons.append(plus_tard)
        boutons.append(installer)

        vue = Adw.ToolbarView()
        vue.add_top_bar(Adw.HeaderBar())
        vue.set_content(page)
        vue.add_bottom_bar(boutons)
        self.set_content(vue)
        self.connect("close-request", lambda *_: self._terminer(None) or False)
        self.resultat = None

    def _terminer(self, acceptees):
        if self.resultat is None:
            self.resultat = {"acceptees": acceptees} if acceptees is not None else False
        self.get_application().quit()


# --------------------------------------------------------------------------
class Application(Adw.Application):
    def __init__(self, propositions=None):
        # Nom de programme = identifiant de l'app : GNOME relie ainsi la fenêtre
        # à son icône, aussi en session X11 (sinon on voit un engrenage gris).
        GLib.set_prgname(ID_APP)
        GLib.set_application_name("SyncMaison")
        flags = Gio.ApplicationFlags.NON_UNIQUE if propositions is not None else Gio.ApplicationFlags.DEFAULT_FLAGS
        super().__init__(application_id=ID_APP, flags=flags)
        self.propositions = propositions
        self.question = None
        for nom, rappel in (("reconfigurer", self._reconfigurer), ("apropos", self._apropos)):
            action = Gio.SimpleAction.new(nom, None)
            action.connect("activate", rappel)
            self.add_action(action)

    def do_activate(self):
        Gtk.Window.set_default_icon_name(ID_APP)
        if self.propositions is not None:
            self.question = QuestionApps(self, self.propositions)
            self.question.present()
            return
        fenetre = self.get_active_window()
        if fenetre is None:
            fenetre = FenetrePrincipale(self) if FICHIER_CONFIG.exists() else Assistant(self)
        fenetre.present()

    def _reconfigurer(self, *_):
        ancienne = self.get_active_window()
        Assistant(self).present()
        if ancienne:
            ancienne.close()

    def _apropos(self, *_):
        Adw.AboutWindow(transient_for=self.get_active_window(), application_name="SyncMaison",
                        application_icon=ID_APP, version=__version__,
                        comments=T("Synchronise tes PC Ubuntu avec ton Raspberry Pi et ton NAS."),
                        license_type=Gtk.License.GPL_3_0).present()


def lancer():
    return Application().run([sys.argv[0]])


def question_apps():
    """Lit les propositions sur l'entrée standard, écrit la réponse sur la sortie.
    Code de sortie : 0 = réponse, 1 = plus tard."""
    propositions = json.loads(sys.stdin.read())
    app = Application(propositions)
    app.run([sys.argv[0]])
    resultat = app.question.resultat if app.question else None
    if resultat:
        print(json.dumps(resultat))
        sys.exit(0)
    sys.exit(1)


if __name__ == "__main__":
    if "--question-apps" in sys.argv:
        question_apps()
    else:
        lancer()
