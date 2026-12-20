package io.github.syncmaison.android;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.TreeSet;

/**
 * Liste partagée des appareils Bluetooth jumelés (même format que sur les PC) :
 * on y ajoute ceux de cet appareil et on propose ceux des autres.
 */
public class ListeBluetooth {
    static final String ESPACE = "parametres", CLE = "bluetooth";

    /** Retourne le nouvel état local : {"en_attente": [...], "refuses": [...], "notifies": [...]}. */
    public static JSONObject synchroniser(Api api, Fernet fernet, String moi, Map<String, JSONObject> locauxParMac,
                                          JSONObject etat) throws IOException, JSONException {
        JSONArray refusesJ = etat.optJSONArray("refuses");
        TreeSet<String> refuses = new TreeSet<>();
        for (int i = 0; refusesJ != null && i < refusesJ.length(); i++) refuses.add(refusesJ.getString(i));

        Map<String, JSONObject> locaux = new TreeMap<>();
        for (JSONObject a : locauxParMac.values()) locaux.put(Fernet.sha256Debut(a.getString("mac").toUpperCase(), 24), a);

        Map<String, JSONObject> liste = new TreeMap<>();
        for (int essai = 0; essai < 3; essai++) {
            Api.Objet obj = api.objets(ESPACE).get(CLE);
            JSONObject brut = obj != null ? new JSONObject(new String(obj.contenu, StandardCharsets.UTF_8)) : new JSONObject();
            long version = obj != null ? obj.version : 0;
            liste.clear();
            Iterator<String> it = brut.keys();
            while (it.hasNext()) {
                String ident = it.next();
                try {
                    liste.put(ident, new JSONObject(new String(fernet.dechiffrer(brut.getString(ident)), StandardCharsets.UTF_8)));
                } catch (java.security.GeneralSecurityException e) {
                    // phrase secrète différente : on ignore cet appareil
                }
            }
            boolean change = false;
            try {
                for (Map.Entry<String, JSONObject> e : locaux.entrySet()) {
                    JSONObject app = e.getValue();
                    JSONObject entree = liste.get(e.getKey());
                    if (entree == null) entree = new JSONObject().put("mac", app.getString("mac").toUpperCase()).put("sur", new JSONArray());
                    TreeSet<String> sur = ensemble(entree.optJSONArray("sur"));
                    String icone = app.optString("icone", "");
                    if (!sur.contains(moi) || !app.getString("nom").equals(entree.optString("nom"))
                            || (!icone.isEmpty() && !icone.equals(entree.optString("icone")))) {
                        sur.add(moi);
                        entree.put("nom", app.getString("nom"))
                                .put("icone", icone.isEmpty() ? entree.optString("icone", "") : icone)
                                .put("sur", new JSONArray(sur));
                        brut.put(e.getKey(), fernet.chiffrer(entree.toString().getBytes(StandardCharsets.UTF_8)));
                        liste.put(e.getKey(), entree);
                        change = true;
                    }
                }
                for (Map.Entry<String, JSONObject> e : liste.entrySet()) {
                    TreeSet<String> sur = ensemble(e.getValue().optJSONArray("sur"));
                    if (!locaux.containsKey(e.getKey()) && sur.remove(moi)) {
                        // Oublié sur cet appareil : on ne le propose plus ici.
                        e.getValue().put("sur", new JSONArray(sur));
                        brut.put(e.getKey(), fernet.chiffrer(e.getValue().toString().getBytes(StandardCharsets.UTF_8)));
                        refuses.add(e.getKey());
                        change = true;
                    }
                }
            } catch (java.security.GeneralSecurityException ex) {
                throw new IOException(ex);
            }
            if (!change) break;
            try {
                api.ecrireObjet(ESPACE, CLE, version, cleTriee(brut).toString().getBytes(StandardCharsets.UTF_8));
                break;
            } catch (Api.Conflit c) {
                // un autre appareil a écrit en même temps : on recommence
            }
        }

        List<JSONObject> attente = new ArrayList<>();
        for (Map.Entry<String, JSONObject> e : liste.entrySet()) {
            TreeSet<String> autres = ensemble(e.getValue().optJSONArray("sur"));
            autres.remove(moi);
            if (!locaux.containsKey(e.getKey()) && !refuses.contains(e.getKey()) && !autres.isEmpty()) {
                StringBuilder sur = new StringBuilder();
                for (String a : autres) sur.append(sur.length() > 0 ? ", " : "").append(a);
                attente.add(new JSONObject().put("ident", e.getKey()).put("mac", e.getValue().getString("mac"))
                        .put("nom", e.getValue().optString("nom", e.getValue().getString("mac")))
                        .put("icone", e.getValue().optString("icone", "")).put("appareil", sur.toString()));
            }
        }
        return new JSONObject().put("en_attente", new JSONArray(attente)).put("refuses", new JSONArray(refuses))
                .put("notifies", etat.optJSONArray("notifies") != null ? etat.getJSONArray("notifies") : new JSONArray());
    }

    static TreeSet<String> ensemble(JSONArray a) throws JSONException {
        TreeSet<String> s = new TreeSet<>();
        for (int i = 0; a != null && i < a.length(); i++) s.add(a.getString(i));
        return s;
    }

    /** JSON aux clés triées (comme json.dumps(sort_keys=True) sur les PC), pour éviter des réécritures inutiles. */
    static JSONObject cleTriee(JSONObject o) throws JSONException {
        JSONObject r = new JSONObject();
        TreeSet<String> cles = new TreeSet<>();
        Iterator<String> it = o.keys();
        while (it.hasNext()) cles.add(it.next());
        for (String k : cles) r.put(k, o.get(k));
        return r;
    }
}
