package io.github.syncmaison.android;

import android.content.Intent;
import android.graphics.drawable.Icon;
import android.os.Handler;
import android.os.Looper;
import android.service.quicksettings.Tile;
import android.service.quicksettings.TileService;
import android.widget.Toast;

/** Tuile « Internet du téléphone » du panneau rapide, à côté de la tuile Wi-Fi. */
public class TuileInternet extends TileService {

    private static volatile TuileInternet visible;

    @Override
    public void onStartListening() {
        T.init(this);
        visible = this;
        majTuile(null);
    }

    @Override
    public void onStopListening() {
        if (visible == this) visible = null;
    }

    /** Appelé quand le signal est parti (ou a échoué) : remet la tuile à son vrai état. */
    static void rafraichir() {
        TuileInternet t = visible;
        if (t != null) t.majTuile(null);
    }

    private void majTuile(String sousTitre) {
        majTuile(sousTitre, InternetTelephone.actif(this));
    }

    private void majTuile(String sousTitre, boolean allume) {
        Tile t = getQsTile();
        if (t == null) return;
        t.setLabel(T.t("Internet mobile"));
        t.setIcon(Icon.createWithResource(this, R.drawable.ic_internet_mobile));
        t.setState(allume ? Tile.STATE_ACTIVE : Tile.STATE_INACTIVE);
        if (android.os.Build.VERSION.SDK_INT >= 29) t.setSubtitle(sousTitre);
        t.updateTile();
    }

    @Override
    public void onClick() {
        T.init(this);
        if (ServiceInternet.enCours) return;
        String manque = null;
        if (!BluetoothLocal.permis(this)) manque = T.t("SyncMaison n'a pas la permission Bluetooth sur cet appareil.");
        else if (ServicePartage.cle(this) == null) manque = T.t("Entre ta phrase secrète dans SyncMaison sur cet appareil.");
        else if (new Reglages(this).p.getString("partage_mac", "").isEmpty())
            manque = T.t("Choisis ton téléphone : carte « Internet mobile » > Téléphone qui partage > Choisir.");
        if (manque != null) {
            Toast.makeText(getApplicationContext(), manque, Toast.LENGTH_LONG).show();
            new Reglages(this).p.edit().putString("partage_manque", manque).apply();
            Intent i = new Intent(this, Principale.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            if (android.os.Build.VERSION.SDK_INT >= 34)
                startActivityAndCollapse(android.app.PendingIntent.getActivity(this, 0, i,
                        android.app.PendingIntent.FLAG_IMMUTABLE));
            else
                startActivityAndCollapse(i);
            return;
        }
        try {
            ServiceInternet.demarrer(this);
        } catch (Exception e) {
            // Android refuse parfois un service au premier plan lancé d'une tuile : on passe par une activité.
            Intent i = new Intent(this, ServiceInternet.Lanceur.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            if (android.os.Build.VERSION.SDK_INT >= 34)
                startActivityAndCollapse(android.app.PendingIntent.getActivity(this, 1, i,
                        android.app.PendingIntent.FLAG_IMMUTABLE));
            else
                startActivityAndCollapse(i);
        }
        // On montre tout de suite l'état visé : allumée après un toucher pour activer, éteinte pour couper.
        boolean cible = !InternetTelephone.actif(this);
        majTuile(cible ? T.t("Activation…") : T.t("Arrêt…"), cible);
    }
}
