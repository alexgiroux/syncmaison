package io.github.syncmaison.android;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.UUID;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/**
 * Petit protocole du « partage de connexion » entre tes appareils, par Bluetooth.
 *
 * Le téléphone envoie un nombre au hasard ; l'autre appareil répond la commande
 * signée avec la clé tirée de la phrase secrète (personne d'autre ne peut
 * allumer ton partage). Le téléphone répond le nom et le mot de passe de son
 * point d'accès, chiffrés de la même façon que tes réseaux Wi-Fi.
 *
 *   téléphone : SYNCMAISON-PARTAGE 1 <hasard>
 *   appareil  : ALLUMER|ETEINDRE|INFO <signature>
 *   téléphone : OK <jeton Fernet {"ssid","mdp","actif","message"}>   ou   ERREUR <texte>
 */
public class Partage {
    public static final UUID SERVICE = UUID.fromString("5e1f0c2a-7b3d-4c8e-9a61-3d2b8f4e7a10");
    public static final String NOM_SERVICE = "SyncMaison partage";
    static final String ENTETE = "SYNCMAISON-PARTAGE 1";

    /** Ce que fait le téléphone pour une commande déjà vérifiée. */
    public interface Action {
        JSONObject executer(String commande) throws Exception;
    }

    static byte[] cleSignature(byte[] cle32) throws GeneralSecurityException {
        Mac m = Mac.getInstance("HmacSHA256");
        m.init(new SecretKeySpec(cle32, "HmacSHA256"));
        return m.doFinal("syncmaison-partage-v1".getBytes(StandardCharsets.UTF_8));
    }

    static String signer(byte[] cle32, String hasard, String commande) throws GeneralSecurityException {
        Mac m = Mac.getInstance("HmacSHA256");
        m.init(new SecretKeySpec(cleSignature(cle32), "HmacSHA256"));
        return hex(m.doFinal((hasard + " " + commande).getBytes(StandardCharsets.UTF_8)));
    }

    static String hex(byte[] b) {
        StringBuilder s = new StringBuilder();
        for (byte x : b) s.append(String.format("%02x", x & 0xff));
        return s.toString();
    }

    static String lireLigne(InputStream in) throws IOException {
        ByteArrayOutputStream b = new ByteArrayOutputStream();
        while (true) {
            int c = in.read();
            if (c < 0) throw new IOException(T.t("connexion coupée"));
            if (c == '\n') break;
            if (b.size() > 8192) throw new IOException(T.t("ligne trop longue"));
            b.write(c);
        }
        return new String(b.toByteArray(), StandardCharsets.UTF_8).trim();
    }

    static void ecrire(OutputStream out, String ligne) throws IOException {
        out.write((ligne.replace('\n', ' ') + "\n").getBytes(StandardCharsets.UTF_8));
        out.flush();
    }

    /** Côté téléphone : une connexion, une commande. */
    public static void servir(InputStream in, OutputStream out, byte[] cle32, Action action) throws IOException {
        byte[] h = new byte[16];
        new SecureRandom().nextBytes(h);
        String hasard = hex(h);
        ecrire(out, ENTETE + " " + hasard);
        String[] demande = lireLigne(in).split(" ");
        try {
            if (demande.length != 2) throw new IOException(T.t("demande invalide"));
            String commande = demande[0];
            if (!commande.equals("ALLUMER") && !commande.equals("ETEINDRE") && !commande.equals("INFO"))
                throw new IOException(T.t("commande inconnue"));
            String attendu = signer(cle32, hasard, commande);
            if (!MessageDigest.isEqual(attendu.getBytes(StandardCharsets.US_ASCII),
                    demande[1].getBytes(StandardCharsets.US_ASCII))) {
                ecrire(out, "ERREUR La phrase secrète n'est pas la même que sur le téléphone.");
                return;
            }
            JSONObject r = action.executer(commande);
            ecrire(out, "OK " + new Fernet(cle32).chiffrer(r.toString().getBytes(StandardCharsets.UTF_8)));
        } catch (Exception e) {
            String m = e.getMessage();
            ecrire(out, "ERREUR " + (m == null ? e.toString() : m));
        }
    }

    /** Côté tablette (ou PC) : envoie la commande, rend la réponse du téléphone. */
    public static JSONObject demander(InputStream in, OutputStream out, byte[] cle32, String commande)
            throws Exception {
        return demander(in, out, cle32, commande, new boolean[1]);
    }

    /** envoye[0] devient vrai dès que la commande est partie (il ne faut alors pas la renvoyer). */
    public static JSONObject demander(InputStream in, OutputStream out, byte[] cle32, String commande,
                                      boolean[] envoye) throws Exception {
        String entete = lireLigne(in);
        if (!entete.startsWith(ENTETE + " ")) throw new IOException(T.t("Ce n'est pas SyncMaison au bout du fil."));
        String hasard = entete.substring(ENTETE.length() + 1).trim();
        ecrire(out, commande + " " + signer(cle32, hasard, commande));
        envoye[0] = true;
        String r = lireLigne(in);
        if (r.startsWith("OK ")) {
            return new JSONObject(new String(new Fernet(cle32).dechiffrer(r.substring(3).trim()),
                    StandardCharsets.UTF_8));
        }
        throw new IOException(r.startsWith("ERREUR ") ? r.substring(7) : T.t("Réponse inattendue du téléphone."));
    }
}
