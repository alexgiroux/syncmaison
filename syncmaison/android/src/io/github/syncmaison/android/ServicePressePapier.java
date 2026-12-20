package io.github.syncmaison.android;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/**
 * Presse-papier automatique.
 * - Réception : attend (attente longue sur le Pi) ce qui est copié sur les PC et le met dans le presse-papier.
 *   Android permet d'écrire dans le presse-papier en arrière-plan.
 * - Envoi : Android refuse la lecture en arrière-plan, mais écrit alors « Denying clipboard access to
 *   io.github.syncmaison.android » dans le journal système. Avec la permission READ_LOGS (donnée une fois
 *   par ADB), on voit cette ligne et on ouvre une fenêtre invisible qui, elle, a le droit de lire.
 *   Depuis Android 13, le journal n'est ouvert que si l'app est à l'écran (fenêtre « accès unique ») :
 *   l'écoute démarre donc à l'ouverture de SyncMaison et dure tant que le service tourne.
 */
public class ServicePressePapier extends Service {
    static final String CANAL = "presse_papier";
    static final int NOTIF = 43;
    static final String ECOUTER = "ecouter";

    private static volatile boolean actif;
    static volatile boolean ecoute;
    /** Après une écriture par nous-mêmes, on ignore le refus qui suit (ce n'est pas une copie de Marie). */
    static volatile long ignorerJusqua;
    private static volatile long dernierDeclenchement;
    /** Moment où l'on vient de demander le journal (le service d'accessibilité n'agit que juste après). */
    static volatile long demandeJournal;

    private Thread fil;
    private Process logcat;

    public static boolean voulu(Context ctx) {
        Reglages r = new Reglages(ctx);
        return r.relie() && r.fernet() != null && r.p.getBoolean("pp_auto", true);
    }

    public static boolean logsPermis(Context ctx) {
        return ctx.checkSelfPermission("android.permission.READ_LOGS") == PackageManager.PERMISSION_GRANTED;
    }

    public static boolean superpositionPermise(Context ctx) {
        return android.provider.Settings.canDrawOverlays(ctx);
    }

    /** ecouter = true seulement quand l'app est à l'écran (Android n'ouvre le journal qu'à ce moment). */
    public static void demarrerSiVoulu(Context ctx, boolean ecouter) {
        if (!voulu(ctx)) {
            ctx.stopService(new Intent(ctx, ServicePressePapier.class));
            return;
        }
        Intent i = new Intent(ctx, ServicePressePapier.class);
        if (ecouter) i.setAction(ECOUTER);
        try {
            ctx.startForegroundService(i);
        } catch (Exception ignore) {
            // Refusé en arrière-plan : il repartira à l'ouverture de l'app.
        }
    }

    @Override
    public void onCreate() {
        super.onCreate();
        T.init(this);
        NotificationManager nm = getSystemService(NotificationManager.class);
        NotificationChannel c = new NotificationChannel(CANAL, T.t("Presse-papier partagé"), NotificationManager.IMPORTANCE_MIN);
        c.setShowBadge(false);
        nm.createNotificationChannel(c);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        Notification n = new Notification.Builder(this, CANAL)
                .setSmallIcon(R.drawable.ic_presse_papier)
                .setContentTitle(T.t("Presse-papier partagé"))
                .setContentText(logsPermis(this) ? T.t("Copie ici, colle sur tes PC (et l'inverse).")
                        : T.t("Reçoit ce que tu copies sur tes PC."))
                .setContentIntent(PendingIntent.getActivity(this, 3, new Intent(this, Principale.class),
                        PendingIntent.FLAG_IMMUTABLE))
                .setOngoing(true).build();
        if (Build.VERSION.SDK_INT >= 34) startForeground(NOTIF, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        else startForeground(NOTIF, n);
        if (fil == null) {
            actif = true;
            fil = new Thread(new Runnable() {
                public void run() {
                    recevoir();
                }
            }, "presse-papier");
            fil.start();
        }
        if (intent != null && ECOUTER.equals(intent.getAction()) && logsPermis(this) && !ecoute) ecouterJournal();
        else if (logsPermis(this) && !ecoute) apresDeverrouillage();
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        if (deverrouille != null) {
            try {
                unregisterReceiver(deverrouille);
            } catch (Exception ignore) {
            }
        }
        actif = false;
        ecoute = false;
        if (logcat != null) logcat.destroy();
        if (fil != null) fil.interrupt();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    private android.content.BroadcastReceiver deverrouille;

    /**
     * Après un redémarrage : Android n'ouvre le journal qu'à une app à l'écran. Dès que l'appareil est
     * déverrouillé, on ouvre une fenêtre invisible ; il ne reste qu'à toucher « Autoriser l'accès unique ».
     */
    private void apresDeverrouillage() {
        if (deverrouille != null) return;
        android.app.KeyguardManager k = getSystemService(android.app.KeyguardManager.class);
        if (k != null && !k.isKeyguardLocked()) {
            ouvrirFenetreJournal();
            return;
        }
        deverrouille = new android.content.BroadcastReceiver() {
            @Override
            public void onReceive(Context c, Intent i) {
                try {
                    unregisterReceiver(this);
                } catch (Exception ignore) {
                }
                deverrouille = null;
                ouvrirFenetreJournal();
            }
        };
        android.content.IntentFilter f = new android.content.IntentFilter(Intent.ACTION_USER_PRESENT);
        if (Build.VERSION.SDK_INT >= 33) registerReceiver(deverrouille, f, Context.RECEIVER_NOT_EXPORTED);
        else registerReceiver(deverrouille, f);
    }

    private void ouvrirFenetreJournal() {
        if (ecoute) return;
        try {
            startActivity(new Intent(this, ActivitePressePapier.class).putExtra(ActivitePressePapier.JOURNAL, true)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_NO_ANIMATION
                            | Intent.FLAG_ACTIVITY_MULTIPLE_TASK));
        } catch (Exception ignore) {
        }
    }

    // -- envoi : surveiller le journal ---------------------------------------------------
    private void ecouterJournal() {
        ecoute = true;
        demandeJournal = System.currentTimeMillis();
        new Thread(new Runnable() {
            public void run() {
                final String moi = getPackageName();
                try {
                    String depuis = new SimpleDateFormat("MM-dd HH:mm:ss.SSS", Locale.US).format(new Date());
                    logcat = Runtime.getRuntime().exec(new String[]{"logcat", "-T", depuis, "-v", "brief", "*:E"});
                    BufferedReader in = new BufferedReader(new InputStreamReader(logcat.getInputStream()));
                    String ligne;
                    while (actif && (ligne = in.readLine()) != null) {
                        if (ligne.contains(moi) && ligne.toLowerCase(Locale.ROOT).contains("clipboard"))
                            declencher();
                    }
                } catch (Exception ignore) {
                } finally {
                    ecoute = false;
                    if (logcat != null) logcat.destroy();
                    logcat = null;
                }
            }
        }, "presse-papier-journal").start();
        // S'abonner aux changements : c'est ce qui fait écrire le refus dans le journal à chaque copie.
        new Handler(Looper.getMainLooper()).post(new Runnable() {
            public void run() {
                ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
                cm.addPrimaryClipChangedListener(new ClipboardManager.OnPrimaryClipChangedListener() {
                    public void onPrimaryClipChanged() {
                        // Appelé seulement si on a le droit de lire (app à l'écran) : la fenêtre fera le travail.
                    }
                });
            }
        });
    }

    private void declencher() {
        long t = System.currentTimeMillis();
        if (t < ignorerJusqua || t - dernierDeclenchement < 1500) return;
        dernierDeclenchement = t;
        try {
            startActivity(new Intent(this, ActivitePressePapier.class).putExtra(ActivitePressePapier.AUTO, true)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_NO_ANIMATION
                            | Intent.FLAG_ACTIVITY_MULTIPLE_TASK));
        } catch (Exception ignore) {
        }
    }

    // -- réception : attente longue sur le Pi --------------------------------------------
    private void recevoir() {
        Reglages r = new Reglages(this);
        long version = -1;
        int pause = 5;
        while (actif) {
            try {
                Fernet f = r.fernet();
                if (f == null) return;
                Api api = new Api(r.serveur(), r.jeton(), r.adresseLocale());
                api.choisir();
                if (version < 0) {
                    // Premier contact : on note où on en est, sans écraser le presse-papier actuel.
                    version = api.attendreObjet(PressePapier.ESPACE, PressePapier.CLE, -1, 0).optLong("version", 0);
                }
                pause = 5;
                while (actif) {
                    JSONObject o = api.attendreObjet(PressePapier.ESPACE, PressePapier.CLE, version, 25);
                    long v = o.optLong("version", 0);
                    if (v <= version) continue;
                    version = v;
                    PressePapier.Recu recu = PressePapier.decoder(o, f);
                    if (recu == null || recu.de.equals(r.appareil())) continue;
                    String h = PressePapier.empreinte(recu.texte);
                    if (h.equals(r.p.getString("pp_derniere", ""))) continue;
                    r.p.edit().putString("pp_derniere", h).apply();
                    coller(recu.texte);
                }
            } catch (Exception e) {
                if (!actif) return;
                try {
                    Thread.sleep(pause * 1000L);
                } catch (InterruptedException i) {
                    return;
                }
                pause = Math.min(pause * 2, 120);
            }
        }
    }

    private void coller(final String texte) {
        new Handler(Looper.getMainLooper()).post(new Runnable() {
            public void run() {
                ignorerJusqua = System.currentTimeMillis() + 4000;
                ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
                cm.setPrimaryClip(ClipData.newPlainText("SyncMaison", texte));
            }
        });
    }
}
