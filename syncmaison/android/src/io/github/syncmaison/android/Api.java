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
public class Api implements Distant {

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
        c.setRequestProperty("X-Chiffrement", "1");  // cette app sait chiffrer (chiffrement complet)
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

    // -- chiffrement complet (serveur 1.19) -------------------------------------
    /** {"actif", "cle"} ; un serveur plus ancien répond {"actif": false, "ancien": true}. */
    public JSONObject chiffrement() throws IOException {
        try {
            return sansConflit(ouvrir("GET", "chiffrement", null, 15000));
        } catch (ErreurServeur e) {
            if (e.code != 404) throw e;
            try {
                return new JSONObject().put("actif", false).put("cle", false).put("ancien", true);
            } catch (org.json.JSONException x) {
                throw new IOException(x);
            }
        }
    }

    // -- remettre un dossier comme il était à une date (serveur 1.20) ----------------------------
    public JSONObject restaurationEssai(String dossier, double quand) throws IOException {
        return sansConflit(ouvrir("GET", "restaurer", params("dossier", dossier,
                "quand", String.format(java.util.Locale.ROOT, "%.3f", quand)), 120000));
    }

    /** Lance la remise en état et attend la fin (appeler hors du fil de l'écran). Retourne le bilan. */
    public JSONObject restaurer(String dossier, double quand, boolean retirerNouveaux) throws IOException {
        try {
            envoyerJson("POST", "restaurer", new JSONObject().put("dossier", dossier).put("quand", quand)
                    .put("retirer_nouveaux", retirerNouveaux));
            while (true) {
                JSONObject e = sansConflit(ouvrir("GET", "restaurer/etat", null, 30000));
                String etat = e.optString("etat");
                if ("erreur".equals(etat)) throw new IOException(e.optString("erreur"));
                if (!"en_cours".equals(etat)) {
                    JSONObject b = e.optJSONObject("bilan");
                    return b != null ? b : new JSONObject();
                }
                Thread.sleep(1000);
            }
        } catch (org.json.JSONException x) {
            throw new IOException(x);
        } catch (InterruptedException x) {
            throw new IOException(x);
        }
    }

    public JSONObject reglerChiffrement(boolean actif) throws IOException {
        try {
            return envoyerJson("PUT", "chiffrement", new JSONObject().put("actif", actif));
        } catch (org.json.JSONException x) {
            throw new IOException(x);
        }
    }

    public long purger(String dossier) throws IOException {
        try {
            return envoyerJson("POST", "chiffrement/purger", new JSONObject().put("dossier", dossier), 600000).optLong("effaces");
        } catch (org.json.JSONException x) {
            throw new IOException(x);
        }
    }

    public JSONObject moi(int delai) throws IOException {
        return sansConflit(ouvrir("GET", "moi", null, delai));
    }

    @Override
    public JSONObject changements(String dossier, long depuis) throws IOException {
        return sansConflit(ouvrir("GET", "dossiers/" + dossier + "/changements",
                params("depuis", Long.toString(depuis)), 120000));
    }

    /** Synchro par morceaux : seulement pour les gros fichiers (le serveur garde les empreintes par 1 Mio). */
    static final long DELTA_MIN = 4L * 1024 * 1024;
    static final int TAILLE_BLOC = 1024 * 1024;

    @Override
    public JSONObject entree(String dossier, String chemin) throws IOException {
        JSONObject r = sansConflit(ouvrir("GET", "dossiers/" + dossier + "/entree", params("chemin", chemin), 30000));
        return r.optJSONObject("entree");
    }

    @Override
    public JSONObject envoyer(String dossier, String chemin, File fichier, long base, String hash, double mtime)
            throws IOException, Conflit {
        return envoyer(dossier, chemin, fichier, base, hash, mtime, null, true);
    }

    /** meta : méta chiffrée d'un fichier de coffre (en-tête X-Meta), ou null. mtime : NaN si inconnue. */
    public JSONObject envoyer(String dossier, String chemin, File fichier, long base, String hash, double mtime,
                              String meta, boolean delta) throws IOException, Conflit {
        if (delta && meta == null && base > 0 && fichier.length() >= DELTA_MIN) {
            try {
                JSONObject r = envoyerDelta(dossier, chemin, fichier, base, hash, mtime);
                if (r != null) return r;
            } catch (Conflit e) {
                throw e;
            } catch (IOException e) {
                if (SyncDossier.arreter) throw e;
                // envoi complet ci-dessous
            }
        }
        Map<String, String> p = params("chemin", chemin, "base", Long.toString(base), "hash", hash);
        if (!Double.isNaN(mtime)) p.put("mtime", Double.toString(mtime));
        HttpURLConnection c = ouvrir("PUT", "dossiers/" + dossier + "/fichier", p, 600000);
        try {
            c.setDoOutput(true);
            c.setFixedLengthStreamingMode(fichier.length());
            c.setRequestProperty("Content-Type", "application/octet-stream");
            if (meta != null) c.setRequestProperty("X-Meta", meta);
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

    /** Empreintes du serveur par bloc de 1 Mio : {version, taille, hash, bloc, blocs: [...]}, ou null. */
    public JSONObject blocs(String dossier, String chemin) throws IOException {
        HttpURLConnection c = ouvrir("GET", "dossiers/" + dossier + "/blocs", params("chemin", chemin), 60000);
        try {
            if (c.getResponseCode() == 404) {
                c.disconnect();
                return null;
            }
        } catch (IOException e) {
            c.disconnect();
            throw e;
        }
        return sansConflit(c);
    }

    /** 32 premiers caractères hexadécimaux du SHA-256 de chaque bloc de 1 Mio (comme le serveur). */
    static java.util.List<String> empreintesBlocs(File f) throws IOException {
        java.util.List<String> l = new java.util.ArrayList<>();
        InputStream in = new FileInputStream(f);
        try {
            byte[] b = new byte[TAILLE_BLOC];
            int n;
            while ((n = Coffre.lireTout(in, b)) > 0) {
                l.add(Coffre.hex(Coffre.sha256(java.util.Arrays.copyOf(b, n))).substring(0, 32));
                if (n < b.length) break;
            }
        } finally {
            in.close();
        }
        return l;
    }

    private JSONObject envoyerDelta(String dossier, String chemin, File fichier, long base, String hash, double mtime)
            throws IOException, Conflit {
        JSONObject b = blocs(dossier, chemin);
        if (b == null || b.optLong("version") != base || b.optInt("bloc") != TAILLE_BLOC) return null;
        org.json.JSONArray distants = b.optJSONArray("blocs");
        Map<String, Integer> connus = new java.util.HashMap<>();
        for (int i = 0; distants != null && i < distants.length(); i++) {
            if (!connus.containsKey(distants.optString(i))) connus.put(distants.optString(i), i);
        }
        java.util.List<String> locaux = empreintesBlocs(fichier);
        org.json.JSONArray plan = new org.json.JSONArray();
        java.util.List<long[]> neufs = new java.util.ArrayList<>();
        long taille = fichier.length();
        long octetsNeufs = 0;
        for (int i = 0; i < locaux.size(); i++) {
            Integer j = connus.get(locaux.get(i));
            if (j != null) {
                plan.put(new org.json.JSONArray().put("a").put(j.intValue()));
            } else {
                long debut = (long) i * TAILLE_BLOC;
                long n = Math.min(TAILLE_BLOC, taille - debut);
                plan.put(new org.json.JSONArray().put("n").put(n));
                neufs.add(new long[]{debut, n});
                octetsNeufs += n;
            }
        }
        if (neufs.size() * 4L > locaux.size() * 3L) return null;  // presque tout a changé : envoi complet
        byte[] entete;
        try {
            entete = new JSONObject().put("taille", taille).put("plan", plan).toString().getBytes(StandardCharsets.UTF_8);
        } catch (org.json.JSONException e) {
            throw new IOException(e);
        }
        Map<String, String> p = params("chemin", chemin, "base", Long.toString(base), "hash", hash);
        if (!Double.isNaN(mtime)) p.put("mtime", Double.toString(mtime));
        HttpURLConnection c = ouvrir("PUT", "dossiers/" + dossier + "/delta", p, 600000);
        try {
            c.setDoOutput(true);
            c.setFixedLengthStreamingMode(4 + entete.length + octetsNeufs);
            c.setRequestProperty("Content-Type", "application/octet-stream");
            OutputStream out = c.getOutputStream();
            java.io.RandomAccessFile f = new java.io.RandomAccessFile(fichier, "r");
            try {
                int l = entete.length;
                out.write(new byte[]{(byte) (l >>> 24), (byte) (l >>> 16), (byte) (l >>> 8), (byte) l});
                out.write(entete);
                byte[] t = new byte[TAILLE_BLOC];
                for (long[] nf : neufs) {
                    f.seek(nf[0]);
                    f.readFully(t, 0, (int) nf[1]);
                    out.write(t, 0, (int) nf[1]);
                    if (SyncDossier.arreter) throw new IOException("arrêt demandé");
                }
            } finally {
                f.close();
                out.close();
            }
            if (c.getResponseCode() == 400) return null;
            return verifier(c);
        } finally {
            c.disconnect();
        }
    }

    public void telecharger(String dossier, String chemin, File destination) throws IOException {
        telecharger(dossier, chemin, destination, null);
    }

    @Override
    public void telecharger(String dossier, String chemin, File destination, File ancien) throws IOException {
        if (ancien != null && ancien.isFile() && ancien.length() >= DELTA_MIN) {
            try {
                if (telechargerDelta(dossier, chemin, destination, ancien)) return;
            } catch (IOException e) {
                if (SyncDossier.arreter) throw e;
                // téléchargement complet ci-dessous
            }
        }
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

    /** Ne télécharge que les blocs absents de la copie locale (les autres sont recopiés d'ici). */
    private boolean telechargerDelta(String dossier, String chemin, File destination, File ancien) throws IOException {
        JSONObject b = blocs(dossier, chemin);
        org.json.JSONArray distants = b == null ? null : b.optJSONArray("blocs");
        if (distants == null || b.optInt("bloc") != TAILLE_BLOC || distants.length() == 0) return false;
        java.util.List<String> l = empreintesBlocs(ancien);
        Map<String, Integer> locaux = new java.util.HashMap<>();
        for (int i = 0; i < l.size(); i++) if (!locaux.containsKey(l.get(i))) locaux.put(l.get(i), i);
        int manquants = 0;
        for (int j = 0; j < distants.length(); j++) if (!locaux.containsKey(distants.optString(j))) manquants++;
        if (manquants * 4L > distants.length() * 3L) return false;
        long taille = b.optLong("taille");
        java.io.RandomAccessFile src = new java.io.RandomAccessFile(ancien, "r");
        java.io.RandomAccessFile dst = new java.io.RandomAccessFile(destination, "rw");
        try {
            dst.setLength(0);
            byte[] t = new byte[TAILLE_BLOC];
            int j = 0;
            while (j < distants.length()) {
                Integer i = locaux.get(distants.optString(j));
                if (i != null) {
                    long debut = (long) i * TAILLE_BLOC;
                    int n = (int) Math.min(TAILLE_BLOC, src.length() - debut);
                    src.seek(debut);
                    src.readFully(t, 0, n);
                    dst.write(t, 0, n);
                    j++;
                    continue;
                }
                int fin = j;
                while (fin + 1 < distants.length() && !locaux.containsKey(distants.optString(fin + 1))) fin++;
                long debut = (long) j * TAILLE_BLOC, finO = Math.min((long) (fin + 1) * TAILLE_BLOC, taille) - 1;
                HttpURLConnection c = ouvrir("GET", "dossiers/" + dossier + "/fichier", params("chemin", chemin), 600000);
                try {
                    c.setRequestProperty("Range", "bytes=" + debut + "-" + finO);
                    int code = c.getResponseCode();
                    if (code >= 400) throw new ErreurServeur(code, lireTout(c.getErrorStream()));
                    if (code != 206 || !String.valueOf(b.optLong("version")).equals(c.getHeaderField("X-Version")))
                        return false;  // a changé entre-temps
                    InputStream in = c.getInputStream();
                    try {
                        int n;
                        while ((n = in.read(t)) > 0) {
                            dst.write(t, 0, n);
                            if (SyncDossier.arreter) throw new IOException("arrêt demandé");
                        }
                    } finally {
                        in.close();
                    }
                } finally {
                    c.disconnect();
                }
                j = fin + 1;
            }
            dst.setLength(taille);
        } finally {
            src.close();
            dst.close();
        }
        return true;
    }

    // -- dossiers partagés, liens de partage, édition ----------------------------------
    /** Dossiers partagés dont cet utilisateur est membre : [{id, nom, membres}] ([] si le Pi est trop ancien). */
    public org.json.JSONArray partages() throws IOException {
        HttpURLConnection c = ouvrir("GET", "partages", null, 30000);
        try {
            if (c.getResponseCode() == 404) {
                c.disconnect();
                return new org.json.JSONArray();
            }
        } catch (IOException e) {
            c.disconnect();
            throw e;
        }
        org.json.JSONArray l = sansConflit(c).optJSONArray("partages");
        return l != null ? l : new org.json.JSONArray();
    }

    private JSONObject envoyerJson(String methode, String chemin, JSONObject corps) throws IOException {
        return envoyerJson(methode, chemin, corps, 30000);
    }

    private JSONObject envoyerJson(String methode, String chemin, JSONObject corps, int delai) throws IOException {
        HttpURLConnection c = ouvrir(methode, chemin, null, delai);
        c.setDoOutput(true);
        c.setRequestProperty("Content-Type", "application/json");
        byte[] b = (corps == null ? "{}" : corps.toString()).getBytes(StandardCharsets.UTF_8);
        c.setFixedLengthStreamingMode(b.length);
        OutputStream out = c.getOutputStream();
        out.write(b);
        out.close();
        return sansConflit(c);
    }

    /** Lien de partage : {id, url (complète), ...}. motDePasse vide = aucun ; maximum 0 = illimité. */
    public JSONObject creerLien(String dossier, String chemin, boolean dossierEntier, int jours, String motDePasse,
                                int maximum) throws IOException {
        try {
            JSONObject d = envoyerJson("POST", "liens", new JSONObject().put("dossier", dossier).put("chemin", chemin)
                    .put("dossier_entier", dossierEntier).put("jours", jours)
                    .put("mot_de_passe", motDePasse == null || motDePasse.isEmpty() ? JSONObject.NULL : motDePasse)
                    .put("max", maximum));
            d.put("url", publique + d.optString("url"));
            return d;
        } catch (org.json.JSONException e) {
            throw new IOException(e);
        }
    }

    public org.json.JSONArray liens() throws IOException {
        org.json.JSONArray l = sansConflit(ouvrir("GET", "liens", null, 30000)).optJSONArray("liens");
        return l != null ? l : new org.json.JSONArray();
    }

    public boolean retirerLien(String ident) throws IOException {
        return sansConflit(ouvrir("DELETE", "liens/" + ident, null, 30000)).optBoolean("retire");
    }

    /** Adresse de l'app web (valable 12 h) pour l'éditeur à plusieurs, dans le navigateur. */
    public String sessionWeb() throws IOException {
        return serveur + envoyerJson("POST", "session-web", null).optString("url");
    }
    @Override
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
        public final String appareil;  // appareil qui l'a écrit (dit par le serveur)

        Objet(long version, byte[] contenu) {
            this(version, contenu, "");
        }

        Objet(long version, byte[] contenu, String appareil) {
            this.version = version;
            this.contenu = contenu;
            this.appareil = appareil;
        }
    }

    public Map<String, Objet> objets(String espace) throws IOException {
        JSONObject r = sansConflit(ouvrir("GET", "objets/" + espace, null, 60000));
        Map<String, Objet> m = new LinkedHashMap<>();
        org.json.JSONArray l = r.optJSONArray("objets");
        for (int i = 0; l != null && i < l.length(); i++) {
            JSONObject o = l.optJSONObject(i);
            m.put(o.optString("cle"), new Objet(o.optLong("version"),
                    java.util.Base64.getDecoder().decode(o.optString("contenu")), o.optString("appareil")));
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

    // -- apps (comme les PC) --------------------------------------------------
    public void annoncerApps(org.json.JSONArray apps) throws IOException {
        HttpURLConnection c = ouvrir("POST", "apps/evenements", null, 30000);
        c.setDoOutput(true);
        c.setRequestProperty("Content-Type", "application/json");
        byte[] b = apps.toString().getBytes(StandardCharsets.UTF_8);
        c.setFixedLengthStreamingMode(b.length);
        OutputStream out = c.getOutputStream();
        out.write(b);
        out.close();
        sansConflit(c);
    }

    public org.json.JSONArray evenementsApps(long depuis) throws IOException {
        org.json.JSONArray l = sansConflit(ouvrir("GET", "apps/evenements", params("depuis", Long.toString(depuis)),
                30000)).optJSONArray("evenements");
        return l != null ? l : new org.json.JSONArray();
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
