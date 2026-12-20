package io.github.syncmaison.android;

import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.Arrays;
import java.util.Base64;

import javax.crypto.Cipher;
import javax.crypto.Mac;
import javax.crypto.SecretKeyFactory;
import javax.crypto.spec.IvParameterSpec;
import javax.crypto.spec.PBEKeySpec;
import javax.crypto.spec.SecretKeySpec;

/**
 * Chiffrement « Fernet », identique à celui des PC (Python cryptography) :
 * la même phrase secrète donne la même clé, donc le téléphone lit ce que les PC écrivent.
 */
public class Fernet {
    private final byte[] signature = new byte[16];
    private final byte[] chiffrement = new byte[16];

    public Fernet(byte[] cle32) {
        System.arraycopy(cle32, 0, signature, 0, 16);
        System.arraycopy(cle32, 16, chiffrement, 0, 16);
    }

    /** Même dérivation que les PC : PBKDF2-SHA256, sel « syncmaison-wifi-v1 », 600 000 tours. */
    public static byte[] deriver(String phrase) throws GeneralSecurityException {
        PBEKeySpec spec = new PBEKeySpec(phrase.toCharArray(), "syncmaison-wifi-v1".getBytes(StandardCharsets.UTF_8),
                600_000, 256);
        return SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256").generateSecret(spec).getEncoded();
    }

    private byte[] hmac(byte[] donnees, int longueur) throws GeneralSecurityException {
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(signature, "HmacSHA256"));
        mac.update(donnees, 0, longueur);
        return mac.doFinal();
    }

    public String chiffrer(byte[] clair) throws GeneralSecurityException {
        byte[] iv = new byte[16];
        new SecureRandom().nextBytes(iv);
        Cipher c = Cipher.getInstance("AES/CBC/PKCS5Padding");
        c.init(Cipher.ENCRYPT_MODE, new SecretKeySpec(chiffrement, "AES"), new IvParameterSpec(iv));
        byte[] chiffre = c.doFinal(clair);
        ByteBuffer b = ByteBuffer.allocate(1 + 8 + 16 + chiffre.length + 32);
        b.put((byte) 0x80).putLong(System.currentTimeMillis() / 1000).put(iv).put(chiffre);
        b.put(hmac(b.array(), b.position()));
        return Base64.getUrlEncoder().encodeToString(b.array());
    }

    public byte[] dechiffrer(String jeton) throws GeneralSecurityException {
        byte[] t;
        try {
            t = Base64.getUrlDecoder().decode(jeton.trim());
        } catch (IllegalArgumentException e) {
            throw new GeneralSecurityException("jeton illisible");
        }
        if (t.length < 1 + 8 + 16 + 16 + 32 || t[0] != (byte) 0x80) throw new GeneralSecurityException("jeton invalide");
        byte[] attendu = hmac(t, t.length - 32);
        if (!MessageDigest.isEqual(attendu, Arrays.copyOfRange(t, t.length - 32, t.length)))
            throw new GeneralSecurityException("mauvaise phrase secrète");
        Cipher c = Cipher.getInstance("AES/CBC/PKCS5Padding");
        c.init(Cipher.DECRYPT_MODE, new SecretKeySpec(chiffrement, "AES"), new IvParameterSpec(t, 9, 16));
        return c.doFinal(t, 25, t.length - 25 - 32);
    }

    public static String sha256Debut(String texte, int n) {
        try {
            byte[] h = MessageDigest.getInstance("SHA-256").digest(texte.getBytes(StandardCharsets.UTF_8));
            StringBuilder s = new StringBuilder();
            for (byte x : h) s.append(String.format("%02x", x & 0xff));
            return s.substring(0, n);
        } catch (GeneralSecurityException e) {
            throw new RuntimeException(e);
        }
    }
}
