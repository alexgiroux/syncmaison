"""Contacts et calendriers du Pi dans GNOME : un compte « SyncMaison » dans les comptes en ligne.

GNOME Online Accounts (fournisseur « webdav ») donne ensuite les agendas et carnets à Evolution Data
Server : ils apparaissent dans Agenda, Contacts, Evolution et le calendrier du panneau du haut.
Le mot de passe est le jeton de ce PC (gardé par GNOME dans le trousseau).
"""
from __future__ import annotations

import logging

log = logging.getLogger("syncmaison.goa")
NOM = "SyncMaison"


def _gio():
    import gi
    from gi.repository import Gio, GLib
    return Gio, GLib


def _manager():
    Gio, _ = _gio()
    return Gio.DBusObjectManagerClient.new_for_bus_sync(
        Gio.BusType.SESSION, Gio.DBusObjectManagerClientFlags.NONE, "org.gnome.OnlineAccounts",
        "/org/gnome/OnlineAccounts", None, None, None)


def comptes() -> list[str]:
    """Chemins D-Bus des comptes SyncMaison déjà présents."""
    r = []
    for obj in _manager().get_objects():
        i = obj.get_interface("org.gnome.OnlineAccounts.Account")
        if i is None:
            continue
        type_ = i.get_cached_property("ProviderType")
        pres = i.get_cached_property("PresentationIdentity")
        if type_ and type_.unpack() == "webdav" and pres and pres.unpack() == NOM:
            r.append(obj.get_object_path())
    return r


def details(serveur: str) -> dict[str, str]:
    dav = serveur.rstrip("/") + "/dav/"
    return {"Uri": "", "CalendarEnabled": "true", "CalDavUri": dav, "ContactsEnabled": "true",
            "CardDavUri": dav, "FilesEnabled": "false", "AcceptSslErrors": "false"}


def ajouter(serveur: str, appareil: str, jeton: str) -> str:
    Gio, GLib = _gio()
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    params = GLib.Variant("(sssa{sv}a{ss})", ("webdav", appareil, NOM,
                                             {"password": GLib.Variant("s", jeton)}, details(serveur)))
    r = bus.call_sync("org.gnome.OnlineAccounts", "/org/gnome/OnlineAccounts/Manager",
                      "org.gnome.OnlineAccounts.Manager", "AddAccount", params, GLib.VariantType("(o)"),
                      Gio.DBusCallFlags.NONE, 30000, None)
    return r.unpack()[0]


def retirer(chemin: str):
    Gio, GLib = _gio()
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    bus.call_sync("org.gnome.OnlineAccounts", chemin, "org.gnome.OnlineAccounts.Account", "Remove",
                  None, None, Gio.DBusCallFlags.NONE, 30000, None)


def regler(config) -> str:
    """Ajoute ou retire le compte selon l'option « Contacts et calendriers ». Rend ce qui a été fait."""
    try:
        presents = comptes()
    except Exception as e:  # pas de session GNOME (ex. service lancé hors session)
        log.debug("Comptes en ligne GNOME indisponibles : %s", e)
        return "indisponible"
    if config.sync_contacts and not presents:
        ajouter(config.serveur, config.nom_appareil, config.jeton)
        log.info("Contacts et calendriers ajoutés aux comptes en ligne de GNOME")
        return "ajouté"
    if not config.sync_contacts and presents:
        for p in presents:
            retirer(p)
        log.info("Contacts et calendriers retirés des comptes en ligne de GNOME")
        return "retiré"
    return "rien"
