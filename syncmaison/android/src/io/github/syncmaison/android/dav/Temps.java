package io.github.syncmaison.android.dav;

import java.text.SimpleDateFormat;
import java.time.DayOfWeek;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.time.zone.ZoneOffsetTransitionRule;
import java.time.zone.ZoneRules;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.TimeZone;

/** Dates iCalendar <-> millisecondes Android. */
public class Temps {
    public static final class Moment {
        public final long ms;
        public final String tz;  // fuseau Android (UTC pour une journée entière)
        public final boolean journee;

        Moment(long ms, String tz, boolean journee) {
            this.ms = ms;
            this.tz = tz;
            this.journee = journee;
        }
    }

    /** Fuseau d'un TZID : nom standard, ou nom Windows/Outlook courant, sinon le fuseau de l'appareil. */
    public static TimeZone fuseau(String tzid) {
        if (tzid == null) return TimeZone.getDefault();
        String t = tzid.startsWith("/") ? tzid.substring(1) : tzid;
        for (String id : TimeZone.getAvailableIDs()) if (id.equals(t)) return TimeZone.getTimeZone(id);
        // Quelques noms Windows fréquents (Outlook) ; les noms qui finissent par un nom IANA (« .../America/Toronto »).
        String[][] windows = {{"Eastern Standard Time", "America/Toronto"}, {"Central Standard Time", "America/Chicago"},
                {"Mountain Standard Time", "America/Edmonton"}, {"Pacific Standard Time", "America/Vancouver"},
                {"Atlantic Standard Time", "America/Halifax"}, {"Romance Standard Time", "Europe/Paris"},
                {"GMT Standard Time", "Europe/London"}, {"UTC", "UTC"}};
        for (String[] w : windows) if (t.equalsIgnoreCase(w[0])) return TimeZone.getTimeZone(w[1]);
        for (String id : TimeZone.getAvailableIDs()) if (id.contains("/") && t.endsWith(id)) return TimeZone.getTimeZone(id);
        return TimeZone.getDefault();
    }

    public static Moment lire(Composant.Prop p) {
        String v = p.valeur.trim();
        if (v.length() == 8 || "DATE".equalsIgnoreCase(p.param("VALUE"))) {
            return new Moment(analyser(v.substring(0, 8), "yyyyMMdd", TimeZone.getTimeZone("UTC")), "UTC", true);
        }
        if (v.endsWith("Z")) {
            return new Moment(analyser(v.substring(0, 15), "yyyyMMdd'T'HHmmss", TimeZone.getTimeZone("UTC")), "UTC", false);
        }
        TimeZone tz = fuseau(p.param("TZID"));
        return new Moment(analyser(v.substring(0, 15), "yyyyMMdd'T'HHmmss", tz), tz.getID(), false);
    }

    /** Liste de dates (EXDATE, RDATE) -> millisecondes. */
    public static List<Long> liste(Composant.Prop p) {
        List<Long> r = new ArrayList<>();
        for (String morceau : p.valeur.split(",")) {
            Composant.Prop q = new Composant.Prop(p.nom, morceau.trim());
            q.params.putAll(p.params);
            if (morceau.contains("/")) continue;  // période : pas gérée
            try {
                r.add(lire(q).ms);
            } catch (Exception ignore) {
            }
        }
        return r;
    }

    static long analyser(String v, String format, TimeZone tz) {
        SimpleDateFormat f = new SimpleDateFormat(format, Locale.ROOT);
        f.setTimeZone(tz);
        f.setLenient(false);
        try {
            return f.parse(v).getTime();
        } catch (java.text.ParseException e) {
            throw new IllegalArgumentException("Date illisible : " + v);
        }
    }

    public static String format(long ms, String format, TimeZone tz) {
        SimpleDateFormat f = new SimpleDateFormat(format, Locale.ROOT);
        f.setTimeZone(tz);
        return f.format(new Date(ms));
    }

    /** Valeur EXDATE/RDATE au format qu'Android comprend (UTC, ou dates seules pour une journée entière). */
    public static String pourAndroid(List<Long> l, boolean journee) {
        StringBuilder b = new StringBuilder();
        for (long ms : l) {
            if (b.length() > 0) b.append(',');
            b.append(journee ? format(ms, "yyyyMMdd", TimeZone.getTimeZone("UTC"))
                    : format(ms, "yyyyMMdd'T'HHmmss'Z'", TimeZone.getTimeZone("UTC")));
        }
        return b.toString();
    }

    /** EXDATE/RDATE d'Android (« TZID;20250101T100000,... » ou UTC) -> millisecondes. */
    public static List<Long> depuisAndroid(String s) {
        List<Long> r = new ArrayList<>();
        if (s == null || s.isEmpty()) return r;
        TimeZone tz = TimeZone.getTimeZone("UTC");
        int pv = s.indexOf(';');
        if (pv > 0) {
            tz = fuseau(s.substring(0, pv));
            s = s.substring(pv + 1);
        }
        for (String m : s.split(",")) {
            m = m.trim();
            try {
                if (m.length() == 8) r.add(analyser(m, "yyyyMMdd", TimeZone.getTimeZone("UTC")));
                else if (m.endsWith("Z")) r.add(analyser(m.substring(0, 15), "yyyyMMdd'T'HHmmss", TimeZone.getTimeZone("UTC")));
                else r.add(analyser(m.substring(0, 15), "yyyyMMdd'T'HHmmss", tz));
            } catch (Exception ignore) {
            }
        }
        return r;
    }

    /** Durée iCalendar (P1D, PT1H30M, -PT15M, P1W) -> millisecondes. */
    public static long duree(String d) {
        d = d.trim();
        boolean neg = d.startsWith("-");
        if (d.startsWith("-") || d.startsWith("+")) d = d.substring(1);
        long ms = 0, n = 0;
        boolean temps = false;
        for (char c : d.toCharArray()) {
            if (Character.isDigit(c)) n = n * 10 + (c - '0');
            else {
                switch (c) {
                    case 'T': temps = true; break;
                    case 'W': ms += n * 7 * 86400000L; break;
                    case 'D': ms += n * 86400000L; break;
                    case 'H': ms += n * 3600000L; break;
                    case 'M': if (temps) ms += n * 60000L; break;
                    case 'S': ms += n * 1000L; break;
                    default: break;
                }
                n = 0;
            }
        }
        return neg ? -ms : ms;
    }

    /** VTIMEZONE pour un fuseau (règles actuelles d'heure normale/avancée), d'après java.time. */
    public static Composant vtimezone(String id) {
        ZoneRules rules = ZoneId.of(id).getRules();
        Composant vt = new Composant("VTIMEZONE");
        vt.ajouter("TZID", id);
        List<ZoneOffsetTransitionRule> regles = rules.getTransitionRules();
        if (regles.isEmpty()) {
            ZoneOffset o = rules.getOffset(java.time.Instant.now());
            Composant st = new Composant("STANDARD");
            st.ajouter("DTSTART", "19700101T000000");
            st.ajouter("TZOFFSETFROM", decalage(o));
            st.ajouter("TZOFFSETTO", decalage(o));
            vt.enfants.add(st);
            return vt;
        }
        for (ZoneOffsetTransitionRule r : regles) {
            boolean ete = r.getOffsetAfter().getTotalSeconds() > r.getStandardOffset().getTotalSeconds();
            Composant c = new Composant(ete ? "DAYLIGHT" : "STANDARD");
            java.time.LocalTime heure = r.getLocalTime();
            // L'heure de la règle est exprimée selon getTimeDefinition ; on la ramène à l'heure locale d'avant.
            int dec = r.getTimeDefinition() == ZoneOffsetTransitionRule.TimeDefinition.UTC
                    ? r.getOffsetBefore().getTotalSeconds()
                    : r.getTimeDefinition() == ZoneOffsetTransitionRule.TimeDefinition.STANDARD
                    ? r.getOffsetBefore().getTotalSeconds() - r.getStandardOffset().getTotalSeconds() : 0;
            heure = heure.plusSeconds(dec);
            c.ajouter("DTSTART", String.format(Locale.ROOT, "1970%02d%02dT%02d%02d00", r.getMonth().getValue(),
                    Math.max(1, Math.abs(r.getDayOfMonthIndicator())), heure.getHour(), heure.getMinute()));
            String jour = r.getDayOfWeek() == null ? null : r.getDayOfWeek().name().substring(0, 2);
            String byday;
            int ind = r.getDayOfMonthIndicator();
            if (jour == null) byday = null;
            else if (ind < 0) byday = "-1" + jour;
            else byday = ((ind - 1) / 7 + 1) + jour;
            c.ajouter("RRULE", "FREQ=YEARLY;BYMONTH=" + r.getMonth().getValue()
                    + (byday != null ? ";BYDAY=" + byday : ";BYMONTHDAY=" + ind));
            c.ajouter("TZOFFSETFROM", decalage(r.getOffsetBefore()));
            c.ajouter("TZOFFSETTO", decalage(r.getOffsetAfter()));
            vt.enfants.add(c);
        }
        return vt;
    }

    static String decalage(ZoneOffset o) {
        int s = o.getTotalSeconds();
        char signe = s < 0 ? '-' : '+';
        s = Math.abs(s);
        return String.format(Locale.ROOT, "%c%02d%02d", signe, s / 3600, (s % 3600) / 60);
    }

    static boolean dimanche(DayOfWeek d) {
        return d == DayOfWeek.SUNDAY;
    }
}
