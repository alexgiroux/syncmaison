package io.github.syncmaison.android;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.IOException;

/**
 * Pour la synchro d'un coffre : chiffre avant l'envoi, déchiffre à la réception (même logique que
 * coffre.ApiCoffre du PC). La synchro voit les vrais noms ; le serveur ne voit que du chiffré.
 */
public class ApiCoffre implements Distant {
    private final Api api;
    final Coffre.Cle cle;
    private final File tmp;

    public ApiCoffre(Api api, Coffre.Cle cle, File tmp) {
        this.api = api;
        this.cle = cle;
        this.tmp = tmp;
        if (!tmp.isDirectory()) tmp.mkdirs();
    }

    private File temporaire(String prefixe) {
        return new File(tmp, prefixe + Coffre.hex(Coffre.hasard(6)));
    }

    /** Entrée du serveur -> entrée claire (null si illisible ou sans méta). */
    JSONObject clair(JSONObject e) throws Coffre.Erreur {
        if (e == null || e.optString("meta", "").isEmpty()) return null;
        String ident = e.optString("chemin");
        JSONObject m = cle.dechiffrerMeta(ident, e.optString("meta"));
        try {
            JSONObject r = new JSONObject(e.toString());
            r.remove("meta");
            r.put("chemin", m.optString("c"));
            r.put("hash", e.optBoolean("supprime") ? JSONObject.NULL : m.opt("h"));
            r.put("mtime", m.has("m") ? m.opt("m") : JSONObject.NULL);
            r.put("taille", m.optLong("t", 0));
            r.put("ident", ident);
            r.remove("vers");  // le tri du Pi ne touche jamais aux coffres
            r.remove("de");
            return r;
        } catch (org.json.JSONException x) {
            throw new Coffre.Erreur(x.getMessage());
        }
    }

    @Override
    public JSONObject changements(String dossier, long depuis) throws IOException {
        JSONObject r = api.changements(dossier, depuis);
        JSONArray entrees = new JSONArray();
        JSONArray l = r.optJSONArray("entrees");
        for (int i = 0; l != null && i < l.length(); i++) {
            try {
                JSONObject c = clair(l.optJSONObject(i));
                if (c != null) entrees.put(c);
            } catch (Coffre.Erreur e) {
                // entrée illisible (modifiée sur le serveur ?) : ignorée, jamais appliquée
            }
        }
        try {
            return new JSONObject().put("seq", r.optLong("seq")).put("entrees", entrees);
        } catch (org.json.JSONException e) {
            throw new IOException(e);
        }
    }

    @Override
    public JSONObject entree(String dossier, String chemin) throws IOException {
        return clair(api.entree(dossier, cle.ident(chemin)));
    }

    private Api.Conflit conflit(Api.Conflit c) throws IOException {
        JSONObject actuel;
        try {
            actuel = clair(c.donnees.optJSONObject("actuel"));
        } catch (Coffre.Erreur e) {
            actuel = null;
        }
        if (actuel == null) throw new IOException("conflit sur une entrée de coffre illisible");
        try {
            return new Api.Conflit(new JSONObject().put("erreur", "conflit").put("actuel", actuel));
        } catch (org.json.JSONException e) {
            throw new IOException(e);
        }
    }

    @Override
    public JSONObject envoyer(String dossier, String chemin, File fichier, long base, String hash, double mtime)
            throws IOException, Api.Conflit {
        String ident = cle.ident(chemin);
        File t = temporaire("envoi-");
        try {
            cle.chiffrer(fichier, t, ident);
            JSONObject m = new JSONObject();
            try {
                m.put("c", Coffre.normaliser(chemin)).put("h", hash)
                        .put("m", Double.isNaN(mtime) ? JSONObject.NULL : (Object) mtime).put("t", fichier.length());
            } catch (org.json.JSONException e) {
                throw new IOException(e);
            }
            String meta = cle.chiffrerMeta(ident, m);
            JSONObject r;
            try {
                r = api.envoyer(dossier, ident, t, base, Coffre.sha256(t), Double.NaN, meta, false);
            } catch (Api.Conflit c) {
                throw conflit(c);
            }
            JSONObject c = clair(r);
            return c != null ? c : r;
        } finally {
            t.delete();
        }
    }

    @Override
    public void telecharger(String dossier, String chemin, File destination, File ancien) throws IOException {
        String ident = cle.ident(chemin);
        File t = temporaire("recu-");
        try {
            api.telecharger(dossier, ident, t, null);
            cle.dechiffrer(t, destination, ident);
        } finally {
            t.delete();
        }
    }

    @Override
    public JSONObject supprimer(String dossier, String chemin, long base) throws IOException, Api.Conflit {
        try {
            JSONObject r = clair(api.supprimer(dossier, cle.ident(chemin), base));
            return r != null ? r : new JSONObject();
        } catch (Api.Conflit c) {
            throw conflit(c);
        }
    }

    /** Lien vers UN fichier du coffre : sa clé va après « # » (le navigateur ne l'envoie jamais au serveur). */
    public JSONObject creerLien(String dossier, String chemin, int jours, String motDePasse, int maximum)
            throws IOException {
        String ident = cle.ident(chemin);
        File t = temporaire("lien-");
        byte[] fk;
        try {
            api.telecharger(dossier, ident, t, null);
            fk = cle.cleFichier(t, ident);
        } finally {
            t.delete();
        }
        JSONObject d = api.creerLien(dossier, ident, false, jours, motDePasse, maximum);
        String nom = Coffre.normaliser(chemin);
        nom = nom.substring(nom.lastIndexOf('/') + 1);
        try {
            d.put("url", d.optString("url") + "#k=" + Coffre.b64(fk) + "&n=" + Coffre.b64(Coffre.utf8(nom)));
        } catch (org.json.JSONException e) {
            throw new IOException(e);
        }
        return d;
    }
}
