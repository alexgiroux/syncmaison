package io.github.syncmaison.android;

import android.app.Activity;
import android.app.Notification;
import android.app.Service;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.service.quicksettings.TileService;
import android.widget.Toast;

/**
 * Fait le travail de la tuile « Internet mobile » au premier plan : sans ça,
 * Android gèle l'app dès que le panneau rapide se referme et la demande
 * Bluetooth au téléphone n'aboutit pas.
 */
public class ServiceInternet extends Service {
    static volatile boolean enCours;
    static final int NOTIF = 43;

    /** Petite activité invisible : le repli quand Android refuse de lancer le service depuis la tuile. */
    public static class Lanceur extends Activity {
        @Override
        protected void onCreate(Bundle b) {
            super.onCreate(b);
            T.init(this);
            demarrer(this);
            finish();
        }
    }

    static void demarrer(Context ctx) {
        Intent i = new Intent(ctx, ServiceInternet.class);
        if (Build.VERSION.SDK_INT >= 26) ctx.startForegroundService(i);
        else ctx.startService(i);
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        ServicePartage.canal(this);
        final boolean couper = InternetTelephone.actif(this);
        Notification n = new Notification.Builder(this, ServicePartage.CANAL)
                .setSmallIcon(R.drawable.ic_internet_mobile)
                .setContentTitle(T.t("Internet mobile"))
                .setContentText(couper ? T.t("Arrêt du partage…") : T.t("Demande au téléphone…"))
                .build();
        if (Build.VERSION.SDK_INT >= 29) startForeground(NOTIF, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE);
        else startForeground(NOTIF, n);
        if (enCours) return START_NOT_STICKY;
        enCours = true;
        majTuile();
        final Handler h = new Handler(Looper.getMainLooper());
        final Context ctx = getApplicationContext();
        new Thread(new Runnable() {
            @Override
            public void run() {
                String m;
                try {
                    if (couper) m = InternetTelephone.couper(ctx);
                    else m = InternetTelephone.connecter(ctx, new InternetTelephone.Suivi() {
                        @Override
                        public void etape(String texte) {
                        }
                    });
                } catch (Exception e) {
                    m = e.getMessage();
                }
                final String message = m;
                h.post(new Runnable() {
                    @Override
                    public void run() {
                        enCours = false;
                        majTuile();
                        Toast.makeText(ctx, message, Toast.LENGTH_LONG).show();
                        stopForeground(true);
                        stopSelf();
                    }
                });
            }
        }, "internet-mobile").start();
        return START_NOT_STICKY;
    }

    void majTuile() {
        TuileInternet.rafraichir();
        try {
            TileService.requestListeningState(this, new ComponentName(this, TuileInternet.class));
        } catch (Exception ignore) {
        }
    }
}
