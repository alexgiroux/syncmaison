package io.github.syncmaison.android.dav;

import io.github.syncmaison.android.T;
import android.accounts.Account;
import android.content.ContentProviderClient;
import android.content.ContentProviderOperation;
import android.content.ContentValues;
import android.database.Cursor;
import android.net.Uri;
import android.provider.ContactsContract;
import android.provider.ContactsContract.CommonDataKinds.Email;
import android.provider.ContactsContract.CommonDataKinds.Event;
import android.provider.ContactsContract.CommonDataKinds.Nickname;
import android.provider.ContactsContract.CommonDataKinds.Note;
import android.provider.ContactsContract.CommonDataKinds.Organization;
import android.provider.ContactsContract.CommonDataKinds.Phone;
import android.provider.ContactsContract.CommonDataKinds.Photo;
import android.provider.ContactsContract.CommonDataKinds.StructuredName;
import android.provider.ContactsContract.CommonDataKinds.StructuredPostal;
import android.provider.ContactsContract.CommonDataKinds.Website;
import android.provider.ContactsContract.Data;
import android.provider.ContactsContract.RawContacts;

import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.UUID;

/**
 * Contacts Android <-> vCard, pour un carnet d'adresses.
 * RawContacts : SOURCE_ID = adresse de la fiche, SYNC1 = etag, SYNC2 = adresse du carnet,
 * SYNC3 = vCard d'origine (pour garder ce qu'Android ne sait pas afficher), SYNC4 = empreinte de la photo.
 */
public class Contacts implements Synchro.Local {
    /** Propriétés vCard qu'on reconstruit à partir d'Android ; tout le reste est gardé tel quel. */
    static final String[] GEREES = {"FN", "N", "NICKNAME", "TEL", "EMAIL", "ADR", "ORG", "TITLE", "NOTE", "BDAY",
            "ANNIVERSARY", "URL", "PHOTO"};

    private final ContentProviderClient cp;
    private final Account compte;
    private final String carnet;
    private final boolean parDefaut;  // les contacts créés sur l'appareil vont dans ce carnet
    private final Dav dav;

    public Contacts(ContentProviderClient cp, Account compte, String carnet, boolean parDefaut, Dav dav) {
        this.dav = dav;
        this.cp = cp;
        this.compte = compte;
        this.carnet = carnet;
        this.parDefaut = parDefaut;
    }

    static Uri sa(Uri u, Account a) {
        return u.buildUpon().appendQueryParameter(ContactsContract.CALLER_IS_SYNCADAPTER, "true")
                .appendQueryParameter(RawContacts.ACCOUNT_NAME, a.name)
                .appendQueryParameter(RawContacts.ACCOUNT_TYPE, a.type).build();
    }

    @Override
    public List<Synchro.FicheLocale> lister() throws Exception {
        List<Synchro.FicheLocale> r = new ArrayList<>();
        Cursor c = cp.query(sa(RawContacts.CONTENT_URI, compte),
                new String[]{RawContacts._ID, RawContacts.SOURCE_ID, RawContacts.SYNC1, RawContacts.DIRTY,
                        RawContacts.DELETED, RawContacts.SYNC2},
                RawContacts.ACCOUNT_NAME + "=? AND " + RawContacts.ACCOUNT_TYPE + "=? AND (" + RawContacts.SYNC2
                        + "=?" + (parDefaut ? " OR " + RawContacts.SYNC2 + " IS NULL)" : ")"),
                new String[]{compte.name, compte.type, carnet}, null);
        try {
            while (c.moveToNext()) {
                r.add(new Synchro.FicheLocale(c.getLong(0), c.getString(1), c.getString(2), c.getInt(3) != 0,
                        c.getInt(4) != 0));
            }
        } finally {
            c.close();
        }
        return r;
    }

    // -- serveur -> Android ----------------------------------------------------------------
    @Override
    public void creer(Dav.Fiche f) throws Exception {
        ArrayList<ContentProviderOperation> ops = new ArrayList<>();
        ContentValues v = new ContentValues();
        v.put(RawContacts.ACCOUNT_NAME, compte.name);
        v.put(RawContacts.ACCOUNT_TYPE, compte.type);
        entete(v, f);
        ops.add(ContentProviderOperation.newInsert(sa(RawContacts.CONTENT_URI, compte)).withValues(v).build());
        for (ContentValues d : lignes(Composant.lire(f.donnees)))
            ops.add(ContentProviderOperation.newInsert(sa(Data.CONTENT_URI, compte))
                    .withValueBackReference(Data.RAW_CONTACT_ID, 0).withValues(d).build());
        long id = android.content.ContentUris.parseId(cp.applyBatch(ops)[0].uri);
        retenirPhoto(id);
    }

    @Override
    public void remplacer(Synchro.FicheLocale l, Dav.Fiche f) throws Exception {
        ArrayList<ContentProviderOperation> ops = new ArrayList<>();
        ContentValues v = new ContentValues();
        entete(v, f);
        v.put(RawContacts.DIRTY, 0);
        v.put(RawContacts.DELETED, 0);
        ops.add(ContentProviderOperation.newUpdate(sa(android.content.ContentUris.withAppendedId(
                RawContacts.CONTENT_URI, l.id), compte)).withValues(v).build());
        ops.add(ContentProviderOperation.newDelete(sa(Data.CONTENT_URI, compte))
                .withSelection(Data.RAW_CONTACT_ID + "=?", new String[]{Long.toString(l.id)}).build());
        for (ContentValues d : lignes(Composant.lire(f.donnees)))
            ops.add(ContentProviderOperation.newInsert(sa(Data.CONTENT_URI, compte))
                    .withValue(Data.RAW_CONTACT_ID, l.id).withValues(d).build());
        cp.applyBatch(ops);
        retenirPhoto(l.id);
    }

    private void entete(ContentValues v, Dav.Fiche f) {
        v.put(RawContacts.SOURCE_ID, f.url);
        v.put(RawContacts.SYNC1, f.etag);
        v.put(RawContacts.SYNC2, carnet);
        v.put(RawContacts.SYNC3, sansPhoto(f.donnees));
    }

    /** L'original sans sa photo (trop grosse pour la base des contacts) ; la photo reste sur le serveur. */
    static String sansPhoto(String vcard) {
        try {
            Composant v = Composant.lire(vcard);
            if (v.prop("PHOTO") == null) return vcard;
            v.enlever("PHOTO");
            v.ajouter("X-SYNCMAISON-PHOTO", "serveur");
            return v.ecrire();
        } catch (Exception e) {
            return vcard;
        }
    }

    @Override
    public void effacer(Synchro.FicheLocale l) throws Exception {
        cp.delete(sa(android.content.ContentUris.withAppendedId(RawContacts.CONTENT_URI, l.id), compte), null, null);
    }

    @Override
    public void envoyee(Synchro.FicheLocale l, String url, String etag, String donnees) throws Exception {
        ContentValues v = new ContentValues();
        v.put(RawContacts.SOURCE_ID, url);
        v.put(RawContacts.SYNC1, etag);
        v.put(RawContacts.SYNC2, carnet);
        v.put(RawContacts.SYNC3, sansPhoto(donnees));
        v.put(RawContacts.DIRTY, 0);
        cp.update(sa(android.content.ContentUris.withAppendedId(RawContacts.CONTENT_URI, l.id), compte), v, null, null);
        retenirPhoto(l.id);
    }

    /** Empreinte de la photo telle qu'Android l'a stockée : si elle ne change pas, on garde la photo d'origine. */
    private void retenirPhoto(long id) throws Exception {
        ContentValues v = new ContentValues();
        v.put(RawContacts.SYNC4, empreinte(photo(id)));
        cp.update(sa(android.content.ContentUris.withAppendedId(RawContacts.CONTENT_URI, id), compte), v, null, null);
    }

    private byte[] photo(long id) throws Exception {
        Cursor c = cp.query(sa(Data.CONTENT_URI, compte), new String[]{Photo.PHOTO},
                Data.RAW_CONTACT_ID + "=? AND " + Data.MIMETYPE + "=?",
                new String[]{Long.toString(id), Photo.CONTENT_ITEM_TYPE}, null);
        try {
            return c.moveToFirst() ? c.getBlob(0) : null;
        } finally {
            c.close();
        }
    }

    static String empreinte(byte[] b) throws Exception {
        if (b == null) return "";
        StringBuilder s = new StringBuilder();
        for (byte x : MessageDigest.getInstance("SHA-256").digest(b)) s.append(String.format("%02x", x));
        return s.toString();
    }

    /** vCard -> lignes de la table Data. Pur : testé sur la JVM. */
    public static List<ContentValues> lignes(Composant v) {
        List<ContentValues> r = new ArrayList<>();
        Composant.Prop n = v.prop("N");
        String fn = v.texte("FN");
        ContentValues nom = ligne(StructuredName.CONTENT_ITEM_TYPE);
        if (n != null) {
            List<String> m = n.morceaux();
            put(nom, StructuredName.FAMILY_NAME, m, 0);
            put(nom, StructuredName.GIVEN_NAME, m, 1);
            put(nom, StructuredName.MIDDLE_NAME, m, 2);
            put(nom, StructuredName.PREFIX, m, 3);
            put(nom, StructuredName.SUFFIX, m, 4);
        }
        if (fn != null && !fn.isEmpty()) nom.put(StructuredName.DISPLAY_NAME, fn);
        if (nom.size() > 1) r.add(nom);
        for (Composant.Prop p : v.toutes("NICKNAME")) {
            ContentValues d = ligne(Nickname.CONTENT_ITEM_TYPE);
            d.put(Nickname.NAME, p.texte());
            r.add(d);
        }
        for (Composant.Prop p : v.toutes("TEL")) {
            ContentValues d = ligne(Phone.CONTENT_ITEM_TYPE);
            String num = p.texte();
            if (num.toLowerCase(Locale.ROOT).startsWith("tel:")) num = num.substring(4);
            d.put(Phone.NUMBER, num);
            List<String> t = p.types();
            int type = t.contains("fax") ? (t.contains("work") ? Phone.TYPE_FAX_WORK : Phone.TYPE_FAX_HOME)
                    : t.contains("cell") ? Phone.TYPE_MOBILE : t.contains("pager") ? Phone.TYPE_PAGER
                    : t.contains("work") ? Phone.TYPE_WORK : t.contains("home") ? Phone.TYPE_HOME
                    : t.contains("main") ? Phone.TYPE_MAIN : Phone.TYPE_OTHER;
            d.put(Phone.TYPE, type);
            if (t.contains("pref")) d.put(Data.IS_PRIMARY, 1);
            r.add(d);
        }
        for (Composant.Prop p : v.toutes("EMAIL")) {
            ContentValues d = ligne(Email.CONTENT_ITEM_TYPE);
            d.put(Email.ADDRESS, p.texte());
            List<String> t = p.types();
            d.put(Email.TYPE, t.contains("work") ? Email.TYPE_WORK : t.contains("home") ? Email.TYPE_HOME
                    : Email.TYPE_OTHER);
            if (t.contains("pref")) d.put(Data.IS_PRIMARY, 1);
            r.add(d);
        }
        for (Composant.Prop p : v.toutes("ADR")) {
            ContentValues d = ligne(StructuredPostal.CONTENT_ITEM_TYPE);
            List<String> m = p.morceaux();
            put(d, StructuredPostal.POBOX, m, 0);
            put(d, StructuredPostal.NEIGHBORHOOD, m, 1);
            put(d, StructuredPostal.STREET, m, 2);
            put(d, StructuredPostal.CITY, m, 3);
            put(d, StructuredPostal.REGION, m, 4);
            put(d, StructuredPostal.POSTCODE, m, 5);
            put(d, StructuredPostal.COUNTRY, m, 6);
            List<String> t = p.types();
            d.put(StructuredPostal.TYPE, t.contains("work") ? StructuredPostal.TYPE_WORK
                    : t.contains("home") ? StructuredPostal.TYPE_HOME : StructuredPostal.TYPE_OTHER);
            r.add(d);
        }
        Composant.Prop org = v.prop("ORG");
        String titre = v.texte("TITLE");
        if (org != null || titre != null) {
            ContentValues d = ligne(Organization.CONTENT_ITEM_TYPE);
            if (org != null) {
                List<String> m = org.morceaux();
                put(d, Organization.COMPANY, m, 0);
                put(d, Organization.DEPARTMENT, m, 1);
            }
            if (titre != null) d.put(Organization.TITLE, titre);
            d.put(Organization.TYPE, Organization.TYPE_WORK);
            r.add(d);
        }
        String note = v.texte("NOTE");
        if (note != null && !note.isEmpty()) {
            ContentValues d = ligne(Note.CONTENT_ITEM_TYPE);
            d.put(Note.NOTE, note);
            r.add(d);
        }
        for (String[] ev : new String[][]{{"BDAY", "" + Event.TYPE_BIRTHDAY}, {"ANNIVERSARY", "" + Event.TYPE_ANNIVERSARY}}) {
            String date = date(v.texte(ev[0]));
            if (date != null) {
                ContentValues d = ligne(Event.CONTENT_ITEM_TYPE);
                d.put(Event.START_DATE, date);
                d.put(Event.TYPE, Integer.parseInt(ev[1]));
                r.add(d);
            }
        }
        for (Composant.Prop p : v.toutes("URL")) {
            ContentValues d = ligne(Website.CONTENT_ITEM_TYPE);
            d.put(Website.URL, p.texte());
            d.put(Website.TYPE, Website.TYPE_HOMEPAGE);
            r.add(d);
        }
        byte[] img = photo(v.prop("PHOTO"));
        if (img != null) {
            ContentValues d = ligne(Photo.CONTENT_ITEM_TYPE);
            d.put(Photo.PHOTO, img);
            r.add(d);
        }
        return r;
    }

    static byte[] photo(Composant.Prop p) {
        if (p == null) return null;
        try {
            String val = p.valeur;
            if (val.startsWith("data:")) {
                int i = val.indexOf("base64,");
                return i < 0 ? null : Base64.getMimeDecoder().decode(val.substring(i + 7));
            }
            String enc = p.param("ENCODING");
            if (enc != null && (enc.equalsIgnoreCase("b") || enc.equalsIgnoreCase("base64")))
                return Base64.getMimeDecoder().decode(val);
        } catch (IllegalArgumentException ignore) {
        }
        return null;  // photo par lien http : pas téléchargée
    }

    /** « 19900512 », « 1990-05-12 », « --0512 », « --05-12 », avec heure éventuelle -> format Android. */
    static String date(String s) {
        if (s == null) return null;
        s = s.trim();
        int t = s.indexOf('T');
        if (t > 0) s = s.substring(0, t);
        if (s.matches("\\d{8}")) return s.substring(0, 4) + "-" + s.substring(4, 6) + "-" + s.substring(6);
        if (s.matches("\\d{4}-\\d{2}-\\d{2}")) return s;
        if (s.matches("--\\d{4}")) return "--" + s.substring(2, 4) + "-" + s.substring(4);
        if (s.matches("--\\d{2}-\\d{2}")) return s;
        return null;
    }

    private static ContentValues ligne(String type) {
        ContentValues d = new ContentValues();
        d.put(Data.MIMETYPE, type);
        return d;
    }

    private static void put(ContentValues d, String col, List<String> m, int i) {
        if (i < m.size() && !m.get(i).isEmpty()) d.put(col, m.get(i));
    }

    // -- Android -> serveur ----------------------------------------------------------------
    @Override
    public String exporter(Synchro.FicheLocale f) throws Exception {
        String origine = null, empreintePhoto = null;
        Cursor c = cp.query(sa(android.content.ContentUris.withAppendedId(RawContacts.CONTENT_URI, f.id), compte),
                new String[]{RawContacts.SYNC3, RawContacts.SYNC4}, null, null, null);
        try {
            if (c.moveToFirst()) {
                origine = c.getString(0);
                empreintePhoto = c.getString(1);
            }
        } finally {
            c.close();
        }
        List<ContentValues> lignes = new ArrayList<>();
        Cursor d = cp.query(sa(Data.CONTENT_URI, compte), null, Data.RAW_CONTACT_ID + "=?",
                new String[]{Long.toString(f.id)}, null);
        try {
            while (d.moveToNext()) {
                ContentValues v = new ContentValues();
                android.database.DatabaseUtils.cursorRowToContentValues(d, v);
                lignes.add(v);
            }
        } finally {
            d.close();
        }
        // Photo inchangée : on reprend celle du serveur (l'originale, en bonne qualité).
        if (origine != null && origine.contains("X-SYNCMAISON-PHOTO") && f.url != null && dav != null) {
            Http.Reponse r = dav.http.requete("GET", f.url, null, (String) null);
            Composant o = Composant.lire(origine);
            o.enlever("X-SYNCMAISON-PHOTO");
            if (r.ok()) {
                Composant.Prop ph = Composant.lire(r.texte()).prop("PHOTO");
                if (ph != null) o.props.add(ph);
            } else if (r.code != 404) {
                // Sans la photo d'origine, on risquerait de la remplacer par la miniature : on réessaiera.
                throw new Http.Erreur(r.code, T.t("Photo d'origine introuvable (") + r.code + ")");
            }
            origine = o.ecrire();
        }
        return vcard(origine, empreintePhoto, lignes);
    }

    /** Reconstruit la vCard : propriétés connues d'après Android, le reste de l'original gardé. Pur. */
    public static String vcard(String origine, String empreintePhoto, List<ContentValues> lignes) throws Exception {
        Composant v;
        if (origine != null && !origine.isEmpty()) {
            v = Composant.lire(origine);
        } else {
            v = new Composant("VCARD");
            v.ajouter("VERSION", "3.0");
            v.ajouter("UID", UUID.randomUUID().toString());
        }
        v.enlever("X-SYNCMAISON-PHOTO");
        Composant.Prop anciennePhoto = v.prop("PHOTO");
        // Enlever les propriétés gérées, et les étiquettes Apple (itemN.X-ABLabel) qui les accompagnaient.
        Set<String> groupes = new HashSet<>();
        for (Composant.Prop p : v.props)
            for (String g : GEREES) if (p.nom.equalsIgnoreCase(g) && p.groupe != null) groupes.add(p.groupe);
        List<Composant.Prop> garder = new ArrayList<>();
        for (Composant.Prop p : v.props) {
            boolean geree = false;
            for (String g : GEREES) if (p.nom.equalsIgnoreCase(g)) geree = true;
            if (!geree && !(p.groupe != null && groupes.contains(p.groupe))) garder.add(p);
        }
        v.props.clear();
        v.props.addAll(garder);
        boolean v4 = "4.0".equals(v.texte("VERSION"));

        String fn = null;
        for (ContentValues l : lignes) {
            String type = l.getAsString(Data.MIMETYPE);
            if (StructuredName.CONTENT_ITEM_TYPE.equals(type)) {
                fn = l.getAsString(StructuredName.DISPLAY_NAME);
                v.ajouter("N", Composant.joindre(s(l, StructuredName.FAMILY_NAME), s(l, StructuredName.GIVEN_NAME),
                        s(l, StructuredName.MIDDLE_NAME), s(l, StructuredName.PREFIX), s(l, StructuredName.SUFFIX)));
            } else if (Nickname.CONTENT_ITEM_TYPE.equals(type)) {
                v.ajouterTexte("NICKNAME", s(l, Nickname.NAME));
            } else if (Phone.CONTENT_ITEM_TYPE.equals(type)) {
                Integer t = l.getAsInteger(Phone.TYPE);
                String tt = t == null ? "voice" : t == Phone.TYPE_MOBILE ? "cell" : t == Phone.TYPE_HOME ? "home"
                        : t == Phone.TYPE_WORK ? "work" : t == Phone.TYPE_FAX_WORK ? "fax,work"
                        : t == Phone.TYPE_FAX_HOME ? "fax,home" : t == Phone.TYPE_PAGER ? "pager"
                        : t == Phone.TYPE_MAIN ? "main" : "voice";
                Composant.Prop p = v.ajouterTexte("TEL", s(l, Phone.NUMBER)).avec("TYPE", premier(l, tt));
            } else if (Email.CONTENT_ITEM_TYPE.equals(type)) {
                Integer t = l.getAsInteger(Email.TYPE);
                String tt = t != null && t == Email.TYPE_WORK ? "work" : t != null && t == Email.TYPE_HOME ? "home"
                        : v4 ? null : "internet";
                Composant.Prop p = v.ajouterTexte("EMAIL", s(l, Email.ADDRESS));
                if (tt != null) p.avec("TYPE", premier(l, tt));
            } else if (StructuredPostal.CONTENT_ITEM_TYPE.equals(type)) {
                Integer t = l.getAsInteger(StructuredPostal.TYPE);
                String street = s(l, StructuredPostal.STREET);
                if (street.isEmpty() && s(l, StructuredPostal.CITY).isEmpty())
                    street = s(l, StructuredPostal.FORMATTED_ADDRESS);
                Composant.Prop p = v.ajouter("ADR", Composant.joindre(s(l, StructuredPostal.POBOX),
                        s(l, StructuredPostal.NEIGHBORHOOD), street, s(l, StructuredPostal.CITY),
                        s(l, StructuredPostal.REGION), s(l, StructuredPostal.POSTCODE), s(l, StructuredPostal.COUNTRY)));
                if (t != null && t != StructuredPostal.TYPE_OTHER && t != StructuredPostal.TYPE_CUSTOM)
                    p.avec("TYPE", t == StructuredPostal.TYPE_WORK ? "work" : "home");
            } else if (Organization.CONTENT_ITEM_TYPE.equals(type)) {
                if (!s(l, Organization.COMPANY).isEmpty() || !s(l, Organization.DEPARTMENT).isEmpty())
                    v.ajouter("ORG", Composant.joindre(s(l, Organization.COMPANY), s(l, Organization.DEPARTMENT))
                            .replaceAll(";$", ""));
                if (!s(l, Organization.TITLE).isEmpty()) v.ajouterTexte("TITLE", s(l, Organization.TITLE));
            } else if (Note.CONTENT_ITEM_TYPE.equals(type)) {
                if (!s(l, Note.NOTE).isEmpty()) v.ajouterTexte("NOTE", s(l, Note.NOTE));
            } else if (Event.CONTENT_ITEM_TYPE.equals(type)) {
                Integer t = l.getAsInteger(Event.TYPE);
                String date = s(l, Event.START_DATE);
                if (t != null && !date.isEmpty() && (t == Event.TYPE_BIRTHDAY || t == Event.TYPE_ANNIVERSARY)) {
                    String nomProp = t == Event.TYPE_BIRTHDAY ? "BDAY" : v4 ? "ANNIVERSARY" : "X-ANNIVERSARY";
                    if (nomProp.startsWith("X-")) v.enlever(nomProp);
                    v.ajouter(nomProp, date.startsWith("--") && !v4 ? date : date);
                }
            } else if (Website.CONTENT_ITEM_TYPE.equals(type)) {
                if (!s(l, Website.URL).isEmpty()) v.ajouter("URL", s(l, Website.URL));
            } else if (Photo.CONTENT_ITEM_TYPE.equals(type)) {
                byte[] img = l.getAsByteArray(Photo.PHOTO);
                if (img == null) continue;
                if (anciennePhoto != null && empreinte(img).equals(empreintePhoto)) {
                    v.props.add(anciennePhoto);  // photo inchangée : on garde l'originale (meilleure qualité)
                } else if (v4) {
                    v.ajouter("PHOTO", "data:image/jpeg;base64," + Base64.getEncoder().encodeToString(img));
                } else {
                    v.ajouter("PHOTO", Base64.getEncoder().encodeToString(img)).avec("ENCODING", "b").avec("TYPE", "JPEG");
                }
            }
        }
        if (fn == null || fn.isEmpty()) {
            for (Composant.Prop p : v.props)
                if (p.nom.equals("ORG")) fn = p.morceaux().get(0);
            if (fn == null || fn.isEmpty()) for (Composant.Prop p : v.props)
                if (p.nom.equals("EMAIL") || p.nom.equals("TEL")) {
                    fn = p.texte();
                    break;
                }
        }
        v.ajouterTexte("FN", fn == null ? "" : fn);
        if (v.prop("N") == null && !v4) v.ajouter("N", ";;;;");
        if (v.prop("UID") == null) v.ajouter("UID", UUID.randomUUID().toString());
        // VERSION doit rester en tête.
        Composant.Prop ver = v.prop("VERSION");
        if (ver != null) {
            v.props.remove(ver);
            v.props.add(0, ver);
        }
        return v.ecrire();
    }

    private static String premier(ContentValues l, String type) {
        Integer p = l.getAsInteger(Data.IS_PRIMARY);
        return p != null && p != 0 ? type + ",pref" : type;
    }

    private static String s(ContentValues l, String col) {
        String x = l.getAsString(col);
        return x == null ? "" : x;
    }
}
