package io.github.syncmaison.android;

import android.content.Context;
import android.content.SharedPreferences;
import android.os.Environment;

import java.io.File;
import java.util.ArrayList;
import java.util.List;

/** Réglages de l'appareil et liste des dossiers synchronisés. */
public class Reglages {
    public static final String SERVEUR_DEFAUT = "";
    public static final String LOCALE_DEFAUT = "";

    /** id serveur, titre, dossier Android */
    public static final String[][] DOSSIERS = {
            {"documents", "Documents", Environment.DIRECTORY_DOCUMENTS},
            {"musique", "Musique", Environment.DIRECTORY_MUSIC},
            {"images", "Images", Environment.DIRECTORY_PICTURES},
            {"videos", "Vidéos", Environment.DIRECTORY_MOVIES},
            {"telechargements", "Téléchargements", Environment.DIRECTORY_DOWNLOADS},
    };
    public static final String CAMERA = "camera";

    public final SharedPreferences p;

    public Reglages(Context ctx) {
        p = ctx.getSharedPreferences("reglages", Context.MODE_PRIVATE);
    }

    public String serveur() { return p.getString("serveur", SERVEUR_DEFAUT); }

    public String adresseLocale() { return p.getString("adresse_locale", LOCALE_DEFAUT); }

    public String jeton() { return p.getString("jeton", ""); }

    public String appareil() { return p.getString("appareil", ""); }

    public boolean relie() { return !jeton().isEmpty(); }

    public boolean actif(String id) { return p.getBoolean("dossier_" + id, true); }

    /** Clé tirée de la phrase secrète (la même que sur les PC), ou null. */
    public Fernet fernet() {
        String k = p.getString("cle_secrete", "");
        return k.isEmpty() ? null : new Fernet(java.util.Base64.getDecoder().decode(k));
    }

    public boolean wifiSeulement() { return p.getBoolean("wifi_seulement", true); }

    public static File racine(String nomAndroid) {
        return Environment.getExternalStoragePublicDirectory(nomAndroid);
    }

    public static File dossierCamera() {
        return new File(racine(Environment.DIRECTORY_DCIM), "Camera");
    }

    /** Sous-dossier du serveur (dans Images) pour les photos de cet appareil. */
    public String prefixeCamera() {
        return "Appareil photo " + appareil() + "/";
    }

    // -- dossiers partagés, coffres, fichiers à la demande (1.20) -------------------------
    public boolean syncPartages() { return p.getBoolean("sync_partages", true); }

    /** Les nouveaux fichiers de ce dossier restent sur le serveur (petite marque « .enligne » ici). */
    public boolean aLaDemande(String id) { return p.getBoolean("demande_" + id, false); }

    public static File dossierPartages() {
        return new File(Environment.getExternalStorageDirectory(), "Dossiers partagés");
    }

    public static File dossierCoffres() {
        return new File(Environment.getExternalStorageDirectory(), "Coffres");
    }

    /** Nom sans caractère interdit (comme espaces.nom_sur du PC). */
    public static String nomSur(String nom) {
        String s = nom.replaceAll("[\\\\/:*?\"<>|\\x00]", "-").trim();
        while (s.endsWith(".")) s = s.substring(0, s.length() - 1).trim();
        return s.isEmpty() ? "Dossier" : s;
    }

    /** Dernière liste des dossiers partagés reçue du Pi : [{id, nom, membres}]. */
    public org.json.JSONArray partages() {
        try {
            return new org.json.JSONArray(p.getString("partages", "[]"));
        } catch (org.json.JSONException e) {
            return new org.json.JSONArray();
        }
    }

    /** Coffres ouverts sur ce téléphone : {id: {nom, cle (chiffrée par le Keystore)}}. */
    public org.json.JSONObject coffres() {
        try {
            return new org.json.JSONObject(p.getString("coffres", "{}"));
        } catch (org.json.JSONException e) {
            return new org.json.JSONObject();
        }
    }

    public List<Correspondance> correspondances() {
        List<Correspondance> l = new ArrayList<>();
        if (syncPartages()) {
            org.json.JSONArray ps = partages();
            for (int i = 0; i < ps.length(); i++) {
                org.json.JSONObject o = ps.optJSONObject(i);
                if (o == null || !o.optString("id").startsWith("partage-")) continue;
                l.add(new Correspondance(o.optString("id"), o.optString("id"), "",
                        new File(dossierPartages(), nomSur(o.optString("nom", o.optString("id"))))));
            }
        }
        org.json.JSONObject cs = coffres();
        java.util.Iterator<String> it = cs.keys();
        while (it.hasNext()) {
            String id = it.next();
            org.json.JSONObject o = cs.optJSONObject(id);
            if (o != null) l.add(new Correspondance(id, id, "", new File(dossierCoffres(), nomSur(o.optString("nom", id)))));
        }
        boolean camera = actif(CAMERA);
        for (String[] d : DOSSIERS) {
            if (!actif(d[0])) continue;
            Correspondance c = new Correspondance(d[0], d[0], "", racine(d[2]));
            // « Appareil photo X/ » et « Appareil photo X - Screenshots/ »... sont gérés par DCIM.
            if (d[0].equals("images") && camera) c.exclus.add("Appareil photo " + appareil());
            l.add(c);
        }
        if (camera) {
            // DCIM/Camera -> Images/« Appareil photo X » ; DCIM/Autre -> Images/« Appareil photo X - Autre ».
            l.add(new Correspondance("images@camera", "images", prefixeCamera(), dossierCamera()));
            File[] sous = racine(Environment.DIRECTORY_DCIM).listFiles();
            if (sous != null) {
                java.util.Arrays.sort(sous);
                for (File f : sous) {
                    String nom = f.getName();
                    if (!f.isDirectory() || nom.equals("Camera") || nom.startsWith(".") || SyncDossier.ignore(nom)) continue;
                    l.add(new Correspondance("images@dcim:" + nom, "images",
                            "Appareil photo " + appareil() + " - " + nom + "/", f));
                }
            }
        }
        return l;
    }
}
