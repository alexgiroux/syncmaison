package io.github.syncmaison.android;

import android.os.Binder;
import android.os.IBinder;
import android.os.Parcel;

import java.lang.reflect.InvocationHandler;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.TimeUnit;

/**
 * Tourne dans un processus lancé par Shizuku avec les droits « shell » (ceux
 * d'adb). C'est la seule façon, sans root, d'allumer le point d'accès Wi-Fi
 * depuis une app : Android réserve cette action aux applis du système.
 *
 * Codes : 1 = allumer, 2 = éteindre, 3 = nom et mot de passe du point d'accès.
 * Réponse : int (0 = correct) puis texte(s).
 */
public class PartageShell extends Binder {
    public static final int ALLUMER = 1, ETEINDRE = 2, CONFIG = 3;
    static final int DETRUIRE = 16777115;  // « destroy » de Shizuku
    static final String SHELL = "com.android.shell";
    static final int WIFI = 0;  // TetheringManager.TETHERING_WIFI

    public PartageShell() {
        exemptions();
    }

    public PartageShell(android.content.Context ctx) {
        this();
    }

    /** Les processus de Shizuku n'ont normalement pas de limite d'API cachée ; au cas où. */
    private static void exemptions() {
        try {
            Method forName = Class.class.getDeclaredMethod("forName", String.class);
            Method getDeclaredMethod = Class.class.getDeclaredMethod("getDeclaredMethod", String.class, Class[].class);
            Class<?> vm = (Class<?>) forName.invoke(null, "dalvik.system.VMRuntime");
            Method getRuntime = (Method) getDeclaredMethod.invoke(vm, "getRuntime", null);
            Method exempt = (Method) getDeclaredMethod.invoke(vm, "setHiddenApiExemptions", new Class[]{String[].class});
            exempt.invoke(getRuntime.invoke(null), new Object[]{new String[]{"L"}});
        } catch (Throwable ignore) {
        }
    }

    @Override
    protected boolean onTransact(int code, Parcel data, Parcel reply, int flags) {
        if (code == DETRUIRE) {
            System.exit(0);
            return true;
        }
        try {
            if (code == ALLUMER) {
                String m = allumer();
                reply.writeInt(m == null ? 0 : 1);
                reply.writeString(m == null ? "" : m);
            } else if (code == ETEINDRE) {
                String m = eteindre();
                reply.writeInt(m == null ? 0 : 1);
                reply.writeString(m == null ? "" : m);
            } else if (code == CONFIG) {
                String[] c = config();
                reply.writeInt(0);
                reply.writeString(c[0]);
                reply.writeString(c[1]);
                reply.writeString(c[2]);
            } else {
                return false;
            }
        } catch (Throwable e) {
            reply.writeInt(2);
            reply.writeString(cause(e));
        }
        return true;
    }

    static String cause(Throwable e) {
        while (e.getCause() != null) e = e.getCause();
        return e.getClass().getSimpleName() + ": " + e.getMessage();
    }

    static IBinder service(String nom) throws Exception {
        Class<?> sm = Class.forName("android.os.ServiceManager");
        return (IBinder) sm.getMethod("getService", String.class).invoke(null, nom);
    }

    static Object interfaceDe(String classe, IBinder b) throws Exception {
        return Class.forName(classe + "$Stub").getMethod("asInterface", IBinder.class).invoke(null, b);
    }

    static Method methode(Object o, String nom) {
        for (Method m : o.getClass().getMethods()) if (m.getName().equals(nom)) return m;
        return null;
    }

    /** Un IIntResultListener fait à la main (la classe d'Android est cachée). */
    static Object ecouteur(final BlockingQueue<Integer> resultat) throws Exception {
        final String desc = "android.net.IIntResultListener";
        final Binder b = new Binder() {
            @Override
            protected boolean onTransact(int code, Parcel data, Parcel reply, int flags) {
                if (code == 1) {
                    try {
                        data.enforceInterface(desc);
                    } catch (Throwable ignore) {
                    }
                    resultat.offer(data.readInt());
                    return true;
                }
                return false;
            }
        };
        b.attachInterface(null, desc);
        Class<?> c = Class.forName(desc);
        return Proxy.newProxyInstance(c.getClassLoader(), new Class[]{c}, new InvocationHandler() {
            @Override
            public Object invoke(Object proxy, Method m, Object[] args) {
                String n = m.getName();
                if (n.equals("asBinder")) return b;
                if (n.equals("onResult")) {
                    resultat.offer((Integer) args[0]);
                    return null;
                }
                if (n.equals("hashCode")) return System.identityHashCode(proxy);
                if (n.equals("equals")) return proxy == args[0];
                if (n.equals("toString")) return "SyncMaisonEcouteur";
                return null;
            }
        });
    }

    static Object requete() throws Exception {
        Class<?> bc;
        try {
            bc = Class.forName("android.net.TetheringManager$TetheringRequest$Builder");
        } catch (ClassNotFoundException e) {
            bc = Class.forName("android.net.TetheringRequest$Builder");
        }
        Object b = bc.getConstructor(int.class).newInstance(WIFI);
        try {
            bc.getMethod("setShouldShowEntitlementUi", boolean.class).invoke(b, false);
        } catch (Throwable ignore) {
        }
        try {
            bc.getMethod("setExemptFromEntitlementCheck", boolean.class).invoke(b, true);
        } catch (Throwable ignore) {
        }
        Object req = bc.getMethod("build").invoke(b);
        Method p = req.getClass().getDeclaredMethod("getParcel");
        p.setAccessible(true);
        return p.invoke(req);
    }

    /** Appelle une méthode de ITetheringConnector en remplissant selon la version d'Android. */
    static String tethering(String nom, Object premier) throws Exception {
        Object con = interfaceDe("android.net.ITetheringConnector", service("tethering"));
        Method m = methode(con, nom);
        if (m == null) throw new IllegalStateException(nom + " absent");
        BlockingQueue<Integer> q = new ArrayBlockingQueue<>(1);
        Object ec = ecouteur(q);
        Object[] args;
        int n = m.getParameterTypes().length;
        if (n == 3) args = new Object[]{premier, SHELL, ec};             // Android 11
        else if (n == 4) args = new Object[]{premier, SHELL, null, ec};  // Android 12 et plus
        else throw new IllegalStateException(nom + " : " + n + T.t(" paramètres"));
        m.invoke(con, args);
        Integer r = q.poll(15, TimeUnit.SECONDS);
        if (r == null) return null;  // pas de réponse : on vérifiera en se connectant
        return r == 0 ? null : T.t("erreur de partage ") + r;
    }

    static String allumer() {
        String erreur;
        try {
            erreur = tethering("startTethering", requete());
            if (erreur == null) return null;
        } catch (Throwable e) {
            erreur = cause(e);
        }
        // Repli : allumer directement le point d'accès (Android prend le relais pour Internet).
        try {
            Object wm = interfaceDe("android.net.wifi.IWifiManager", service("wifi"));
            Method m = methode(wm, "startTetheredHotspot");
            Object ok = m.getParameterTypes().length == 2 ? m.invoke(wm, null, SHELL) : m.invoke(wm, (Object) null);
            if (Boolean.TRUE.equals(ok)) return null;
        } catch (Throwable e) {
            erreur += " / " + cause(e);
        }
        return erreur;
    }

    static String eteindre() {
        try {
            return tethering("stopTethering", WIFI);
        } catch (Throwable e) {
            return cause(e);
        }
    }

    static String[] config() throws Exception {
        Object wm = interfaceDe("android.net.wifi.IWifiManager", service("wifi"));
        Object c = methode(wm, "getSoftApConfiguration").invoke(wm);
        String ssid = null;
        try {
            Object ws = methode(c, "getWifiSsid").invoke(c);
            if (ws != null) ssid = ws.toString();
        } catch (Throwable ignore) {
        }
        if (ssid == null || ssid.isEmpty()) ssid = (String) methode(c, "getSsid").invoke(c);
        if (ssid != null && ssid.length() >= 2 && ssid.startsWith("\"") && ssid.endsWith("\""))
            ssid = ssid.substring(1, ssid.length() - 1);
        String mdp = (String) methode(c, "getPassphrase").invoke(c);
        String securite = "wpa-psk";
        try {
            int t = (Integer) methode(c, "getSecurityType").invoke(c);
            if (t == 0) securite = "";
            else if (t == 3) securite = "sae";  // WPA3 seulement
        } catch (Throwable ignore) {
        }
        return new String[]{ssid == null ? "" : ssid, mdp == null ? "" : mdp, securite};
    }
}
