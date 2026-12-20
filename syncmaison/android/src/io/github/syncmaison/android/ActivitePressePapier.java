package io.github.syncmaison.android;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipDescription;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.widget.Toast;

/**
 * Activité invisible lancée par la tuile « Presse-papier » ou par « Partager > SyncMaison ».
 * Android ne laisse lire le presse-papier qu'à l'app au premier plan : d'où cette activité.
 * - Si ce qui est copié ici est plus récent que le dernier texte des autres appareils : on l'envoie.
 * - Sinon : on colle ici le dernier texte copié sur un PC ou l'autre appareil.
 */
public class ActivitePressePapier extends Activity {

    static final String AUTO = "auto", JOURNAL = "journal";

    private boolean fait, auto, journal, focusPerdu;
    private String partage;

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        T.init(this);
        Intent i = getIntent();
        auto = i != null && i.getBooleanExtra(AUTO, false);
        journal = i != null && i.getBooleanExtra(JOURNAL, false);
        if (auto || journal) {
            // Fenêtre minuscule et transparente : juste le temps qu'Android nous laisse lire le presse-papier.
            setContentView(new android.view.View(this));
            android.view.WindowManager.LayoutParams w = getWindow().getAttributes();
            w.dimAmount = 0f;
            w.width = 1;
            w.height = 1;
            w.gravity = android.view.Gravity.TOP | android.view.Gravity.START;
            w.flags |= android.view.WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL;
            getWindow().setAttributes(w);
        }
        if (i != null && Intent.ACTION_SEND.equals(i.getAction())) {
            CharSequence t = i.getCharSequenceExtra(Intent.EXTRA_TEXT);
            partage = t == null ? "" : t.toString();
        }
        if (partage != null) {
            fait = true;
            lancer(partage, 0, true);
        }
        if (journal) {
            // On reste « à l'écran » le temps qu'Android affiche sa fenêtre d'accès au journal.
            fait = true;
            ServicePressePapier.demarrerSiVoulu(this, true);
            final Handler h = new Handler(Looper.getMainLooper());
            h.postDelayed(new Runnable() {
                public void run() {
                    if (!focusPerdu) finish();  // pas de fenêtre : accès déjà accordé
                }
            }, 4000);
            h.postDelayed(new Runnable() {
                public void run() {
                    finish();
                }
            }, 90000);
        }
    }

    @Override
    public void onWindowFocusChanged(boolean focus) {
        super.onWindowFocusChanged(focus);
        if (journal) {
            if (!focus) focusPerdu = true;
            else if (focusPerdu) finish();  // la fenêtre « Autoriser l'accès unique » vient de se fermer
            return;
        }
        if (!focus || fait) return;
        fait = true;
        String local = "";
        long quand = 0;
        boolean sensible = false;
        try {
            ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
            ClipData c = cm.getPrimaryClip();
            if (c != null && c.getItemCount() > 0) {
                CharSequence t = c.getItemAt(0).coerceToText(this);
                if (t != null) local = t.toString();
                ClipDescription d = c.getDescription();
                if (d != null && android.os.Build.VERSION.SDK_INT >= 26) quand = d.getTimestamp();
                // Mot de passe copié depuis un gestionnaire : jamais envoyé automatiquement.
                if (d != null && d.getExtras() != null
                        && d.getExtras().getBoolean("android.content.extra.IS_SENSITIVE", false)) sensible = true;
            }
        } catch (Exception ignore) {
        }
        if (auto) {
            Reglages r = new Reglages(this);
            if (sensible || local.isEmpty() || PressePapier.empreinte(local).equals(r.p.getString("pp_derniere", ""))) {
                finish();
                return;
            }
            // Envoi en silence ; l'activité se ferme tout de suite, le fil termine l'envoi.
            envoyerEnSilence(r, local);
            finish();
            return;
        }
        lancer(local, quand, false);
    }

    private void envoyerEnSilence(final Reglages r, final String texte) {
        final Fernet f = r.fernet();
        if (f == null || !r.relie()) return;
        r.p.edit().putString("pp_derniere", PressePapier.empreinte(texte)).apply();
        new Thread(new Runnable() {
            public void run() {
                for (int essai = 0; essai < 3; essai++) {
                    try {
                        Api api = new Api(r.serveur(), r.jeton(), r.adresseLocale());
                        api.choisir();
                        PressePapier.envoyer(api, f, r.appareil(), texte);
                        r.p.edit().putLong("pp_envoi", System.currentTimeMillis()).apply();
                        return;
                    } catch (Exception e) {
                        try {
                            Thread.sleep(3000);
                        } catch (InterruptedException i) {
                            return;
                        }
                    }
                }
                r.p.edit().putString("pp_derniere", "").apply();
            }
        }, "presse-papier-envoi").start();
    }

    private void lancer(final String local, final long quandLocal, final boolean forcerEnvoi) {
        final Reglages r = new Reglages(this);
        final Fernet f = r.fernet();
        if (!r.relie() || f == null) {
            fin(!r.relie() ? T.t("Relie d'abord cet appareil dans SyncMaison.")
                    : T.t("Entre ta phrase secrète dans SyncMaison (carte Wi-Fi)."));
            return;
        }
        final Context app = getApplicationContext();
        new Thread(new Runnable() {
            public void run() {
                String msg;
                try {
                    Api api = new Api(r.serveur(), r.jeton(), r.adresseLocale());
                    api.choisir();
                    String appareil = r.appareil();
                    String vu = r.p.getString("pp_derniere", "");
                    boolean nouveauIci = !local.isEmpty() && !PressePapier.empreinte(local).equals(vu);
                    PressePapier.Recu recu = forcerEnvoi ? null : PressePapier.dernier(api, f, appareil);
                    boolean envoyer = forcerEnvoi
                            || (nouveauIci && (recu == null || quandLocal == 0
                            || quandLocal >= recu.quand * 1000
                            || PressePapier.empreinte(recu.texte).equals(vu)));
                    if (envoyer) {
                        if (local.isEmpty()) throw new IllegalArgumentException(T.t("Rien à envoyer."));
                        PressePapier.envoyer(api, f, appareil, local);
                        r.p.edit().putString("pp_derniere", PressePapier.empreinte(local)).apply();
                        msg = T.t("Copié sur tes autres appareils : « ") + apercu(local) + " »";
                    } else if (recu == null) {
                        msg = T.t("Rien de nouveau dans le presse-papier partagé.");
                    } else if (recu.texte.equals(local)) {
                        r.p.edit().putString("pp_derniere", PressePapier.empreinte(local)).apply();
                        msg = T.t("Déjà à jour : « ") + apercu(local) + " »";
                    } else {
                        final String texte = recu.texte;
                        new Handler(Looper.getMainLooper()).post(new Runnable() {
                            public void run() {
                                ServicePressePapier.ignorerJusqua = System.currentTimeMillis() + 4000;
                                ClipboardManager cm = (ClipboardManager) app.getSystemService(Context.CLIPBOARD_SERVICE);
                                cm.setPrimaryClip(ClipData.newPlainText("SyncMaison", texte));
                            }
                        });
                        r.p.edit().putString("pp_derniere", PressePapier.empreinte(texte)).apply();
                        msg = T.t("Prêt à coller") + (recu.de.isEmpty() ? "" : " (de " + recu.de + ")")
                                + " : « " + apercu(texte) + " »";
                    }
                } catch (Exception e) {
                    msg = "Presse-papier : " + (e.getMessage() == null ? e.toString() : e.getMessage());
                }
                final String m = msg;
                new Handler(Looper.getMainLooper()).post(new Runnable() {
                    public void run() {
                        fin(m);
                    }
                });
            }
        }).start();
    }

    static String apercu(String t) {
        String s = t.replace('\n', ' ').trim();
        return s.length() > 40 ? s.substring(0, 40) + "…" : s;
    }

    private void fin(String msg) {
        Toast.makeText(getApplicationContext(), msg, Toast.LENGTH_LONG).show();
        finish();
    }
}
