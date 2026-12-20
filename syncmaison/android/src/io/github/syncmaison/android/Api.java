package io.github.syncmaison.android;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.Map;

import javax.net.ssl.HostnameVerifier;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLSession;

/**
 * Parle au serveur du Pi (même protocole que le client Ubuntu).
 * À la maison : directement par l'IP du Pi, en vérifiant quand même le
 * certificat DuckDNS. Ailleurs : par l'adresse publique.
 */
public class Api {

    /** Le fichier a changé sur le serveur entre-temps (HTTP 409). */
    public static class Conflit extends Exception {
        public final JSONObject donnees;

        Conflit(JSONObject donnees) {
            super("conflit");
            this.donnees = donnees;
        }
    }

    public static class ErreurServeur extends IOException {
        public final int code;

        ErreurServeur(int code, String message) {
            super("Serveur : " + code + " " + message);
            this.code = code;
        }
    }

    private final String publique;
    private final String locale;
    private final String hoteCertificat;
    private final String jeton;
    private String serveur;
    public String mode = "distance";
    private String empreinteAttendue = "";

    /** Empreinte du certificat maison donnée par le code QR (« e= ») : vérifiée au jumelage. */
    public Api attendre(String empreinte) {
        empreinteAttendue = empreinte == null ? "" : empreinte;
        return this;
    }

    public Api(String publique, String jeton, String adresseLocale) throws IOException {
        this.publique = sansBarre(publique);
        this.jeton = jeton;
        this.serveur = this.publique;
        URL u = new URL(this.publique);
        if (adresseLocale != null && !adresseLocale.trim().isEmpty()) {
            String a = adresseLocale.trim();
            // « 192.168.1.10 » prend le port de l'adresse publique ; « 192.168.1.10:8770 » est gardé.
            String port = (u.getPort() > 0 && !a.contains(":")) ? ":" + u.getPort() : "";
            this.locale = u.getProtocol() + "://" + a + port;
            this.hoteCertificat = "https".equals(u.getProtocol()) ? u.getHost() : null;
        } else {
            this.locale = null;
            this.hoteCertificat = null;
        }
    }

    static String sansBarre(String s) {
        s = s.trim();
        while (s.endsWith("/")) s = s.substring(0, s.length() - 1);
        return s;
    }

    /** Choisit la meilleure route. Retourne « maison », « distance » ou « direct ». */
    public String choisir() throws IOException {
        IOException erreurLocale = null;
        if (locale != null) {
            serveur = locale;
            try {
                moi(4000);
                mode = "maison";
                return mode;
            } catch (IOException e) {
                erreurLocale = e;
            }
        }
        serveur = publique;
        try {
            moi(15000);
        } catch (IOException e) {
            if (erreurLocale != null) {
                throw new IOException("maison : " + erreurLocale.getMessage() + " | public : " + e.getMessage(), e);
            }
            throw e;
        }
        mode = locale != null ? "distance" : "direct";
        return mode;
    }

    // -- outils HTTP ------------------------------------------------------
    static String encoder(String s) {
        try {
            return URLEncoder.encode(s, "UTF-8").replace("+", "%20");
        } catch (IOException e) {
            throw new RuntimeException(e);
        }
    }

    private HttpURLConnection ouvrir(String base, String methode, String chemin, Map<String, String> params,
                                     int delai, boolean authentifier) throws IOException {
        StringBuilder url = new StringBuilder(base).append("/api");
        for (String partie : chemin.split("/")) url.append('/').append(encoder(partie));
        if (params != null && !params.isEmpty()) {
            char sep = '?';
            for (Map.Entry<String, String> p : params.entrySet()) {
                url.append(sep).append(encoder(p.getKey())).append('=').append(encoder(p.getValue()));
                sep = '&';
            }
        }
        HttpURLConnection c = (HttpURLConnection) new URL(url.toString()).openConnection();
        CertificatMaison.appliquer(c);
        if (!CertificatMaison.actif() && c instanceof HttpsURLConnection && hoteCertificat != null
                && base.equals(locale)) {
            final String nom = hoteCertificat;
            ((HttpsURLConnection) c).setHostnameVerifier(new HostnameVerifier() {
                @Override
                public boolean verify(String hote, SSLSession session) {
                    return HttpsURLConnection.getDefaultHostnameVerifier().verify(nom, session);
                }
            });
        }
        c.setRequestMethod(methode);
        c.setConnectTimeout(Math.min(delai, 10000));
        c.setReadTimeout(delai);
        c.setUseCaches(false);
        if (authentifier) c.setRequestProperty("Authorization", "Bearer " + jeton);
        return c;
    }

    private HttpURLConnection ouvrir(String methode, String chemin, Map<String, String> params, int delai)
            throws IOException {
        return ouvrir(serveur, methode, chemin, params, delai, true);
    }

    static String lireTout(InputStream in) throws IOException {
        if (in == null) return "";
        ByteArrayOutputStream b = new ByteArrayOutputStream();
        byte[] tampon = new byte[16384];
        int n;
        try {
            while ((n = in.read(tampon)) > 0) b.write(tampon, 0, n);
        } finally {
            in.close();
        }
        return new String(b.toByteArray(), StandardCharsets.UTF_8);
    }

    private static JSONObject verifier(HttpURLConnection c) throws IOException, Conflit {
        int code = c.getResponseCode();
        if (code >= 400) {
            String texte = lireTout(c.getErrorStream());
            JSONObject j = null;
            try {
                j = new JSONObject(texte);
            } catch (Exception ignore) {
                // pas du JSON
            }
            if (code == 409 && j != null) throw new Conflit(j);
            throw new ErreurServeur(code, j != null ? j.optString("erreur", texte) : texte);
        }
        try {
            return new JSONObject(lireTout(c.getInputStream()));
        } catch (org.json.JSONException e) {
            throw new IOException(T.t("Réponse illisible du serveur"), e);
        }
    }

    private static JSONObject sansConflit(HttpURLConnection c) throws IOException {
        try {
            return verifier(c);
        } catch (Conflit e) {
            throw new ErreurServeur(409, "conflit");
        } finally {
            c.disconnect();
        }
    }

    private static Map<String, String> params(String... kv) {
        Map<String, String> m = new LinkedHashMap<>();
        for (int i = 0; i + 1 < kv.length; i += 2) m.put(kv[i], kv[i + 1]);
        return m;
    }

    // -- appels -------------------------------------------------------------
    /** Réglages de cet utilisateur gardés par le Pi : {"tri": "pays"|"region"|"non", "tri_serveur": bool}. */
    public JSONObject reglages() throws IOException {
        return sansConflit(ouvrir("GET", "reglages", null, 15000));
    }

    public JSONObject regler(JSONObject valeurs) throws IOException {
        HttpURLConnection c = ouvrir("PUT", "reglages", null, 15000);
        c.setDoOutput(true);
        c.setRequestProperty("Content-Type", "application/json");
        byte[] corps = valeurs.toString().getBytes(StandardCharsets.UTF_8);
        c.setFixedLengthStreamingMode(corps.length);
        OutputStream out = c.getOutputStream();
        out.write(corps);
        out.close();
        return sansConflit(c);
    }

    public JSONObject moi(int delai) throws IOException {
        return sansConflit(ouvrir("GET", "moi", null, delai));
    }

    public JSONObject changements(String dossier, long depuis) throws IOException {
        return sansConflit(ouvrir("GET", "dossiers/" + dossier + "/changements",
                params("depuis", Long.toString(depuis)), 120000));
    }

    public JSONObject envoyer(String dossier, String chemin, File fichier, long base, String hash, double mtime)
            throws IOException, Conflit {
        HttpURLConnection c = ouvrir("PUT", "dossiers/" + dossier + "/fichier",
                params("chemin", chemin, "base", Long.toString(base), "hash", hash, "mtime", Double.toString(mtime)),
                600000);
        try {
            c.setDoOutput(true);
            c.setFixedLengthStreamingMode(fichier.length());
            c.setRequestProperty("Content-Type", "application/octet-stream");
            OutputStream out = c.getOutputStream();
            InputStream in = new FileInputStream(fichier);
            try {
                copier(in, out);
            } finally {
                in.close();
                out.close();
            }
            return verifier(c);
        } finally {
            c.disconnect();
        }
    }

    public void telecharger(String dossier, String chemin, File destination) throws IOException {
        HttpURLConnection c = ouvrir("GET", "dossiers/" + dossier + "/fichier", params("chemin", chemin), 600000);
        try {
            int code = c.getResponseCode();
            if (code >= 400) throw new ErreurServeur(code, lireTout(c.getErrorStream()));
            InputStream in = c.getInputStream();
            OutputStream out = new FileOutputStream(destination);
            try {
                copier(in, out);
            } finally {
                in.close();
                out.close();
            }
        } finally {
            c.disconnect();
        }
    }

    public JSONObject supprimer(String dossier, String chemin, long base) throws IOException, Conflit {
        HttpURLConnection c = ouvrir("DELETE", "dossiers/" + dossier + "/fichier",
                params("chemin", chemin, "base", Long.toString(base)), 60000);
        try {
            return verifier(c);
        } finally {
            c.disconnect();
        }
    }

    // -- objets (Wi-Fi, Bluetooth...) -----------------------------------------
    /** Un objet du serveur : version + contenu brut. */
    public static final class Objet {
        public final long version;
        public final byte[] contenu;

        Objet(long version, byte[] contenu) {
            this.version = version;
            this.contenu = contenu;
        }
    }

    public Map<String, Objet> objets(String espace) throws IOException {
        JSONObject r = sansConflit(ouvrir("GET", "objets/" + espace, null, 60000));
        Map<String, Objet> m = new LinkedHashMap<>();
        org.json.JSONArray l = r.optJSONArray("objets");
        for (int i = 0; l != null && i < l.length(); i++) {
            JSONObject o = l.optJSONObject(i);
            m.put(o.optString("cle"), new Objet(o.optLong("version"),
                    java.util.Base64.getDecoder().decode(o.optString("contenu"))));
        }
        return m;
    }

    /** Un seul objet ; attend jusqu'à « attendre » secondes qu'il dépasse la version « apres ». */
    public JSONObject attendreObjet(String espace, String cle, long apres, int attendre) throws IOException {
        return sansConflit(ouvrir("GET", "objets/" + espace + "/" + cle,
                params("apres", Long.toString(apres), "attendre", Integer.toString(attendre)), (attendre + 30) * 1000));
    }

    public long ecrireObjet(String espace, String cle, long base, byte[] contenu) throws IOException, Conflit {
        HttpURLConnection c = ouvrir("PUT", "objets/" + espace + "/" + cle, params("base", Long.toString(base)), 60000);
        try {
            c.setDoOutput(true);
            c.setFixedLengthStreamingMode(contenu.length);
            OutputStream out = c.getOutputStream();
            out.write(contenu);
            out.close();
            return verifier(c).optLong("version");
        } finally {
            c.disconnect();
        }
    }

    // -- mises à jour (zip déposé sur le NAS) ---------------------------------
    public JSONObject misesAJour() throws IOException {
        return sansConflit(ouvrir("GET", "mises-a-jour", null, 30000));
    }

    public void telechargerApk(File destination) throws IOException {
        HttpURLConnection c = ouvrir("GET", "mises-a-jour/android", null, 600000);
        try {
            int code = c.getResponseCode();
            if (code >= 400) throw new ErreurServeur(code, lireTout(c.getErrorStream()));
            InputStream in = c.getInputStream();
            OutputStream out = new FileOutputStream(destination);
            try {
                byte[] tampon = new byte[256 * 1024];
                int n;
                while ((n = in.read(tampon)) > 0) out.write(tampon, 0, n);
            } finally {
                in.close();
                out.close();
            }
        } finally {
            c.disconnect();
        }
    }

    static void copier(InputStream in, OutputStream out) throws IOException {
        byte[] tampon = new byte[256 * 1024];
        int n;
        while ((n = in.read(tampon)) > 0) {
            out.write(tampon, 0, n);
            if (SyncDossier.arreter) throw new IOException("arrêt demandé");
        }
    }

    /** Échange le code de jumelage (donné par le Pi) contre un jeton. */
    public JSONObject appairer(String code) throws IOException {
        IOException derniere = null;
        String[] bases = locale != null ? new String[]{locale, publique} : new String[]{publique};
        for (String base : bases) {
            try {
                String ca = "";
                if (!CertificatMaison.actif()) {
                    ca = CertificatMaison.recuperer(base, empreinteAttendue);
                    if (!ca.isEmpty()) CertificatMaison.definir(ca);  // gardé par l'app si le jumelage réussit
                }
                HttpURLConnection c = ouvrir(base, "POST", "appairage", null, 15000, false);
                c.setDoOutput(true);
                c.setRequestProperty("Content-Type", "application/json");
                byte[] corps = new JSONObject().put("code", code).toString().getBytes(StandardCharsets.UTF_8);
                c.setFixedLengthStreamingMode(corps.length);
                OutputStream out = c.getOutputStream();
                out.write(corps);
                out.close();
                JSONObject r = sansConflit(c);
                serveur = base;
                if (!ca.isEmpty()) r.put("_ca", ca);
                return r;
            } catch (ErreurServeur e) {
                throw e;  // le serveur a répondu : inutile d'essayer l'autre route
            } catch (IOException e) {
                derniere = e;
            } catch (org.json.JSONException e) {
                throw new IOException(e);
            }
        }
        throw derniere;
    }
}
