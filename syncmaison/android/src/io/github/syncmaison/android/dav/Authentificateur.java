package io.github.syncmaison.android.dav;

import android.accounts.AbstractAccountAuthenticator;
import android.accounts.Account;
import android.accounts.AccountAuthenticatorResponse;
import android.accounts.AccountManager;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.os.Bundle;
import android.os.IBinder;

/** Le compte se crée dans l'app SyncMaison (carte « Contacts et calendriers »). */
public class Authentificateur extends AbstractAccountAuthenticator {
    private final Context ctx;

    public Authentificateur(Context c) {
        super(c);
        ctx = c;
    }

    public static class Service_ extends Service {
        private Authentificateur a;

        @Override
        public IBinder onBind(Intent intent) {
            if (a == null) a = new Authentificateur(this);
            return a.getIBinder();
        }
    }

    @Override
    public Bundle addAccount(AccountAuthenticatorResponse r, String type, String jeton, String[] options, Bundle b) {
        Bundle res = new Bundle();
        res.putParcelable(AccountManager.KEY_INTENT, new Intent(ctx, io.github.syncmaison.android.Principale.class));
        return res;
    }

    @Override
    public Bundle editProperties(AccountAuthenticatorResponse r, String type) {
        return null;
    }

    @Override
    public Bundle confirmCredentials(AccountAuthenticatorResponse r, Account a, Bundle b) {
        return null;
    }

    @Override
    public Bundle getAuthToken(AccountAuthenticatorResponse r, Account a, String type, Bundle b) {
        return null;
    }

    @Override
    public String getAuthTokenLabel(String type) {
        return null;
    }

    @Override
    public Bundle updateCredentials(AccountAuthenticatorResponse r, Account a, String type, Bundle b) {
        return null;
    }

    @Override
    public Bundle hasFeatures(AccountAuthenticatorResponse r, Account a, String[] f) {
        Bundle res = new Bundle();
        res.putBoolean(AccountManager.KEY_BOOLEAN_RESULT, false);
        return res;
    }
}
