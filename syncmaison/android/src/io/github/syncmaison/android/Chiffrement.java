package io.github.syncmaison.android;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Build;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.IOException;
import java.util.List;

/** Chiffrement complet sur le téléphone : état, clé, demandes d'accès, notifications, dossiers chiffrés. */
final class Chiffrement {
    static final String CANAL = "chiffrement";

    private Chiffrement() {
    }

    /** Trousseau du téléphone : valeurs chiffrées par une clé du Keystore d'Android (puce sécurisée). */
    static Profil.Trousseau trousseau(Context ctx) {
        final SharedPreferences p = ctx.getSharedPreferences("trousseau", Context.MODE_PRIVATE);
        return new Profil.Trousseau() {
            @Override
            public byte[] lire(String nom) {
                String s = p.getString(nom, null);
                if (s == null) return null;
                try {
                    return CleLocale.lire(s, "trousseau:" + nom);
                } catch (Exception e) {
                    return null;
                }
            }

            @Override
            public void garder(String nom, byte[] valeur) throws IOException {
                try {
                    p.edit().putString(nom, CleLocale.garder(valeur, "trousseau:" + nom)).commit();
                } catch (Exception e) {
                    throw new IOException(e);
                }
            }
        };
    }

    static SharedPreferences etat(Context ctx) {
        return ctx.getSharedPreferences("chiffrement", Context.MODE_PRIVATE);
    }

    static boolean actif(Context ctx) {
        return etat(ctx).getBoolean("actif", false);
    }

    static byte[] cle(Context ctx) {
        return trousseau(ctx).lire(Profil.NOM_CLE);
    }

    static void notifier(Context ctx, int id, String titre, String texte) {
        try {
            NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
            if (Build.VERSION.SDK_INT >= 26)
                nm.createNotificationChannel(new NotificationChannel(CANAL, T.t("Chiffrement : appareils"),
                        NotificationManager.IMPORTANCE_HIGH));
            Notification n = new Notification.Builder(ctx, CANAL)
                    .setSmallIcon(R.drawable.icone_avant)
                    .setContentTitle(titre)
                    .setContentText(texte)
                    .setStyle(new Notification.BigTextStyle().bigText(texte))
                    .setContentIntent(PendingIntent.getActivity(ctx, 40 + id,
                            new Intent(ctx, Principale.class).putExtra("chiffrement", true), PendingIntent.FLAG_IMMUTABLE))
                    .setAutoCancel(true).build();
            nm.notify(4000 + id, n);
        } catch (Exception e) {
            // pas de permission de notification : l'écran de l'app montre quand même la demande
        }
    }

    /** Nom de ce téléphone tel que le serveur le connaît (renommé dans la Console ?) : sert aux demandes d'accès. */
    static String nom(Context ctx, Reglages r, Api api) {
        SharedPreferences s = etat(ctx);
        try {
            String n = api.moi(15000).optString("appareil");
            if (!n.isEmpty()) {
                s.edit().putString("nom_serveur", n).apply();
                return n;
            }
        } catch (Exception e) {
            // hors ligne : dernier nom connu
        }
        return s.getString("nom_serveur", r.appareil());
    }

    /**
     * Avant une synchro : met l'état à jour, récupère la clé si un autre appareil l'a donnée, sinon demande
     * l'accès (notification avec le code). Avertit aussi des demandes d'autres appareils. Rend la clé ou null.
     */
    static byte[] preparer(Context ctx, Reglages r, Api api) {
        SharedPreferences s = etat(ctx);
        try {
            JSONObject e = api.chiffrement();
            s.edit().putBoolean("actif", e.optBoolean("actif")).putBoolean("cle_serveur", e.optBoolean("cle"))
                    .putBoolean("ancien", e.optBoolean("ancien")).apply();
        } catch (Exception x) {
            // hors ligne : on garde le dernier état connu
        }
        if (!s.getBoolean("actif", false)) return null;
        Profil.Trousseau t = trousseau(ctx);
        byte[] k = t.lire(Profil.NOM_CLE);
        String nom = nom(ctx, r, api);
        try {
            if (k == null) {
                k = Profil.recupererAcces(api, t, nom);
                if (k == null) {
                    String code = Profil.demanderAcces(api, t, nom);
                    if (!code.equals(s.getString("code", ""))) {
                        s.edit().putString("code", code).apply();
                        notifier(ctx, 0, T.t("SyncMaison : approbation nécessaire"),
                                T.t("Confirme ce téléphone sur un de tes appareils déjà approuvés. Code : ") + code);
                    }
                } else {
                    s.edit().remove("code").remove("refuse").apply();
                }
            }
        } catch (Profil.Erreur x) {
            s.edit().putBoolean("refuse", true).apply();
        } catch (Exception x) {
            Moteur.journal(ctx, T.t("Chiffrement : ") + x.getMessage());
        }
        if (k != null) {
            try {
                JSONArray vues = new JSONArray(s.getString("notifies", "[]"));
                String deja = vues.toString();
                List<Profil.Demande> l = Profil.demandes(api, nom);
                for (Profil.Demande d : l) {
                    String cle = d.cle + d.code;
                    if (deja.contains("\"" + cle + "\"")) continue;
                    notifier(ctx, 1, T.t("SyncMaison : nouvel appareil"),
                            T.t("« ") + d.appareil + T.t(" » demande l'accès à tes fichiers (code ") + d.code
                                    + T.t("). Touche ici pour approuver ou refuser."));
                    vues.put(cle);
                }
                JSONArray garde = new JSONArray();
                for (int i = Math.max(0, vues.length() - 50); i < vues.length(); i++) garde.put(vues.optString(i));
                s.edit().putString("notifies", garde.toString()).apply();
            } catch (Exception x) {
                // on réessaiera à la prochaine synchro
            }
        }
        return k;
    }

    /** Dossier normal (pas un partage ni un coffre) : concerné par le chiffrement complet. */
    static boolean regulier(Correspondance c) {
        return !c.id.startsWith("partage-") && !c.id.startsWith("coffre-");
    }

    /** La même correspondance, version chiffrée (« c:<id> » dans la mémoire locale). */
    static Correspondance chiffree(Correspondance c) {
        Correspondance n = new Correspondance("c:" + c.id, c.dossier, c.prefixe, c.racine);
        n.exclus.addAll(c.exclus);
        return n;
    }

    static ApiCoffre distant(Context ctx, Api api, byte[] k, Correspondance c) {
        try {
            return new ApiCoffre(api, new Coffre.Cle(Profil.cleDossier(k, c.dossier)), new File(ctx.getCacheDir(), "coffres"));
        } catch (Coffre.Erreur e) {
            return null;
        }
    }

    /** Au changement de mode d'un dossier : sa mémoire repart à neuf (rapprochement par empreintes, rien supprimé). */
    static void changerMode(Context ctx, Memoire memoire, Correspondance c, boolean chiffre) {
        SharedPreferences s = etat(ctx);
        String mode = chiffre ? "c" : "p";
        if (mode.equals(s.getString("mode_" + c.id, "p"))) return;
        String id = chiffre ? "c:" + c.id : c.id;
        for (String chemin : new java.util.ArrayList<>(memoire.fichiers(id).keySet())) memoire.oublier(id, chemin);
        memoire.avancer(id, 0);
        s.edit().putString("mode_" + c.id, mode).apply();
    }
}
