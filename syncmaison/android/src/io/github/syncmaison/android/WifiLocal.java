package io.github.syncmaison.android;

import android.content.Context;
import android.net.wifi.WifiConfiguration;
import android.net.wifi.WifiManager;
import android.net.wifi.WifiNetworkSuggestion;
import android.os.Build;

import org.json.JSONArray;
import org.json.JSONObject;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/** Réseaux Wi-Fi enregistrés sur les PC (chiffrés avec la phrase secrète). */
public class WifiLocal {

    /** Liste déchiffrée : [{"ident", "ssid", "securite", "mdp"}]. */
    public static List<JSONObject> reseaux(Api api, Fernet fernet) throws Exception {
        List<JSONObject> l = new ArrayList<>();
        for (Map.Entry<String, Api.Objet> e : api.objets("wifi").entrySet()) {
            try {
                JSONObject r = new JSONObject(new String(fernet.dechiffrer(
                        new String(e.getValue().contenu, StandardCharsets.US_ASCII)), StandardCharsets.UTF_8));
                l.add(r.put("ident", e.getKey()));
            } catch (java.security.GeneralSecurityException ex) {
                // phrase secrète différente
            }
        }
        return l;
    }

    /** Même liste, sans les mots de passe (gardée pour l'affichage). */
    public static JSONArray sansMotsDePasse(List<JSONObject> l) throws Exception {
        JSONArray a = new JSONArray();
        for (JSONObject r : l)
            a.put(new JSONObject().put("ident", r.getString("ident")).put("ssid", r.getString("ssid"))
                    .put("securite", r.optString("securite")));
        return a;
    }

    /** Pour Android 10 et plus. */
    public static WifiNetworkSuggestion suggestion(JSONObject r) {
        WifiNetworkSuggestion.Builder b = new WifiNetworkSuggestion.Builder().setSsid(r.optString("ssid"));
        String mdp = r.optString("mdp");
        if ("sae".equals(r.optString("securite"))) b.setWpa3Passphrase(mdp);
        else if (!mdp.isEmpty()) b.setWpa2Passphrase(mdp);
        return b.build();
    }

    /** Android 8 et 9 : on peut encore ajouter un réseau directement. */
    @SuppressWarnings("deprecation")
    public static boolean ajouterAncien(Context ctx, JSONObject r) {
        WifiManager wm = (WifiManager) ctx.getApplicationContext().getSystemService(Context.WIFI_SERVICE);
        WifiConfiguration c = new WifiConfiguration();
        c.SSID = "\"" + r.optString("ssid") + "\"";
        String mdp = r.optString("mdp");
        if (mdp.isEmpty()) c.allowedKeyManagement.set(WifiConfiguration.KeyMgmt.NONE);
        else c.preSharedKey = "\"" + mdp + "\"";
        int id = wm.addNetwork(c);
        if (id < 0) return false;
        wm.saveConfiguration();
        return true;
    }

    /** Android 10 : propositions (une notification demande ton accord). */
    public static boolean proposerAndroid10(Context ctx, List<JSONObject> l) {
        if (Build.VERSION.SDK_INT < 29) return false;
        WifiManager wm = (WifiManager) ctx.getApplicationContext().getSystemService(Context.WIFI_SERVICE);
        List<WifiNetworkSuggestion> s = new ArrayList<>();
        for (JSONObject r : l) s.add(suggestion(r));
        return wm.addNetworkSuggestions(s) == WifiManager.STATUS_NETWORK_SUGGESTIONS_SUCCESS;
    }
}
