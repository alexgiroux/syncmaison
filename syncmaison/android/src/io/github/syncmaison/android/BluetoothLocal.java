package io.github.syncmaison.android;

import android.Manifest;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothClass;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;

import org.json.JSONObject;

import java.util.Map;
import java.util.TreeMap;

/** Bluetooth de ce téléphone : lire les appareils jumelés, en jumeler un nouveau. */
public class BluetoothLocal {

    public interface Resultat {
        void fini(boolean ok, String message);
    }

    public static String[] permissions() {
        if (Build.VERSION.SDK_INT >= 31)
            return new String[]{Manifest.permission.BLUETOOTH_CONNECT, Manifest.permission.BLUETOOTH_SCAN};
        return new String[0];
    }

    public static boolean permis(Context ctx) {
        for (String p : permissions())
            if (ctx.checkSelfPermission(p) != PackageManager.PERMISSION_GRANTED) return false;
        return true;
    }

    static BluetoothAdapter adaptateur(Context ctx) {
        BluetoothManager m = (BluetoothManager) ctx.getSystemService(Context.BLUETOOTH_SERVICE);
        return m != null ? m.getAdapter() : null;
    }

    /** Même noms d'icônes que BlueZ sur les PC. */
    static String icone(BluetoothDevice d) {
        BluetoothClass c = d.getBluetoothClass();
        if (c == null) return "";
        int dev = c.getDeviceClass();
        switch (c.getMajorDeviceClass()) {
            case BluetoothClass.Device.Major.AUDIO_VIDEO:
                return dev == BluetoothClass.Device.AUDIO_VIDEO_LOUDSPEAKER ? "audio-speakers" : "audio-headset";
            case BluetoothClass.Device.Major.PERIPHERAL:
                if ((dev & 0x40) != 0) return "input-keyboard";
                if ((dev & 0x80) != 0) return "input-mouse";
                return "input-gaming";
            case BluetoothClass.Device.Major.PHONE:
                return "phone";
            case BluetoothClass.Device.Major.COMPUTER:
                return "computer";
            default:
                return "";
        }
    }

    /** Bluetooth présent, allumé et permis (sinon la liste des jumelés serait vide à tort). */
    public static boolean disponible(Context ctx) {
        BluetoothAdapter a = adaptateur(ctx);
        try {
            return a != null && permis(ctx) && a.isEnabled();
        } catch (SecurityException e) {
            return false;
        }
    }

    /** {mac: {"mac", "nom", "icone"}} ; vide si pas de Bluetooth ou pas la permission. */
    public static Map<String, JSONObject> jumeles(Context ctx) {
        Map<String, JSONObject> r = new TreeMap<>();
        BluetoothAdapter a = adaptateur(ctx);
        if (a == null || !permis(ctx)) return r;
        try {
            for (BluetoothDevice d : a.getBondedDevices()) {
                String nom = d.getName() != null ? d.getName() : d.getAddress();
                r.put(d.getAddress().toUpperCase(), new JSONObject().put("mac", d.getAddress().toUpperCase())
                        .put("nom", nom).put("icone", icone(d)));
            }
        } catch (Exception e) {
            // Bluetooth éteint ou permission retirée : rien à partager pour l'instant
        }
        return r;
    }

    /** Cherche l'appareil (en mode jumelage) puis le jumelle. Android demande une confirmation. */
    public static void jumeler(final Context ctx, final String mac, final Resultat resultat) {
        final BluetoothAdapter a = adaptateur(ctx);
        if (a == null) {
            resultat.fini(false, T.t("Cet appareil n'a pas de Bluetooth."));
            return;
        }
        if (!a.isEnabled()) {
            resultat.fini(false, T.t("Active d'abord le Bluetooth."));
            return;
        }
        final Handler h = new Handler(Looper.getMainLooper());
        final boolean[] termine = {false};
        final boolean[] demande = {false};
        final BroadcastReceiver recepteur = new BroadcastReceiver() {
            @Override
            public void onReceive(Context c, Intent i) {
                BluetoothDevice d = i.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE);
                if (d == null || !mac.equalsIgnoreCase(d.getAddress())) return;
                if (BluetoothDevice.ACTION_FOUND.equals(i.getAction())) {
                    lancerJumelage(a, d, demande);
                } else if (BluetoothDevice.ACTION_BOND_STATE_CHANGED.equals(i.getAction())) {
                    int etat = i.getIntExtra(BluetoothDevice.EXTRA_BOND_STATE, BluetoothDevice.BOND_NONE);
                    int avant = i.getIntExtra(BluetoothDevice.EXTRA_PREVIOUS_BOND_STATE, BluetoothDevice.BOND_NONE);
                    if (etat == BluetoothDevice.BOND_BONDED) terminer(true, T.t("Jumelé"));
                    else if (etat == BluetoothDevice.BOND_NONE && avant == BluetoothDevice.BOND_BONDING)
                        terminer(false, T.t("Le jumelage a été refusé ou a échoué. Réessaie avec l'appareil en mode jumelage."));
                }
            }

            void terminer(boolean ok, String message) {
                if (termine[0]) return;
                termine[0] = true;
                try {
                    ctx.unregisterReceiver(this);
                    a.cancelDiscovery();
                } catch (Exception ignore) {
                    // déjà arrêté
                }
                resultat.fini(ok, message);
            }
        };
        IntentFilter f = new IntentFilter(BluetoothDevice.ACTION_FOUND);
        f.addAction(BluetoothDevice.ACTION_BOND_STATE_CHANGED);
        ctx.registerReceiver(recepteur, f);
        try {
            if (!a.startDiscovery()) lancerJumelage(a, a.getRemoteDevice(mac), demande);
        } catch (SecurityException e) {
            lancerJumelage(a, a.getRemoteDevice(mac), demande);
        }
        // Pas trouvé en 25 s : on tente quand même directement.
        h.postDelayed(new Runnable() {
            @Override
            public void run() {
                if (!termine[0] && !demande[0]) lancerJumelage(a, a.getRemoteDevice(mac), demande);
            }
        }, 25000);
        h.postDelayed(new Runnable() {
            @Override
            public void run() {
                if (termine[0]) return;
                termine[0] = true;
                try {
                    ctx.unregisterReceiver(recepteur);
                    a.cancelDiscovery();
                } catch (Exception ignore) {
                    // déjà arrêté
                }
                resultat.fini(false, T.t("Appareil introuvable. Est-il allumé et en mode jumelage ?"));
            }
        }, 90000);
    }

    static void lancerJumelage(BluetoothAdapter a, BluetoothDevice d, boolean[] demande) {
        if (demande[0]) return;
        demande[0] = true;
        try {
            a.cancelDiscovery();
            d.createBond();
        } catch (SecurityException e) {
            demande[0] = false;
        }
    }
}
