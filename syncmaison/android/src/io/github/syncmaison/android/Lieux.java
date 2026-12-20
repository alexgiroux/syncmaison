package io.github.syncmaison.android;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.zip.GZIPInputStream;

/** Pays et région les plus proches d'une position, sans Internet (mêmes données et calcul que tri.py du Pi). */
final class Lieux {
    private final Map<Long, List<Object[]>> grille = new HashMap<>();
    private final JSONObject pays, regions;

    Lieux(InputStream lieuxCsvGz, String paysJson, String regionsJson) throws IOException {
        try {
            pays = new JSONObject(paysJson);
            regions = new JSONObject(regionsJson);
        } catch (org.json.JSONException e) {
            throw new IOException(e);
        }
        BufferedReader in = new BufferedReader(new InputStreamReader(new GZIPInputStream(lieuxCsvGz), StandardCharsets.UTF_8));
        try {
            String ligne;
            while ((ligne = in.readLine()) != null) {
                List<String> c = champs(ligne);
                if (c.size() < 4) continue;
                double lat = Double.parseDouble(c.get(0)), lon = Double.parseDouble(c.get(1));
                long cle = cle((int) Math.floor(lat), (int) Math.floor(lon));
                List<Object[]> l = grille.get(cle);
                if (l == null) grille.put(cle, l = new ArrayList<>());
                l.add(new Object[]{lat, lon, c.get(2), c.get(3)});
            }
        } finally {
            in.close();
        }
    }

    private static long cle(int lat, int lon) {
        return ((long) lat << 32) ^ (lon & 0xffffffffL);
    }

    /** Une ligne CSV simple (guillemets possibles). */
    static List<String> champs(String ligne) {
        List<String> r = new ArrayList<>();
        StringBuilder s = new StringBuilder();
        boolean guillemets = false;
        for (int i = 0; i < ligne.length(); i++) {
            char ch = ligne.charAt(i);
            if (ch == '"') {
                if (guillemets && i + 1 < ligne.length() && ligne.charAt(i + 1) == '"') {
                    s.append('"');
                    i++;
                } else guillemets = !guillemets;
            } else if (ch == ',' && !guillemets) {
                r.add(s.toString());
                s.setLength(0);
            } else s.append(ch);
        }
        r.add(s.toString());
        return r;
    }

    static String propre(String nom) {
        String s = nom.replace("/", "-").replace("\\", "-");
        int a = 0, b = s.length();
        while (a < b && (s.charAt(a) == ' ' || s.charAt(a) == '.')) a++;
        while (b > a && (s.charAt(b - 1) == ' ' || s.charAt(b - 1) == '.')) b--;
        s = s.substring(a, b);
        return s.isEmpty() ? "Inconnu" : s;
    }

    /** {pays en français, région} ou null si rien à moins d'environ 500 km. */
    String[] trouver(double lat, double lon) {
        Object[] meilleur = null;
        double distance = Double.POSITIVE_INFINITY;
        int cl = (int) Math.floor(lat), cg = (int) Math.floor(lon);
        double coslat = Math.max(Math.cos(Math.toRadians(lat)), 0.01);
        for (int anneau = 0; anneau < 6; anneau++) {
            for (int dl = -anneau; dl <= anneau; dl++) {
                for (int dg = -anneau; dg <= anneau; dg++) {
                    if (Math.max(Math.abs(dl), Math.abs(dg)) != anneau) continue;
                    int g = Math.floorMod(cg + dg + 180, 360) - 180;
                    List<Object[]> l = grille.get(cle(cl + dl, g));
                    if (l == null) continue;
                    for (Object[] p : l) {
                        double dlon = mod((Double) p[1] - lon + 180, 360) - 180;
                        double d = Math.pow((Double) p[0] - lat, 2) + Math.pow(dlon * coslat, 2);
                        if (d < distance) {
                            meilleur = p;
                            distance = d;
                        }
                    }
                }
            }
            if (meilleur != null && Math.sqrt(distance) <= anneau * coslat) break;
        }
        if (meilleur == null) return null;
        String region = (String) meilleur[2], cc = (String) meilleur[3];
        region = regions.optString(cc + "|" + region, region);
        return new String[]{propre(pays.optString(cc, cc)), region.isEmpty() ? "" : propre(region)};
    }

    private static double mod(double a, double b) {
        double r = a % b;
        return r < 0 ? r + b : r;
    }
}
