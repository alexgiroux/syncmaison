package io.github.syncmaison.android;

import android.app.Activity;
import android.app.ProgressDialog;
import android.net.Uri;
import android.os.Bundle;
import android.widget.Toast;

import org.json.JSONObject;

import java.io.File;
import java.io.InputStream;

/**
 * Ouvre une marque « .enligne » (fichier à la demande) touchée dans un gestionnaire de fichiers :
 * télécharge le vrai fichier, retire la marque, puis l'ouvre.
 */
public class OuvrirEnLigne extends Activity {
    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        T.init(this);
        final Uri uri = getIntent().getData();
        if (uri == null) {
            finish();
            return;
        }
        final ProgressDialog attente = ProgressDialog.show(this, null, T.t("Téléchargement…"), true);
        new Thread(new Runnable() {
            @Override
            public void run() {
                String erreur = null;
                File f = null;
                try {
                    InputStream in = getContentResolver().openInputStream(uri);
                    byte[] d = new byte[64 * 1024];
                    int n = Coffre.lireTout(in, d);
                    in.close();
                    JSONObject j = new JSONObject(new String(d, 0, n, "UTF-8"));
                    if (!"en-ligne".equals(j.optString("syncmaison"))) throw new Exception(T.t("Ce n'est pas un fichier SyncMaison."));
                    Reglages r = new Reglages(OuvrirEnLigne.this);
                    Object[] t = Moteur.trouverServeur(r, j.optString("dossier"), j.optString("chemin"));
                    if (t == null) throw new Exception(T.t("Ce dossier n'est pas synchronisé sur ce téléphone."));
                    MemoireSqlite m = new MemoireSqlite(OuvrirEnLigne.this);
                    try {
                        f = Moteur.pour(OuvrirEnLigne.this, (Correspondance) t[0], Moteur.api(OuvrirEnLigne.this), m)
                                .rapatrier((String) t[1]);
                    } finally {
                        m.close();
                    }
                } catch (Exception e) {
                    erreur = e.getMessage();
                }
                final String err = erreur;
                final File fichier = f;
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        attente.dismiss();
                        if (err != null) Toast.makeText(OuvrirEnLigne.this, err, Toast.LENGTH_LONG).show();
                        else Fournisseur.ouvrir(OuvrirEnLigne.this, fichier);
                        finish();
                    }
                });
            }
        }).start();
    }
}
