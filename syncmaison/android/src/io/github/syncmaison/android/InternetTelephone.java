package io.github.syncmaison.android;

import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothSocket;
import android.content.Context;
import android.net.wifi.WifiManager;
import android.net.wifi.WifiNetworkSuggestion;
import android.os.Build;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;
import java.util.Set;

/**
 * Sur la tablette : demande au téléphone, par Bluetooth, d'allumer son partage
 * de connexion, puis fait connaître son point d'accès à Android, qui s'y
 * connecte tout seul.
 */
public class InternetTelephone {

    public interface Suivi {
        void etape(String texte);
    }

    /** Appareils jumelés (mac -> nom), pour choisir le téléphone. */
    @SuppressWarnings("MissingPermission")
    public static List<String[]> jumeles(Context ctx) {
        List<String[]> l = new ArrayList<>();
        try {
            BluetoothAdapter a = ((BluetoothManager) ctx.getSystemService(Context.BLUETOOTH_SERVICE)).getAdapter();
            Set<BluetoothDevice> s = a.getBondedDevices();
            for (BluetoothDevice d : s) l.add(new String[]{d.getAddress(), d.getName() == null ? d.getAddress() : d.getName()});
        } catch (Exception ignore) {
        }
        return l;
    }

    @SuppressWarnings("MissingPermission")
    static JSONObject commande(Context ctx, String mac, String commande) throws Exception {
        byte[] cle = ServicePartage.cle(ctx);
        if (cle == null) throw new IllegalStateException(T.t("Entre d'abord ta phrase secrète dans SyncMaison."));
        BluetoothAdapter a = ((BluetoothManager) ctx.getSystemService(Context.BLUETOOTH_SERVICE)).getAdapter();
        if (a == null || !a.isEnabled()) throw new IllegalStateException(T.t("Le Bluetooth de cet appareil est éteint."));
        a.cancelDiscovery();
        BluetoothDevice d = a.getRemoteDevice(mac);
        Exception derniere = null;
        for (int essai = 0; essai < 3; essai++) {
            BluetoothSocket s = d.createRfcommSocketToServiceRecord(Partage.SERVICE);
            boolean[] envoye = new boolean[1];
            try {
                s.connect();
                return Partage.demander(s.getInputStream(), s.getOutputStream(), cle, commande, envoye);
            } catch (java.io.IOException e) {
                derniere = e;
                if (envoye[0] && signalSeul(ctx)) return new JSONObject().put("message", T.t("Signal envoyé au téléphone."));
                if (envoye[0]) {
                    // Le téléphone a reçu la demande : on ne la renvoie pas (sinon 2 notifications).
                    JSONObject connu = new JSONObject(new Reglages(ctx).p.getString("partage_reseau", "{}"));
                    if (commande.equals("ALLUMER") && !connu.optString("ssid").isEmpty())
                        return connu.put("actif", false).put("message", T.t("Demande envoyée au téléphone."));
                    if (commande.equals("ETEINDRE"))
                        return new JSONObject().put("actif", false).put("message", T.t("Demande envoyée au téléphone."));
                    break;
                }
                Thread.sleep(1500);
            } finally {
                try {
                    s.close();
                } catch (Exception ignore) {
                }
            }
        }
        throw new IllegalStateException(T.t("Le téléphone ne répond pas par Bluetooth. Est-il proche, avec le ")
                + T.t("partage activé dans SyncMaison ? (") + (derniere == null ? "" : derniere.getMessage()) + ")");
    }

    /** Tout le parcours ; rend le message à afficher. */
    public static String connecter(Context ctx, Suivi suivi) throws Exception {
        String mac = new Reglages(ctx).p.getString("partage_mac", "");
        if (mac.isEmpty()) throw new IllegalStateException(T.t("Choisis ton téléphone dans SyncMaison (carte « Internet mobile »)."));
        suivi.etape(T.t("Demande au téléphone…"));
        JSONObject r = commande(ctx, mac, "ALLUMER");
        if (signalSeul(ctx)) {
            new Reglages(ctx).p.edit().putBoolean("partage_actif", true).apply();
            return T.t("Signal envoyé : le téléphone allume son point d'accès.");
        }
        String ssid = r.optString("ssid");
        suivi.etape(r.optBoolean("actif") ? T.t("Partage allumé, connexion à « ") + ssid + " »…"
                : r.optString("message", T.t("En attente du téléphone…")));
        WifiManager wm = (WifiManager) ctx.getApplicationContext().getSystemService(Context.WIFI_SERVICE);
        if (!wm.isWifiEnabled() && Build.VERSION.SDK_INT < 29) wm.setWifiEnabled(true);
        JSONObject reseau = new JSONObject().put("ssid", ssid).put("mdp", r.optString("mdp"))
                .put("securite", r.optString("securite", "wpa-psk"));
        if (Build.VERSION.SDK_INT >= 29) {
            List<WifiNetworkSuggestion> l = new ArrayList<>();
            l.add(WifiLocal.suggestion(reseau));
            // Une suggestion qui existe déjà est simplement remplacée.
            wm.removeNetworkSuggestions(l);
            int s = wm.addNetworkSuggestions(l);
            if (s != WifiManager.STATUS_NETWORK_SUGGESTIONS_SUCCESS)
                throw new IllegalStateException(T.t("Android a refusé le réseau du téléphone (code ") + s + ").");
            if (!wm.isWifiEnabled()) return T.t("Allume le Wi-Fi de la tablette : elle se connectera au téléphone.");
        } else {
            WifiLocal.ajouterAncien(ctx, reseau);
        }
        new Reglages(ctx).p.edit().putBoolean("partage_actif", true).putString("partage_ssid_distant", ssid)
                .putString("partage_reseau", reseau.toString()).apply();
        return r.optBoolean("actif") ? T.t("Le téléphone partage sa connexion. La tablette se connecte à « ") + ssid + " »."
                : r.optString("message");
    }

    /** Seulement envoyer le signal au téléphone, sans connecter cet appareil à son point d'accès. */
    public static boolean signalSeul(Context ctx) {
        return new Reglages(ctx).p.getBoolean("partage_signal_seul", true);
    }

    public static boolean actif(Context ctx) {
        return new Reglages(ctx).p.getBoolean("partage_actif", false);
    }

    /** Coupe : demande au téléphone d'éteindre son point d'accès et oublie le réseau. */
    public static String couper(Context ctx) throws Exception {
        Reglages reg = new Reglages(ctx);
        String mac = reg.p.getString("partage_mac", "");
        JSONObject r = commande(ctx, mac, "ETEINDRE");
        reg.p.edit().putBoolean("partage_actif", false).apply();
        String reseau = reg.p.getString("partage_reseau", "");
        if (Build.VERSION.SDK_INT >= 29 && !reseau.isEmpty()) {
            try {
                WifiManager wm = (WifiManager) ctx.getApplicationContext().getSystemService(Context.WIFI_SERVICE);
                List<WifiNetworkSuggestion> l = new ArrayList<>();
                l.add(WifiLocal.suggestion(new JSONObject(reseau)));
                wm.removeNetworkSuggestions(l);
            } catch (Exception ignore) {
            }
        }
        return signalSeul(ctx) ? T.t("Signal envoyé : le téléphone éteint son point d'accès.")
                : r.optString("message", T.t("Partage de connexion arrêté."));
    }
}
