package io.github.syncmaison.android;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothServerSocket;
import android.bluetooth.BluetoothSocket;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;
import android.provider.Settings;

import org.json.JSONObject;

/**
 * Sur le téléphone : attend, par Bluetooth, qu'une tablette ou un PC demande
 * Internet, puis allume le point d'accès Wi-Fi (avec Shizuku) et donne son nom
 * et son mot de passe.
 */
public class ServicePartage extends Service {
    static final String CANAL = "partage";
    static final int NOTIF = 41, NOTIF_ALLUMER = 42;
    private volatile boolean actif;
    private final ThreadLocal<String[]> aNotifier = new ThreadLocal<>();
    private String derniereNotif = "";
    private long derniereNotifQuand;
    private volatile BluetoothServerSocket ecoute;
    private Thread fil;

    public static boolean voulu(Context ctx) {
        return new Reglages(ctx).p.getBoolean("partage_telephone", false);
    }

    public static void demarrerSiVoulu(Context ctx) {
        if (!voulu(ctx) || !BluetoothLocal.permis(ctx)) return;
        Intent i = new Intent(ctx, ServicePartage.class);
        try {
            if (Build.VERSION.SDK_INT >= 26) ctx.startForegroundService(i);
            else ctx.startService(i);
        } catch (Exception ignore) {
            // Android refuse parfois de démarrer un service en arrière-plan ; il repartira à l'ouverture de l'app.
        }
    }

    public static void arreter(Context ctx) {
        ctx.stopService(new Intent(ctx, ServicePartage.class));
    }

    static void canal(Context ctx) {
        if (Build.VERSION.SDK_INT < 26) return;
        NotificationManager nm = (NotificationManager) ctx.getSystemService(NOTIFICATION_SERVICE);
        NotificationChannel c = new NotificationChannel(CANAL, T.t("Partage de connexion"), NotificationManager.IMPORTANCE_LOW);
        c.setShowBadge(false);
        nm.createNotificationChannel(c);
        nm.createNotificationChannel(new NotificationChannel(CANAL + "_action", T.t("Partage : action nécessaire"),
                NotificationManager.IMPORTANCE_HIGH));
    }

    @Override
    public void onCreate() {
        super.onCreate();
        T.init(this);
        canal(this);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        Notification n = new Notification.Builder(this, CANAL)
                .setSmallIcon(R.drawable.ic_internet_mobile)
                .setContentTitle(T.t("Partage de connexion prêt"))
                .setContentText(T.t("Ta tablette et tes PC peuvent te demander Internet."))
                .setContentIntent(PendingIntent.getActivity(this, 0, new Intent(this, Principale.class),
                        PendingIntent.FLAG_IMMUTABLE))
                .setOngoing(true).build();
        if (Build.VERSION.SDK_INT >= 29) startForeground(NOTIF, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE);
        else startForeground(NOTIF, n);
        if (fil == null) {
            actif = true;
            fil = new Thread(new Runnable() {
                @Override
                public void run() {
                    boucle();
                }
            }, "partage");
            fil.start();
        }
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        actif = false;
        fermer();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    private void fermer() {
        try {
            if (ecoute != null) ecoute.close();
        } catch (Exception ignore) {
        }
    }

    @SuppressWarnings("MissingPermission")
    private void boucle() {
        while (actif) {
            try {
                BluetoothAdapter a = ((BluetoothManager) getSystemService(BLUETOOTH_SERVICE)).getAdapter();
                if (a == null || !a.isEnabled()) {
                    Thread.sleep(15000);
                    continue;
                }
                ecoute = a.listenUsingRfcommWithServiceRecord(Partage.NOM_SERVICE, Partage.SERVICE);
                while (actif) {
                    final BluetoothSocket s = ecoute.accept();
                    new Thread(new Runnable() {
                        @Override
                        public void run() {
                            repondre(s);
                        }
                    }, "partage-client").start();
                }
            } catch (Exception e) {
                fermer();
                try {
                    Thread.sleep(5000);
                } catch (InterruptedException ignore) {
                    return;
                }
            }
        }
    }

    private void repondre(BluetoothSocket s) {
        try {
            byte[] cle = cle(this);
            if (cle == null) return;
            aNotifier.remove();
            Partage.servir(s.getInputStream(), s.getOutputStream(), cle, new Partage.Action() {
                @Override
                public JSONObject executer(String commande) throws Exception {
                    return ServicePartage.this.executer(commande);
                }
            });
            // La notification (qui déclenche la routine) vient APRÈS la réponse : allumer le point
            // d'accès peut couper le Bluetooth un instant, la tablette a déjà sa réponse.
            String[] n = aNotifier.get();
            if (n != null) notifierUneFois(n[0], n[1]);
            Thread.sleep(300);
        } catch (Exception ignore) {
        } finally {
            try {
                s.close();
            } catch (Exception ignore) {
            }
        }
    }

    static byte[] cle(Context ctx) {
        String k = new Reglages(ctx).p.getString("cle_secrete", "");
        return k.isEmpty() ? null : java.util.Base64.getDecoder().decode(k);
    }

    /** Nom et mot de passe : lus par Shizuku, sinon ceux entrés dans l'app. */
    static JSONObject infos(Context ctx, boolean avecShizuku) throws Exception {
        Reglages r = new Reglages(ctx);
        String ssid = r.p.getString("partage_ssid", ""), mdp = r.p.getString("partage_mdp", "");
        String securite = r.p.getString("partage_securite", "wpa-psk");
        if (avecShizuku) {
            try {
                String[] c = ShizukuPont.appeler(ctx, PartageShell.CONFIG);
                if (c[0] == null && c[1] != null && !c[1].isEmpty()) {
                    ssid = c[1];
                    mdp = c[2];
                    securite = c[3] == null ? "wpa-psk" : c[3];
                    r.p.edit().putString("partage_ssid", ssid).putString("partage_mdp", mdp)
                            .putString("partage_securite", securite).apply();
                }
            } catch (Exception ignore) {
            }
        }
        if (ssid.isEmpty())
            throw new IllegalStateException(T.t("Le téléphone ne connaît pas le nom de son point d'accès : ")
                    + T.t("entre-le dans SyncMaison sur le téléphone."));
        if (mdp.isEmpty()) securite = "";
        return new JSONObject().put("ssid", ssid).put("mdp", mdp).put("securite", securite);
    }

    JSONObject executer(String commande) throws Exception {
        if (new Reglages(this).p.getBoolean("partage_routine", false)) {
            // Une routine Samsung s'en occupe, déclenchée par la notification envoyée après la réponse.
            if (commande.equals("ETEINDRE")) {
                aNotifier.set(new String[]{T.t("Internet terminé"), T.t("SyncMaison : éteindre le point d'accès mobile")});
                return new JSONObject().put("actif", false).put("ssid", "").put("mdp", "")
                        .put("message", T.t("La routine du téléphone éteint le point d'accès."));
            }
            if (commande.equals("ALLUMER")) {
                aNotifier.set(new String[]{T.t("Internet demandé"), T.t("SyncMaison : allumer le point d'accès mobile")});
                JSONObject i;
                try {
                    i = infos(this, false);
                } catch (Exception e) {
                    i = new JSONObject().put("ssid", "").put("mdp", "");  // simple signal : pas besoin du nom
                }
                return i.put("actif", false)
                        .put("message", T.t("La routine du téléphone allume le point d'accès…"));
            }
        }
        String probleme = ShizukuPont.probleme(this);
        if (commande.equals("INFO")) return infos(this, probleme == null).put("actif", false);
        if (commande.equals("ETEINDRE")) {
            if (probleme != null && new Reglages(this).p.getBoolean("partage_routine", false)) {
                notifier(T.t("Internet terminé"), T.t("SyncMaison : éteindre le point d'accès mobile"));
                return new JSONObject().put("actif", false).put("ssid", "").put("mdp", "")
                        .put("message", T.t("La routine du téléphone éteint le point d'accès."));
            }
            if (probleme != null) throw new IllegalStateException(probleme);
            String[] r = ShizukuPont.appeler(this, PartageShell.ETEINDRE);
            if (r[0] != null) throw new IllegalStateException(T.t("Le téléphone n'a pas pu arrêter le partage : ") + r[0]);
            return new JSONObject().put("actif", false).put("ssid", "").put("mdp", "");
        }
        // ALLUMER
        if (probleme != null && new Reglages(this).p.getBoolean("partage_routine", false)) {
            // Une routine Samsung s'en occupe : déclenchée par la connexion Bluetooth ou par cette notification.
            notifierDemande();
            return infos(this, false).put("actif", false)
                    .put("message", T.t("La routine du téléphone allume le point d'accès…"));
        }
        if (probleme != null) {
            // Sans Shizuku : on demande à la personne de toucher la notification.
            notifierAllumer(probleme);
            return infos(this, false).put("actif", false)
                    .put("message", T.t("Touche la notification sur le téléphone pour allumer le partage."));
        }
        String[] r = ShizukuPont.appeler(this, PartageShell.ALLUMER);
        if (r[0] != null) {
            notifierAllumer(r[0]);
            return infos(this, true).put("actif", false)
                    .put("message", T.t("Le téléphone n'a pas pu allumer le partage tout seul (")
                            + r[0] + T.t("). Touche la notification sur le téléphone."));
        }
        return infos(this, true).put("actif", true);
    }

    /** Notification « SyncMaison : Internet demandé » ; une routine peut s'en servir comme déclencheur. */
    void notifierDemande() {
        notifier(T.t("Internet demandé"), T.t("SyncMaison : allumer le point d'accès mobile"));
    }

    /** Évite les doublons si la même demande arrive deux fois en moins de 30 secondes. */
    synchronized void notifierUneFois(String titre, String texte) {
        long maintenant = System.currentTimeMillis();
        if (titre.equals(derniereNotif) && maintenant - derniereNotifQuand < 30000) return;
        derniereNotif = titre;
        derniereNotifQuand = maintenant;
        notifier(titre, texte);
    }

    void notifier(String titre, String texte) {
        Notification n = new Notification.Builder(this, CANAL + "_action")
                .setSmallIcon(R.drawable.ic_internet_mobile)
                .setContentTitle(titre)
                .setContentText(texte)
                .setTimeoutAfter(120000)
                .setAutoCancel(true).build();
        try {
            ((NotificationManager) getSystemService(NOTIFICATION_SERVICE)).notify(NOTIF_ALLUMER, n);
        } catch (Exception ignore) {
        }
    }

    void notifierAllumer(String raison) {
        Intent reglages = new Intent();
        reglages.setClassName("com.android.settings", "com.android.settings.TetherSettings");
        if (getPackageManager().resolveActivity(reglages, 0) == null)
            reglages = new Intent(Settings.ACTION_WIRELESS_SETTINGS);
        reglages.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        Notification n = new Notification.Builder(this, CANAL + "_action")
                .setSmallIcon(R.drawable.ic_internet_mobile)
                .setContentTitle(T.t("Allumer le partage de connexion ?"))
                .setContentText(T.t("Ta tablette ou ton PC demande Internet. Touche ici."))
                .setStyle(new Notification.BigTextStyle().bigText(
                        T.t("Ta tablette ou ton PC demande Internet. Touche ici, puis allume « Point d'accès Wi-Fi ».\n")
                                + raison))
                .setContentIntent(PendingIntent.getActivity(this, 1, reglages, PendingIntent.FLAG_IMMUTABLE))
                .setAutoCancel(true).build();
        try {
            ((NotificationManager) getSystemService(NOTIFICATION_SERVICE)).notify(NOTIF_ALLUMER, n);
        } catch (Exception ignore) {
        }
    }
}
