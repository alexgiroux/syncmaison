package io.github.syncmaison.android.dav;

import io.github.syncmaison.android.T;
import android.accounts.Account;
import android.app.Service;
import android.content.AbstractThreadedSyncAdapter;
import android.content.ContentProviderClient;
import android.content.ContentUris;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.SyncResult;
import android.database.Cursor;
import android.graphics.Color;
import android.os.Bundle;
import android.os.IBinder;
import android.provider.CalendarContract;
import android.provider.CalendarContract.Calendars;
import android.provider.ContactsContract;
import android.provider.ContactsContract.RawContacts;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.TimeZone;

/** Synchro Android des contacts et agendas avec le serveur SyncMaison (appelée par le système). */
public class AdaptateurSync extends AbstractThreadedSyncAdapter {

    public AdaptateurSync(Context c) {
        super(c, true, false);
    }

    public static class Contacts_ extends Service {
        private static AdaptateurSync a;

        @Override
        public IBinder onBind(Intent i) {
            synchronized (Contacts_.class) {
                if (a == null) a = new AdaptateurSync(getApplicationContext());
            }
            return a.getSyncAdapterBinder();
        }
    }

    public static class Agendas_ extends Service {
        private static AdaptateurSync a;

        @Override
        public IBinder onBind(Intent i) {
            synchronized (Agendas_.class) {
                if (a == null) a = new AdaptateurSync(getApplicationContext());
            }
            return a.getSyncAdapterBinder();
        }
    }

    @Override
    public void onPerformSync(Account compte, Bundle extras, String autorite, ContentProviderClient cp,
                              SyncResult res) {
        T.init(getContext());
        Context c = getContext();
        boolean contacts = ContactsContract.AUTHORITY.equals(autorite);
        String quoi = contacts ? "Contacts" : "Agendas";
        Synchro.Bilan bilan = new Synchro.Bilan();
        try {
            Dav dav = Compte.dav(c, compte);
            List<Dav.Carnet> carnets = new ArrayList<>();
            for (Dav.Carnet k : dav.collections())
                if (k.genre == (contacts ? Dav.Genre.CONTACTS : Dav.Genre.AGENDA) && (contacts || k.evenements))
                    carnets.add(k);
            memoriserListe(c, contacts, carnets);
            if (contacts) contacts(c, dav, compte, cp, carnets, bilan);
            else agendas(c, dav, compte, cp, carnets, bilan);
            res.stats.numInserts += bilan.recues;
            res.stats.numDeletes += bilan.effacees;
            Compte.prefs(c).edit().putString("etat_" + quoi, bilan.toString())
                    .putLong("quand_" + quoi, System.currentTimeMillis()).apply();
        } catch (Http.Erreur e) {
            if (e.code == 401) res.stats.numAuthExceptions++;
            else res.stats.numIoExceptions++;
            erreur(c, quoi, e);
        } catch (java.io.IOException e) {
            res.stats.numIoExceptions++;
            erreur(c, quoi, e);
        } catch (Exception e) {
            res.databaseError = true;
            erreur(c, quoi, e);
        }
    }

    private static void erreur(Context c, String quoi, Exception e) {
        Compte.prefs(c).edit().putString("etat_" + quoi, "Erreur : " + e.getMessage())
                .putLong("quand_" + quoi, System.currentTimeMillis()).apply();
    }

    /** Liste des carnets/agendas trouvés, pour les interrupteurs de l'app. */
    private static void memoriserListe(Context c, boolean contacts, List<Dav.Carnet> carnets) {
        org.json.JSONArray l = new org.json.JSONArray();
        try {
            for (Dav.Carnet k : carnets) l.put(new org.json.JSONObject().put("url", k.url).put("nom", k.nom));
        } catch (org.json.JSONException ignore) {
        }
        Compte.prefs(c).edit().putString(contacts ? "liste_contacts" : "liste_agendas", l.toString()).apply();
    }

    private static void contacts(Context c, Dav dav, Account compte, ContentProviderClient cp, List<Dav.Carnet> carnets,
                                 Synchro.Bilan bilan) throws Exception {
        List<String> gardes = new ArrayList<>();
        boolean premier = true;
        for (Dav.Carnet k : carnets) {
            if (!Compte.actif(c, k.url)) continue;
            gardes.add(k.url);
            Contacts local = new Contacts(cp, compte, k.url, premier, dav);
            premier = false;
            String ctag = Synchro.synchroniser(dav, k, local, Compte.prefs(c).getString("ctag_" + k.url, null), bilan);
            Compte.prefs(c).edit().putString("ctag_" + k.url, ctag).apply();
        }
        for (Dav.Carnet k : carnets) if (!gardes.contains(k.url)) Compte.prefs(c).edit().remove("ctag_" + k.url).apply();
        // Carnets disparus du serveur ou désactivés : on retire leurs copies de l'appareil.
        Cursor r = cp.query(Contacts.sa(RawContacts.CONTENT_URI, compte), new String[]{RawContacts._ID, RawContacts.SYNC2},
                RawContacts.SYNC2 + " IS NOT NULL", null, null);
        try {
            while (r.moveToNext()) {
                if (!gardes.contains(r.getString(1)))
                    cp.delete(Contacts.sa(ContentUris.withAppendedId(RawContacts.CONTENT_URI, r.getLong(0)), compte), null, null);
            }
        } finally {
            r.close();
        }
    }

    private static void agendas(Context c, Dav dav, Account compte, ContentProviderClient cp, List<Dav.Carnet> carnets,
                                Synchro.Bilan bilan) throws Exception {
        // Agendas déjà créés sur l'appareil (NAME = adresse sur le serveur).
        Map<String, Long> existants = new HashMap<>();
        Cursor q = cp.query(Agenda.sa(Calendars.CONTENT_URI, compte), new String[]{Calendars._ID, Calendars.NAME},
                Calendars.ACCOUNT_NAME + "=? AND " + Calendars.ACCOUNT_TYPE + "=?",
                new String[]{compte.name, compte.type}, null);
        try {
            while (q.moveToNext()) existants.put(q.getString(1), q.getLong(0));
        } finally {
            q.close();
        }
        for (Dav.Carnet k : carnets) {
            if (!Compte.actif(c, k.url)) continue;
            ContentValues v = new ContentValues();
            v.put(Calendars.CALENDAR_DISPLAY_NAME, k.nom);
            v.put(Calendars.CALENDAR_COLOR, couleur(k.couleur));
            Long id = existants.remove(k.url);
            if (id == null) {
                v.put(Calendars.ACCOUNT_NAME, compte.name);
                v.put(Calendars.ACCOUNT_TYPE, compte.type);
                v.put(Calendars.NAME, k.url);
                v.put(Calendars.OWNER_ACCOUNT, compte.name);
                v.put(Calendars.CALENDAR_ACCESS_LEVEL, Calendars.CAL_ACCESS_OWNER);
                v.put(Calendars.SYNC_EVENTS, 1);
                v.put(Calendars.VISIBLE, 1);
                v.put(Calendars.CALENDAR_TIME_ZONE, TimeZone.getDefault().getID());
                v.put(Calendars.ALLOWED_REMINDERS, CalendarContract.Reminders.METHOD_ALERT + ","
                        + CalendarContract.Reminders.METHOD_DEFAULT);
                id = ContentUris.parseId(cp.insert(Agenda.sa(Calendars.CONTENT_URI, compte), v));
            } else {
                cp.update(Agenda.sa(ContentUris.withAppendedId(Calendars.CONTENT_URI, id), compte), v, null, null);
            }
            Agenda local = new Agenda(cp, compte, id);
            String ctag = Synchro.synchroniser(dav, k, local, Compte.prefs(c).getString("ctag_" + k.url, null), bilan);
            Compte.prefs(c).edit().putString("ctag_" + k.url, ctag).apply();
        }
        // Agendas disparus du serveur ou désactivés : retirés de l'appareil (rien n'est effacé sur le serveur).
        for (Map.Entry<String, Long> e : existants.entrySet()) {
            cp.delete(Agenda.sa(ContentUris.withAppendedId(Calendars.CONTENT_URI, e.getValue()), compte), null, null);
            Compte.prefs(c).edit().remove("ctag_" + e.getKey()).apply();
        }
    }

    static int couleur(String c) {
        if (c == null || !c.startsWith("#")) return 0xFF1C71D8;
        try {
            String h = c.substring(1);
            if (h.length() == 8) h = h.substring(0, 6);  // #RRGGBBAA -> #RRGGBB
            return 0xFF000000 | Integer.parseInt(h, 16);
        } catch (Exception e) {
            return 0xFF1C71D8;
        }
    }
}
