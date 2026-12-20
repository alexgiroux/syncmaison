package io.github.syncmaison.android;

import android.content.ComponentName;
import android.content.Context;
import android.content.ServiceConnection;
import android.content.pm.PackageManager;
import android.os.IBinder;
import android.os.Parcel;

import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

import rikka.shizuku.Shizuku;

/** Lien avec Shizuku : il donne à SyncMaison les droits d'adb pour allumer le point d'accès. */
public class ShizukuPont {
    public static final String PAQUET = "moe.shizuku.privileged.api";
    private static IBinder service;
    private static Shizuku.UserServiceArgs args;

    public static boolean installe(Context ctx) {
        try {
            ctx.getPackageManager().getPackageInfo(PAQUET, 0);
            return true;
        } catch (Exception e) {
            return false;
        }
    }

    /** Attend jusqu'à « ms » que Shizuku nous ait donné son lien. */
    public static boolean pret(long ms) {
        long fin = System.currentTimeMillis() + ms;
        while (true) {
            try {
                if (Shizuku.pingBinder()) return true;
            } catch (Throwable ignore) {
            }
            if (System.currentTimeMillis() > fin) return false;
            try {
                Thread.sleep(200);
            } catch (InterruptedException e) {
                return false;
            }
        }
    }

    public static boolean permis() {
        try {
            return Shizuku.pingBinder() && !Shizuku.isPreV11()
                    && Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED;
        } catch (Throwable e) {
            return false;
        }
    }

    public static void demanderPermission(int code) {
        try {
            Shizuku.requestPermission(code);
        } catch (Throwable ignore) {
        }
    }

    /** « Shizuku n'est pas démarré », etc. ; null si tout est prêt. */
    public static String probleme(Context ctx) {
        if (!installe(ctx)) return T.t("Shizuku n'est pas installé sur ce téléphone.");
        if (!pret(3000)) return T.t("Shizuku n'est pas démarré sur le téléphone (ouvre Shizuku et touche « Démarrer »).");
        if (!permis()) return T.t("SyncMaison n'a pas encore l'autorisation de Shizuku (ouvre SyncMaison sur le téléphone).");
        return null;
    }

    private static synchronized IBinder lien(Context ctx) throws Exception {
        if (service != null && service.pingBinder()) return service;
        service = null;
        final CountDownLatch fait = new CountDownLatch(1);
        args = new Shizuku.UserServiceArgs(new ComponentName(ctx.getPackageName(), PartageShell.class.getName()))
                .daemon(false).processNameSuffix("partage").debuggable(false).version(Principale.CODE);
        ServiceConnection c = new ServiceConnection() {
            @Override
            public void onServiceConnected(ComponentName n, IBinder b) {
                if (b != null && b.pingBinder()) service = b;
                fait.countDown();
            }

            @Override
            public void onServiceDisconnected(ComponentName n) {
                service = null;
            }
        };
        Shizuku.bindUserService(args, c);
        if (!fait.await(15, TimeUnit.SECONDS) || service == null)
            throw new IllegalStateException(T.t("Shizuku n'a pas lancé l'aide de SyncMaison."));
        return service;
    }

    /** Envoie un code à PartageShell ; rend [message d'erreur ou null, autres textes...]. */
    public static String[] appeler(Context ctx, int code) throws Exception {
        IBinder b = lien(ctx);
        Parcel d = Parcel.obtain(), r = Parcel.obtain();
        try {
            b.transact(code, d, r, 0);
            int statut = r.readInt();
            if (statut != 0) return new String[]{r.readString()};
            if (code == PartageShell.CONFIG) return new String[]{null, r.readString(), r.readString(), r.readString()};
            r.readString();
            return new String[]{null};
        } finally {
            d.recycle();
            r.recycle();
        }
    }
}
