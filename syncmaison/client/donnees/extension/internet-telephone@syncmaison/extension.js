// SyncMaison : tuile « Internet mobile » dans les réglages rapides (en haut à droite).
// Un clic envoie un signal Bluetooth au téléphone (sa routine allume le point d'accès),
// un 2e clic envoie le signal pour l'éteindre. Le travail est fait par « syncmaison partage ».
import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import GObject from 'gi://GObject';
import Meta from 'gi://Meta';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as QuickSettings from 'resource:///org/gnome/shell/ui/quickSettings.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const ICONE = 'network-wireless-hotspot-symbolic';

function etat() {
    try {
        const chemin = GLib.build_filenamev([GLib.get_home_dir(), '.local', 'state', 'syncmaison', 'partage.json']);
        const [ok, contenu] = GLib.file_get_contents(chemin);
        if (ok)
            return JSON.parse(new TextDecoder().decode(contenu));
    } catch (e) {
    }
    return {};
}

// -- Presse-papier partagé -------------------------------------------------------------
// Sous Wayland, seul GNOME Shell peut lire le presse-papier en arrière-plan : on écrit ce qui
// est copié dans local.json (le service SyncMaison l'envoie chiffré) et on colle distant.json.
const DOSSIER_PP = GLib.build_filenamev([GLib.get_home_dir(), '.local', 'state', 'syncmaison', 'presse-papier']);
const TAILLE_MAX = 1024 * 1024;

class PressePapier {
    constructor() {
        GLib.mkdir_with_parents(DOSSIER_PP, 0o700);
        this._clip = St.Clipboard.get_default();
        this._dernier = null;
        this._selection = global.display.get_selection();
        this._idSel = this._selection.connect('owner-changed', (_s, type) => {
            if (type === Meta.SelectionType.SELECTION_CLIPBOARD)
                this._copie();
        });
        const distant = Gio.File.new_for_path(GLib.build_filenamev([DOSSIER_PP, 'distant.json']));
        this._moniteur = distant.monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, null);
        this._idMon = this._moniteur.connect('changed', () => this._plusTard());
        this._delai = 0;
    }

    _actif() {
        // Le service crée ce fichier seulement si « Presse-papier » est activé dans SyncMaison.
        return GLib.file_test(GLib.build_filenamev([DOSSIER_PP, 'actif']), GLib.FileTest.EXISTS);
    }

    _copie() {
        if (!this._actif())
            return;
        this._clip.get_text(St.ClipboardType.CLIPBOARD, (_c, texte) => {
            if (!texte || texte === this._dernier || texte.length > TAILLE_MAX)
                return;
            this._dernier = texte;
            const donnees = new TextEncoder().encode(JSON.stringify({texte, quand: Date.now() / 1000}));
            try {
                GLib.file_set_contents_full(GLib.build_filenamev([DOSSIER_PP, 'local.json']), donnees,
                    GLib.FileSetContentsFlags.CONSISTENT, 0o600);
            } catch (e) {
                logError(e, 'SyncMaison presse-papier');
            }
        });
    }

    _plusTard() {
        if (this._delai)
            return;
        this._delai = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 150, () => {
            this._delai = 0;
            this._arrive();
            return GLib.SOURCE_REMOVE;
        });
    }

    _arrive() {
        try {
            const [ok, contenu] = GLib.file_get_contents(GLib.build_filenamev([DOSSIER_PP, 'distant.json']));
            if (!ok)
                return;
            const texte = JSON.parse(new TextDecoder().decode(contenu)).texte;
            if (!texte || texte === this._dernier)
                return;
            this._dernier = texte;
            this._clip.set_text(St.ClipboardType.CLIPBOARD, texte);
        } catch (e) {
        }
    }

    detruire() {
        if (this._delai)
            GLib.source_remove(this._delai);
        this._selection.disconnect(this._idSel);
        this._moniteur.disconnect(this._idMon);
        this._moniteur.cancel();
    }
}

const TuileInternet = GObject.registerClass(
class TuileInternet extends QuickSettings.QuickToggle {
    _init() {
        super._init({title: 'Internet mobile', iconName: ICONE, toggleMode: false});
        this._enCours = false;
        this._sub = null;
        this.connect('clicked', () => this._basculer());
        this._rafraichir();
    }

    _rafraichir(sousTitre = null) {
        const e = etat();
        this.checked = !!e.actif;
        this.subtitle = sousTitre ?? (e.nom || null);
    }

    _basculer() {
        if (this._enCours)
            return;
        this._enCours = true;
        const cible = !etat().actif;
        // L'état visé tout de suite : allumée pour activer, éteinte pour couper.
        this.checked = cible;
        this.subtitle = cible ? 'Activation…' : 'Arrêt…';
        const bin = GLib.build_filenamev([GLib.get_home_dir(), '.local', 'bin', 'syncmaison']);
        try {
            this._sub = Gio.Subprocess.new([bin, 'partage', cible ? 'allumer' : 'eteindre'],
                Gio.SubprocessFlags.NONE);
            this._sub.wait_async(null, () => this._fini());
        } catch (e) {
            Main.notify('Internet mobile', `SyncMaison introuvable : ${e.message}`);
            this._fini();
        }
    }

    _fini() {
        this._enCours = false;
        this._sub = null;
        this._rafraichir();
    }

    arreter() {
        this._sub?.force_exit();
        this._sub = null;
    }
});

const Indicateur = GObject.registerClass(
class Indicateur extends QuickSettings.SystemIndicator {
    _init() {
        super._init();
        this._tuile = new TuileInternet();
        this.quickSettingsItems.push(this._tuile);
    }

    destroy() {
        this._tuile.arreter();
        this.quickSettingsItems.forEach(i => i.destroy());
        super.destroy();
    }
});

export default class InternetMobile extends Extension {
    enable() {
        this._pressePapier = new PressePapier();
        this._indicateur = new Indicateur();
        Main.panel.statusArea.quickSettings.addExternalIndicator(this._indicateur);
    }

    disable() {
        this._pressePapier?.detruire();
        this._pressePapier = null;
        this._indicateur?.destroy();
        this._indicateur = null;
    }
}
