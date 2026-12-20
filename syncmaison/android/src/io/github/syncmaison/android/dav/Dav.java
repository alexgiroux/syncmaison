package io.github.syncmaison.android.dav;

import org.w3c.dom.Document;
import org.w3c.dom.Element;
import org.w3c.dom.Node;
import org.w3c.dom.NodeList;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.net.URI;
import java.net.URLDecoder;
import java.util.ArrayList;
import java.util.Collection;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import javax.xml.parsers.DocumentBuilder;
import javax.xml.parsers.DocumentBuilderFactory;

/** WebDAV / CardDAV / CalDAV : juste ce qu'il faut pour le serveur SyncMaison et Radicale (et les serveurs standards). */
public class Dav {
    public static final String DAV = "DAV:", CARD = "urn:ietf:params:xml:ns:carddav",
            CAL = "urn:ietf:params:xml:ns:caldav", CS = "http://calendarserver.org/ns/",
            APPLE = "http://apple.com/ns/ical/";

    public enum Genre {CONTACTS, AGENDA}

    /** Un carnet d'adresses ou un agenda sur le serveur. */
    public static final class Carnet {
        public final String url;  // absolue, se termine par /
        public final Genre genre;
        public String nom, couleur, ctag;
        public boolean evenements = true;  // agenda qui accepte des VEVENT

        Carnet(String url, Genre genre) {
            this.url = url;
            this.genre = genre;
        }
    }

    /** Une fiche (vCard ou .ics) : son adresse, son etag, et éventuellement son contenu. */
    public static final class Fiche {
        public final String url, etag, donnees;

        Fiche(String url, String etag, String donnees) {
            this.url = url;
            this.etag = etag;
            this.donnees = donnees;
        }
    }

    public final Http http;
    public final String base;

    public Dav(String base, String utilisateur, String motDePasse) {
        this.base = base.endsWith("/") ? base : base + "/";
        http = new Http(utilisateur, motDePasse);
    }

    // -- découverte ----------------------------------------------------------------------
    public List<Carnet> collections() throws IOException {
        String principal = principal();
        Element rep = propfind(principal, "0",
                "<d:prop><c:addressbook-home-set/><a:calendar-home-set/></d:prop>").get(0);
        List<String> maisons = new ArrayList<>();
        for (String nom : new String[]{"addressbook-home-set", "calendar-home-set"}) {
            for (Element e : enfants(rep, nom.startsWith("address") ? CARD : CAL, nom))
                for (Element h : enfants(e, DAV, "href")) {
                    String u = absolue(principal, h.getTextContent().trim());
                    if (!maisons.contains(u)) maisons.add(u);
                }
        }
        if (maisons.isEmpty()) maisons.add(principal);
        Map<String, Carnet> r = new LinkedHashMap<>();
        for (String m : maisons) {
            for (Element e : propfind(m, "1", "<d:prop><d:resourcetype/><d:displayname/><s:getctag/>"
                    + "<i:calendar-color/><a:supported-calendar-component-set/></d:prop>")) {
                String href = absolue(m, texte(e, DAV, "href"));
                if (!href.endsWith("/")) href += "/";
                List<Element> types = enfants(e, DAV, "resourcetype");
                if (types.isEmpty()) continue;
                Genre g = !enfants(types.get(0), CARD, "addressbook").isEmpty() ? Genre.CONTACTS
                        : !enfants(types.get(0), CAL, "calendar").isEmpty() ? Genre.AGENDA : null;
                if (g == null) continue;
                Carnet c = new Carnet(href, g);
                c.nom = texte(e, DAV, "displayname");
                if (c.nom == null || c.nom.isEmpty()) c.nom = dernierMorceau(href);
                c.ctag = texte(e, CS, "getctag");
                c.couleur = texte(e, APPLE, "calendar-color");
                List<Element> comps = enfants(e, CAL, "supported-calendar-component-set");
                if (!comps.isEmpty()) {
                    c.evenements = false;
                    for (Element comp : enfants(comps.get(0), CAL, "comp"))
                        if ("VEVENT".equalsIgnoreCase(comp.getAttribute("name"))) c.evenements = true;
                }
                r.put(href, c);
            }
        }
        return new ArrayList<>(r.values());
    }

    String principal() throws IOException {
        for (String essai : new String[]{base, absolue(base, "/.well-known/carddav")}) {
            try {
                List<Element> l = propfind(essai, "0", "<d:prop><d:current-user-principal/></d:prop>");
                if (l.isEmpty()) continue;
                List<Element> p = enfants(l.get(0), DAV, "current-user-principal");
                if (!p.isEmpty()) {
                    List<Element> h = enfants(p.get(0), DAV, "href");
                    if (!h.isEmpty()) return absolue(essai, h.get(0).getTextContent().trim());
                }
            } catch (Http.Erreur e) {
                if (e.code == 401) throw e;
            }
        }
        return base;
    }

    /** Le ctag (change dès qu'une fiche change) : permet de sauter une collection inchangée. */
    public String ctag(String collection) throws IOException {
        List<Element> l = propfind(collection, "0", "<d:prop><s:getctag/><d:sync-token/></d:prop>");
        if (l.isEmpty()) return null;
        String t = texte(l.get(0), CS, "getctag");
        return t != null ? t : texte(l.get(0), DAV, "sync-token");
    }

    /** url -> etag de toutes les fiches de la collection. */
    public Map<String, String> etags(String collection) throws IOException {
        Map<String, String> r = new HashMap<>();
        for (Element e : propfind(collection, "1", "<d:prop><d:getetag/><d:resourcetype/></d:prop>")) {
            String href = absolue(collection, texte(e, DAV, "href"));
            if (href.equals(collection) || href.endsWith("/")) continue;
            String etag = texte(e, DAV, "getetag");
            if (etag != null) r.put(href, etag);
        }
        return r;
    }

    /** Télécharge plusieurs fiches d'un coup (REPORT multiget), par paquets de 50. */
    public List<Fiche> telecharger(String collection, Genre g, Collection<String> urls) throws IOException {
        List<Fiche> r = new ArrayList<>();
        List<String> l = new ArrayList<>(urls);
        for (int i = 0; i < l.size(); i += 50) {
            StringBuilder b = new StringBuilder();
            String racine = g == Genre.CONTACTS ? "c:addressbook-multiget" : "a:calendar-multiget";
            b.append("<?xml version=\"1.0\" encoding=\"utf-8\"?><").append(racine).append(ESPACES).append('>');
            b.append("<d:prop><d:getetag/>").append(g == Genre.CONTACTS ? "<c:address-data/>" : "<a:calendar-data/>")
                    .append("</d:prop>");
            for (String u : l.subList(i, Math.min(l.size(), i + 50)))
                b.append("<d:href>").append(xml(URI.create(u).getRawPath())).append("</d:href>");
            b.append("</").append(racine).append('>');
            for (Element e : multistatus(requete("REPORT", collection, "1", b.toString()))) {
                String href = absolue(collection, texte(e, DAV, "href"));
                String donnees = texte(e, g == Genre.CONTACTS ? CARD : CAL,
                        g == Genre.CONTACTS ? "address-data" : "calendar-data");
                String etag = texte(e, DAV, "getetag");
                if (donnees != null && etag != null) r.add(new Fiche(href, etag, donnees));
            }
        }
        return r;
    }

    /** Envoie une fiche. base = etag connu (null : nouvelle fiche). Rend le nouvel etag (ou null). */
    public String envoyer(String url, String donnees, String type, String etagConnu) throws IOException {
        Map<String, String> h = new LinkedHashMap<>();
        h.put("Content-Type", type + "; charset=utf-8");
        if (etagConnu == null) h.put("If-None-Match", "*");
        else h.put("If-Match", etagConnu);
        Http.Reponse r = http.requete("PUT", url, h, donnees);
        if (r.code == 412) throw new Conflit();
        if (!r.ok()) throw new Http.Erreur(r.code, "PUT " + r.code + " " + court(r.texte()));
        return r.entete("etag");
    }

    public void supprimer(String url, String etagConnu) throws IOException {
        Map<String, String> h = new LinkedHashMap<>();
        if (etagConnu != null) h.put("If-Match", etagConnu);
        Http.Reponse r = http.requete("DELETE", url, h, (String) null);
        if (r.code == 412) throw new Conflit();
        if (!r.ok() && r.code != 404) throw new Http.Erreur(r.code, "DELETE " + r.code);
    }

    public static class Conflit extends IOException {
        Conflit() {
            super("La fiche a changé sur le serveur");
        }
    }

    // -- XML -------------------------------------------------------------------------------
    static final String ESPACES = " xmlns:d=\"DAV:\" xmlns:c=\"" + CARD + "\" xmlns:a=\"" + CAL + "\" xmlns:s=\""
            + CS + "\" xmlns:i=\"" + APPLE + "\"";

    List<Element> propfind(String url, String profondeur, String prop) throws IOException {
        return multistatus(requete("PROPFIND", url, profondeur,
                "<?xml version=\"1.0\" encoding=\"utf-8\"?><d:propfind" + ESPACES + ">" + prop + "</d:propfind>"));
    }

    private Http.Reponse requete(String methode, String url, String profondeur, String corps) throws IOException {
        Map<String, String> h = new LinkedHashMap<>();
        h.put("Depth", profondeur);
        h.put("Content-Type", "application/xml; charset=utf-8");
        for (int redirection = 0; ; redirection++) {
            Http.Reponse r = http.requete(methode, url, h, corps);
            if ((r.code == 301 || r.code == 302 || r.code == 307 || r.code == 308) && redirection < 3
                    && r.entete("location") != null) {
                url = absolue(url, r.entete("location"));
                continue;
            }
            if (r.code == 401) throw new Http.Erreur(401, "Nom d'utilisateur ou mot de passe refusé par le serveur");
            if (r.code != 207) throw new Http.Erreur(r.code, methode + " " + r.code + " " + court(r.texte()));
            return r;
        }
    }

    /** Les <response> d'un 207, avec les propriétés trouvées (status 200) regroupées. */
    static List<Element> multistatus(Http.Reponse r) throws IOException {
        Document d;
        try {
            DocumentBuilderFactory f = DocumentBuilderFactory.newInstance();
            f.setNamespaceAware(true);
            f.setExpandEntityReferences(false);
            try {
                f.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true);
            } catch (Exception ignore) {
            }
            DocumentBuilder b = f.newDocumentBuilder();
            d = b.parse(new ByteArrayInputStream(r.corps));
        } catch (Exception e) {
            throw new IOException("Réponse XML illisible", e);
        }
        List<Element> l = new ArrayList<>();
        NodeList rs = d.getElementsByTagNameNS(DAV, "response");
        for (int i = 0; i < rs.getLength(); i++) {
            Element rep = (Element) rs.item(i);
            // On retire les <propstat> en erreur (404 : propriété inconnue).
            for (Element ps : enfants(rep, DAV, "propstat")) {
                String st = texte(ps, DAV, "status");
                if (st != null && !st.contains(" 200")) ps.getParentNode().removeChild(ps);
            }
            l.add(rep);
        }
        return l;
    }

    static List<Element> enfants(Element e, String ns, String nom) {
        List<Element> r = new ArrayList<>();
        NodeList l = e.getElementsByTagNameNS(ns, nom);
        for (int i = 0; i < l.getLength(); i++) r.add((Element) l.item(i));
        return r;
    }

    static String texte(Element e, String ns, String nom) {
        List<Element> l = enfants(e, ns, nom);
        if (l.isEmpty()) return null;
        Node n = l.get(0);
        return n.getTextContent() == null ? null : n.getTextContent().trim();
    }

    static String xml(String s) {
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;");
    }

    static String court(String s) {
        s = s.replaceAll("<[^>]+>", " ").replaceAll("\\s+", " ").trim();
        return s.length() > 160 ? s.substring(0, 160) : s;
    }

    /** Adresse absolue, normalisée (encodage des caractères) pour comparer les fiches entre elles. */
    public static String absolue(String base, String href) {
        URI u = URI.create(base).resolve(href.replace(" ", "%20"));
        try {
            String chemin = URLDecoder.decode(u.getRawPath().replace("+", "%2B"), "UTF-8");
            return new URI(u.getScheme(), null, u.getHost(), u.getPort(), chemin, null, null).toASCIIString();
        } catch (Exception e) {
            return u.toString();
        }
    }

    static String dernierMorceau(String url) {
        String s = url.endsWith("/") ? url.substring(0, url.length() - 1) : url;
        return s.substring(s.lastIndexOf('/') + 1);
    }
}
