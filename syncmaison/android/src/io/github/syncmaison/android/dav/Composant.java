package io.github.syncmaison.android.dav;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Lecture/écriture des formats vCard et iCalendar (RFC 6350 / 5545) : des lignes « NOM;PARAM=x:valeur »
 * regroupées en BEGIN/END. On garde TOUTES les propriétés, même celles qu'Android ne connaît pas,
 * pour ne rien perdre quand on renvoie une fiche modifiée.
 */
public class Composant {
    public static final class Prop {
        public String groupe;  // « item1 » dans « item1.TEL » (vCard)
        public String nom;
        public final Map<String, List<String>> params = new LinkedHashMap<>();
        public String valeur;  // brute (échappements \, \; \n conservés)

        public Prop(String nom, String valeur) {
            this.nom = nom;
            this.valeur = valeur;
        }

        public String param(String p) {
            List<String> v = params.get(p.toUpperCase(Locale.ROOT));
            return v == null || v.isEmpty() ? null : v.get(0);
        }

        /** Tous les TYPE=, en minuscules (TYPE=HOME,VOICE et TYPE=home;TYPE=voice). */
        public List<String> types() {
            List<String> t = new ArrayList<>();
            List<String> v = params.get("TYPE");
            if (v != null) for (String x : v) for (String y : x.split(",")) t.add(y.trim().toLowerCase(Locale.ROOT));
            return t;
        }

        public Prop avec(String p, String v) {
            List<String> l = new ArrayList<>();
            l.add(v);
            params.put(p.toUpperCase(Locale.ROOT), l);
            return this;
        }

        /** Valeur texte sans échappements. */
        public String texte() {
            return deseq(valeur);
        }

        /** Morceaux séparés par « ; » (N, ADR, ORG), sans échappements. */
        public List<String> morceaux() {
            List<String> r = new ArrayList<>();
            StringBuilder b = new StringBuilder();
            for (int i = 0; i < valeur.length(); i++) {
                char c = valeur.charAt(i);
                if (c == '\\' && i + 1 < valeur.length()) {
                    b.append(c).append(valeur.charAt(++i));
                } else if (c == ';') {
                    r.add(deseq(b.toString()));
                    b.setLength(0);
                } else b.append(c);
            }
            r.add(deseq(b.toString()));
            return r;
        }
    }

    public String nom;
    public final List<Prop> props = new ArrayList<>();
    public final List<Composant> enfants = new ArrayList<>();

    public Composant(String nom) {
        this.nom = nom;
    }

    // -- accès ---------------------------------------------------------------------------
    public Prop prop(String nom) {
        for (Prop p : props) if (p.nom.equalsIgnoreCase(nom)) return p;
        return null;
    }

    public String texte(String nom) {
        Prop p = prop(nom);
        return p == null ? null : p.texte();
    }

    public List<Prop> toutes(String nom) {
        List<Prop> r = new ArrayList<>();
        for (Prop p : props) if (p.nom.equalsIgnoreCase(nom)) r.add(p);
        return r;
    }

    public void enlever(String... noms) {
        Iterator<Prop> it = props.iterator();
        while (it.hasNext()) {
            Prop p = it.next();
            for (String n : noms) if (p.nom.equalsIgnoreCase(n)) {
                it.remove();
                break;
            }
        }
    }

    public Prop ajouter(String nom, String valeurBrute) {
        Prop p = new Prop(nom, valeurBrute);
        props.add(p);
        return p;
    }

    public Prop ajouterTexte(String nom, String texte) {
        return ajouter(nom, eq(texte));
    }

    public void remplacerTexte(String nom, String texte) {
        Prop p = prop(nom);
        if (texte == null || texte.isEmpty()) {
            enlever(nom);
        } else if (p == null) {
            ajouterTexte(nom, texte);
        } else {
            p.valeur = eq(texte);
        }
    }

    public List<Composant> enfants(String nom) {
        List<Composant> r = new ArrayList<>();
        for (Composant c : enfants) if (c.nom.equalsIgnoreCase(nom)) r.add(c);
        return r;
    }

    // -- échappements --------------------------------------------------------------------
    public static String eq(String s) {
        if (s == null) return "";
        StringBuilder b = new StringBuilder();
        for (char c : s.toCharArray()) {
            if (c == '\\' || c == ';' || c == ',') b.append('\\').append(c);
            else if (c == '\n') b.append("\\n");
            else if (c != '\r') b.append(c);
        }
        return b.toString();
    }

    public static String deseq(String s) {
        if (s == null) return null;
        StringBuilder b = new StringBuilder();
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '\\' && i + 1 < s.length()) {
                char d = s.charAt(++i);
                b.append(d == 'n' || d == 'N' ? '\n' : d);
            } else b.append(c);
        }
        return b.toString();
    }

    public static String joindre(String... morceaux) {
        StringBuilder b = new StringBuilder();
        for (int i = 0; i < morceaux.length; i++) {
            if (i > 0) b.append(';');
            b.append(eq(morceaux[i]));
        }
        return b.toString();
    }

    // -- lecture -------------------------------------------------------------------------
    public static Composant lire(String texte) {
        // Déplier les lignes (une ligne qui commence par un espace continue la précédente).
        List<String> lignes = new ArrayList<>();
        for (String l : texte.split("\r?\n")) {
            if ((l.startsWith(" ") || l.startsWith("\t")) && !lignes.isEmpty()) {
                int d = lignes.size() - 1;
                lignes.set(d, lignes.get(d) + l.substring(1));
            } else if (!l.isEmpty()) lignes.add(l);
        }
        // vCard 2.1 : valeurs « quoted-printable » coupées par « = » en fin de ligne.
        List<Composant> pile = new ArrayList<>();
        Composant racine = null;
        for (String l : lignes) {
            Prop p = ligne(l);
            if (p == null) continue;
            if (p.nom.equalsIgnoreCase("BEGIN")) {
                Composant c = new Composant(p.valeur.toUpperCase(Locale.ROOT));
                if (pile.isEmpty()) racine = c;
                else pile.get(pile.size() - 1).enfants.add(c);
                pile.add(c);
            } else if (p.nom.equalsIgnoreCase("END")) {
                if (!pile.isEmpty()) pile.remove(pile.size() - 1);
            } else if (!pile.isEmpty()) {
                pile.get(pile.size() - 1).props.add(p);
            }
        }
        if (racine == null) throw new IllegalArgumentException("Pas de BEGIN: dans la fiche");
        return racine;
    }

    static Prop ligne(String l) {
        // Trouver le « : » qui n'est pas entre guillemets.
        boolean guillemets = false;
        int deuxPoints = -1;
        for (int i = 0; i < l.length(); i++) {
            char c = l.charAt(i);
            if (c == '"') guillemets = !guillemets;
            else if (c == ':' && !guillemets) {
                deuxPoints = i;
                break;
            }
        }
        if (deuxPoints < 0) return null;
        String tete = l.substring(0, deuxPoints);
        List<String> morceaux = new ArrayList<>();
        StringBuilder b = new StringBuilder();
        guillemets = false;
        for (char c : tete.toCharArray()) {
            if (c == '"') {
                guillemets = !guillemets;
                b.append(c);
            } else if (c == ';' && !guillemets) {
                morceaux.add(b.toString());
                b.setLength(0);
            } else b.append(c);
        }
        morceaux.add(b.toString());
        String nom = morceaux.get(0);
        String groupe = null;
        int point = nom.indexOf('.');
        if (point > 0) {
            groupe = nom.substring(0, point);
            nom = nom.substring(point + 1);
        }
        Prop p = new Prop(nom.toUpperCase(Locale.ROOT), l.substring(deuxPoints + 1));
        p.groupe = groupe;
        for (int i = 1; i < morceaux.size(); i++) {
            String m = morceaux.get(i);
            int eg = m.indexOf('=');
            String k = (eg < 0 ? "TYPE" : m.substring(0, eg)).toUpperCase(Locale.ROOT);  // vCard 2.1 : « ;HOME »
            String v = eg < 0 ? m : m.substring(eg + 1);
            if (v.length() >= 2 && v.startsWith("\"") && v.endsWith("\"")) v = v.substring(1, v.length() - 1);
            List<String> l2 = p.params.get(k);
            if (l2 == null) p.params.put(k, l2 = new ArrayList<>());
            l2.add(v);
        }
        return p;
    }

    // -- écriture ------------------------------------------------------------------------
    public String ecrire() {
        StringBuilder b = new StringBuilder();
        ecrire(b);
        return b.toString();
    }

    private void ecrire(StringBuilder b) {
        plier(b, "BEGIN:" + nom);
        for (Prop p : props) {
            StringBuilder l = new StringBuilder();
            if (p.groupe != null) l.append(p.groupe).append('.');
            l.append(p.nom);
            for (Map.Entry<String, List<String>> e : p.params.entrySet())
                for (String v : e.getValue()) {
                    l.append(';').append(e.getKey()).append('=');
                    boolean citer = v.indexOf(':') >= 0 || v.indexOf(';') >= 0 || v.indexOf(',') >= 0 && !"TYPE".equals(e.getKey());
                    l.append(citer ? "\"" + v + "\"" : v);
                }
            l.append(':').append(p.valeur);
            plier(b, l.toString());
        }
        for (Composant c : enfants) c.ecrire(b);
        plier(b, "END:" + nom);
    }

    /** Lignes de 75 octets maximum, sans couper un caractère UTF-8. */
    private static void plier(StringBuilder b, String l) {
        int octets = 0;
        int debut = 0;
        for (int i = 0; i < l.length(); ) {
            int cp = l.codePointAt(i);
            int n = new String(Character.toChars(cp)).getBytes(StandardCharsets.UTF_8).length;
            if (octets + n > (debut == 0 ? 75 : 74)) {
                b.append(l, debut, i).append("\r\n ");
                debut = i;
                octets = 0;
            }
            octets += n;
            i += Character.charCount(cp);
        }
        b.append(l.substring(debut)).append("\r\n");
    }
}
