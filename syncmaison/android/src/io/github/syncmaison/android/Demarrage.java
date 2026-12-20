package io.github.syncmaison.android;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Au démarrage du téléphone : relance l'écoute du partage de connexion. */
public class Demarrage extends BroadcastReceiver {
    @Override
    public void onReceive(Context ctx, Intent intent) {
        T.init(ctx);
        ServicePartage.demarrerSiVoulu(ctx);
        ServicePressePapier.demarrerSiVoulu(ctx, false);
    }
}
