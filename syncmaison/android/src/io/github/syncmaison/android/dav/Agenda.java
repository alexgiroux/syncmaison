package io.github.syncmaison.android.dav;

import android.accounts.Account;
import android.content.ContentProviderClient;
import android.content.ContentUris;
import android.content.ContentValues;
import android.database.Cursor;
import android.database.DatabaseUtils;
import android.net.Uri;
import android.provider.CalendarContract;
import android.provider.CalendarContract.Events;
import android.provider.CalendarContract.Reminders;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TimeZone;
import java.util.UUID;

/**
 * Agenda Android <-> iCalendar (VEVENT), pour un agenda.
 * Events : _SYNC_ID = adresse du .ics, SYNC_DATA1 = etag, SYNC_DATA2 = .ics d'origine (rien n'est perdu :
 * participants, pièces jointes, etc. restent dans la fiche renvoyée).
 * Occurrences modifiées d'un événement répétitif : événements « exception » (ORIGINAL_SYNC_ID).
 */
public class Agenda implements Synchro.Local {
    static final String PRODID = "-//SyncMaison//Agenda//FR";

    private final ContentProviderClient cp;
    private final Account compte;
    private final long agenda;

    public Agenda(ContentProviderClient cp, Account compte, long agenda) {
        this.cp = cp;
        this.compte = compte;
        this.agenda = agenda;
    }

    public static Uri sa(Uri u, Account a) {
        return u.buildUpon().appendQueryParameter(CalendarContract.CALLER_IS_SYNCADAPTER, "true")
                .appendQueryParameter(CalendarContract.Calendars.ACCOUNT_NAME, a.name)
                .appendQueryParameter(CalendarContract.Calendars.ACCOUNT_TYPE, a.type).build();
    }

    private Uri evenement(long id) {
        return sa(ContentUris.withAppendedId(Events.CONTENT_URI, id), compte);
    }

    @Override
    public List<Synchro.FicheLocale> lister() throws Exception {
        // Une exception modifiée (ou supprimée) ici = l'événement principal est à renvoyer.
        Set<Long> parents = new HashSet<>();
        Cursor x = cp.query(sa(Events.CONTENT_URI, compte), new String[]{Events.ORIGINAL_ID},
                Events.CALENDAR_ID + "=? AND " + Events.ORIGINAL_ID + " IS NOT NULL AND (" + Events.DIRTY + "=1 OR "
                        + Events.DELETED + "=1)", new String[]{Long.toString(agenda)}, null);
        try {
            while (x.moveToNext()) parents.add(x.getLong(0));
        } finally {
            x.close();
        }
        List<Synchro.FicheLocale> r = new ArrayList<>();
        Cursor c = cp.query(sa(Events.CONTENT_URI, compte),
                new String[]{Events._ID, Events._SYNC_ID, Events.SYNC_DATA1, Events.DIRTY, Events.DELETED},
                Events.CALENDAR_ID + "=? AND " + Events.ORIGINAL_ID + " IS NULL AND " + Events.ORIGINAL_SYNC_ID
                        + " IS NULL", new String[]{Long.toString(agenda)}, null);
        try {
            while (c.moveToNext()) {
                long id = c.getLong(0);
                r.add(new Synchro.FicheLocale(id, c.getString(1), c.getString(2),
                        c.getInt(3) != 0 || parents.contains(id), c.getInt(4) != 0));
            }
        } finally {
            c.close();
        }
        return r;
    }

    // -- serveur -> Android ----------------------------------------------------------------
    @Override
    public void creer(Dav.Fiche f) throws Exception {
        Composant cal = Composant.lire(f.donnees);
        Composant maitre = maitre(cal);
        if (maitre == null) return;  // pas d'événement (tâche, journal) : ignoré
        ContentValues v = valeurs(maitre, false);
        v.put(Events.CALENDAR_ID, agenda);
        v.put(Events._SYNC_ID, f.url);
        v.put(Events.SYNC_DATA1, f.etag);
        v.put(Events.SYNC_DATA2, f.donnees);
        v.put(Events.DIRTY, 0);
        long id = ContentUris.parseId(cp.insert(sa(Events.CONTENT_URI, compte), v));
        rappels(id, maitre, v);
        Temps.Moment debut = Temps.lire(maitre.prop("DTSTART"));
        for (Composant e : cal.enfants("VEVENT")) {
            if (e == maitre || e.prop("RECURRENCE-ID") == null) continue;
            if (!memeUid(e, maitre)) continue;
            ContentValues ve = valeurs(e, true);
            ve.put(Events.CALENDAR_ID, agenda);
            ve.put(Events.ORIGINAL_SYNC_ID, f.url);
            ve.put(Events.ORIGINAL_ID, id);
            ve.put(Events.ORIGINAL_INSTANCE_TIME, Temps.lire(e.prop("RECURRENCE-ID")).ms);
            ve.put(Events.ORIGINAL_ALL_DAY, debut.journee ? 1 : 0);
            ve.put(Events.DIRTY, 0);
            long ide = ContentUris.parseId(cp.insert(sa(Events.CONTENT_URI, compte), ve));
            rappels(ide, e, ve);
        }
    }

    @Override
    public void remplacer(Synchro.FicheLocale l, Dav.Fiche f) throws Exception {
        effacer(l);
        creer(f);
    }

    @Override
    public void effacer(Synchro.FicheLocale l) throws Exception {
        cp.delete(sa(Events.CONTENT_URI, compte), Events.ORIGINAL_ID + "=?", new String[]{Long.toString(l.id)});
        cp.delete(evenement(l.id), null, null);
    }

    @Override
    public void envoyee(Synchro.FicheLocale l, String url, String etag, String donnees) throws Exception {
        ContentValues v = new ContentValues();
        v.put(Events._SYNC_ID, url);
        v.put(Events.SYNC_DATA1, etag);
        v.put(Events.SYNC_DATA2, donnees);
        v.put(Events.DIRTY, 0);
        cp.update(evenement(l.id), v, null, null);
        // Exceptions : supprimées pour de bon si effacées ici, sinon « propres ».
        cp.delete(sa(Events.CONTENT_URI, compte), Events.ORIGINAL_ID + "=? AND " + Events.DELETED + "=1",
                new String[]{Long.toString(l.id)});
        ContentValues e = new ContentValues();
        e.put(Events.DIRTY, 0);
        e.put(Events.ORIGINAL_SYNC_ID, url);
        cp.update(sa(Events.CONTENT_URI, compte), e, Events.ORIGINAL_ID + "=?", new String[]{Long.toString(l.id)});
    }

    private void rappels(long id, Composant ev, ContentValues v) throws Exception {
        for (int m : minutesRappels(ev, v)) {
            ContentValues r = new ContentValues();
            r.put(Reminders.EVENT_ID, id);
            r.put(Reminders.MINUTES, m);
            r.put(Reminders.METHOD, Reminders.METHOD_ALERT);
            cp.insert(sa(Reminders.CONTENT_URI, compte), r);
        }
    }

    static Composant maitre(Composant cal) {
        Composant premier = null;
        for (Composant e : cal.enfants("VEVENT")) {
            if (e.prop("DTSTART") == null) continue;
            if (e.prop("RECURRENCE-ID") == null) return e;
            if (premier == null) premier = e;
        }
        return premier;
    }

    static boolean memeUid(Composant a, Composant b) {
        String x = a.texte("UID"), y = b.texte("UID");
        return x == null || y == null || x.equals(y);
    }

    /** VEVENT -> colonnes Events. Pur : testé sur la JVM. */
    public static ContentValues valeurs(Composant e, boolean exception) {
        ContentValues v = new ContentValues();
        v.put(Events.TITLE, e.texte("SUMMARY") == null ? "" : e.texte("SUMMARY"));
        v.put(Events.DESCRIPTION, e.texte("DESCRIPTION"));
        v.put(Events.EVENT_LOCATION, e.texte("LOCATION"));
        v.put(Events.UID_2445, e.texte("UID"));
        Temps.Moment debut = Temps.lire(e.prop("DTSTART"));
        long fin;
        String tzFin = debut.tz;
        if (e.prop("DTEND") != null) {
            Temps.Moment f = Temps.lire(e.prop("DTEND"));
            fin = f.ms;
            tzFin = f.tz;
        } else if (e.prop("DURATION") != null) {
            fin = debut.ms + Temps.duree(e.prop("DURATION").valeur);
        } else {
            fin = debut.ms + (debut.journee ? 86400000L : 0);
        }
        if (fin < debut.ms) fin = debut.ms;
        v.put(Events.DTSTART, debut.ms);
        v.put(Events.EVENT_TIMEZONE, debut.tz);
        v.put(Events.ALL_DAY, debut.journee ? 1 : 0);
        boolean repete = !exception && (e.prop("RRULE") != null || e.prop("RDATE") != null);
        if (repete) {
            long d = fin - debut.ms;
            v.put(Events.DURATION, debut.journee ? "P" + Math.max(1, d / 86400000L) + "D" : "P" + (d / 1000) + "S");
            v.putNull(Events.DTEND);
            if (e.prop("RRULE") != null) v.put(Events.RRULE, e.prop("RRULE").valeur);
            if (e.prop("EXRULE") != null) v.put(Events.EXRULE, e.prop("EXRULE").valeur);
            List<Long> rdates = new ArrayList<>(), exdates = new ArrayList<>();
            for (Composant.Prop p : e.toutes("RDATE")) rdates.addAll(Temps.liste(p));
            for (Composant.Prop p : e.toutes("EXDATE")) exdates.addAll(Temps.liste(p));
            if (!rdates.isEmpty()) v.put(Events.RDATE, Temps.pourAndroid(rdates, debut.journee));
            if (!exdates.isEmpty()) v.put(Events.EXDATE, Temps.pourAndroid(exdates, debut.journee));
        } else {
            v.put(Events.DTEND, fin);
            v.put(Events.EVENT_END_TIMEZONE, tzFin);
        }
        String transp = e.texte("TRANSP");
        v.put(Events.AVAILABILITY, "TRANSPARENT".equalsIgnoreCase(transp) ? Events.AVAILABILITY_FREE
                : Events.AVAILABILITY_BUSY);
        String st = e.texte("STATUS");
        if (st != null) v.put(Events.STATUS, "CANCELLED".equalsIgnoreCase(st) ? Events.STATUS_CANCELED
                : "TENTATIVE".equalsIgnoreCase(st) ? Events.STATUS_TENTATIVE : Events.STATUS_CONFIRMED);
        String cl = e.texte("CLASS");
        v.put(Events.ACCESS_LEVEL, "PRIVATE".equalsIgnoreCase(cl) ? Events.ACCESS_PRIVATE
                : "CONFIDENTIAL".equalsIgnoreCase(cl) ? Events.ACCESS_CONFIDENTIAL
                : "PUBLIC".equalsIgnoreCase(cl) ? Events.ACCESS_PUBLIC : Events.ACCESS_DEFAULT);
        v.put(Events.HAS_ALARM, e.enfants("VALARM").isEmpty() ? 0 : 1);
        return v;
    }

    /** Minutes avant le début de chaque rappel (VALARM). */
    public static List<Integer> minutesRappels(Composant e, ContentValues v) {
        List<Integer> r = new ArrayList<>();
        long debut = v.getAsLong(Events.DTSTART);
        Long fin = v.getAsLong(Events.DTEND);
        for (Composant a : e.enfants("VALARM")) {
            Composant.Prop t = a.prop("TRIGGER");
            if (t == null) continue;
            try {
                long ms;
                if ("DATE-TIME".equalsIgnoreCase(t.param("VALUE")) || t.valeur.matches("\\d{8}T.*")) {
                    ms = debut - Temps.lire(t).ms;
                } else {
                    ms = -Temps.duree(t.valeur);
                    if ("END".equalsIgnoreCase(t.param("RELATED")) && fin != null) ms -= fin - debut;
                }
                int m = (int) (ms / 60000L);
                if (!r.contains(m)) r.add(m);
            } catch (Exception ignore) {
            }
        }
        return r;
    }

    // -- Android -> serveur ----------------------------------------------------------------
    @Override
    public String exporter(Synchro.FicheLocale f) throws Exception {
        ContentValues maitre = ligne(evenement(f.id));
        List<Integer> rappels = rappelsLocaux(f.id);
        List<ContentValues> exceptions = new ArrayList<>();
        Cursor c = cp.query(sa(Events.CONTENT_URI, compte), null, Events.ORIGINAL_ID + "=?",
                new String[]{Long.toString(f.id)}, null);
        try {
            while (c.moveToNext()) {
                ContentValues v = new ContentValues();
                DatabaseUtils.cursorRowToContentValues(c, v);
                exceptions.add(v);
            }
        } finally {
            c.close();
        }
        return ics(maitre.getAsString(Events.SYNC_DATA2), maitre, rappels, exceptions);
    }

    private ContentValues ligne(Uri u) throws Exception {
        Cursor c = cp.query(u, null, null, null, null);
        try {
            ContentValues v = new ContentValues();
            if (c.moveToFirst()) DatabaseUtils.cursorRowToContentValues(c, v);
            return v;
        } finally {
            c.close();
        }
    }

    private List<Integer> rappelsLocaux(long id) throws Exception {
        List<Integer> r = new ArrayList<>();
        Cursor c = cp.query(sa(Reminders.CONTENT_URI, compte), new String[]{Reminders.MINUTES},
                Reminders.EVENT_ID + "=?", new String[]{Long.toString(id)}, null);
        try {
            while (c.moveToNext()) r.add(c.getInt(0));
        } finally {
            c.close();
        }
        return r;
    }

    /** Reconstruit le .ics : champs d'Android, tout le reste de l'original gardé. Pur : testé sur la JVM. */
    public static String ics(String origine, ContentValues m, List<Integer> rappels, List<ContentValues> exceptions) {
        Composant cal;
        if (origine != null && !origine.isEmpty()) {
            cal = Composant.lire(origine);
        } else {
            cal = new Composant("VCALENDAR");
            cal.ajouter("VERSION", "2.0");
            cal.ajouter("PRODID", PRODID);
        }
        Composant ev = maitre(cal);
        if (ev == null) {
            ev = new Composant("VEVENT");
            String uid = m.getAsString(Events.UID_2445);
            ev.ajouter("UID", uid != null && !uid.isEmpty() ? uid : UUID.randomUUID().toString());
            cal.enfants.add(ev);
        }
        boolean journee = entier(m, Events.ALL_DAY) != 0;
        String tz = journee ? "UTC" : m.getAsString(Events.EVENT_TIMEZONE);
        if (tz == null) tz = TimeZone.getDefault().getID();
        Set<String> fuseaux = new HashSet<>();

        // Occurrences annulées ici -> EXDATE ; exceptions gardées -> VEVENT avec RECURRENCE-ID.
        List<Long> annulees = new ArrayList<>();
        Map<Long, Composant> anciennes = new HashMap<>();
        List<Composant> autres = new ArrayList<>();
        for (Composant e : cal.enfants) {
            if (e.nom.equals("VEVENT") && e != ev && e.prop("RECURRENCE-ID") != null && memeUid(e, ev)) {
                try {
                    anciennes.put(Temps.lire(e.prop("RECURRENCE-ID")).ms, e);
                } catch (Exception ignore) {
                }
            } else autres.add(e);
        }
        cal.enfants.clear();
        cal.enfants.addAll(autres);
        for (ContentValues x : exceptions) {
            Long instant = x.getAsLong(Events.ORIGINAL_INSTANCE_TIME);
            if (instant == null) continue;
            if (entier(x, Events.DELETED) != 0 || entier(x, Events.STATUS) == Events.STATUS_CANCELED) {
                annulees.add(instant);
                continue;
            }
            Composant e = anciennes.get(instant);
            if (e == null) {
                e = new Composant("VEVENT");
                e.ajouter("UID", ev.texte("UID") == null ? "" : ev.texte("UID"));
            }
            e.enlever("RECURRENCE-ID");
            ajouterDate(e, "RECURRENCE-ID", instant, tz, journee, fuseaux);
            remplir(e, x, null, fuseaux);
            cal.enfants.add(e);
        }
        remplir(ev, m, annulees, fuseaux);
        // Rappels : on garde les VALARM d'origine si l'ensemble n'a pas changé.
        ContentValues avant = valeursSansErreur(ev, m);
        List<Integer> anciens = avant == null ? new ArrayList<Integer>() : minutesRappels(ev, avant);
        if (!new HashSet<>(anciens).equals(new HashSet<>(rappels))) {
            ev.enfants.removeAll(ev.enfants("VALARM"));
            for (int minutes : rappels) {
                Composant a = new Composant("VALARM");
                a.ajouter("ACTION", "DISPLAY");
                a.ajouterTexte("DESCRIPTION", m.getAsString(Events.TITLE) == null ? "Rappel" : m.getAsString(Events.TITLE));
                a.ajouter("TRIGGER", (minutes >= 0 ? "-" : "") + "PT" + Math.abs(minutes) + "M");
                ev.enfants.add(a);
            }
        }
        // Un VTIMEZONE pour chaque fuseau utilisé (gardé s'il était déjà là).
        Set<String> presents = new HashSet<>();
        for (Composant t : cal.enfants("VTIMEZONE")) presents.add(t.texte("TZID"));
        int position = 0;
        for (String f : fuseaux) {
            if (presents.contains(f)) continue;
            try {
                cal.enfants.add(position++, Temps.vtimezone(f));
            } catch (Exception ignore) {
            }
        }
        return cal.ecrire();
    }

    private static ContentValues valeursSansErreur(Composant ev, ContentValues m) {
        ContentValues v = new ContentValues();
        v.put(Events.DTSTART, m.getAsLong(Events.DTSTART));
        if (m.getAsLong(Events.DTEND) != null) v.put(Events.DTEND, m.getAsLong(Events.DTEND));
        return v;
    }

    private static int entier(ContentValues v, String col) {
        Integer i = v.getAsInteger(col);
        return i == null ? 0 : i;
    }

    /** Copie les champs d'Android dans un VEVENT existant (les autres propriétés restent). */
    static void remplir(Composant e, ContentValues m, List<Long> annulees, Set<String> fuseaux) {
        boolean journee = entier(m, Events.ALL_DAY) != 0;
        String tz = journee ? "UTC" : m.getAsString(Events.EVENT_TIMEZONE);
        if (tz == null) tz = TimeZone.getDefault().getID();
        e.remplacerTexte("SUMMARY", m.getAsString(Events.TITLE));
        e.remplacerTexte("DESCRIPTION", m.getAsString(Events.DESCRIPTION));
        e.remplacerTexte("LOCATION", m.getAsString(Events.EVENT_LOCATION));
        e.enlever("DTSTART", "DTEND", "DURATION", "DTSTAMP", "LAST-MODIFIED");
        if (annulees != null) e.enlever("RRULE", "RDATE", "EXDATE", "EXRULE");
        long debut = m.getAsLong(Events.DTSTART);
        ajouterDate(e, "DTSTART", debut, tz, journee, fuseaux);
        Long fin = m.getAsLong(Events.DTEND);
        String duree = m.getAsString(Events.DURATION);
        if (fin == null && duree != null) fin = debut + Temps.duree(duree);
        if (fin != null) {
            String tzFin = m.getAsString(Events.EVENT_END_TIMEZONE);
            ajouterDate(e, "DTEND", fin, journee ? "UTC" : tzFin == null ? tz : tzFin, journee, fuseaux);
        }
        if (annulees != null) {
            String rrule = m.getAsString(Events.RRULE);
            if (rrule != null && !rrule.isEmpty()) e.ajouter("RRULE", rrule);
            String exrule = m.getAsString(Events.EXRULE);
            if (exrule != null && !exrule.isEmpty()) e.ajouter("EXRULE", exrule);
            List<Long> ex = Temps.depuisAndroid(m.getAsString(Events.EXDATE));
            ex.addAll(annulees);
            for (long x : new java.util.TreeSet<>(ex)) ajouterDate(e, "EXDATE", x, tz, journee, fuseaux);
            for (long x : Temps.depuisAndroid(m.getAsString(Events.RDATE))) ajouterDate(e, "RDATE", x, tz, journee, fuseaux);
        }
        Integer dispo = m.getAsInteger(Events.AVAILABILITY);
        e.enlever("TRANSP");
        e.ajouter("TRANSP", dispo != null && dispo == Events.AVAILABILITY_FREE ? "TRANSPARENT" : "OPAQUE");
        Integer st = m.getAsInteger(Events.STATUS);
        e.enlever("STATUS");
        if (st != null) e.ajouter("STATUS", st == Events.STATUS_CANCELED ? "CANCELLED"
                : st == Events.STATUS_TENTATIVE ? "TENTATIVE" : "CONFIRMED");
        Integer acces = m.getAsInteger(Events.ACCESS_LEVEL);
        e.enlever("CLASS");
        if (acces != null && acces != Events.ACCESS_DEFAULT) e.ajouter("CLASS", acces == Events.ACCESS_PRIVATE
                ? "PRIVATE" : acces == Events.ACCESS_CONFIDENTIAL ? "CONFIDENTIAL" : "PUBLIC");
        String maintenant = Temps.format(System.currentTimeMillis(), "yyyyMMdd'T'HHmmss'Z'", TimeZone.getTimeZone("UTC"));
        e.ajouter("DTSTAMP", maintenant);
        e.ajouter("LAST-MODIFIED", maintenant);
        String seq = e.texte("SEQUENCE");
        e.enlever("SEQUENCE");
        int s = 0;
        try {
            s = seq == null ? 0 : Integer.parseInt(seq.trim()) + 1;
        } catch (NumberFormatException ignore) {
        }
        e.ajouter("SEQUENCE", Integer.toString(s));
    }

    static void ajouterDate(Composant e, String nom, long ms, String tz, boolean journee, Set<String> fuseaux) {
        if (journee) {
            e.ajouter(nom, Temps.format(ms, "yyyyMMdd", TimeZone.getTimeZone("UTC"))).avec("VALUE", "DATE");
        } else if ("UTC".equals(tz) || "GMT".equals(tz) || "Etc/UTC".equals(tz)) {
            e.ajouter(nom, Temps.format(ms, "yyyyMMdd'T'HHmmss'Z'", TimeZone.getTimeZone("UTC")));
        } else {
            e.ajouter(nom, Temps.format(ms, "yyyyMMdd'T'HHmmss", TimeZone.getTimeZone(tz))).avec("TZID", tz);
            fuseaux.add(tz);
        }
    }
}
