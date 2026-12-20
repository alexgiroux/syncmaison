package io.github.syncmaison.android;

import android.app.PendingIntent;
import android.content.Intent;
import android.graphics.drawable.Icon;
import android.service.quicksettings.Tile;
import android.service.quicksettings.TileService;

/** Tuile « Presse-papier » : envoie ce qui est copié ici, ou colle ce qui a été copié ailleurs. */
public class TuilePressePapier extends TileService {

    @Override
    public void onStartListening() {
        T.init(this);
        Tile t = getQsTile();
        if (t == null) return;
        t.setLabel(T.t("Presse-papier"));
        t.setIcon(Icon.createWithResource(this, R.drawable.ic_presse_papier));
        t.setState(Tile.STATE_INACTIVE);
        if (android.os.Build.VERSION.SDK_INT >= 29) t.setSubtitle(T.t("Mes appareils"));
        t.updateTile();
    }

    @Override
    public void onClick() {
        T.init(this);
        Intent i = new Intent(this, ActivitePressePapier.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        if (android.os.Build.VERSION.SDK_INT >= 34)
            startActivityAndCollapse(PendingIntent.getActivity(this, 2, i, PendingIntent.FLAG_IMMUTABLE));
        else
            startActivityAndCollapse(i);
    }
}
