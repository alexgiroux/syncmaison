package io.github.syncmaison.android;

import android.content.Context;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.Iterator;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Traductions : le texte français sert de clé (android/langues/<code>.json, copié dans Langues.java à la construction).
 *  Une clé peut contenir {} pour une partie qui change ; la traduction utilise {} dans l'ordre, ou {0}, {1}… */
public final class T {
    private static Map<String, String> catalogue;
    private static List<Object[]> motifs;
    private static String code = "";

    private T() {}

    /** Langue choisie dans l'app (« langue » des réglages), sinon celle d'Android. */
    public static synchronized void init(Context c) {
        String l = "";
        try {
            l = c.getSharedPreferences("reglages", Context.MODE_PRIVATE).getString("langue", "");
        } catch (Exception ignore) { }
        choisir(l);
        CertificatMaison.init(c);  // même point d'entrée partout : activités, services, tuiles
    }

    public static synchronized String code() {
        if (catalogue == null) choisir("");
        return code;
    }

    public static synchronized void choisir(String langue) {
        if (langue == null || langue.isEmpty()) langue = Locale.getDefault().getLanguage();
        catalogue = new HashMap<>();
        motifs = new ArrayList<>();
        code = "fr";
        String json = Langues.json(langue);
        if (json == null) return;
        try {
            JSONObject o = new JSONObject(json);
            for (Iterator<String> it = o.keys(); it.hasNext(); ) {
                String k = it.next(), v = o.optString(k, "");
                if (v.isEmpty()) continue;
                catalogue.put(k, v);
                if (k.contains("{}")) {
                    StringBuilder rx = new StringBuilder();
                    String[] m = k.split("\\{\\}", -1);
                    for (int i = 0; i < m.length; i++) {
                        if (i > 0) rx.append("(.*?)");
                        rx.append(Pattern.quote(m[i]));
                    }
                    motifs.add(new Object[]{Pattern.compile(rx.toString(), Pattern.DOTALL), v, k.replace("{}", "")});
                }
            }
            // Les motifs les plus précis d'abord.
            java.util.Collections.sort(motifs, new java.util.Comparator<Object[]>() {
                @Override
                public int compare(Object[] a, Object[] b) {
                    return ((String) b[2]).length() - ((String) a[2]).length();
                }
            });
            code = langue;
        } catch (Exception ignore) { }
    }

    public static String t(String texte) {
        Map<String, String> cat;
        List<Object[]> mo;
        synchronized (T.class) {
            if (catalogue == null) choisir("");
            cat = catalogue;
            mo = motifs;
        }
        if (texte == null || cat.isEmpty()) return texte;
        String r = cat.get(texte);
        if (r != null) return r;
        for (Object[] m : mo) {
            Matcher x = ((Pattern) m[0]).matcher(texte);
            if (x.matches()) {
                String[] v = new String[x.groupCount()];
                for (int i = 0; i < v.length; i++) v[i] = x.group(i + 1);
                return remplir((String) m[1], v);
            }
        }
        return texte;
    }

    static String remplir(String trad, String[] v) {
        StringBuilder sb = new StringBuilder();
        Matcher m = Pattern.compile("\\{(\\d*)\\}").matcher(trad);
        int suivant = 0, fin = 0;
        while (m.find()) {
            sb.append(trad, fin, m.start());
            int n = m.group(1).isEmpty() ? suivant++ : Integer.parseInt(m.group(1));
            sb.append(n < v.length ? v[n] : "");
            fin = m.end();
        }
        return sb.append(trad.substring(fin)).toString();
    }
}
