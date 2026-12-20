package io.github.syncmaison.android.dav;

import android.accounts.Account;
import android.accounts.AccountManager;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.SharedPreferences;
import android.os.Bundle;
import android.provider.CalendarContract;
import android.provider.ContactsContract;

/** Le compte Android « SyncMaison » qui porte les contacts et les agendas du serveur SyncMaison. */
public class Compte {
    public static final String TYPE = "io.github.syncmaison.android.dav";
    public static final String SERVEUR_DEFAUT = "";
    static final String[] AUTORITES = {ContactsContract.AUTHORITY, CalendarContract.AUTHORITY};

    public static SharedPreferences prefs(Context c) {
        return c.getSharedPreferences("dav", Context.MODE_PRIVATE);
    }

    @SuppressWarnings("MissingPermission")
    public static Account compte(Context c) {
        Account[] l = AccountManager.get(c).getAccountsByType(TYPE);
        return l.length == 0 ? null : l[0];
    }

    public static String serveur(Context c, Account a) {
        String s = AccountManager.get(c).getUserData(a, "serveur");
        return s == null ? SERVEUR_DEFAUT : s;
    }

    public static String utilisateur(Context c, Account a) {
        String s = AccountManager.get(c).getUserData(a, "utilisateur");
        return s == null ? a.name : s;
    }

    public static Dav dav(Context c, Account a) {
        return new Dav(serveur(c, a), utilisateur(c, a), AccountManager.get(c).getPassword(a));
    }

    public static Account creer(Context c, String serveur, String utilisateur, String motDePasse) {
        AccountManager am = AccountManager.get(c);
        Account a = new Account("SyncMaison", TYPE);
        Bundle donnees = new Bundle();
        donnees.putString("serveur", serveur);
        donnees.putString("utilisateur", utilisateur);
        if (!am.addAccountExplicitly(a, motDePasse, donnees)) {
            am.setPassword(a, motDePasse);
            am.setUserData(a, "serveur", serveur);
            am.setUserData(a, "utilisateur", utilisateur);
        }
        for (String aut : AUTORITES) {
            ContentResolver.setIsSyncable(a, aut, 1);
            ContentResolver.setSyncAutomatically(a, aut, true);  // une modif ici déclenche l'envoi
            ContentResolver.addPeriodicSync(a, aut, new Bundle(), 15 * 60);
        }
        // Sinon certaines apps Contacts cachent les fiches « sans groupe ».
        try {
            ContentValues v = new ContentValues();
            v.put(ContactsContract.Settings.ACCOUNT_NAME, a.name);
            v.put(ContactsContract.Settings.ACCOUNT_TYPE, a.type);
            v.put(ContactsContract.Settings.UNGROUPED_VISIBLE, 1);
            v.put(ContactsContract.Settings.SHOULD_SYNC, 1);
            c.getContentResolver().insert(ContactsContract.Settings.CONTENT_URI.buildUpon()
                    .appendQueryParameter(ContactsContract.CALLER_IS_SYNCADAPTER, "true").build(), v);
        } catch (Exception ignore) {
        }
        synchroniser(a);
        return a;
    }

    public static void synchroniser(Account a) {
        Bundle b = new Bundle();
        b.putBoolean(ContentResolver.SYNC_EXTRAS_MANUAL, true);
        b.putBoolean(ContentResolver.SYNC_EXTRAS_EXPEDITED, true);
        for (String aut : AUTORITES) ContentResolver.requestSync(a, aut, b);
    }

    /** Retire le compte : les copies sur l'appareil disparaissent, rien n'est effacé sur le serveur. */
    @SuppressWarnings("deprecation")
    public static void retirer(Context c, Account a) {
        AccountManager.get(c).removeAccount(a, null, null);
        prefs(c).edit().clear().apply();
    }

    public static boolean actif(Context c, String url) {
        return prefs(c).getBoolean("actif_" + url, true);
    }
}
