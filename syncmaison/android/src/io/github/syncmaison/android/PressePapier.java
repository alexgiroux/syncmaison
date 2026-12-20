package io.github.syncmaison.android;

import org.json.JSONObject;

import java.nio.charset.StandardCharsets;

/**
 * Presse-papier partagé avec les PC (même objet chiffré sur le Pi : « presse-papier/dernier »).
 * Le Pi ne voit que du texte chiffré avec la phrase secrète.
 */
public class PressePapier {
    public static final String ESPACE = "presse-papier", CLE = "dernier";
    public static final int TAILLE_MAX = 1024 * 1024;

    /** Ce qui vient d'arriver : texte + appareil d'origine. */
    public static final class Recu {
        public final String texte, de;
        public final double quand;

        Recu(String texte, String de, double quand) {
            this.texte = texte;
            this.de = de;
            this.quand = quand;
        }
    }

    public static String empreinte(String texte) {
        return Fernet.sha256Debut(texte, 64);
    }

    public static void envoyer(Api api, Fernet f, String appareil, String texte) throws Exception {
        if (texte == null || texte.isEmpty() || texte.getBytes(StandardCharsets.UTF_8).length > TAILLE_MAX)
            throw new IllegalArgumentException(T.t("Texte vide ou trop long."));
        byte[] jeton = f.chiffrer(new JSONObject().put("texte", texte).put("appareil", appareil)
                .put("quand", System.currentTimeMillis() / 1000.0).toString().getBytes(StandardCharsets.UTF_8))
                .getBytes(StandardCharsets.US_ASCII);
        long base = api.attendreObjet(ESPACE, CLE, -1, 0).optLong("version", 0);
        for (int essai = 0; ; essai++) {
            try {
                api.ecrireObjet(ESPACE, CLE, base, jeton);
                return;
            } catch (Api.Conflit c) {
                if (essai >= 2) throw c;
                base = api.attendreObjet(ESPACE, CLE, -1, 0).optLong("version", 0);
            }
        }
    }

    /** Le dernier texte copié sur un autre appareil, ou null. */
    public static Recu dernier(Api api, Fernet f, String appareil) throws Exception {
        return decoder(api.attendreObjet(ESPACE, CLE, -1, 0), f);
    }

    /** Déchiffre l'objet renvoyé par le Pi, ou null s'il est vide. */
    public static Recu decoder(JSONObject o, Fernet f) throws Exception {
        String c = o.optString("contenu", "");
        if (c.isEmpty()) return null;
        String jeton = new String(java.util.Base64.getDecoder().decode(c), StandardCharsets.US_ASCII);
        JSONObject d = new JSONObject(new String(f.dechiffrer(jeton), StandardCharsets.UTF_8));
        String texte = d.optString("texte", "");
        if (texte.isEmpty()) return null;
        return new Recu(texte, d.optString("appareil", ""), d.optDouble("quand", 0));
    }
}
