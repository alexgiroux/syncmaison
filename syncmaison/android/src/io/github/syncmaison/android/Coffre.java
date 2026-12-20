package io.github.syncmaison.android;

import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.text.Normalizer;
import java.util.Arrays;
import java.util.Base64;

import javax.crypto.Cipher;
import javax.crypto.Mac;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;

/**
 * Coffres chiffrés de bout en bout : exactement le même format que le client PC (coffre.py)
 * et la page des liens de partage (lien.html). Rien ne sort de l'appareil en clair.
 *
 * - Clé du coffre K (32 octets au hasard), gardée par le serveur seulement chiffrée : par la phrase
 *   (scrypt N=2^17, r=8, p=1) et par un code de secours (160 bits au hasard).
 * - Sous-clés HKDF-SHA256 : « contenu », « noms », « meta ».
 * - Nom sur le serveur : HMAC-SHA256(noms, chemin) en base32.
 * - Contenu : clé propre au fichier (enveloppée), AES-256-GCM par morceaux de 64 Kio (STREAM),
 *   longueur réelle au début et remplissage Padmé pour cacher la taille.
 */
public final class Coffre {
    static final byte[] MAGIQUE = {'S', 'M', 'C', '1'};
    static final int MORCEAU = 64 * 1024;
    static final byte[] SEL_HKDF = "syncmaison-coffre-v1".getBytes(StandardCharsets.UTF_8);
    static final int ENTETE = 4 + 12 + 48 + 7;
    /** Coût de scrypt (les tests le baissent). */
    static int scryptN = 1 << 17;
    private static final SecureRandom HASARD = new SecureRandom();

    private Coffre() {
    }

    public static class Erreur extends IOException {
        public Erreur(String message) {
            super(message);
        }
    }

    // -- petits outils ----------------------------------------------------------
    static byte[] hasard(int n) {
        byte[] b = new byte[n];
        HASARD.nextBytes(b);
        return b;
    }

    public static String b64(byte[] d) {
        return Base64.getUrlEncoder().withoutPadding().encodeToString(d);
    }

    public static byte[] deb64(String s) {
        return Base64.getUrlDecoder().decode(s.trim());
    }

    static String normaliser(String s) {
        return Normalizer.normalize(s, Normalizer.Form.NFC);
    }

    static byte[] utf8(String s) {
        return s.getBytes(StandardCharsets.UTF_8);
    }

    static byte[] concat(byte[]... parties) {
        int n = 0;
        for (byte[] p : parties) n += p.length;
        byte[] r = new byte[n];
        int i = 0;
        for (byte[] p : parties) {
            System.arraycopy(p, 0, r, i, p.length);
            i += p.length;
        }
        return r;
    }

    static byte[] hmac(byte[] cle, byte[] donnees) {
        try {
            Mac m = Mac.getInstance("HmacSHA256");
            m.init(new SecretKeySpec(cle, "HmacSHA256"));
            return m.doFinal(donnees);
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException(e);
        }
    }

    /** HKDF-SHA256 (RFC 5869), 32 octets. */
    static byte[] hkdf(byte[] cle, String info) {
        byte[] prk = hmac(SEL_HKDF, cle);
        return hmac(prk, concat(utf8(info), new byte[]{1}));
    }

    private static final String B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

    static String base32(byte[] d) {
        StringBuilder s = new StringBuilder();
        int tampon = 0, bits = 0;
        for (byte b : d) {
            tampon = (tampon << 8) | (b & 0xff);
            bits += 8;
            while (bits >= 5) {
                s.append(B32.charAt((tampon >> (bits - 5)) & 31));
                bits -= 5;
            }
        }
        if (bits > 0) s.append(B32.charAt((tampon << (5 - bits)) & 31));
        return s.toString();
    }

    static byte[] debase32(String s) throws Erreur {
        java.io.ByteArrayOutputStream o = new java.io.ByteArrayOutputStream();
        int tampon = 0, bits = 0;
        for (char c : s.toCharArray()) {
            int v = B32.indexOf(c);
            if (v < 0) throw new Erreur(T.t("Code de secours incorrect."));
            tampon = (tampon << 5) | v;
            bits += 5;
            if (bits >= 8) {
                o.write((tampon >> (bits - 8)) & 0xff);
                bits -= 8;
            }
        }
        return o.toByteArray();
    }

    static long padme(long l) {
        if (l < 2) return l;
        int e = 63 - Long.numberOfLeadingZeros(l);
        int s = 32 - Integer.numberOfLeadingZeros(e);
        long masque = (1L << (e - s)) - 1;
        return (l + masque) & ~masque;
    }

    static byte[] gcm(boolean chiffrer, byte[] cle, byte[] nonce, byte[] donnees, byte[] aad) throws Erreur {
        try {
            Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
            c.init(chiffrer ? Cipher.ENCRYPT_MODE : Cipher.DECRYPT_MODE, new SecretKeySpec(cle, "AES"),
                    new GCMParameterSpec(128, nonce));
            if (aad != null) c.updateAAD(aad);
            return c.doFinal(donnees);
        } catch (javax.crypto.AEADBadTagException e) {
            throw new Erreur("tag");
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException(e);
        }
    }

    static String envelopper(byte[] kek, byte[] k, byte[] aad) throws Erreur {
        byte[] n = hasard(12);
        return b64(concat(n, gcm(true, kek, n, k, aad)));
    }

    static byte[] desenvelopper(byte[] kek, String s, byte[] aad) throws Erreur {
        byte[] d = deb64(s);
        if (d.length < 28) throw new Erreur("tag");
        return gcm(false, kek, Arrays.copyOfRange(d, 0, 12), Arrays.copyOfRange(d, 12, d.length), aad);
    }

    // -- scrypt (RFC 7914), écrit ici : Android n'en fournit pas ------------------------
    static byte[] pbkdf2(byte[] mdp, byte[] sel, int longueur) {
        try {
            Mac m = Mac.getInstance("HmacSHA256");
            m.init(new SecretKeySpec(mdp, "HmacSHA256"));
            byte[] sortie = new byte[longueur];
            for (int i = 1, pos = 0; pos < longueur; i++) {
                m.update(sel);
                m.update(new byte[]{(byte) (i >>> 24), (byte) (i >>> 16), (byte) (i >>> 8), (byte) i});
                byte[] u = m.doFinal();
                int n = Math.min(u.length, longueur - pos);
                System.arraycopy(u, 0, sortie, pos, n);
                pos += n;
            }
            return sortie;
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException(e);
        }
    }

    private static int r(int a, int b) {
        return (a << b) | (a >>> (32 - b));
    }

    private static void salsa8(int[] b, int o, int[] x) {
        System.arraycopy(b, o, x, 0, 16);
        for (int i = 0; i < 8; i += 2) {
            x[4] ^= r(x[0] + x[12], 7); x[8] ^= r(x[4] + x[0], 9);
            x[12] ^= r(x[8] + x[4], 13); x[0] ^= r(x[12] + x[8], 18);
            x[9] ^= r(x[5] + x[1], 7); x[13] ^= r(x[9] + x[5], 9);
            x[1] ^= r(x[13] + x[9], 13); x[5] ^= r(x[1] + x[13], 18);
            x[14] ^= r(x[10] + x[6], 7); x[2] ^= r(x[14] + x[10], 9);
            x[6] ^= r(x[2] + x[14], 13); x[10] ^= r(x[6] + x[2], 18);
            x[3] ^= r(x[15] + x[11], 7); x[7] ^= r(x[3] + x[15], 9);
            x[11] ^= r(x[7] + x[3], 13); x[15] ^= r(x[11] + x[7], 18);
            x[1] ^= r(x[0] + x[3], 7); x[2] ^= r(x[1] + x[0], 9);
            x[3] ^= r(x[2] + x[1], 13); x[0] ^= r(x[3] + x[2], 18);
            x[6] ^= r(x[5] + x[4], 7); x[7] ^= r(x[6] + x[5], 9);
            x[4] ^= r(x[7] + x[6], 13); x[5] ^= r(x[4] + x[7], 18);
            x[11] ^= r(x[10] + x[9], 7); x[8] ^= r(x[11] + x[10], 9);
            x[9] ^= r(x[8] + x[11], 13); x[10] ^= r(x[9] + x[8], 18);
            x[12] ^= r(x[15] + x[14], 7); x[13] ^= r(x[12] + x[15], 9);
            x[14] ^= r(x[13] + x[12], 13); x[15] ^= r(x[14] + x[13], 18);
        }
        for (int i = 0; i < 16; i++) b[o + i] += x[i];
    }

    /** BlockMix : entrée b (32r mots), sortie y. */
    private static void blockMix(int[] b, int[] y, int rr, int[] x, int[] t) {
        System.arraycopy(b, (2 * rr - 1) * 16, t, 0, 16);
        for (int i = 0; i < 2 * rr; i++) {
            for (int j = 0; j < 16; j++) t[j] ^= b[i * 16 + j];
            salsa8(t, 0, x);
            int dest = (i % 2 == 0 ? i / 2 : rr + i / 2) * 16;
            System.arraycopy(t, 0, y, dest, 16);
        }
    }

    public static byte[] scrypt(byte[] mdp, byte[] sel, int n, int rr, int p, int longueur) {
        if (n < 2 || (n & (n - 1)) != 0) throw new IllegalArgumentException("N");
        int taille = 128 * rr;
        byte[] b = pbkdf2(mdp, sel, p * taille);
        int mots = 32 * rr;
        int[] v = new int[mots * n];
        int[] xx = new int[mots], yy = new int[mots], tmp = new int[16], t = new int[16];
        for (int k = 0; k < p; k++) {
            int o = k * taille;
            for (int i = 0; i < mots; i++) {
                int q = o + i * 4;
                xx[i] = (b[q] & 0xff) | (b[q + 1] & 0xff) << 8 | (b[q + 2] & 0xff) << 16 | (b[q + 3] & 0xff) << 24;
            }
            for (int i = 0; i < n; i++) {
                System.arraycopy(xx, 0, v, i * mots, mots);
                blockMix(xx, yy, rr, tmp, t);
                int[] c = xx; xx = yy; yy = c;
            }
            for (int i = 0; i < n; i++) {
                int j = xx[(2 * rr - 1) * 16] & (n - 1);
                for (int m = 0; m < mots; m++) xx[m] ^= v[j * mots + m];
                blockMix(xx, yy, rr, tmp, t);
                int[] c = xx; xx = yy; yy = c;
            }
            for (int i = 0; i < mots; i++) {
                int q = o + i * 4;
                b[q] = (byte) xx[i]; b[q + 1] = (byte) (xx[i] >>> 8);
                b[q + 2] = (byte) (xx[i] >>> 16); b[q + 3] = (byte) (xx[i] >>> 24);
            }
        }
        Arrays.fill(v, 0);
        return pbkdf2(mdp, b, longueur);
    }

    // -- coffre : création et ouverture ------------------------------------------
    public static String codeSecoursTexte(byte[] secret) {
        String t = base32(secret);
        StringBuilder s = new StringBuilder();
        for (int i = 0; i < t.length(); i += 4) {
            if (s.length() > 0) s.append('-');
            s.append(t, i, Math.min(t.length(), i + 4));
        }
        return s.toString();
    }

    public static byte[] codeSecoursOctets(String texte) throws Erreur {
        StringBuilder s = new StringBuilder();
        for (char c : texte.toUpperCase(java.util.Locale.ROOT).toCharArray()) {
            if (Character.isLetterOrDigit(c)) s.append(c == '0' ? 'O' : c == '1' ? 'I' : c == '8' ? 'B' : c);
        }
        return debase32(s.toString());
    }

    private static byte[] cleDePhrase(String phrase, byte[] sel, int n, int rr, int p) {
        return scrypt(utf8(normaliser(phrase)), sel, n, rr, p, 32);
    }

    /** Nouveau coffre : {identifiant, objet JSON pour le serveur, clé K (b64), code de secours}. */
    public static String[] creer(String nom, String phrase) throws Erreur {
        if (phrase.length() < 10) throw new Erreur(T.t("La phrase du coffre doit avoir au moins 10 caractères."));
        String ident = "coffre-" + base32(hasard(10)).toLowerCase(java.util.Locale.ROOT);
        byte[] k = hasard(32);
        byte[] secret = hasard(20);
        byte[] sel = hasard(16);
        byte[] aad = utf8("coffre:" + ident);
        try {
            JSONObject kdf = new JSONObject().put("algo", "scrypt").put("n", scryptN).put("r", 8).put("p", 1)
                    .put("sel", b64(sel));
            JSONObject o = new JSONObject().put("v", 1).put("kdf", kdf)
                    .put("cle_phrase", envelopper(cleDePhrase(phrase, sel, scryptN, 8, 1), k, aad))
                    .put("cle_secours", envelopper(hkdf(secret, "secours"), k, aad))
                    .put("nom", envelopper(hkdf(k, "nom-coffre"), utf8(normaliser(nom)), aad));
            return new String[]{ident, o.toString(), b64(k), codeSecoursTexte(secret)};
        } catch (org.json.JSONException e) {
            throw new IllegalStateException(e);
        }
    }

    /** Rend la clé K du coffre, avec la phrase OU le code de secours. */
    public static byte[] ouvrir(String ident, String objet, String phrase, String secours) throws Erreur {
        byte[] aad = utf8("coffre:" + ident);
        try {
            JSONObject o = new JSONObject(objet);
            if (phrase != null) {
                JSONObject p = o.getJSONObject("kdf");
                int n = p.getInt("n"), rr = p.getInt("r"), pp = p.getInt("p");
                if (!"scrypt".equals(p.optString("algo")) || n > (1 << 20) || rr > 16 || pp > 4)
                    throw new Erreur(T.t("Réglages de chiffrement inconnus."));
                return desenvelopper(cleDePhrase(phrase, deb64(p.getString("sel")), n, rr, pp),
                        o.getString("cle_phrase"), aad);
            }
            if (secours != null)
                return desenvelopper(hkdf(codeSecoursOctets(secours), "secours"), o.getString("cle_secours"), aad);
        } catch (Erreur e) {
            if (!"tag".equals(e.getMessage())) throw e;
        } catch (org.json.JSONException | IllegalArgumentException e) {
            // objet ou code mal formé
        }
        throw new Erreur(T.t("Phrase ou code de secours incorrect."));
    }

    public static String nom(String ident, String objet, byte[] k) throws Erreur {
        try {
            return new String(desenvelopper(hkdf(k, "nom-coffre"), new JSONObject(objet).getString("nom"),
                    utf8("coffre:" + ident)), StandardCharsets.UTF_8);
        } catch (Exception e) {
            throw new Erreur(T.t("Nom du coffre illisible."));
        }
    }

    // -- clé d'un coffre ouvert ------------------------------------------------------
    public static final class Cle {
        final byte[] contenu, noms, meta;

        public Cle(byte[] k) throws Erreur {
            if (k == null || k.length != 32) throw new Erreur(T.t("Clé de coffre invalide."));
            contenu = hkdf(k, "contenu");
            noms = hkdf(k, "noms");
            meta = hkdf(k, "meta");
        }

        public String ident(String chemin) {
            byte[] d = Arrays.copyOf(hmac(noms, utf8(normaliser(chemin))), 20);
            String t = base32(d).toLowerCase(java.util.Locale.ROOT);
            return t.substring(0, 2) + "/" + t;
        }

        public String chiffrerMeta(String ident, JSONObject m) throws Erreur {
            byte[] n = hasard(12);
            return b64(concat(n, gcm(true, meta, n, utf8(m.toString()), utf8("meta:" + ident))));
        }

        public JSONObject dechiffrerMeta(String ident, String s) throws Erreur {
            JSONObject m;
            try {
                byte[] d = deb64(s);
                m = new JSONObject(new String(gcm(false, meta, Arrays.copyOfRange(d, 0, 12),
                        Arrays.copyOfRange(d, 12, d.length), utf8("meta:" + ident)), StandardCharsets.UTF_8));
            } catch (Exception e) {
                throw new Erreur(T.t("Méta illisible ou modifiée."));
            }
            if (!ident(m.optString("c", "")).equals(ident)) throw new Erreur(T.t("Méta déplacée."));
            return m;
        }

        /** Chiffre « source » dans « destination ». */
        public void chiffrer(File source, File destination, String ident) throws IOException {
            byte[] fk = hasard(32);
            byte[] n = hasard(12);
            byte[] prefixe = hasard(7);
            byte[] enveloppe = gcm(true, contenu, n, fk, concat(MAGIQUE, utf8(ident)));
            long longueur = source.length();
            long total = padme(8 + longueur);
            long lus = 0;
            InputStream in = new FileInputStream(source);
            OutputStream out = new FileOutputStream(destination);
            try {
                out.write(concat(MAGIQUE, n, enveloppe, prefixe));
                long morceaux = (total + MORCEAU - 1) / MORCEAU;
                byte[] clair = new byte[MORCEAU];
                long pos = 0;  // position dans le texte clair rempli (longueur + fichier + zéros)
                for (long i = 0; i < morceaux; i++) {
                    int taille = (int) Math.min(MORCEAU, total - pos);
                    int rempli = 0;
                    while (rempli < taille) {
                        long p = pos + rempli;
                        if (p < 8) {
                            clair[rempli++] = (byte) (longueur >>> (8 * (7 - p)));
                        } else if (p - 8 < longueur) {
                            int voulu = (int) Math.min(taille - rempli, longueur - (p - 8));
                            int lu = in.read(clair, rempli, voulu);
                            if (lu <= 0) throw new Erreur(T.t("Le fichier a changé pendant le chiffrement."));
                            rempli += lu;
                            lus += lu;
                        } else {
                            clair[rempli++] = 0;
                        }
                    }
                    boolean dernier = i == morceaux - 1;
                    out.write(gcm(true, fk, nonce(prefixe, i, dernier), Arrays.copyOf(clair, taille), null));
                    pos += taille;
                    if (SyncDossier.arreter) throw new IOException("arrêt demandé");
                }
                if (lus != longueur || in.read() != -1)
                    throw new Erreur(T.t("Le fichier a changé pendant le chiffrement."));
            } finally {
                in.close();
                out.close();
            }
        }

        /** Clé propre à ce fichier (pour un lien de partage : mise après « # »). */
        public byte[] cleFichier(File source, String ident) throws IOException {
            byte[] e = new byte[ENTETE];
            InputStream in = new FileInputStream(source);
            try {
                if (lireTout(in, e) != ENTETE || !Arrays.equals(Arrays.copyOf(e, 4), MAGIQUE))
                    throw new Erreur(T.t("Fichier de coffre invalide."));
            } finally {
                in.close();
            }
            try {
                return gcm(false, contenu, Arrays.copyOfRange(e, 4, 16), Arrays.copyOfRange(e, 16, 64),
                        concat(MAGIQUE, utf8(ident)));
            } catch (Erreur x) {
                throw new Erreur(T.t("Fichier de coffre modifié ou déplacé."));
            }
        }

        public void dechiffrer(File source, File destination, String ident) throws IOException {
            dechiffrerAvecCle(source, destination, cleFichier(source, ident));
        }
    }

    static byte[] nonce(byte[] prefixe, long i, boolean dernier) {
        return new byte[]{prefixe[0], prefixe[1], prefixe[2], prefixe[3], prefixe[4], prefixe[5], prefixe[6],
                (byte) (i >>> 24), (byte) (i >>> 16), (byte) (i >>> 8), (byte) i, (byte) (dernier ? 1 : 0)};
    }

    static int lireTout(InputStream in, byte[] b) throws IOException {
        int n = 0;
        while (n < b.length) {
            int lu = in.read(b, n, b.length - n);
            if (lu < 0) break;
            n += lu;
        }
        return n;
    }

    public static void dechiffrerAvecCle(File source, File destination, byte[] fk) throws IOException {
        InputStream in = new FileInputStream(source);
        OutputStream out = new FileOutputStream(destination);
        try {
            byte[] e = new byte[ENTETE];
            if (lireTout(in, e) != ENTETE || !Arrays.equals(Arrays.copyOf(e, 4), MAGIQUE))
                throw new Erreur(T.t("Fichier de coffre invalide."));
            byte[] prefixe = Arrays.copyOfRange(e, 64, 71);
            byte[] bloc = new byte[MORCEAU + 16], suivant = new byte[MORCEAU + 16];
            int nb = lireTout(in, bloc);
            long reste = -1;
            for (long i = 0; ; i++) {
                int ns = lireTout(in, suivant);
                boolean dernier = ns == 0;
                byte[] clair;
                try {
                    clair = gcm(false, fk, nonce(prefixe, i, dernier), Arrays.copyOf(bloc, nb), null);
                } catch (Erreur x) {
                    throw new Erreur(T.t("Fichier de coffre abîmé ou modifié."));
                }
                int debut = 0;
                if (i == 0) {
                    if (clair.length < 8) throw new Erreur(T.t("Fichier de coffre invalide."));
                    reste = 0;
                    for (int j = 0; j < 8; j++) reste = (reste << 8) | (clair[j] & 0xff);
                    debut = 8;
                }
                int n = (int) Math.min(reste, clair.length - debut);
                out.write(clair, debut, n);
                reste -= n;
                if (dernier) break;
                byte[] c = bloc; bloc = suivant; suivant = c;
                nb = ns;
            }
            if (reste != 0) throw new Erreur(T.t("Fichier de coffre tronqué."));
        } finally {
            in.close();
            out.close();
        }
    }

    static String sha256(File f) throws IOException {
        return SyncDossier.empreinte(f);
    }

    static String hex(byte[] d) {
        StringBuilder s = new StringBuilder();
        for (byte b : d) s.append(String.format("%02x", b & 0xff));
        return s.toString();
    }

    static byte[] sha256(byte[] d) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(d);
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException(e);
        }
    }
}
