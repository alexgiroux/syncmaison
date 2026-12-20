package io.github.syncmaison.android.dav;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;

import javax.net.ssl.SSLSocket;
import javax.net.ssl.SSLSocketFactory;

/**
 * Petit client HTTP/1.1 (HttpURLConnection refuse PROPFIND et REPORT).
 * Une connexion par requête : simple et sûr ; les synchros font peu de requêtes.
 */
public class Http {
    public static final class Reponse {
        public final int code;
        public final Map<String, String> entetes;
        public final byte[] corps;

        Reponse(int code, Map<String, String> entetes, byte[] corps) {
            this.code = code;
            this.entetes = entetes;
            this.corps = corps;
        }

        public String entete(String nom) {
            return entetes.get(nom.toLowerCase(Locale.ROOT));
        }

        public String texte() {
            return new String(corps, StandardCharsets.UTF_8);
        }

        public boolean ok() {
            return code >= 200 && code < 300;
        }
    }

    public static class Erreur extends IOException {
        public final int code;

        public Erreur(int code, String message) {
            super(message);
            this.code = code;
        }
    }

    private final String autorisation;
    public int delai = 30000;

    public Http(String utilisateur, String motDePasse) {
        autorisation = utilisateur == null || utilisateur.isEmpty() ? null : "Basic " + Base64.getEncoder()
                .encodeToString((utilisateur + ":" + motDePasse).getBytes(StandardCharsets.UTF_8));
    }

    public Reponse requete(String methode, String url, Map<String, String> entetes, String corps) throws IOException {
        return requete(methode, URI.create(url), entetes, corps == null ? null : corps.getBytes(StandardCharsets.UTF_8));
    }

    public Reponse requete(String methode, URI u, Map<String, String> entetes, byte[] corps) throws IOException {
        boolean https = "https".equalsIgnoreCase(u.getScheme());
        int port = u.getPort() > 0 ? u.getPort() : (https ? 443 : 80);
        String hote = u.getHost();
        Socket s;
        if (https) {
            boolean maison = io.github.syncmaison.android.CertificatMaison.actif();
            SSLSocket ss = (SSLSocket) (maison ? io.github.syncmaison.android.CertificatMaison.fabrique()
                    : SSLSocketFactory.getDefault()).createSocket();
            ss.connect(new InetSocketAddress(hote, port), Math.min(delai, 15000));
            ss.setSoTimeout(delai);
            javax.net.ssl.SSLParameters p = ss.getSSLParameters();
            // Certificat public : vérifie le nom. Certificat maison : seul celui du jumelage est accepté.
            if (!maison) p.setEndpointIdentificationAlgorithm("HTTPS");
            p.setServerNames(java.util.Collections.<javax.net.ssl.SNIServerName>singletonList(
                    new javax.net.ssl.SNIHostName(hote)));
            ss.setSSLParameters(p);
            ss.startHandshake();
            s = ss;
        } else {
            s = new Socket();
            s.connect(new InetSocketAddress(hote, port), Math.min(delai, 15000));
            s.setSoTimeout(delai);
        }
        try {
            String chemin = u.getRawPath() == null || u.getRawPath().isEmpty() ? "/" : u.getRawPath();
            if (u.getRawQuery() != null) chemin += "?" + u.getRawQuery();
            StringBuilder r = new StringBuilder();
            r.append(methode).append(' ').append(chemin).append(" HTTP/1.1\r\n");
            r.append("Host: ").append(hote).append(u.getPort() > 0 ? ":" + u.getPort() : "").append("\r\n");
            r.append("User-Agent: SyncMaison\r\nConnection: close\r\nAccept-Encoding: identity\r\n");
            if (autorisation != null) r.append("Authorization: ").append(autorisation).append("\r\n");
            if (entetes != null)
                for (Map.Entry<String, String> e : entetes.entrySet())
                    r.append(e.getKey()).append(": ").append(e.getValue()).append("\r\n");
            r.append("Content-Length: ").append(corps == null ? 0 : corps.length).append("\r\n\r\n");
            OutputStream out = s.getOutputStream();
            out.write(r.toString().getBytes(StandardCharsets.UTF_8));
            if (corps != null) out.write(corps);
            out.flush();
            return lire(s.getInputStream(), "HEAD".equals(methode));
        } finally {
            s.close();
        }
    }

    private static String ligne(InputStream in) throws IOException {
        ByteArrayOutputStream b = new ByteArrayOutputStream();
        int c;
        while ((c = in.read()) != -1) {
            if (c == '\n') break;
            if (c != '\r') b.write(c);
        }
        if (c == -1 && b.size() == 0) throw new IOException("Connexion fermée par le serveur");
        return new String(b.toByteArray(), StandardCharsets.ISO_8859_1);
    }

    static Reponse lire(InputStream brut, boolean sansCorps) throws IOException {
        InputStream in = new java.io.BufferedInputStream(brut);
        String statut = ligne(in);
        String[] m = statut.split(" ", 3);
        if (m.length < 2 || !m[0].startsWith("HTTP/")) throw new IOException("Réponse HTTP invalide : " + statut);
        int code = Integer.parseInt(m[1]);
        Map<String, String> h = new LinkedHashMap<>();
        for (String l = ligne(in); !l.isEmpty(); l = ligne(in)) {
            int i = l.indexOf(':');
            if (i > 0) h.put(l.substring(0, i).trim().toLowerCase(Locale.ROOT), l.substring(i + 1).trim());
        }
        ByteArrayOutputStream corps = new ByteArrayOutputStream();
        if (!sansCorps && code != 204 && code != 304 && code >= 200) {
            if ("chunked".equalsIgnoreCase(h.get("transfer-encoding"))) {
                while (true) {
                    String taille = ligne(in);
                    int pv = taille.indexOf(';');
                    int n = Integer.parseInt((pv >= 0 ? taille.substring(0, pv) : taille).trim(), 16);
                    if (n == 0) break;
                    copier(in, corps, n);
                    ligne(in);
                }
            } else if (h.containsKey("content-length")) {
                copier(in, corps, Long.parseLong(h.get("content-length")));
            } else {
                byte[] t = new byte[8192];
                int n;
                while ((n = in.read(t)) > 0) corps.write(t, 0, n);
            }
        }
        return new Reponse(code, h, corps.toByteArray());
    }

    private static void copier(InputStream in, ByteArrayOutputStream out, long n) throws IOException {
        byte[] t = new byte[8192];
        while (n > 0) {
            int k = in.read(t, 0, (int) Math.min(t.length, n));
            if (k < 0) throw new IOException("Réponse coupée");
            out.write(t, 0, k);
            n -= k;
        }
    }
}
