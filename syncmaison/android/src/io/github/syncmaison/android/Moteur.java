package io.github.syncmaison.android;

import android.Manifest;
import android.app.job.JobInfo;
import android.app.job.JobScheduler;
import android.content.ComponentName;
import android.content.Context;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.media.MediaScannerConnection;
import android.os.Build;
import android.os.Environment;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.atomic.AtomicBoolean;

/** Lance une synchronisation complète et tient l'état à jour pour l'écran. */
public class Moteur {
    private static final AtomicBoolean EN_COURS = new AtomicBoolean(false);
    static final int TACHE_PERIODIQUE = 1;

    public static boolean enCours() {
        return EN_COURS.get();
    }

    public static SharedPreferences statut(Context ctx) {
        return ctx.getSharedPreferences("statut", Context.MODE_PRIVATE);
    }

    public static boolean accesFichiers(Context ctx) {
        if (Build.VERSION.SDK_INT >= 30) return Environment.isExternalStorageManager();
        return ctx.checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) == PackageManager.PERMISSION_GRANTED;
    }

    public static synchronized void journal(Context ctx, String message) {
        SharedPreferences s = statut(ctx);
        JSONArray ancien;
        try {
            ancien = new JSONArray(s.getString("journal", "[]"));
        } catch (Exception e) {
            ancien = new JSONArray();
        }
        JSONArray j = new JSONArray();
        for (int i = Math.max(0, ancien.length() - 29); i < ancien.length(); i++) j.put(ancien.optString(i));
        j.put(new SimpleDateFormat("HH:mm", Locale.ROOT).format(new Date()) + " " + message);
        s.edit().putString("journal", j.toString()).apply();
    }

    public static void planifier(Context ctx) {
        Reglages r = new Reglages(ctx);
        JobScheduler js = (JobScheduler) ctx.getSystemService(Context.JOB_SCHEDULER_SERVICE);
        if (!r.relie()) {
            js.cancel(TACHE_PERIODIQUE);
            return;
        }
        JobInfo info = new JobInfo.Builder(TACHE_PERIODIQUE, new ComponentName(ctx, ServiceSync.class))
                .setPeriodic(15 * 60 * 1000L)
                .setRequiredNetworkType(r.wifiSeulement() ? JobInfo.NETWORK_TYPE_UNMETERED : JobInfo.NETWORK_TYPE_ANY)
                .setPersisted(true)
                .build();
        js.schedule(info);
    }

    /** Bluetooth et Wi-Fi (seulement si la phrase secrète est entrée). */
    static void synchroniserReste(Context ctx, Reglages r, Api api, SharedPreferences s) {
        Fernet f = r.fernet();
        if (f == null || SyncDossier.arreter) return;
        if (r.p.getBoolean("sync_bluetooth", true) && BluetoothLocal.disponible(ctx)) {
            try {
                JSONObject etat = new JSONObject(s.getString("bluetooth", "{}"));
                JSONObject nouveau = ListeBluetooth.synchroniser(api, f, r.appareil(), BluetoothLocal.jumeles(ctx), etat);
                s.edit().putString("bluetooth", nouveau.toString()).apply();
            } catch (Exception e) {
                journal(ctx, T.t("Erreur Bluetooth : ") + e.getMessage());
            }
        }
        if (r.p.getBoolean("sync_wifi", true)) {
            try {
                s.edit().putString("wifi", WifiLocal.sansMotsDePasse(WifiLocal.reseaux(api, f)).toString()).apply();
            } catch (Exception e) {
                journal(ctx, T.t("Erreur Wi-Fi : ") + e.getMessage());
            }
        }
    }

    /** Synchronise tout. Retourne false si une synchro tournait déjà. */
    public static boolean lancer(final Context ctx) {
        if (!EN_COURS.compareAndSet(false, true)) return false;
        SyncDossier.arreter = false;
        SharedPreferences s = statut(ctx);
        try {
            Reglages r = new Reglages(ctx);
            if (!r.relie()) return true;
            if (!accesFichiers(ctx)) {
                s.edit().putString("etat", "permission").apply();
                return true;
            }
            s.edit().putString("etat", "synchronisation").apply();
            Api api = new Api(r.serveur(), r.jeton(), r.adresseLocale());
            String mode;
            try {
                mode = api.choisir();
            } catch (Exception e) {
                s.edit().putString("etat", "hors_ligne").putString("erreur", String.valueOf(e.getMessage())).apply();
                return true;
            }
            s.edit().putString("connexion", mode).apply();
            final List<String> changes = new ArrayList<>();
            SyncDossier.Rappels rappels = new SyncDossier.Rappels() {
                @Override
                public void journal(String message) {
                    Moteur.journal(ctx, message);
                }

                @Override
                public void fichierChange(File f) {
                    changes.add(f.getAbsolutePath());
                }
            };
            MemoireSqlite memoire = new MemoireSqlite(ctx);
            try {
                List<Correspondance> toutes = r.correspondances();
                for (Correspondance c : toutes) {
                    if (SyncDossier.arreter) break;
                    if (c.id.startsWith("images@") && !c.racine.isDirectory()) continue;  // pas d'appareil photo
                    try {
                        new SyncDossier(api, memoire, c, r.appareil(), rappels).avec(toutes).synchroniser();
                    } catch (Exception e) {
                        journal(ctx, T.t("Erreur sur ") + c.dossier + " : " + e.getMessage());
                    }
                }
            } finally {
                memoire.close();
            }
            synchroniserReste(ctx, r, api, s);
            if (!changes.isEmpty()) {
                // Pour que la galerie et le lecteur de musique voient les nouveaux fichiers.
                MediaScannerConnection.scanFile(ctx, changes.toArray(new String[0]), null, null);
            }
            s.edit().putString("etat", SyncDossier.arreter ? "en_pause" : "a_jour")
                    .putLong("derniere", System.currentTimeMillis()).apply();
            return true;
        } catch (Exception e) {
            s.edit().putString("etat", "hors_ligne").putString("erreur", String.valueOf(e.getMessage())).apply();
            return true;
        } finally {
            EN_COURS.set(false);
        }
    }
}
