package io.github.syncmaison.android.dav;

import android.accounts.Account;
import android.content.ContentProviderOperation;
import android.content.ContentResolver;
import android.content.ContentUris;
import android.content.ContentValues;
import android.content.Context;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.net.Uri;
import android.provider.CalendarContract;
import android.provider.CalendarContract.Calendars;
import android.provider.CalendarContract.Events;
import android.provider.CalendarContract.Reminders;
import android.provider.ContactsContract;
import android.provider.ContactsContract.CommonDataKinds.Email;
import android.provider.ContactsContract.CommonDataKinds.Phone;
import android.provider.ContactsContract.CommonDataKinds.Photo;
import android.provider.ContactsContract.CommonDataKinds.StructuredName;
import android.provider.ContactsContract.Data;
import android.provider.ContactsContract.RawContacts;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Copie dans le compte SyncMaison les contacts et les événements déjà sur l'appareil
 * (compte Samsung, Google, « Téléphone », carte SIM…). Les originaux ne sont jamais touchés.
 * Les copies sont « à envoyer » : la synchro suivante les met sur le NAS.
 * Un contact déjà présent dans SyncMaison (même fiche liée par Android) n'est pas recopié,
 * et un événement déjà copié n'est pas recopié (liste gardée dans les préférences).
 */
public class Importer {
    public static class Bilan {
        public int contacts, evenements, exceptions;
        public String agenda;  // nom de l'agenda SyncMaison qui reçoit les événements (null : aucun encore)
    }

    /** Types de données recopiés (les groupes, sonneries, etc. restent propres à l'appareil). */
    private static final Set<String> TYPES = new HashSet<>(java.util.Arrays.asList(
            StructuredName.CONTENT_ITEM_TYPE, ContactsContract.CommonDataKinds.Nickname.CONTENT_ITEM_TYPE,
            Phone.CONTENT_ITEM_TYPE, Email.CONTENT_ITEM_TYPE,
            ContactsContract.CommonDataKinds.StructuredPostal.CONTENT_ITEM_TYPE,
            ContactsContract.CommonDataKinds.Organization.CONTENT_ITEM_TYPE,
            ContactsContract.CommonDataKinds.Note.CONTENT_ITEM_TYPE,
            ContactsContract.CommonDataKinds.Event.CONTENT_ITEM_TYPE,
            ContactsContract.CommonDataKinds.Website.CONTENT_ITEM_TYPE, Photo.CONTENT_ITEM_TYPE));

    // -- contacts ---------------------------------------------------------------------------
    public static Bilan contacts(Context ctx, Account compte, boolean faire, Bilan b) throws Exception {
        ContentResolver cr = ctx.getContentResolver();
        Map<Long, List<Long>> parContact = new LinkedHashMap<>();
        Set<Long> dejaLa = new HashSet<>();
        Cursor c = cr.query(RawContacts.CONTENT_URI,
                new String[]{RawContacts._ID, RawContacts.CONTACT_ID, RawContacts.ACCOUNT_TYPE},
                RawContacts.DELETED + "=0", null, null);
        try {
            while (c.moveToNext()) {
                long contact = c.getLong(1);
                if (compte.type.equals(c.getString(2))) {
                    dejaLa.add(contact);
                } else {
                    List<Long> l = parContact.get(contact);
                    if (l == null) parContact.put(contact, l = new ArrayList<>());
                    l.add(c.getLong(0));
                }
            }
        } finally {
            c.close();
        }
        ArrayList<ContentProviderOperation> ops = new ArrayList<>();
        for (Map.Entry<Long, List<Long>> e : parContact.entrySet()) {
            if (dejaLa.contains(e.getKey())) continue;
            List<ContentValues> lignes = donnees(cr, e.getValue());
            if (lignes.isEmpty()) continue;
            b.contacts++;
            if (!faire) continue;
            int debut = ops.size();
            ContentValues rc = new ContentValues();
            rc.put(RawContacts.ACCOUNT_NAME, compte.name);
            rc.put(RawContacts.ACCOUNT_TYPE, compte.type);
            // Sans le drapeau « adaptateur de synchro » : Android marque la fiche « à envoyer ».
            ops.add(ContentProviderOperation.newInsert(RawContacts.CONTENT_URI).withValues(rc).build());
            for (ContentValues d : lignes)
                ops.add(ContentProviderOperation.newInsert(Data.CONTENT_URI)
                        .withValueBackReference(Data.RAW_CONTACT_ID, debut).withValues(d).build());
            if (ops.size() > 300) {
                cr.applyBatch(ContactsContract.AUTHORITY, ops);
                ops.clear();
            }
        }
        if (!ops.isEmpty()) cr.applyBatch(ContactsContract.AUTHORITY, ops);
        return b;
    }

    /** Les données de toutes les fiches liées d'un contact, sans doublons. */
    private static List<ContentValues> donnees(ContentResolver cr, List<Long> fiches) {
        StringBuilder ids = new StringBuilder();
        for (Long id : fiches) ids.append(ids.length() == 0 ? "" : ",").append(id);
        List<ContentValues> r = new ArrayList<>();
        Set<String> vus = new HashSet<>();
        String[] colonnes = new String[18];
        colonnes[0] = Data.MIMETYPE;
        colonnes[1] = Data.IS_PRIMARY;
        colonnes[2] = Data.IS_SUPER_PRIMARY;
        for (int i = 1; i <= 15; i++) colonnes[2 + i] = "data" + i;
        Cursor c = cr.query(Data.CONTENT_URI, colonnes, Data.RAW_CONTACT_ID + " IN (" + ids + ")", null,
                Data.RAW_CONTACT_ID);
        try {
            while (c.moveToNext()) {
                String type = c.getString(0);
                if (!TYPES.contains(type)) continue;
                String cle = cle(type, c.getString(3));
                if (Photo.CONTENT_ITEM_TYPE.equals(type)) {
                    if (c.isNull(17)) continue;
                    cle = type;  // une seule photo
                }
                if (cle == null || !vus.add(cle)) continue;
                ContentValues v = new ContentValues();
                v.put(Data.MIMETYPE, type);
                if (c.getInt(1) != 0) v.put(Data.IS_PRIMARY, 1);
                for (int i = 1; i <= 14; i++) if (!c.isNull(2 + i)) v.put("data" + i, c.getString(2 + i));
                if (!c.isNull(17)) v.put("data15", c.getBlob(17));
                r.add(v);
            }
        } finally {
            c.close();
        }
        return r;
    }

    public static String cle(String type, String valeur) {
        if (StructuredName.CONTENT_ITEM_TYPE.equals(type)) return type;  // un seul nom
        if (valeur == null || valeur.trim().isEmpty()) return null;
        if (Phone.CONTENT_ITEM_TYPE.equals(type)) {
            String chiffres = valeur.replaceAll("[^0-9]", "");
            if (chiffres.length() > 10) chiffres = chiffres.substring(chiffres.length() - 10);
            return type + chiffres;
        }
        if (Email.CONTENT_ITEM_TYPE.equals(type)) return type + valeur.trim().toLowerCase(Locale.ROOT);
        return type + valeur.trim();
    }

    // -- événements ------------------------------------------------------------------------
    public static final String[] COLONNES = {Events._ID, Events.CALENDAR_ID, Events.TITLE, Events.DESCRIPTION,
            Events.EVENT_LOCATION, Events.DTSTART, Events.DTEND, Events.DURATION, Events.ALL_DAY,
            Events.EVENT_TIMEZONE, Events.EVENT_END_TIMEZONE, Events.RRULE, Events.RDATE, Events.EXRULE,
            Events.EXDATE, Events.AVAILABILITY, Events.ACCESS_LEVEL, Events.HAS_ALARM};

    public static Bilan evenements(Context ctx, Account compte, boolean faire, Bilan b) throws Exception {
        ContentResolver cr = ctx.getContentResolver();
        long cible = -1;
        StringBuilder sources = new StringBuilder();
        Cursor c = cr.query(Calendars.CONTENT_URI, new String[]{Calendars._ID, Calendars.ACCOUNT_TYPE,
                Calendars.CALENDAR_ACCESS_LEVEL, Calendars.NAME, Calendars.CALENDAR_DISPLAY_NAME}, null, null, null);
        try {
            while (c.moveToNext()) {
                if (compte.type.equals(c.getString(1))) {
                    String nom = c.getString(3);
                    if (cible < 0 || (nom != null && nom.endsWith("/agenda/"))) {
                        cible = c.getLong(0);
                        b.agenda = c.getString(4);
                    }
                } else if (c.getInt(2) >= Calendars.CAL_ACCESS_CONTRIBUTOR) {
                    // Les agendas en lecture seule (jours fériés, anniversaires) ne sont pas copiés.
                    sources.append(sources.length() == 0 ? "" : ",").append(c.getLong(0));
                }
            }
        } finally {
            c.close();
        }
        if (cible < 0 || sources.length() == 0) return b;
        SharedPreferences prefs = Compte.prefs(ctx);
        Set<String> copies = new HashSet<>(prefs.getStringSet("importes", new HashSet<String>()));
        Cursor ex = cr.query(Events.CONTENT_URI, new String[]{Events._ID},
                Events.CALENDAR_ID + " IN (" + sources + ") AND " + Events.DELETED + "=0 AND "
                        + Events.ORIGINAL_ID + " IS NOT NULL", null, null);
        try {
            b.exceptions = ex.getCount();  // instances modifiées d'une répétition : non copiées
        } finally {
            ex.close();
        }
        Cursor e = cr.query(Events.CONTENT_URI, COLONNES, Events.CALENDAR_ID + " IN (" + sources + ") AND "
                + Events.DELETED + "=0 AND " + Events.ORIGINAL_ID + " IS NULL", null, null);
        try {
            while (e.moveToNext()) {
                String marque = e.getLong(1) + ":" + e.getLong(0);
                if (copies.contains(marque) || e.isNull(5)) continue;
                b.evenements++;
                if (!faire) continue;
                ContentValues v = valeurs(e, cible);
                long id = ContentUris.parseId(cr.insert(Events.CONTENT_URI, v));
                copierRappels(cr, e.getLong(0), id);
                copies.add(marque);
                if (copies.size() % 50 == 0) prefs.edit().putStringSet("importes", new HashSet<>(copies)).apply();
            }
        } finally {
            e.close();
            prefs.edit().putStringSet("importes", copies).apply();
        }
        return b;
    }

    public static ContentValues valeurs(Cursor e, long cible) {
        ContentValues v = new ContentValues();
        v.put(Events.CALENDAR_ID, cible);
        for (int i = 2; i < COLONNES.length - 1; i++) {
            if (e.isNull(i)) continue;
            switch (e.getType(i)) {
                case Cursor.FIELD_TYPE_INTEGER:
                    v.put(COLONNES[i], e.getLong(i));
                    break;
                default:
                    v.put(COLONNES[i], e.getString(i));
            }
        }
        long debut = e.getLong(5);
        boolean journee = e.getInt(8) != 0;
        if (!v.containsKey(Events.EVENT_TIMEZONE)) v.put(Events.EVENT_TIMEZONE, journee ? "UTC" : java.util.TimeZone.getDefault().getID());
        boolean repete = v.containsKey(Events.RRULE) || v.containsKey(Events.RDATE);
        if (repete) {  // Android veut une durée (et pas de fin) pour un événement qui se répète
            if (!v.containsKey(Events.DURATION)) {
                long fin = v.containsKey(Events.DTEND) ? v.getAsLong(Events.DTEND) : debut + (journee ? 86400000L : 3600000L);
                v.put(Events.DURATION, journee ? "P" + Math.max(1, (fin - debut) / 86400000L) + "D"
                        : "P" + Math.max(0, (fin - debut) / 1000L) + "S");
            }
            v.remove(Events.DTEND);
        } else {
            if (!v.containsKey(Events.DTEND)) v.put(Events.DTEND, debut + (journee ? 86400000L : 3600000L));
            v.remove(Events.DURATION);
        }
        return v;
    }

    private static void copierRappels(ContentResolver cr, long source, long id) {
        Cursor r = cr.query(Reminders.CONTENT_URI, new String[]{Reminders.MINUTES, Reminders.METHOD},
                Reminders.EVENT_ID + "=?", new String[]{Long.toString(source)}, null);
        if (r == null) return;
        try {
            while (r.moveToNext()) {
                ContentValues v = new ContentValues();
                v.put(Reminders.EVENT_ID, id);
                v.put(Reminders.MINUTES, r.getInt(0));
                v.put(Reminders.METHOD, r.getInt(1));
                try {
                    cr.insert(Reminders.CONTENT_URI, v);
                } catch (Exception ignore) {
                }
            }
        } finally {
            r.close();
        }
    }
}
