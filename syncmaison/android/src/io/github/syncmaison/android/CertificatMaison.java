package io.github.syncmaison.android;

import android.content.Context;

import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;

import javax.net.ssl.HostnameVerifier;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLSession;
import javax.net.ssl.SSLSocketFactory;
import javax.net.ssl.TrustManager;
import javax.net.ssl.TrustManagerFactory;
import javax.net.ssl.X509TrustManager;

/**
 * Serveur avec un certificat maison (tls = "auto", sans domaine) : l'app n'accepte QUE le certificat
 * racine reçu au jumelage (son empreinte vient du code QR). Personne ne peut se faire passer pour
 * le serveur, même sur le Wi-Fi de la maison. Sans certificat maison : certificats publics habituels.
 */
public final class CertificatMaison {
    private static volatile SSLSocketFactory fabrique;
    private static volatile String actuel = "";

    private CertificatMaison() {}

    public static void init(Context ctx) {
        definir(ctx.getSharedPreferences("reglages", Context.MODE_PRIVATE).getString("ca_pem", ""));
    }

    public static synchronized void definir(String pem) {
        if (pem == null) pem = "";
        if (pem.equals(actuel)) return;
        actuel = pem;
        fabrique = null;
        if (pem.isEmpty()) return;
        try {
            KeyStore ks = KeyStore.getInstance(KeyStore.getDefaultType());
            ks.load(null, null);
            ks.setCertificateEntry("syncmaison", lire(pem));
            TrustManagerFactory tmf = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
            tmf.init(ks);
            SSLContext ctx = SSLContext.getInstance("TLS");
            ctx.init(null, tmf.getTrustManagers(), null);
            fabrique = ctx.getSocketFactory();
        } catch (Exception e) {
            fabrique = null;
        }
    }

    public static boolean actif() { return fabrique != null; }

    public static SSLSocketFactory fabrique() { return fabrique; }

    /** Connexions HTTPS de l'app : seulement le certificat maison (le nom/IP peut changer, la clé non). */
    public static void appliquer(HttpURLConnection c) {
        SSLSocketFactory f = fabrique;
        if (f != null && c instanceof HttpsURLConnection) {
            ((HttpsURLConnection) c).setSSLSocketFactory(f);
            ((HttpsURLConnection) c).setHostnameVerifier(new HostnameVerifier() {
                @Override
                public boolean verify(String hote, SSLSession session) {
                    return true;  // la chaîne a déjà été vérifiée contre le seul certificat permis
                }
            });
        }
    }

    static X509Certificate lire(String pem) throws Exception {
        CertificateFactory cf = CertificateFactory.getInstance("X.509");
        return (X509Certificate) cf.generateCertificate(new ByteArrayInputStream(pem.getBytes(StandardCharsets.US_ASCII)));
    }

    public static String empreinte(String pem) throws Exception {
        byte[] h = MessageDigest.getInstance("SHA-256").digest(lire(pem).getEncoded());
        StringBuilder sb = new StringBuilder();
        for (byte b : h) sb.append(String.format("%02x", b & 0xff));
        return sb.toString();
    }

    /**
     * Au jumelage : lit le certificat racine du serveur (donnée publique) et vérifie l'empreinte du
     * code QR si on l'a. Retourne "" si le serveur a un certificat public (ex. Let's Encrypt).
     */
    public static String recuperer(String base, String attendue) throws IOException {
        if (!base.startsWith("https://")) return "";
        String pem = "";
        try {
            HttpsURLConnection c = (HttpsURLConnection) new URL(base + "/api/certificat").openConnection();
            SSLContext tous = SSLContext.getInstance("TLS");
            tous.init(null, new TrustManager[]{new X509TrustManager() {
                @Override public void checkClientTrusted(X509Certificate[] ch, String t) {}
                @Override public void checkServerTrusted(X509Certificate[] ch, String t) {}
                @Override public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
            }}, null);
            c.setSSLSocketFactory(tous.getSocketFactory());
            c.setHostnameVerifier(new HostnameVerifier() {
                @Override public boolean verify(String h, SSLSession s) { return true; }
            });
            c.setConnectTimeout(10000);
            c.setReadTimeout(15000);
            if (c.getResponseCode() == 200) {
                InputStream in = c.getInputStream();
                java.io.ByteArrayOutputStream out = new java.io.ByteArrayOutputStream();
                byte[] b = new byte[8192];
                for (int n; (n = in.read(b)) > 0; ) out.write(b, 0, n);
                in.close();
                pem = new JSONObject(out.toString("UTF-8")).optString("ca", "");
            }
        } catch (Exception e) {
            pem = "";
        }
        boolean veut = attendue != null && !attendue.isEmpty();
        if (pem.isEmpty()) {
            if (veut) throw new IOException(T.t("Le serveur ne présente pas le certificat attendu. Jumelage annulé."));
            return "";
        }
        try {
            if (veut && !empreinte(pem).equalsIgnoreCase(attendue)) {
                throw new IOException(T.t("L'empreinte du certificat ne correspond pas : quelqu'un se fait peut-être "
                        + "passer pour ton serveur. Jumelage annulé."));
            }
        } catch (IOException e) {
            throw e;
        } catch (Exception e) {
            throw new IOException(e);
        }
        return pem;
    }
}
