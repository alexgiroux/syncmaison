package io.github.syncmaison.android;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/**
 * Apps de tes autres appareils (comme sur les PC) : une app installée sur le téléphone est proposée sur
 * la tablette, et une app installée sur un PC est proposée si elle existe sur Android (tableau
 * equivalents-apps.json, le même que celui des PC). Rien n'est installé tout seul : « Installer » ouvre
 * la page de l'app dans le Play Store, et « Non » est retenu pour ne plus la proposer.
 *
 * Pas de dépendance à Android ici (testé sur la JVM) ; la liste des apps installées vient de Principale/Moteur.
 */
public final class Apps {
    private Apps() {
    }

    /** L'app Android qui correspond à « source:nom » (android:…, flatpak:…, snap:…, apt-app:…), ou null. */
    static JSONObject equivalent(JSONArray table, String source, String nom) {
        String cle = source + ":" + nom;
        for (int i = 0; table != null && i < table.length(); i++) {
            JSONObject e = table.optJSONObject(i);
            if (e == null || e.optString("android").isEmpty()) continue;
            if (source.equals("android") && e.optString("android").equals(nom)) return e;
            JSONArray pc = e.optJSONArray("pc");
            for (int j = 0; pc != null && j < pc.length(); j++) if (pc.optString(j).equals(cle)) return e;
            if ((source.equals("winget") || source.equals("brew")) && e.optString(source).equals(nom)) return e;
        }
        return null;
    }

    /**
     * Un tour : annonce les apps installées depuis la dernière fois, puis recueille celles des autres appareils.
     * etat = {"inventaire": [...], "curseur": n, "en_attente": [{"paquet", "nom", "appareil"}], "refusees": [...]}.
     * Rend le nombre de NOUVELLES propositions (pour une notification).
     */
    public static int synchroniser(Api api, String appareil, Set<String> installees, JSONObject etat, JSONArray table)
            throws IOException, JSONException {
        // 1. Annoncer ce qu'on a installé depuis la dernière fois (rien au premier tour : pas d'avalanche).
        JSONArray inv = etat.optJSONArray("inventaire");
        if (inv != null) {
            Set<String> connues = ensemble(inv);
            JSONArray nouvelles = new JSONArray();
            for (String p : trier(installees)) {
                if (!connues.contains(p)) nouvelles.put(new JSONObject().put("source", "android").put("nom", p));
            }
            if (nouvelles.length() > 0) api.annoncerApps(nouvelles);
        }
        etat.put("inventaire", new JSONArray(trier(installees)));

        // 2. Ce que les autres appareils ont installé.
        Set<String> refusees = ensemble(etat.optJSONArray("refusees"));
        JSONArray attente = etat.optJSONArray("en_attente");
        if (attente == null) attente = new JSONArray();
        Set<String> deja = new HashSet<>();
        for (int i = 0; i < attente.length(); i++) deja.add(attente.getJSONObject(i).optString("paquet"));
        int nouvelles = 0;
        JSONArray evs = api.evenementsApps(etat.optLong("curseur", 0));
        for (int i = 0; i < evs.length(); i++) {
            JSONObject ev = evs.getJSONObject(i);
            etat.put("curseur", ev.optLong("id"));
            if (appareil.equals(ev.optString("appareil"))) continue;
            JSONObject e = equivalent(table, ev.optString("source"), ev.optString("nom"));
            String paquet = e != null ? e.optString("android")
                    : ev.optString("source").equals("android") ? ev.optString("nom") : null;
            if (paquet == null || paquet.isEmpty() || !paquet.matches("[A-Za-z0-9_]+(\\.[A-Za-z0-9_]+)+")) continue;
            if (installees.contains(paquet) || refusees.contains(paquet) || deja.contains(paquet)) continue;
            attente.put(new JSONObject().put("paquet", paquet).put("nom", e != null ? e.optString("nom") : paquet)
                    .put("appareil", ev.optString("appareil")));
            deja.add(paquet);
            nouvelles++;
        }
        // 3. Oublier celles qui ont été installées entre-temps.
        JSONArray garder = new JSONArray();
        for (int i = 0; i < attente.length(); i++) {
            JSONObject p = attente.getJSONObject(i);
            if (!installees.contains(p.optString("paquet"))) garder.put(p);
        }
        etat.put("en_attente", garder);
        return nouvelles;
    }

    /** « Non » : ne plus proposer cette app. */
    public static void refuser(JSONObject etat, String paquet) throws JSONException {
        JSONArray r = etat.optJSONArray("refusees");
        if (r == null) r = new JSONArray();
        if (!ensemble(r).contains(paquet)) r.put(paquet);
        etat.put("refusees", r);
        JSONArray attente = etat.optJSONArray("en_attente");
        JSONArray garder = new JSONArray();
        for (int i = 0; attente != null && i < attente.length(); i++) {
            if (!attente.getJSONObject(i).optString("paquet").equals(paquet)) garder.put(attente.get(i));
        }
        etat.put("en_attente", garder);
    }

    private static Set<String> ensemble(JSONArray a) {
        Set<String> s = new HashSet<>();
        for (int i = 0; a != null && i < a.length(); i++) s.add(a.optString(i));
        return s;
    }

    private static List<String> trier(Set<String> s) {
        List<String> l = new ArrayList<>(s);
        java.util.Collections.sort(l);
        return l;
    }
}
