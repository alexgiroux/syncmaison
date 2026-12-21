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

    /** Apps installées par l'utilisateur (pas celles du système), par nom de paquet. */
    static java.util.Set<String> appsInstallees(Context ctx) {
        java.util.Set<String> s = new java.util.HashSet<>();
        PackageManager pm = ctx.getPackageManager();
        for (android.content.pm.ApplicationInfo a : pm.getInstalledApplications(0)) {
            if ((a.flags & android.content.pm.ApplicationInfo.FLAG_SYSTEM) != 0) continue;
            if (a.packageName.equals(ctx.getPackageName()) || pm.getLaunchIntentForPackage(a.packageName) == null) continue;
            s.add(a.packageName);
        }
        return s;
    }

    /** Apps de tes autres appareils : annonce les nouvelles d'ici, recueille celles des autres. */
    static void synchroniserApps(Context ctx, Reglages r, Api api) {
        if (!r.p.getBoolean("sync_apps", true)) return;
        try {
            JSONObject etat = new JSONObject(r.p.getString("apps", "{}"));
            int n = Apps.synchroniser(api, r.appareil(), appsInstallees(ctx), etat,
                    new JSONArray(lireAsset(ctx, "equivalents-apps.json")));
            r.p.edit().putString("apps", etat.toString()).apply();
            if (n > 0) Chiffrement.notifier(ctx, 5, T.t("SyncMaison : apps de tes autres appareils"),
                    T.t("De nouvelles apps sont proposées. Ouvre SyncMaison pour les installer (ou dire non)."));
        } catch (Exception e) {
            journal(ctx, T.t("Erreur apps : ") + e.getMessage());
        }
    }

    /** Bluetooth et Wi-Fi (seulement si la phrase secrète est entrée). */
    static void synchroniserReste(Context ctx, Reglages r, Api api, SharedPreferences s) {
        synchroniserApps(ctx, r, api);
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

    /** Met à jour la liste des dossiers partagés (gardée pour les synchros sans réponse du Pi). */
    static void rafraichirPartages(Reglages r, Api api) {
        try {
            r.p.edit().putString("partages", api.partages().toString()).apply();
        } catch (Exception e) {
            // on garde la dernière liste
        }
    }

    /** Api pour ce dossier : celle d'un coffre chiffre et déchiffre au passage. null = coffre verrouillé. */
    static Distant distant(Context ctx, Reglages r, Api api, Correspondance c) {
        if (!c.id.startsWith("coffre-")) return api;
        JSONObject o = r.coffres().optJSONObject(c.id);
        if (o == null) return null;
        try {
            return new ApiCoffre(api, new Coffre.Cle(CleLocale.lire(o.optString("cle"), c.id)),
                    new File(ctx.getCacheDir(), "coffres"));
        } catch (Exception e) {
            journal(ctx, T.t("Coffre illisible sur ce téléphone : ") + o.optString("nom") + " (" + e.getMessage() + ")");
            return null;
        }
    }

    /** Crée le dossier d'un partage ou d'un coffre la première fois seulement : s'il disparaît plus tard
     * (supprimé, carte retirée), la synchro ne doit surtout pas annoncer « tout supprimé ». */
    static void preparer(Correspondance c, Memoire memoire) {
        if ((c.id.startsWith("partage-") || c.id.startsWith("coffre-")) && !c.racine.exists()
                && memoire.curseur(c.id) == 0 && memoire.fichiers(c.id).isEmpty()) {
            c.racine.mkdirs();
        }
    }

    /** Pour un fichier du téléphone : {Correspondance, chemin relatif} ou null. Accepte une marque « .enligne ». */
    static Object[] trouver(Reglages r, File f) {
        String chemin = f.getAbsolutePath();
        if (chemin.endsWith(SyncDossier.EXT_EN_LIGNE))
            chemin = chemin.substring(0, chemin.length() - SyncDossier.EXT_EN_LIGNE.length());
        Correspondance meilleure = null;
        for (Correspondance c : r.correspondances()) {
            String racine = c.racine.getAbsolutePath() + "/";
            if (chemin.startsWith(racine) && (meilleure == null
                    || racine.length() > meilleure.racine.getAbsolutePath().length() + 1)) meilleure = c;
        }
        if (meilleure == null) return null;
        String rel = chemin.substring(meilleure.racine.getAbsolutePath().length() + 1);
        if (meilleure.versLocal(meilleure.versServeur(rel)) == null) return null;  // géré par un autre dossier
        return new Object[]{meilleure, rel};
    }

    /** Dossier local pour un fichier du serveur (marque ouverte depuis un gestionnaire de fichiers). */
    static Object[] trouverServeur(Reglages r, String dossier, String cheminServeur) {
        for (Correspondance c : r.correspondances()) {
            if (!c.dossier.equals(dossier)) continue;
            String rel = c.versLocal(cheminServeur);
            if (rel != null && !rel.isEmpty()) return new Object[]{c, rel};
        }
        return null;
    }

    /** SyncDossier prêt à l'emploi pour une action ponctuelle (ouvrir, libérer, lien). */
    static SyncDossier pour(final Context ctx, Correspondance c, Api api, Memoire memoire) throws java.io.IOException {
        Reglages r = new Reglages(ctx);
        Distant d = distant(ctx, r, api, c);
        if (d == null && c.id.startsWith("coffre-"))
            throw new java.io.IOException(T.t("Coffre verrouillé sur ce téléphone."));
        if (Chiffrement.regulier(c) && Chiffrement.actif(ctx)) {  // chiffrement complet
            byte[] k = Chiffrement.cle(ctx);
            if (k == null) throw new java.io.IOException(T.t("Ce téléphone attend d'être approuvé par un de tes appareils."));
            d = Chiffrement.distant(ctx, api, k, c);
            c = Chiffrement.chiffree(c);
        }
        return new SyncDossier(d, memoire, c, r.appareil(), new SyncDossier.Rappels() {
            @Override
            public void journal(String message) {
                Moteur.journal(ctx, message);
            }

            @Override
            public void fichierChange(File f) {
                MediaScannerConnection.scanFile(ctx, new String[]{f.getAbsolutePath()}, null, null);
            }
        }).aLaDemande(r.aLaDemande(c.id));
    }

    /** Api reliée au Pi (meilleure route), pour les actions ponctuelles. */
    static Api api(Context ctx) throws java.io.IOException {
        Reglages r = new Reglages(ctx);
        Api api = new Api(r.serveur(), r.jeton(), r.adresseLocale());
        api.choisir();
        return api;
    }

    /** Tri des photos du DCIM sur le téléphone (le Pi ne les voit plus quand tout est chiffré). */
    static void trierPhotos(final Context ctx, Reglages r, Api api, List<String> changes) {
        if (!r.actif(Reglages.CAMERA)) return;
        String mode = statut(ctx).getString("tri", "pays");
        try {
            mode = api.reglages().optString("tri", mode);
            statut(ctx).edit().putString("tri", mode).apply();
        } catch (Exception e) {
            // hors ligne : dernier réglage connu
        }
        List<File> dcim = new ArrayList<>();
        for (Correspondance c : r.correspondances())
            if (c.id.startsWith("images@") && c.racine.isDirectory()) dcim.add(c.racine);
        File videos = r.actif("videos") ? Reglages.racine(android.os.Environment.DIRECTORY_MOVIES) : null;
        try {
            List<String> l = TriLocal.trier(dcim, videos, mode, new TriLocal.Position() {
                @Override
                public double[] lire(File photo) {
                    try {
                        android.media.ExifInterface x = new android.media.ExifInterface(photo.getAbsolutePath());
                        float[] ll = new float[2];
                        return x.getLatLong(ll) ? new double[]{ll[0], ll[1]} : null;
                    } catch (Exception e) {
                        return null;
                    }
                }
            }, new TriLocal.FournisseurLieux() {
                @Override
                public Lieux lieux() throws Exception {
                    return new Lieux(ctx.getAssets().open("lieux.csv.gz"), lireAsset(ctx, "pays_fr.json"),
                            lireAsset(ctx, "regions_fr.json"));
                }
            }, System.currentTimeMillis());
            if (!l.isEmpty()) {
                journal(ctx, T.t("Tri : ") + l.size() / 2 + T.t(" fichier(s) rangé(s) sur le téléphone."));
                changes.addAll(l);
            }
        } catch (Exception e) {
            journal(ctx, T.t("Tri : ") + e.getMessage());
        }
    }

    static String lireAsset(Context ctx, String nom) throws java.io.IOException {
        java.io.InputStream in = ctx.getAssets().open(nom);
        return Api.lireTout(in);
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
            rafraichirPartages(r, api);
            // Chiffrement complet : clé de ce téléphone (ou demande d'accès), tri des photos fait ici.
            byte[] k = Chiffrement.preparer(ctx, r, api);
            boolean chiffre = Chiffrement.actif(ctx);
            if (chiffre && k != null) trierPhotos(ctx, r, api, changes);
            MemoireSqlite memoire = new MemoireSqlite(ctx);
            try {
                List<Correspondance> toutes = r.correspondances();
                boolean pause = false;
                for (Correspondance c : toutes) {
                    if (SyncDossier.arreter) break;
                    if (c.id.startsWith("images@") && !c.racine.isDirectory()) continue;  // pas d'appareil photo
                    try {
                        Distant d = distant(ctx, r, api, c);
                        if (d == null) continue;  // coffre verrouillé ici
                        if (Chiffrement.regulier(c)) {
                            if (chiffre && k == null) {  // en attente d'approbation : rien n'est envoyé ni supprimé
                                pause = true;
                                continue;
                            }
                            Chiffrement.changerMode(ctx, memoire, c, chiffre);
                            if (chiffre) {
                                d = Chiffrement.distant(ctx, api, k, c);
                                if (d == null) continue;
                                c = Chiffrement.chiffree(c);
                            }
                        }
                        preparer(c, memoire);
                        new SyncDossier(d, memoire, c, r.appareil(), rappels).avec(toutes)
                                .aLaDemande(r.aLaDemande(c.id.startsWith("c:") ? c.id.substring(2) : c.id)).synchroniser();
                    } catch (Exception e) {
                        journal(ctx, T.t("Erreur sur ") + c.dossier + " : " + e.getMessage());
                    }
                }
                if (pause) journal(ctx, T.t("Chiffrement : dossiers en pause, ce téléphone attend d'être approuvé."));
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
