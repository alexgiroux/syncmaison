package io.github.syncmaison.android;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.IOException;
import java.math.BigInteger;
import java.security.AlgorithmParameters;
import java.security.GeneralSecurityException;
import java.security.KeyFactory;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.SecureRandom;
import java.security.interfaces.ECPrivateKey;
import java.security.interfaces.ECPublicKey;
import java.security.spec.ECGenParameterSpec;
import java.security.spec.ECParameterSpec;
import java.security.spec.ECPoint;
import java.security.spec.ECPrivateKeySpec;
import java.security.spec.ECPublicKeySpec;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

import javax.crypto.KeyAgreement;

/**
 * Chiffrement complet d'un utilisateur : même format que profil.py du PC.
 *
 * - Clé K de l'utilisateur (32 octets) ; chaque dossier a sa sous-clé HKDF(K, « dossier:<nom> »).
 * - Clé de secours de 64 lettres et chiffres : chiffre K (scrypt + AES-256-GCM) dans « profil/cle ».
 * - Chaque appareil a sa paire de clés P-256. Un nouvel appareil dépose « profil/demande-<id> » ; un appareil
 *   déjà approuvé compare le code à 6 chiffres puis dépose « profil/acces-<id> » (ECDH + HKDF + AES-GCM).
 */
final class Profil {
    static final String ALPHABET_SECOURS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
    static final int LONGUEUR_SECOURS = 64;
    static int scryptN = 1 << 15;
    static final String NOM_CLE = "profil";
    static final String NOM_PRIVEE = "profil-appareil";
    private static final SecureRandom HASARD = new SecureRandom();

    /** Où cet appareil garde K et sa clé privée (Keystore d'Android sur le téléphone). */
    interface Trousseau {
        byte[] lire(String nom);

        void garder(String nom, byte[] valeur) throws IOException;
    }

    static class Erreur extends IOException {
        Erreur(String message) {
            super(message);
        }
    }

    private Profil() {
    }

    static String identAppareil(String nom) {
        return Coffre.base32(Coffre.sha256(Coffre.utf8(nom))).toLowerCase(Locale.ROOT).substring(0, 26);
    }

    static byte[] cleDossier(byte[] k, String dossier) {
        return Coffre.hkdf(k, "dossier:" + dossier);
    }

    /** HKDF-SHA256 avec un « info » binaire (même sel que les coffres). */
    static byte[] hkdf(byte[] cle, byte[] info) {
        byte[] prk = Coffre.hmac(Coffre.SEL_HKDF, cle);
        return Coffre.hmac(prk, Coffre.concat(info, new byte[]{1}));
    }

    // -- clé de secours -----------------------------------------------------------
    static String nouvelleCleSecours() {
        while (true) {
            StringBuilder s = new StringBuilder();
            for (int i = 0; i < LONGUEUR_SECOURS; i++)
                s.append(ALPHABET_SECOURS.charAt(HASARD.nextInt(ALPHABET_SECOURS.length())));
            String c = s.toString();
            if (c.matches(".*[0-9].*") && c.matches(".*[A-Z].*")) return c;
        }
    }

    static String afficherSecours(String c) {
        StringBuilder s = new StringBuilder();
        for (int i = 0; i < c.length(); i += 8) {
            if (i > 0) s.append('-');
            s.append(c, i, Math.min(c.length(), i + 8));
        }
        return s.toString();
    }

    static String normaliserSecours(String texte) {
        StringBuilder s = new StringBuilder();
        for (char c : texte.toUpperCase(Locale.ROOT).toCharArray()) if (Character.isLetterOrDigit(c)) s.append(c);
        return s.toString();
    }

    static String validerSecours(String texte) throws Erreur {
        String t = normaliserSecours(texte);
        boolean chiffre = false, lettre = false;
        for (char c : t.toCharArray()) {
            chiffre |= Character.isDigit(c);
            lettre |= Character.isLetter(c);
        }
        if (t.length() < 50 || !chiffre || !lettre)
            throw new Erreur(T.t("La clé de secours doit avoir au moins 50 lettres et chiffres."));
        return t;
    }

    private static byte[] kekSecours(String secours, byte[] sel, int n, int r, int p) throws Erreur {
        return Coffre.scrypt(Coffre.utf8(Coffre.normaliser(validerSecours(secours))), sel, n, r, p, 32);
    }

    static byte[] objetSecours(byte[] k, String secours, String utilisateur) throws IOException {
        byte[] sel = Coffre.hasard(16);
        try {
            JSONObject kdf = new JSONObject().put("algo", "scrypt").put("n", scryptN).put("r", 8).put("p", 1)
                    .put("sel", Coffre.b64(sel));
            String cle = Coffre.envelopper(kekSecours(secours, sel, scryptN, 8, 1), k, Coffre.utf8("profil:" + utilisateur));
            return Coffre.utf8(new JSONObject().put("v", 1).put("kdf", kdf).put("cle", cle).toString());
        } catch (JSONException e) {
            throw new IOException(e);
        }
    }

    static byte[] ouvrirSecours(byte[] objet, String secours, String utilisateur) throws Erreur {
        JSONObject o, p;
        try {
            o = new JSONObject(new String(objet, java.nio.charset.StandardCharsets.UTF_8));
            p = o.getJSONObject("kdf");
        } catch (JSONException e) {
            throw new Erreur(T.t("Réglages de chiffrement inconnus."));
        }
        int n = p.optInt("n"), r = p.optInt("r"), pp = p.optInt("p");
        if (!"scrypt".equals(p.optString("algo")) || n > (1 << 20) || r > 16 || pp > 4 || n < 2)
            throw new Erreur(T.t("Réglages de chiffrement inconnus."));
        byte[] kek = kekSecours(secours, Coffre.deb64(p.optString("sel")), n, r, pp);
        try {
            return Coffre.desenvelopper(kek, o.optString("cle"), Coffre.utf8("profil:" + utilisateur));
        } catch (Coffre.Erreur e) {
            throw new Erreur(T.t("Clé de secours incorrecte."));
        }
    }

    // -- clés des appareils (P-256) --------------------------------------------------
    static ECParameterSpec courbe() throws GeneralSecurityException {
        AlgorithmParameters a = AlgorithmParameters.getInstance("EC");
        a.init(new ECGenParameterSpec("secp256r1"));
        return a.getParameterSpec(ECParameterSpec.class);
    }

    private static byte[] octets32(BigInteger v) {
        byte[] b = v.toByteArray();
        if (b.length == 32) return b;
        byte[] r = new byte[32];
        if (b.length > 32) System.arraycopy(b, b.length - 32, r, 0, 32);
        else System.arraycopy(b, 0, r, 32 - b.length, b.length);
        return r;
    }

    static byte[] point(ECPublicKey cle) {
        ECPoint w = cle.getW();
        return Coffre.concat(new byte[]{4}, octets32(w.getAffineX()), octets32(w.getAffineY()));
    }

    static ECPublicKey publique(byte[] point) throws GeneralSecurityException {
        if (point.length != 65 || point[0] != 4) throw new GeneralSecurityException("point");
        ECPoint w = new ECPoint(new BigInteger(1, Arrays.copyOfRange(point, 1, 33)),
                new BigInteger(1, Arrays.copyOfRange(point, 33, 65)));
        return (ECPublicKey) KeyFactory.getInstance("EC").generatePublic(new ECPublicKeySpec(w, courbe()));
    }

    /** {privée, publique} de cet appareil ; créée la première fois. */
    static Object[] paireAppareil(Trousseau t) throws IOException {
        try {
            byte[] brut = t.lire(NOM_PRIVEE);
            byte[] pub = t.lire(NOM_PRIVEE + "-pub");
            if (brut == null || pub == null) {
                KeyPairGenerator g = KeyPairGenerator.getInstance("EC");
                g.initialize(new ECGenParameterSpec("secp256r1"), HASARD);
                KeyPair kp = g.generateKeyPair();
                brut = octets32(((ECPrivateKey) kp.getPrivate()).getS());
                pub = point((ECPublicKey) kp.getPublic());
                t.garder(NOM_PRIVEE, brut);
                t.garder(NOM_PRIVEE + "-pub", pub);
            }
            ECPrivateKey priv = (ECPrivateKey) KeyFactory.getInstance("EC")
                    .generatePrivate(new ECPrivateKeySpec(new BigInteger(1, brut), courbe()));
            return new Object[]{priv, pub};
        } catch (GeneralSecurityException e) {
            throw new IOException(e);
        }
    }

    /** 6 chiffres affichés sur le nouvel appareil ET sur celui qui approuve. */
    static String code(byte[] pub) {
        byte[] h = Coffre.sha256(Coffre.concat(Coffre.utf8("syncmaison-code:"), pub));
        long n = (((h[0] & 0xffL) << 24) | ((h[1] & 0xffL) << 16) | ((h[2] & 0xffL) << 8) | (h[3] & 0xffL)) % 1000000;
        return String.format(Locale.ROOT, "%03d %03d", n / 1000, n % 1000);
    }

    private static byte[] ecdh(ECPrivateKey priv, ECPublicKey autre) throws GeneralSecurityException {
        KeyAgreement a = KeyAgreement.getInstance("ECDH");
        a.init(priv);
        a.doPhase(autre, true);
        return a.generateSecret();
    }

    private static byte[] kek(byte[] partage, byte[] eph, byte[] pub, String appareil) {
        return hkdf(partage, Coffre.concat(Coffre.utf8("profil-appareil:" + appareil), eph, pub));
    }

    static JSONObject envelopperPour(byte[] k, byte[] pub, String appareil) throws IOException {
        try {
            KeyPairGenerator g = KeyPairGenerator.getInstance("EC");
            g.initialize(new ECGenParameterSpec("secp256r1"), HASARD);
            KeyPair eph = g.generateKeyPair();
            byte[] e = point((ECPublicKey) eph.getPublic());
            byte[] cle = kek(ecdh((ECPrivateKey) eph.getPrivate(), publique(pub)), e, pub, appareil);
            byte[] n = Coffre.hasard(12);
            return new JSONObject().put("v", 1).put("eph", Coffre.b64(e))
                    .put("cle", Coffre.b64(Coffre.concat(n, Coffre.gcm(true, cle, n, k, Coffre.utf8(appareil)))));
        } catch (GeneralSecurityException | JSONException x) {
            throw new IOException(x);
        }
    }

    static byte[] desenvelopper(JSONObject o, String appareil, Trousseau t) throws IOException {
        Object[] paire = paireAppareil(t);
        try {
            byte[] e = Coffre.deb64(o.optString("eph"));
            byte[] cle = kek(ecdh((ECPrivateKey) paire[0], publique(e)), e, (byte[]) paire[1], appareil);
            byte[] d = Coffre.deb64(o.optString("cle"));
            if (d.length < 28) throw new Erreur("tag");
            return Coffre.gcm(false, cle, Arrays.copyOf(d, 12), Arrays.copyOfRange(d, 12, d.length), Coffre.utf8(appareil));
        } catch (GeneralSecurityException x) {
            throw new IOException(x);
        }
    }

    // -- avec le serveur ---------------------------------------------------------------
    private static Map<String, Api.Objet> objets(Api api) {
        try {
            return api.objets("profil");
        } catch (IOException e) {
            return new HashMap<>();
        }
    }

    private static JSONObject json(byte[] b) {
        try {
            return new JSONObject(b == null || b.length == 0 ? "{}" : new String(b, java.nio.charset.StandardCharsets.UTF_8));
        } catch (JSONException e) {
            return new JSONObject();
        }
    }

    /** Ce nouvel appareil demande la clé. Rend le code à comparer sur l'appareil qui approuve. */
    static String demanderAcces(Api api, Trousseau t, String appareil) throws IOException {
        byte[] pub = (byte[]) paireAppareil(t)[1];
        String cle = "demande-" + identAppareil(appareil);
        Api.Objet o = objets(api).get(cle);
        if (o == null || !Coffre.b64(pub).equals(json(o.contenu).optString("pub"))) {
            try {
                api.ecrireObjet("profil", cle, o != null ? o.version : 0, Coffre.utf8(new JSONObject()
                        .put("appareil", appareil).put("pub", Coffre.b64(pub))
                        .put("quand", System.currentTimeMillis() / 1000.0).toString()));
            } catch (JSONException e) {
                throw new IOException(e);
            } catch (Api.Conflit e) {
                throw new IOException(e.getMessage());
            }
        }
        return code(pub);
    }

    /** La clé a-t-elle été donnée à cet appareil ? Si oui, elle est gardée dans le trousseau. */
    static byte[] recupererAcces(Api api, Trousseau t, String appareil) throws IOException {
        Api.Objet o = objets(api).get("acces-" + identAppareil(appareil));
        if (o == null) return null;
        JSONObject d = json(o.contenu);
        if (d.optBoolean("refuse")) throw new Erreur(T.t("L'accès a été refusé par un de tes appareils."));
        byte[] k;
        try {
            k = desenvelopper(d, appareil, t);
        } catch (IOException e) {
            return null;  // donnée pour une autre clé de cet appareil (réinstallé) : il faut redemander
        }
        t.garder(NOM_CLE, k);
        return k;
    }

    /** Une demande d'accès d'un autre appareil. */
    static final class Demande {
        final String cle, appareil, code;
        final byte[] pub;

        Demande(String cle, String appareil, String code, byte[] pub) {
            this.cle = cle;
            this.appareil = appareil;
            this.code = code;
            this.pub = pub;
        }
    }

    static List<Demande> demandes(Api api, String moi) {
        Map<String, Api.Objet> objs = objets(api);
        List<Demande> l = new ArrayList<>();
        for (Map.Entry<String, Api.Objet> e : objs.entrySet()) {
            if (!e.getKey().startsWith("demande-")) continue;
            JSONObject d = json(e.getValue().contenu);
            String appareil = d.optString("appareil");
            byte[] pub;
            try {
                pub = Coffre.deb64(d.optString("pub"));
            } catch (IllegalArgumentException x) {
                continue;
            }
            if (pub.length != 65 || appareil.equals(moi) || !appareil.equals(e.getValue().appareil)) continue;
            String id = e.getKey().substring(8);
            Api.Objet acces = objs.get("acces-" + id);
            if (acces != null && acces.version > e.getValue().version) continue;  // déjà réglée
            l.add(new Demande(id, appareil, code(pub), pub));
        }
        return l;
    }

    static void repondre(Api api, byte[] k, Demande d, boolean accepter) throws IOException {
        String cle = "acces-" + d.cle;
        Api.Objet o = objets(api).get(cle);
        try {
            JSONObject contenu = accepter ? envelopperPour(k, d.pub, d.appareil) : new JSONObject().put("refuse", true);
            api.ecrireObjet("profil", cle, o != null ? o.version : 0, Coffre.utf8(contenu.toString()));
        } catch (JSONException e) {
            throw new IOException(e);
        } catch (Api.Conflit e) {
            throw new IOException(e.getMessage());
        }
    }

    /** Active le chiffrement complet. Rend la clé de secours (null si une clé existait déjà). */
    static String activer(Api api, Trousseau t, String utilisateur) throws IOException {
        String secours = preparerCle(api, t, utilisateur);
        api.reglerChiffrement(true);
        return secours;
    }

    /** Remplace la clé de secours (l'ancienne ne marche plus). Il faut la clé de l'utilisateur ici. */
    static String nouvelleSecours(Api api, Trousseau t, String utilisateur) throws IOException {
        byte[] k = t.lire(NOM_CLE);
        if (k == null) throw new Erreur(T.t("Ce téléphone attend d'être approuvé par un de tes appareils."));
        String secours = nouvelleCleSecours();
        Api.Objet o = objets(api).get("cle");
        try {
            api.ecrireObjet("profil", "cle", o != null ? o.version : 0, objetSecours(k, secours, utilisateur));
        } catch (Api.Conflit e) {
            throw new IOException(e.getMessage());
        }
        return secours;
    }

    /** Crée la clé de l'utilisateur et « profil/cle » si besoin. Rend la nouvelle clé de secours (ou null). */
    static String preparerCle(Api api, Trousseau t, String utilisateur) throws IOException {
        JSONObject etat = api.chiffrement();
        if (etat.optBoolean("actif") && t.lire(NOM_CLE) != null) return null;
        byte[] k = etat.optBoolean("cle") ? t.lire(NOM_CLE) : null;
        if (etat.optBoolean("cle") && k == null)
            throw new Erreur(T.t("Cet appareil n'a pas ta clé : utilise d'abord ta clé de secours."));
        String secours = null;
        if (k == null) {
            k = Coffre.hasard(32);
            secours = nouvelleCleSecours();
            Api.Objet o = objets(api).get("cle");
            try {
                api.ecrireObjet("profil", "cle", o != null ? o.version : 0, objetSecours(k, secours, utilisateur));
            } catch (Api.Conflit e) {
                throw new IOException(e.getMessage());
            }
            t.garder(NOM_CLE, k);
        }
        return secours;
    }

    static byte[] ouvrirAvecSecours(Api api, Trousseau t, String secours, String utilisateur) throws IOException {
        Api.Objet o = objets(api).get("cle");
        if (o == null) throw new Erreur(T.t("Aucune clé de secours sur le serveur."));
        byte[] k = ouvrirSecours(o.contenu, secours, utilisateur);
        t.garder(NOM_CLE, k);
        return k;
    }

    /** Recopie dans le nouveau mode les fichiers qui n'y sont pas encore. Rend {copiés, restants}. */
    static int[] migrer(Api api, byte[] k, String dossier, boolean versChiffre, File tmp) throws IOException {
        ApiCoffre ac = new ApiCoffre(api, new Coffre.Cle(cleDossier(k, dossier)), tmp);
        Map<String, JSONObject> clairs = new HashMap<>(), chiffres = new HashMap<>();
        org.json.JSONArray l = api.changements(dossier, 0).optJSONArray("entrees");
        for (int i = 0; l != null && i < l.length(); i++) {
            JSONObject e = l.optJSONObject(i);
            if (e.optString("meta", "").isEmpty() && !e.optBoolean("supprime")) clairs.put(e.optString("chemin"), e);
        }
        l = ac.changements(dossier, 0).optJSONArray("entrees");
        for (int i = 0; l != null && i < l.length(); i++) {
            JSONObject e = l.optJSONObject(i);
            if (!e.optBoolean("supprime")) chiffres.put(e.optString("chemin"), e);
        }
        Map<String, JSONObject> source = versChiffre ? clairs : chiffres, cible = versChiffre ? chiffres : clairs;
        int copies = 0, restants = 0;
        if (!tmp.isDirectory()) tmp.mkdirs();
        for (Map.Entry<String, JSONObject> e : source.entrySet()) {
            if (cible.containsKey(e.getKey())) continue;
            File f = new File(tmp, "migr-" + Coffre.hex(Coffre.hasard(6)));
            String hash = e.getValue().optString("hash");
            double mtime = e.getValue().isNull("mtime") ? Double.NaN : e.getValue().optDouble("mtime", Double.NaN);
            try {
                if (versChiffre) {
                    api.telecharger(dossier, e.getKey(), f);
                    if (!Coffre.sha256(f).equals(hash)) throw new Erreur("empreinte");
                    ac.envoyer(dossier, e.getKey(), f, 0, hash, mtime);
                } else {
                    ac.telecharger(dossier, e.getKey(), f, null);
                    if (!Coffre.sha256(f).equals(hash)) throw new Erreur("empreinte");
                    api.envoyer(dossier, e.getKey(), f, 0, hash, mtime, null, false);
                }
                copies++;
            } catch (Exception x) {
                restants++;
            } finally {
                f.delete();
            }
        }
        return new int[]{copies, restants};
    }
}
