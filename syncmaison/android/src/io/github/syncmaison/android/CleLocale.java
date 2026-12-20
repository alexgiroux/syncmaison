package io.github.syncmaison.android;

import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;

import java.security.KeyStore;
import java.util.Arrays;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/**
 * Garde les clés des coffres ouverts sur ce téléphone : chiffrées par une clé AES-256 du Keystore
 * d'Android (puce sécurisée quand le téléphone en a une ; elle ne peut pas être copiée hors de l'appareil).
 */
final class CleLocale {
    private static final String ALIAS = "syncmaison-coffres";

    private CleLocale() {
    }

    private static SecretKey cle() throws Exception {
        KeyStore ks = KeyStore.getInstance("AndroidKeyStore");
        ks.load(null);
        if (!ks.containsAlias(ALIAS)) {
            KeyGenerator g = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
            g.init(new KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                    .setKeySize(256).build());
            return g.generateKey();
        }
        return (SecretKey) ks.getKey(ALIAS, null);
    }

    static String garder(byte[] k, String ident) throws Exception {
        Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
        c.init(Cipher.ENCRYPT_MODE, cle());
        c.updateAAD(Coffre.utf8(ident));
        return Coffre.b64(Coffre.concat(c.getIV(), c.doFinal(k)));
    }

    static byte[] lire(String s, String ident) throws Exception {
        byte[] d = Coffre.deb64(s);
        Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
        c.init(Cipher.DECRYPT_MODE, cle(), new GCMParameterSpec(128, Arrays.copyOf(d, 12)));
        c.updateAAD(Coffre.utf8(ident));
        return c.doFinal(Arrays.copyOfRange(d, 12, d.length));
    }
}
