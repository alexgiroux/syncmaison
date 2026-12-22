package io.github.syncmaison.android;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.DialogInterface;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.res.Configuration;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.CompoundButton;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.Date;
import java.util.Locale;

/** Écran unique de l'application : jumelage, puis état et réglages. */
public class Principale extends Activity {
    static final String VERSION = "1.25.0";
    static final int CODE = 28;
    static final String ACTION_MAJ = "io.github.syncmaison.android.MAJ";

    Reglages reglages;
    private Espaces espaces;
    private boolean nuit;
    int cFond, cCarte, cTexte, cDiscret, cAccent;
    private TextView tEtat, tEtatDetail;
    private LinearLayout boiteJournal, boiteBt, boiteWifi;
    private TextView tMaj;
    private Button bMaj;
    private JSONObject majDispo;
    private String cleBtWifi = "";
    private List<String> wifiEnCours = new ArrayList<>();
    private Button bMaintenant;
    private final SharedPreferences.OnSharedPreferenceChangeListener ecoute =
            new SharedPreferences.OnSharedPreferenceChangeListener() {
                @Override
                public void onSharedPreferenceChanged(SharedPreferences sp, String cle) {
                    runOnUiThread(new Runnable() {
                        @Override
                        public void run() {
                            majEtat();
                        }
                    });
                }
            };

    // -- apparence --------------------------------------------------------------
    int dp(float v) {
        return (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics());
    }

    private void couleurs() {
        nuit = (getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK)
                == Configuration.UI_MODE_NIGHT_YES;
        cFond = nuit ? 0xFF1E1E1E : 0xFFF6F5F4;
        cCarte = nuit ? 0xFF2E2E32 : 0xFFFFFFFF;
        cTexte = nuit ? 0xFFFFFFFF : 0xFF1E1E1E;
        cDiscret = nuit ? 0xFFB0B0B0 : 0xFF6E6E6E;
        cAccent = nuit ? 0xFF78AEED : 0xFF1C71D8;
        if (Build.VERSION.SDK_INT >= 31) {  // couleurs « Material You » du téléphone
            cAccent = getColor(nuit ? android.R.color.system_accent1_200 : android.R.color.system_accent1_600);
        }
    }

    TextView texte(String s, float taille, int couleur, boolean gras) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextSize(taille);
        t.setTextColor(couleur);
        if (gras) t.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        return t;
    }

    LinearLayout carte(LinearLayout parent, String titre) {
        if (titre != null) {
            TextView t = texte(titre, 14, cAccent, true);
            t.setPadding(dp(12), dp(18), dp(12), dp(6));
            parent.addView(t);
        }
        LinearLayout c = new LinearLayout(this);
        c.setOrientation(LinearLayout.VERTICAL);
        GradientDrawable fond = new GradientDrawable();
        fond.setColor(cCarte);
        fond.setCornerRadius(dp(16));
        c.setBackground(fond);
        c.setPadding(dp(16), dp(8), dp(16), dp(8));
        parent.addView(c, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT));
        return c;
    }

    Button bouton(String s, boolean principal) {
        Button b = new Button(this);
        b.setText(s);
        b.setAllCaps(false);
        b.setTextColor(principal ? (nuit ? 0xFF10131A : 0xFFFFFFFF) : cAccent);
        GradientDrawable fond = new GradientDrawable();
        fond.setCornerRadius(dp(24));
        fond.setColor(principal ? cAccent : 0x00000000);
        b.setBackground(fond);
        b.setPadding(dp(20), dp(10), dp(20), dp(10));
        return b;
    }

    View ligneInterrupteur(LinearLayout carte, String titre, String detail, boolean actif,
                                   CompoundButton.OnCheckedChangeListener action) {
        LinearLayout l = new LinearLayout(this);
        l.setGravity(Gravity.CENTER_VERTICAL);
        l.setPadding(0, dp(10), 0, dp(10));
        LinearLayout textes = new LinearLayout(this);
        textes.setOrientation(LinearLayout.VERTICAL);
        textes.addView(texte(titre, 16, cTexte, false));
        if (detail != null) textes.addView(texte(detail, 13, cDiscret, false));
        l.addView(textes, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));
        Switch s = new Switch(this);
        s.setChecked(actif);
        s.setOnCheckedChangeListener(action);
        l.addView(s);
        carte.addView(l);
        return l;
    }

    private LinearLayout page() {
        couleurs();
        ScrollView defil = new ScrollView(this);
        defil.setBackgroundColor(cFond);
        defil.setFillViewport(true);
        LinearLayout p = new LinearLayout(this);
        p.setOrientation(LinearLayout.VERTICAL);
        p.setPadding(dp(16), dp(24), dp(16), dp(32));
        defil.addView(p);
        setContentView(defil);
        getWindow().setStatusBarColor(cFond);
        getWindow().setNavigationBarColor(cFond);
        if (!nuit) getWindow().getDecorView().setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
        return p;
    }

    private void entete(LinearLayout p, String sousTitre) {
        TextView t = texte("SyncMaison", 28, cTexte, true);
        t.setPadding(dp(8), dp(8), dp(8), 0);
        p.addView(t);
        TextView s = texte(sousTitre, 14, cDiscret, false);
        s.setPadding(dp(8), 0, dp(8), dp(4));
        p.addView(s);
    }

    // -- cycle de vie ----------------------------------------------------------
    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        T.init(this);
        reglages = new Reglages(this);
        if (b == null) lireLien(getIntent());
    }

    // -- lien de jumelage (code QR de la Console Pi) ------------------------------
    private String lienCode, lienServeur, lienLocale, lienEmpreinte = "";

    /** syncmaison://relier?c=ABCD-EFGH&s=https://…:8770&l=192.168.1.10 (ouvert par la page /relier du Pi). */
    private void lireLien(Intent intent) {
        Uri u = intent == null ? null : intent.getData();
        if (u == null || !Intent.ACTION_VIEW.equals(intent.getAction()) || !"syncmaison".equals(u.getScheme())
                || !"relier".equals(u.getHost())) return;
        String c = u.getQueryParameter("c"), sv = u.getQueryParameter("s"), l = u.getQueryParameter("l");
        if (c == null || !c.replace("-", "").matches("[A-Za-z0-9]{8}")) return;
        if (sv == null || !(sv.startsWith("https://") || sv.startsWith("http://"))) sv = null;
        lienCode = c.toUpperCase(Locale.ROOT);
        lienServeur = sv;
        lienLocale = l != null && l.matches("[A-Za-z0-9.:\\-]{1,64}") ? l : null;
        String e = u.getQueryParameter("e");
        lienEmpreinte = e != null && e.matches("[0-9a-fA-F]{64}") ? e.toLowerCase(Locale.ROOT) : "";
        if (reglages.relie()) proposerNouvelleCle();
    }

    /** Appareil déjà relié : le code sert à lui donner une nouvelle clé (Console › Nouvelle clé). */
    private void proposerNouvelleCle() {
        final String code = lienCode;
        lienCode = null;
        new AlertDialog.Builder(this).setTitle(T.t("Nouvelle clé ?"))
                .setMessage(T.t("Remplacer la clé de « ") + reglages.appareil() + T.t(" » avec ce code ?\n\n")
                        + "Serveur : " + reglages.serveur())
                .setNegativeButton(T.t("Annuler"), null)
                .setPositiveButton(T.t("Remplacer"), new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface d, int w) {
                        new Thread(new Runnable() {
                            @Override
                            public void run() {
                                String erreur = null;
                                try {
                                    JSONObject r = new Api(reglages.serveur(), "", reglages.adresseLocale())
                                            .appairer(code);
                                    enregistrerJumelage(reglages.serveur(), reglages.adresseLocale(), r);
                                } catch (Exception e) {
                                    erreur = e instanceof Api.ErreurServeur ? e.getMessage() : detail(e);
                                }
                                final String m = erreur;
                                runOnUiThread(new Runnable() {
                                    @Override
                                    public void run() {
                                        new AlertDialog.Builder(Principale.this)
                                                .setTitle(m == null ? T.t("Nouvelle clé enregistrée") : T.t("Échec"))
                                                .setMessage(m == null ? T.t("L'ancienne clé ne marche plus.") : m)
                                                .setPositiveButton("OK", null).show();
                                        construire();
                                    }
                                });
                            }
                        }).start();
                    }
                }).show();
    }

    /** Garde la clé reçue du Pi (jamais affichée) et la met aussi dans le compte Contacts et calendriers. */
    void enregistrerJumelage(String serveur, String locale, JSONObject r) throws org.json.JSONException {
        String jeton = r.getString("jeton");
        if (r.has("_ca")) {
            reglages.p.edit().putString("ca_pem", r.getString("_ca")).commit();
            CertificatMaison.definir(r.getString("_ca"));
        }
        reglages.p.edit().putString("serveur", Api.sansBarre(serveur)).putString("adresse_locale", locale)
                .putString("jeton", jeton).putString("appareil", r.getString("appareil"))
                .putString("utilisateur", r.optString("utilisateur", "")).commit();
        android.accounts.Account a = io.github.syncmaison.android.dav.Compte.compte(this);
        if (a != null) {
            android.accounts.AccountManager.get(this).setPassword(a, jeton);
            android.accounts.AccountManager.get(this).setUserData(a, "utilisateur", r.getString("appareil"));
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        construire();
        Moteur.statut(this).registerOnSharedPreferenceChangeListener(ecoute);
        if (reglages.relie()) {
            Moteur.planifier(this);
            if (Moteur.accesFichiers(this)) maintenant();
            // 1.21 : position des photos (sinon Android l'efface des copies : tri et sauvegarde incomplets)
            // et notifications (nouvel appareil à approuver). Demandé une seule fois.
            if (Build.VERSION.SDK_INT >= 29 && Moteur.accesFichiers(this) && !reglages.p.getBoolean("permissions_121", false)) {
                reglages.p.edit().putBoolean("permissions_121", true).apply();
                requestPermissions(Build.VERSION.SDK_INT >= 33
                        ? new String[]{"android.permission.ACCESS_MEDIA_LOCATION", "android.permission.POST_NOTIFICATIONS"}
                        : new String[]{"android.permission.ACCESS_MEDIA_LOCATION"}, 8);
            }
            verifierMaj(false);
            // L'écoute du presse-papier doit démarrer pendant que l'app est à l'écran (règle d'Android 13+).
            ServicePressePapier.demarrerSiVoulu(this, true);
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        Moteur.statut(this).unregisterOnSharedPreferenceChangeListener(ecoute);
    }

    private void construire() {
        if (reglages.relie()) ecranPrincipal();
        else ecranJumelage();
    }

    // -- écran de jumelage -------------------------------------------------------
    EditText champ(LinearLayout carte, String titre, String valeur, String indice) {
        carte.addView(texte(titre, 13, cDiscret, false));
        EditText e = new EditText(this);
        e.setText(valeur);
        e.setHint(indice);
        e.setSingleLine(true);
        e.setTextColor(cTexte);
        e.setHintTextColor(cDiscret);
        carte.addView(e);
        return e;
    }

    /** Diffusion UDP « SYNCMAISON-OU? » sur le port 8772 : le serveur répond avec son adresse. */
    private void chercherServeur(final TextView tTrouve, final EditText eServeur, final EditText eLocale) {
        new Thread(new Runnable() {
            @Override
            public void run() {
                JSONObject trouve = null;
                java.net.DatagramSocket sock = null;
                try {
                    sock = new java.net.DatagramSocket();
                    sock.setBroadcast(true);
                    sock.setSoTimeout(300);
                    byte[] q = "SYNCMAISON-OU?".getBytes("UTF-8");
                    long fin = System.currentTimeMillis() + 3000, envoi = 0;
                    byte[] tampon = new byte[4096];
                    while (trouve == null && System.currentTimeMillis() < fin) {
                        if (System.currentTimeMillis() - envoi > 700) {
                            envoi = System.currentTimeMillis();
                            sock.send(new java.net.DatagramPacket(q, q.length,
                                    java.net.InetAddress.getByName("255.255.255.255"), 8772));
                        }
                        try {
                            java.net.DatagramPacket rep = new java.net.DatagramPacket(tampon, tampon.length);
                            sock.receive(rep);
                            JSONObject o = new JSONObject(new String(rep.getData(), 0, rep.getLength(), "UTF-8"));
                            String sv = o.optString("serveur");
                            if (o.optInt("syncmaison") == 1 && (sv.startsWith("https://") || sv.startsWith("http://"))) trouve = o;
                        } catch (java.net.SocketTimeoutException e) {
                            // on renvoie la question
                        } catch (org.json.JSONException e) {
                            // pas pour nous
                        }
                    }
                } catch (Exception e) {
                    trouve = null;
                } finally {
                    if (sock != null) sock.close();
                }
                final JSONObject t = trouve;
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        if (t == null) {
                            tTrouve.setText(T.t("Serveur pas trouvé automatiquement. Entre son adresse ci-dessous, ou scanne le code QR."));
                            return;
                        }
                        if (eServeur.getText().toString().trim().isEmpty()) {
                            eServeur.setText(t.optString("serveur"));
                            eLocale.setText(t.optString("locale"));
                            String e = t.optString("empreinte").toLowerCase(Locale.ROOT);
                            if (e.matches("[0-9a-f]{64}")) lienEmpreinte = e;
                        }
                        tTrouve.setTextColor(nuit ? 0xFF8FE0AE : 0xFF1A7F44);
                        tTrouve.setText(T.t("✓ Serveur trouvé : ") + (t.optString("nom").isEmpty() ? t.optString("locale")
                                : t.optString("nom")) + T.t(". Il ne reste qu'à entrer le code de jumelage."));
                    }
                });
            }
        }).start();
    }

    private void ecranJumelage() {
        boiteBt = boiteWifi = null;
        LinearLayout p = page();
        entete(p, T.t("Relie ce téléphone ou cette tablette à ton serveur SyncMaison"));

        LinearLayout c1 = carte(p, lienCode != null ? T.t("Code reçu du Pi") : T.t("1. Dans la Console Pi › SyncMaison"));
        c1.addView(texte(lienCode != null
                ? T.t("Vérifie l'adresse du serveur ci-dessous, puis touche « Relier ».")
                : T.t("« Relier un nouvel appareil », choisis « Téléphone ou tablette Android », puis scanne ")
                + T.t("le code QR avec l'appareil photo. Le code est valide 15 minutes, une seule fois."),
                13, cDiscret, false));

        LinearLayout c2 = carte(p, lienCode != null ? "Relier" : T.t("2. Ou entre le code ici"));
        final EditText eCode = champ(c2, T.t("Code de jumelage"), lienCode != null ? lienCode : "", "ABCD-EFGH");
        eCode.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS
                | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        final EditText eServeur = champ(c2, T.t("Adresse publique"),
                lienServeur != null ? lienServeur : reglages.serveur(), "https://maison.duckdns.org:8770");
        eServeur.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        final EditText eLocale = champ(c2, T.t("Adresse du Pi à la maison"),
                lienLocale != null ? lienLocale : reglages.adresseLocale(), "192.168.1.10");
        // 1.24 : le serveur répond sur le Wi-Fi de la maison ; il ne reste que le code à entrer.
        final TextView tTrouve = texte(T.t("Recherche du serveur à la maison…"), 14, cDiscret, false);
        tTrouve.setPadding(0, dp(8), 0, dp(4));
        c2.addView(tTrouve, 0);
        if (lienServeur == null) chercherServeur(tTrouve, eServeur, eLocale);
        else tTrouve.setVisibility(View.GONE);

        final Button relier = bouton(T.t("Relier"), true);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(20);
        p.addView(relier, lp);
        relier.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                final String code = eCode.getText().toString().trim();
                final String serveur = eServeur.getText().toString().trim();
                final String locale = eLocale.getText().toString().trim();
                if (code.isEmpty()) {
                    eCode.setError(T.t("Entre le code affiché par le Pi"));
                    return;
                }
                relier.setEnabled(false);
                relier.setText(T.t("Connexion…"));
                new Thread(new Runnable() {
                    @Override
                    public void run() {
                        String erreur = null;
                        try {
                            JSONObject r;
                            if (code.length() > 30) {  // un jeton complet collé à la place du code
                                Api api = new Api(serveur, code, locale);
                                api.choisir();
                                r = api.moi(15000).put("jeton", code);
                            } else {
                                CertificatMaison.definir("");  // nouveau serveur : son certificat arrive avec le code
                                r = new Api(serveur, "", locale).attendre(lienEmpreinte).appairer(code);
                            }
                            enregistrerJumelage(serveur, locale, r);
                            lienCode = lienServeur = lienLocale = null;
                            lienEmpreinte = "";
                        } catch (Api.ErreurServeur e) {
                            CertificatMaison.init(Principale.this);  // jumelage raté : on garde l'ancien
                            erreur = e.code == 404
                                    ? T.t("Le serveur du Pi doit d'abord être mis à jour (version 1.5).")
                                    : e.getMessage();
                        } catch (Exception e) {
                            CertificatMaison.init(Principale.this);
                            erreur = T.t("Serveur injoignable.\n\n") + detail(e);
                        }
                        final String message = erreur;
                        runOnUiThread(new Runnable() {
                            @Override
                            public void run() {
                                if (message != null) {
                                    relier.setEnabled(true);
                                    relier.setText(T.t("Relier"));
                                    new AlertDialog.Builder(Principale.this).setTitle(T.t("Jumelage impossible"))
                                            .setMessage(message).setPositiveButton("OK", null).show();
                                } else {
                                    Moteur.planifier(Principale.this);
                                    construire();
                                    demanderAcces();
                                }
                            }
                        });
                    }
                }).start();
            }
        });
    }

    /** Message d'erreur complet (avec la cause), pour pouvoir diagnostiquer. */
    static String detail(Throwable e) {
        StringBuilder s = new StringBuilder();
        for (Throwable t = e; t != null && s.length() < 800; t = t.getCause()) {
            if (s.length() > 0) s.append("\n← ");
            s.append(t.getClass().getSimpleName()).append(" : ").append(t.getMessage());
        }
        return s.toString();
    }

    // -- écran principal : grandes tuiles (1.23) ------------------------------------
    /** Section ouverte depuis une tuile (null = accueil). */
    private String section;
    private GradientDrawable fondEtat;
    private static final String[][] TUILES = {
            // id, icône, titre, description
            {"dossiers", "📁", "Mes dossiers", "Ce qui est copié sur ton serveur"},
            {"photos", "🖼️", "Photos", "Tri automatique des photos"},
            {"copier", "📋", "Copier-coller", "Entre tes appareils"},
            {"reseau", "📶", "Wi-Fi et Internet", "Réseaux de tes PC, Bluetooth, Internet mobile"},
            {"contacts", "👤", "Contacts et agendas", "Les mêmes partout"},
            {"securite", "🔒", "Sécurité", "Chiffrement et coffres"},
            {"partager", "🔗", "Partager", "Liens et fichiers à la demande"},
            {"apps", "🧩", "Apps", "Celles de tes autres appareils"},
            {"plus", "⚙️", "Plus", "Mises à jour, langue, activité"},
    };

    @Override
    public void onBackPressed() {
        if (section != null && reglages.relie()) {
            section = null;
            construire();
        } else {
            super.onBackPressed();
        }
    }

    private void ecranPrincipal() {
        tEtat = tEtatDetail = null;
        boiteBt = boiteWifi = null;
        fondEtat = null;
        bMaintenant = null;
        boiteJournal = null;
        tMaj = null;
        bMaj = null;
        if (section != null) {
            ecranSection(section);
            return;
        }
        LinearLayout p = page();
        String util = reglages.p.getString("utilisateur", "");
        entete(p, reglages.appareil() + (util.isEmpty() ? "" : " · " + util));

        // Bandeau d'état : vert quand tout est à jour
        LinearLayout etat = new LinearLayout(this);
        etat.setOrientation(LinearLayout.VERTICAL);
        fondEtat = new GradientDrawable();
        fondEtat.setCornerRadius(dp(18));
        fondEtat.setColor(0xFF1A7F44);
        etat.setBackground(fondEtat);
        etat.setPadding(dp(20), dp(16), dp(20), dp(16));
        tEtat = texte("", 21, 0xFFFFFFFF, true);
        tEtatDetail = texte("", 14, 0xFFFFFFFF, false);
        etat.addView(tEtat);
        etat.addView(tEtatDetail);
        bMaintenant = bouton(T.t("Synchroniser maintenant"), false);
        bMaintenant.setTextColor(0xFFFFFFFF);
        GradientDrawable fb = new GradientDrawable();
        fb.setCornerRadius(dp(24));
        fb.setStroke(dp(1), 0xCCFFFFFF);
        bMaintenant.setBackground(fb);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(12);
        etat.addView(bMaintenant, lp);
        bMaintenant.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                maintenant();
            }
        });
        LinearLayout.LayoutParams le = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        le.topMargin = dp(12);
        p.addView(etat, le);

        if (!Moteur.accesFichiers(this)) carteAcces(p);

        TextView aide = texte(T.t("Touche une tuile pour voir ou changer ce qui se passe."), 15, cDiscret, false);
        aide.setPadding(dp(4), dp(16), dp(4), dp(8));
        p.addView(aide);

        LinearLayout rangee = null;
        for (int i = 0; i < TUILES.length; i++) {
            if (i % 2 == 0) {
                rangee = new LinearLayout(this);
                LinearLayout.LayoutParams lr = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT);
                lr.bottomMargin = dp(12);
                p.addView(rangee, lr);
            }
            View t = tuile(TUILES[i]);
            LinearLayout.LayoutParams lt = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1);
            if (i % 2 == 0) lt.rightMargin = dp(6);
            else lt.leftMargin = dp(6);
            rangee.addView(t, lt);
        }
        if (TUILES.length % 2 == 1 && rangee != null) {  // case vide pour garder la grille
            rangee.addView(new View(this), new LinearLayout.LayoutParams(0, 1, 1));
        }
        majEtat();
    }

    /** Petit texte vert sous la tuile (ce qui est actif). */
    private String badge(String id) {
        if ("dossiers".equals(id)) {
            int n = 0;
            for (String[] d : Reglages.DOSSIERS) if (reglages.actif(d[0])) n++;
            if (reglages.actif(Reglages.CAMERA)) n++;
            return n + T.t(" activé(s)");
        }
        if ("plus".equals(id) && majDispo != null) return T.t("Mise à jour prête");
        return null;
    }

    private View tuile(final String[] t) {
        LinearLayout c = new LinearLayout(this);
        c.setOrientation(LinearLayout.VERTICAL);
        GradientDrawable fond = new GradientDrawable();
        fond.setColor(cCarte);
        fond.setCornerRadius(dp(18));
        c.setBackground(fond);
        c.setPadding(dp(16), dp(16), dp(16), dp(16));
        c.setMinimumHeight(dp(140));
        c.setClickable(true);
        c.setFocusable(true);
        c.setContentDescription(T.t(t[2]));
        c.addView(texte(t[1], 28, cTexte, false));
        TextView titre = texte(T.t(t[2]), 17, cTexte, true);
        titre.setPadding(0, dp(8), 0, dp(2));
        c.addView(titre);
        c.addView(texte(T.t(t[3]), 13, cDiscret, false));
        String b = badge(t[0]);
        if (b != null) {
            TextView tb = texte("✓ " + b, 13, nuit ? 0xFF8FE0AE : 0xFF1A7F44, true);
            tb.setPadding(0, dp(8), 0, 0);
            c.addView(tb);
        }
        c.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                section = t[0];
                construire();
            }
        });
        return c;
    }

    /** Une section : le titre de la tuile, un bouton Retour, puis ses cartes. */
    private void ecranSection(String id) {
        LinearLayout p = page();
        String[] t = TUILES[0];
        for (String[] x : TUILES) if (x[0].equals(id)) t = x;
        Button retour = bouton("‹ " + T.t("Retour"), false);
        retour.setPadding(dp(4), dp(4), dp(12), dp(4));
        LinearLayout.LayoutParams lr = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        p.addView(retour, lr);
        retour.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                onBackPressed();
            }
        });
        TextView titre = texte(t[1] + "  " + T.t(t[2]), 26, cTexte, true);
        titre.setPadding(dp(8), dp(4), dp(8), dp(4));
        p.addView(titre);
        espaces = new Espaces(this);
        switch (id) {
            case "dossiers":
                if (!Moteur.accesFichiers(this)) carteAcces(p);
                LinearLayout d = carte(p, T.t("Dossiers synchronisés"));
                for (final String[] dossier : Reglages.DOSSIERS) {
                    ligneInterrupteur(d, dossier[1], "/" + dossier[2], reglages.actif(dossier[0]), basculer("dossier_" + dossier[0]));
                }
                ligneInterrupteur(d, T.t("Appareil photo (tout DCIM)"),
                        "DCIM/Camera → Images/" + reglages.prefixeCamera() + T.t("\nDCIM/Autre → Images/Appareil photo ")
                                + reglages.appareil() + " - Autre/", reglages.actif(Reglages.CAMERA),
                        basculer("dossier_" + Reglages.CAMERA));
                LinearLayout o = carte(p, T.t("Options"));
                ligneInterrupteur(o, T.t("Seulement en Wi-Fi"), T.t("Ne pas utiliser tes données cellulaires en arrière-plan"),
                        reglages.wifiSeulement(), basculer("wifi_seulement"));
                espaces.construirePartages(p);
                construireRestaurer(p);
                break;
            case "photos":
                construireTri(p);
                break;
            case "copier":
                construirePressePapier(p);
                break;
            case "reseau":
                construireSecret(p);
                construirePartage(p);
                break;
            case "contacts":
                construireDav(p);
                break;
            case "securite":
                espaces.construireChiffrement(p);
                espaces.construireCoffres(p);
                break;
            case "partager":
                espaces.construireLiens(p);
                espaces.construireDemande(p);
                break;
            case "apps":
                construireApps(p);
                break;
            default:
                construirePlus(p);
        }
        majEtat();
    }

    // -- remettre comme avant (1.23) -----------------------------------------------------------
    private static final long[] MOMENTS = {3600, 3 * 3600, 86400, 2 * 86400, 7 * 86400, 30 * 86400};
    private static final String[] NOMS_MOMENTS = {"Il y a 1 heure", "Il y a 3 heures", "Hier à la même heure",
            "Il y a 2 jours", "Il y a 1 semaine", "Il y a 1 mois"};

    private void construireRestaurer(LinearLayout p) {
        LinearLayout c = carte(p, T.t("Remettre comme avant"));
        c.addView(texte(T.t("Un virus ou une fausse manœuvre a abîmé tes fichiers ? Remets un dossier comme il était. ")
                + T.t("Rien n'est effacé : la version d'aujourd'hui reste gardée sur le NAS."), 14, cTexte, false));
        Button b = bouton(T.t("Choisir le dossier et le moment…"), true);
        LinearLayout.LayoutParams lb = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        lb.topMargin = dp(10);
        lb.bottomMargin = dp(8);
        c.addView(b, lb);
        b.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                choisirDossierRestaurer();
            }
        });
    }

    private void choisirDossierRestaurer() {
        final String[] noms = new String[Reglages.DOSSIERS.length];
        for (int i = 0; i < noms.length; i++) noms[i] = T.t(Reglages.DOSSIERS[i][1]);
        new AlertDialog.Builder(this).setTitle(T.t("Quel dossier ?"))
                .setItems(noms, new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface d, int i) {
                        choisirMomentRestaurer(Reglages.DOSSIERS[i][0], noms[i]);
                    }
                }).setNegativeButton(T.t("Annuler"), null).show();
    }

    private void choisirMomentRestaurer(final String dossier, final String nom) {
        final String[] noms = new String[NOMS_MOMENTS.length];
        for (int i = 0; i < noms.length; i++) noms[i] = T.t(NOMS_MOMENTS[i]);
        new AlertDialog.Builder(this).setTitle(nom + T.t(" : comme il était…"))
                .setItems(noms, new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface d, int i) {
                        verifierRestaurer(dossier, nom, noms[i], System.currentTimeMillis() / 1000.0 - MOMENTS[i]);
                    }
                }).setNegativeButton(T.t("Annuler"), null).show();
    }

    private void verifierRestaurer(final String dossier, final String nom, final String moment, final double quand) {
        Toast.makeText(this, T.t("Vérification…"), Toast.LENGTH_SHORT).show();
        new Thread(new Runnable() {
            @Override
            public void run() {
                JSONObject essai = null;
                String erreur = null;
                try {
                    essai = apiChoisie().restaurationEssai(dossier, quand);
                } catch (Exception e) {
                    erreur = e instanceof Api.ErreurServeur && ((Api.ErreurServeur) e).code == 404
                            ? T.t("Le serveur est trop vieux : mets à jour le Pi (1.20 ou plus).") : detail(e);
                }
                final JSONObject r = essai;
                final String m = erreur;
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        if (m != null) {
                            new AlertDialog.Builder(Principale.this).setTitle(T.t("Échec")).setMessage(m)
                                    .setPositiveButton("OK", null).show();
                            return;
                        }
                        confirmerRestaurer(dossier, nom, moment, quand, r);
                    }
                });
            }
        }).start();
    }

    private void confirmerRestaurer(final String dossier, String nom, String moment, final double quand, JSONObject essai) {
        int remettre = essai.optInt("a_remettre"), nouveaux = essai.optInt("nouveaux"), perdus = essai.optInt("introuvables");
        if (remettre == 0 && nouveaux == 0) {
            new AlertDialog.Builder(this).setTitle(T.t("Remettre comme avant"))
                    .setMessage(T.t("Rien à changer : ce dossier est déjà comme il était à ce moment-là."))
                    .setPositiveButton("OK", null).show();
            return;
        }
        StringBuilder t = new StringBuilder();
        t.append(remettre).append(T.t(" fichier(s) seront remis comme avant."));
        if (nouveaux > 0) t.append("\n").append(nouveaux).append(T.t(" fichier(s) créés depuis."));
        if (perdus > 0) t.append("\n").append(perdus).append(T.t(" fichier(s) sont trop vieux pour être remis."));
        t.append("\n\n").append(T.t("Rien n'est effacé : la version d'aujourd'hui reste gardée sur le NAS."));
        final android.widget.CheckBox retirer = new android.widget.CheckBox(this);
        retirer.setText(T.t("Retirer aussi les fichiers créés depuis (gardés 1 an dans « Fichiers supprimés »)"));
        retirer.setPadding(dp(8), dp(8), dp(8), dp(8));
        AlertDialog.Builder d = new AlertDialog.Builder(this).setTitle(nom + " : " + moment.toLowerCase(Locale.ROOT) + " ?")
                .setMessage(t.toString()).setNegativeButton(T.t("Annuler"), null)
                .setPositiveButton(T.t("Remettre comme avant"), new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface di, int w) {
                        lancerRestaurer(dossier, quand, retirer.isChecked());
                    }
                });
        if (nouveaux > 0) {
            LinearLayout boite = new LinearLayout(this);
            boite.setPadding(dp(16), 0, dp(16), 0);
            boite.addView(retirer);
            d.setView(boite);
        }
        d.show();
    }

    private void lancerRestaurer(final String dossier, final double quand, final boolean retirer) {
        Toast.makeText(this, T.t("Remise en état en cours…"), Toast.LENGTH_LONG).show();
        new Thread(new Runnable() {
            @Override
            public void run() {
                String m;
                try {
                    JSONObject b = apiChoisie().restaurer(dossier, quand, retirer);
                    m = T.t("C'est fait : ") + b.optInt("remis") + T.t(" fichier(s) remis comme avant. Tes appareils les reçoivent à la prochaine synchro.");
                } catch (Exception e) {
                    m = detail(e);
                }
                final String msg = m;
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        new AlertDialog.Builder(Principale.this).setTitle(T.t("Remettre comme avant")).setMessage(msg)
                                .setPositiveButton("OK", null).show();
                        maintenant();
                    }
                });
            }
        }).start();
    }

    private void carteAcces(LinearLayout p) {
        LinearLayout a = carte(p, T.t("Permission nécessaire"));
        a.addView(texte(T.t("SyncMaison doit pouvoir lire et écrire tes dossiers Documents, Musique, Images, ")
                + T.t("Vidéos et Téléchargements."), 14, cTexte, false));
        Button b = bouton(T.t("Autoriser l'accès aux fichiers"), true);
        LinearLayout.LayoutParams lb = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        lb.topMargin = dp(10);
        lb.bottomMargin = dp(8);
        a.addView(b, lb);
        b.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                demanderAcces();
            }
        });
    }

    private void construirePlus(LinearLayout p) {
        LinearLayout m = carte(p, T.t("Mises à jour"));
        LinearLayout lm = new LinearLayout(this);
        lm.setGravity(Gravity.CENTER_VERTICAL);
        lm.setPadding(0, dp(8), 0, dp(8));
        tMaj = texte("Version " + VERSION + T.t(" installée"), 15, cTexte, false);
        lm.addView(tMaj, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));
        bMaj = bouton(T.t("Vérifier"), false);
        lm.addView(bMaj);
        m.addView(lm);
        bMaj.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                if (majDispo != null) installerMaj();
                else verifierMaj(true);
            }
        });
        if (majDispo != null) montrerMaj();
        construireLangue(p);

        LinearLayout j = carte(p, T.t("Activité récente"));
        boiteJournal = j;

        Button delier = bouton(T.t("Délier cet appareil"), false);
        LinearLayout.LayoutParams ld = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        ld.topMargin = dp(16);
        ld.gravity = Gravity.CENTER_HORIZONTAL;
        p.addView(delier, ld);
        delier.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                new AlertDialog.Builder(Principale.this).setTitle(T.t("Délier cet appareil ?"))
                        .setMessage(T.t("La synchronisation s'arrête. Tes fichiers restent sur ce téléphone et sur le NAS."))
                        .setNegativeButton(T.t("Annuler"), null)
                        .setPositiveButton(T.t("Délier"), new DialogInterface.OnClickListener() {
                            @Override
                            public void onClick(DialogInterface di, int i) {
                                reglages.p.edit().remove("jeton").remove("appareil").remove("cle_secrete").commit();
                                MemoireSqlite m = new MemoireSqlite(Principale.this);
                                m.toutOublier();
                                m.close();
                                Moteur.planifier(Principale.this);
                                section = null;
                                construire();
                            }
                        }).show();
            }
        });
        majEtat();
    }

    // -- Wi-Fi et Bluetooth -------------------------------------------------------
    LinearLayout ligneBoutons(LinearLayout parent, String titre, String detail, Button... boutons) {
        LinearLayout l = new LinearLayout(this);
        l.setGravity(Gravity.CENTER_VERTICAL);
        l.setPadding(0, dp(8), 0, dp(8));
        LinearLayout textes = new LinearLayout(this);
        textes.setOrientation(LinearLayout.VERTICAL);
        textes.addView(texte(titre, 16, cTexte, false));
        if (detail != null) textes.addView(texte(detail, 13, cDiscret, false));
        l.addView(textes, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));
        for (Button b : boutons) {
            b.setPadding(dp(14), dp(6), dp(14), dp(6));
            b.setMinWidth(0);
            b.setMinimumWidth(0);
            l.addView(b);
        }
        parent.addView(l);
        return l;
    }

    /** Comme ligneBoutons, mais les boutons vont sous le texte (textes longs, écran étroit). */
    LinearLayout ligneBoutonsDessous(LinearLayout parent, String titre, String detail, Button... boutons) {
        LinearLayout l = new LinearLayout(this);
        l.setOrientation(LinearLayout.VERTICAL);
        l.setPadding(0, dp(8), 0, dp(8));
        l.addView(texte(titre, 16, cTexte, false));
        if (detail != null) l.addView(texte(detail, 13, cDiscret, false));
        LinearLayout rangee = new LinearLayout(this);
        rangee.setGravity(Gravity.END);
        for (Button b : boutons) {
            b.setPadding(dp(14), dp(6), dp(14), dp(6));
            b.setMinWidth(0);
            b.setMinimumWidth(0);
            rangee.addView(b);
        }
        l.addView(rangee, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        parent.addView(l);
        return l;
    }

    private void construireSecret(LinearLayout p) {
        boiteBt = boiteWifi = null;
        final LinearLayout c = carte(p, T.t("Wi-Fi et Bluetooth de tes PC"));
        if (reglages.fernet() == null) {
            c.addView(texte(T.t("Entre ta phrase secrète, la même que sur tes PC. Elle sert à déchiffrer tes réseaux ")
                    + T.t("Wi-Fi et ta liste d'appareils Bluetooth."), 14, cTexte, false));
            final EditText phrase = new EditText(this);
            phrase.setHint(T.t("Phrase secrète"));
            phrase.setSingleLine(true);
            phrase.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
            phrase.setTextColor(cTexte);
            phrase.setHintTextColor(cDiscret);
            c.addView(phrase);
            final Button ok = bouton(T.t("Enregistrer"), true);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT);
            lp.topMargin = dp(8);
            lp.bottomMargin = dp(8);
            c.addView(ok, lp);
            ok.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    final String texte = phrase.getText().toString();
                    if (texte.isEmpty()) return;
                    ok.setEnabled(false);
                    ok.setText(T.t("Vérification…"));
                    new Thread(new Runnable() {
                        @Override
                        public void run() {
                            String erreur = null;
                            try {
                                byte[] cle = Fernet.deriver(texte);
                                Api api = new Api(reglages.serveur(), reglages.jeton(), reglages.adresseLocale());
                                api.choisir();
                                Fernet f = new Fernet(cle);
                                int total = api.objets("wifi").size();
                                if (total > 0 && WifiLocal.reseaux(api, f).isEmpty())
                                    erreur = T.t("Cette phrase ne correspond pas à celle de tes PC.");
                                else
                                    reglages.p.edit().putString("cle_secrete",
                                            java.util.Base64.getEncoder().encodeToString(cle)).commit();
                            } catch (Exception e) {
                                erreur = T.t("Serveur injoignable.\n\n") + detail(e);
                            }
                            final String message = erreur;
                            runOnUiThread(new Runnable() {
                                @Override
                                public void run() {
                                    if (message != null) {
                                        ok.setEnabled(true);
                                        ok.setText(T.t("Enregistrer"));
                                        new AlertDialog.Builder(Principale.this).setTitle(T.t("Phrase secrète"))
                                                .setMessage(message).setPositiveButton("OK", null).show();
                                    } else {
                                        demanderBluetooth();
                                        construire();
                                        maintenant();
                                    }
                                }
                            });
                        }
                    }).start();
                }
            });
            return;
        }
        ligneInterrupteur(c, T.t("Appareils Bluetooth"), T.t("Partager ceux de cet appareil et jumeler ceux des PC"),
                reglages.p.getBoolean("sync_bluetooth", true), basculer("sync_bluetooth"));
        ligneInterrupteur(c, T.t("Réseaux Wi-Fi"), T.t("Ajouter ici les réseaux enregistrés sur tes PC"),
                reglages.p.getBoolean("sync_wifi", true), basculer("sync_wifi"));
        if (!BluetoothLocal.permis(this)) {
            Button b = bouton(T.t("Autoriser le Bluetooth"), true);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT);
            lp.bottomMargin = dp(8);
            c.addView(b, lp);
            b.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    demanderBluetooth();
                }
            });
        }
        boiteBt = new LinearLayout(this);
        boiteBt.setOrientation(LinearLayout.VERTICAL);
        c.addView(boiteBt);
        boiteWifi = new LinearLayout(this);
        boiteWifi.setOrientation(LinearLayout.VERTICAL);
        c.addView(boiteWifi);
        cleBtWifi = "";
    }

    // -- Presse-papier partagé -----------------------------------------------------------
    private void construirePressePapier(LinearLayout p) {
        LinearLayout c = carte(p, T.t("Presse-papier"));
        if (reglages.fernet() == null) {
            c.addView(texte(T.t("Entre d'abord ta phrase secrète (carte « Wi-Fi et Bluetooth de tes PC »)."), 14, cDiscret, false));
            return;
        }
        ligneInterrupteur(c, T.t("Presse-papier automatique"),
                T.t("Ce que tu copies sur tes PC arrive ici tout seul (chiffré)."),
                reglages.p.getBoolean("pp_auto", true), new CompoundButton.OnCheckedChangeListener() {
                    @Override
                    public void onCheckedChanged(CompoundButton b, boolean actif) {
                        reglages.p.edit().putBoolean("pp_auto", actif).apply();
                        ServicePressePapier.demarrerSiVoulu(Principale.this, true);
                        construire();
                    }
                });
        if (!reglages.p.getBoolean("pp_auto", true)) return;
        boolean logs = ServicePressePapier.logsPermis(this), dessus = ServicePressePapier.superpositionPermise(this);
        if (logs && dessus) {
            c.addView(texte(T.t("✓ Ce que tu copies ici part aussi tout seul vers tes PC. ")
                    + (accessibiliteActive() ? T.t("Après un redémarrage, l'accès au journal est accepté tout seul. ")
                    : T.t("Après un redémarrage, touche « Autoriser l'accès unique » au déverrouillage ")
                    + T.t("(ou relance « syncmaison android-presse-papier » pour que ce soit automatique). "))
                    + T.t("Les mots de passe copiés ne sont jamais envoyés."), 14, cTexte, false));
            long envoi = reglages.p.getLong("pp_envoi", 0);
            if (envoi > 0) c.addView(texte(T.t("Dernier envoi : ") + android.text.format.DateFormat
                    .format("d MMM HH:mm", envoi), 13, cDiscret, false));
        } else {
            c.addView(texte(T.t("Pour que ce que tu copies ici parte tout seul vers tes PC, Android exige une ")
                    + T.t("permission spéciale, donnée une seule fois depuis ton PC. Branche cet appareil au PC en USB ")
                    + T.t("(débogage USB activé), puis dans un terminal :\n\nsyncmaison android-presse-papier")
                    + T.t("\n\nEn attendant : tuile « Presse-papier » ou Partager > Presse-papier de mes appareils."),
                    14, cTexte, false));
            c.addView(texte((logs ? "✓" : "✗") + T.t(" Lecture du journal   ") + (dessus ? "✓" : "✗")
                    + T.t(" Afficher par-dessus les apps"), 13, cDiscret, false));
        }
    }

    private boolean accessibiliteActive() {
        String v = android.provider.Settings.Secure.getString(getContentResolver(),
                android.provider.Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES);
        return v != null && v.contains(getPackageName() + "/");
    }

    // -- Contacts et calendriers (serveur SyncMaison) -------------------------------------------------
    static final String[] PERMISSIONS_DAV = {Manifest.permission.READ_CONTACTS, Manifest.permission.WRITE_CONTACTS,
            Manifest.permission.READ_CALENDAR, Manifest.permission.WRITE_CALENDAR};

    private String adresseDav() {
        String s = reglages.serveur();
        return (s.endsWith("/") ? s : s + "/") + "dav/";
    }

    private boolean permisDav() {
        for (String x : PERMISSIONS_DAV) if (checkSelfPermission(x) != android.content.pm.PackageManager.PERMISSION_GRANTED) return false;
        return true;
    }

    private void construireDav(LinearLayout p) {
        final LinearLayout c = carte(p, T.t("Contacts et calendriers"));
        final android.accounts.Account compte = io.github.syncmaison.android.dav.Compte.compte(this);
        if (compte == null) {
            c.addView(texte(T.t("Tes contacts et tes calendriers, gardés par SyncMaison sur ton NAS (plus besoin de ")
                    + T.t("Radicale ni de DAVx5). Ils apparaissent dans tes apps Contacts et Agenda."), 14, cTexte, false));
            final TextView message = texte("", 13, cDiscret, false);
            final Button ok = bouton(T.t("Activer"), true);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT);
            lp.topMargin = dp(8);
            lp.bottomMargin = dp(8);
            c.addView(ok, lp);
            c.addView(message);
            ok.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    if (!permisDav()) {
                        requestPermissions(PERMISSIONS_DAV, 7);
                        message.setText(T.t("Autorise l'accès aux contacts et à l'agenda, puis touche « Activer » encore."));
                        return;
                    }
                    // Même serveur et même clé que la synchro des fichiers : rien à taper.
                    final String s = adresseDav(), u = reglages.appareil(), m = reglages.jeton();
                    ok.setEnabled(false);
                    ok.setText(T.t("Vérification…"));
                    new Thread(new Runnable() {
                        @Override
                        public void run() {
                            String erreur = null;
                            try {
                                new io.github.syncmaison.android.dav.Dav(s, u, m).collections();
                            } catch (Exception e) {
                                erreur = detail(e);
                            }
                            final String err = erreur;
                            runOnUiThread(new Runnable() {
                                @Override
                                public void run() {
                                    if (err != null) {
                                        ok.setEnabled(true);
                                        ok.setText(T.t("Activer"));
                                        message.setText(err.contains("404") || err.contains("405")
                                                ? T.t("Le serveur du Pi doit d'abord passer à la version 1.11.") : err);
                                        return;
                                    }
                                    io.github.syncmaison.android.dav.Compte.creer(Principale.this, s, u, m);
                                    construire();
                                }
                            });
                        }
                    }).start();
                }
            });
            return;
        }
        SharedPreferences dp_ = io.github.syncmaison.android.dav.Compte.prefs(this);
        if (!permisDav()) {
            Button b = bouton(T.t("Autoriser"), true);
            ligneBoutons(c, T.t("Permission nécessaire"), T.t("Accès aux contacts et à l'agenda."), b);
            b.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    requestPermissions(PERMISSIONS_DAV, 7);
                }
            });
        }
        c.addView(texte("Compte : " + compte.name, 14, cTexte, false));
        for (String quoi : new String[]{"Contacts", "Agendas"}) {
            long quand = dp_.getLong("quand_" + quoi, 0);
            String etat = dp_.getString("etat_" + quoi, T.t("pas encore synchronisés"));
            c.addView(texte(quoi + " : " + etat + (quand > 0 ? " (" + new SimpleDateFormat("d MMM HH:mm",
                    Locale.CANADA_FRENCH).format(new Date(quand)) + ")" : ""), 13, cDiscret, false));
        }
        for (String[] liste : new String[][]{{"liste_contacts", "Carnet"}, {"liste_agendas", "Agenda"}}) {
            try {
                JSONArray l = new JSONArray(dp_.getString(liste[0], "[]"));
                for (int i = 0; i < l.length(); i++) {
                    final String url = l.getJSONObject(i).getString("url");
                    ligneInterrupteur(c, liste[1] + " : " + l.getJSONObject(i).optString("nom"), null,
                            io.github.syncmaison.android.dav.Compte.actif(this, url), new CompoundButton.OnCheckedChangeListener() {
                                @Override
                                public void onCheckedChanged(CompoundButton b, boolean actif) {
                                    io.github.syncmaison.android.dav.Compte.prefs(Principale.this).edit()
                                            .putBoolean("actif_" + url, actif).apply();
                                    io.github.syncmaison.android.dav.Compte.synchroniser(compte);
                                }
                            });
                }
            } catch (Exception ignore) {
            }
        }
        Button sync = bouton(T.t("Synchroniser"), true);
        Button retirer = bouton(T.t("Retirer"), false);
        ligneBoutons(c, T.t("Serveur SyncMaison"), T.t("Contacts et calendriers sur ton NAS"), sync, retirer);
        sync.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                io.github.syncmaison.android.dav.Compte.synchroniser(compte);
                android.widget.Toast.makeText(Principale.this, T.t("Synchro des contacts et agendas lancée"),
                        android.widget.Toast.LENGTH_SHORT).show();
            }
        });
        final Button importer = bouton(T.t("Copier"), false);
        ligneBoutons(c, T.t("Contacts et agendas déjà sur cet appareil"),
                T.t("Les copier dans SyncMaison (Samsung, Google, téléphone, SIM). Les originaux restent."), importer);
        importer.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                if (!permisDav()) {
                    requestPermissions(PERMISSIONS_DAV, 7);
                    return;
                }
                importer.setEnabled(false);
                importerDonnees(compte, false, importer);
            }
        });
        retirer.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                new AlertDialog.Builder(Principale.this).setTitle(T.t("Retirer contacts et calendriers ?"))
                        .setMessage(T.t("Les copies sur cet appareil disparaissent. Rien n'est effacé sur le NAS."))
                        .setNegativeButton(T.t("Annuler"), null)
                        .setPositiveButton(T.t("Retirer"), new DialogInterface.OnClickListener() {
                            @Override
                            public void onClick(DialogInterface d, int w) {
                                io.github.syncmaison.android.dav.Compte.retirer(Principale.this, compte);
                                construire();
                            }
                        }).show();
            }
        });
    }

    Api apiChoisie() throws java.io.IOException {
        Api api = new Api(reglages.serveur(), reglages.jeton(), reglages.adresseLocale());
        api.choisir();
        return api;
    }

    // -- Apps de tes autres appareils (comme sur les PC) ---------------------------------------
    private void construireApps(LinearLayout p) {
        final LinearLayout c = carte(p, T.t("Apps de tes autres appareils"));
        ligneInterrupteur(c, T.t("Proposer les apps de mes autres appareils"),
                T.t("Une app installée sur ton téléphone, ta tablette ou un PC (si elle existe sur Android) est proposée ici. ")
                        + T.t("Rien ne s'installe sans toi : « Installer » ouvre le Play Store."),
                reglages.p.getBoolean("sync_apps", true), basculer("sync_apps"));
        final LinearLayout liste = new LinearLayout(this);
        liste.setOrientation(LinearLayout.VERTICAL);
        c.addView(liste);
        remplirApps(liste);
    }

    private void remplirApps(final LinearLayout liste) {
        liste.removeAllViews();
        JSONArray attente;
        try {
            attente = new JSONObject(reglages.p.getString("apps", "{}")).optJSONArray("en_attente");
        } catch (Exception e) {
            attente = null;
        }
        java.util.Set<String> ici = Moteur.appsInstallees(this);
        int n = 0;
        for (int i = 0; attente != null && i < attente.length(); i++) {
            final JSONObject a = attente.optJSONObject(i);
            if (a == null || ici.contains(a.optString("paquet"))) continue;
            n++;
            LinearLayout l = new LinearLayout(this);
            l.setGravity(Gravity.CENTER_VERTICAL);
            l.setPadding(0, dp(8), 0, dp(8));
            LinearLayout textes = new LinearLayout(this);
            textes.setOrientation(LinearLayout.VERTICAL);
            textes.addView(texte(a.optString("nom"), 16, cTexte, false));
            textes.addView(texte(T.t("de ") + a.optString("appareil"), 13, cDiscret, false));
            l.addView(textes, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));
            Button oui = bouton(T.t("Installer"), true);
            Button non = bouton(T.t("Non"), false);
            l.addView(non);
            l.addView(oui);
            liste.addView(l);
            oui.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    String paquet = a.optString("paquet");
                    try {
                        startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse("market://details?id=" + paquet)));
                    } catch (Exception e) {
                        startActivity(new Intent(Intent.ACTION_VIEW,
                                Uri.parse("https://play.google.com/store/apps/details?id=" + paquet)));
                    }
                }
            });
            non.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    try {
                        JSONObject etat = new JSONObject(reglages.p.getString("apps", "{}"));
                        Apps.refuser(etat, a.optString("paquet"));
                        reglages.p.edit().putString("apps", etat.toString()).apply();
                    } catch (Exception e) {
                        // on garde la liste telle quelle
                    }
                    remplirApps(liste);
                }
            });
        }
        if (n == 0) liste.addView(texte(T.t("Aucune app à proposer pour l'instant."), 14, cDiscret, false));
    }

    // -- Tri des photos (fait par le Pi, réglage propre à chaque utilisateur) -----------------------
    /** Langue de l'app : celle d'Android, ou une autre choisie ici. */
    private void construireLangue(LinearLayout p) {
        final LinearLayout c = carte(p, T.t("Langue"));
        final String[][] choix = {{"", T.t("Langue du téléphone")}, {"fr", "Français"}, {"en", "English"},
                {"es", "Español"}};
        final android.widget.RadioGroup g = new android.widget.RadioGroup(this);
        String actuel = reglages.p.getString("langue", "");
        for (int i = 0; i < choix.length; i++) {
            android.widget.RadioButton b = new android.widget.RadioButton(this);
            b.setId(200 + i);
            b.setText(choix[i][1]);
            b.setTextColor(cTexte);
            g.addView(b);
            if (choix[i][0].equals(actuel)) b.setChecked(true);
        }
        g.setOnCheckedChangeListener(new android.widget.RadioGroup.OnCheckedChangeListener() {
            @Override
            public void onCheckedChanged(android.widget.RadioGroup grp, int id) {
                if (id < 200) return;
                reglages.p.edit().putString("langue", choix[id - 200][0]).apply();
                T.init(Principale.this);
                recreate();
            }
        });
        c.addView(g);
    }

    private void construireTri(LinearLayout p) {
        final LinearLayout c = carte(p, T.t("Tri automatique des photos"));
        c.addView(texte(T.t("Le Pi range tes photos qui ont une position GPS, et met les vidéos dans Vidéos. ")
                + T.t("Tes propres dossiers ne bougent jamais."), 13, cDiscret, false));
        final android.widget.RadioGroup g = new android.widget.RadioGroup(this);
        final String[][] choix = {{"pays", T.t("Par pays (Images/Canada)")},
                {"region", T.t("Par pays et région (Images/Canada/Québec)")}, {"non", T.t("Ne rien trier")}};
        for (int i = 0; i < choix.length; i++) {
            android.widget.RadioButton b = new android.widget.RadioButton(this);
            b.setId(100 + i);
            b.setText(choix[i][1]);
            b.setTextColor(cTexte);
            b.setEnabled(false);
            g.addView(b);
        }
        c.addView(g);
        final TextView etat = texte(T.t("Lecture du réglage…"), 13, cDiscret, false);
        c.addView(etat);
        final boolean[] pret = {false};
        g.setOnCheckedChangeListener(new android.widget.RadioGroup.OnCheckedChangeListener() {
            @Override
            public void onCheckedChanged(android.widget.RadioGroup grp, final int id) {
                if (!pret[0] || id < 100) return;
                final String valeur = choix[id - 100][0];
                etat.setText(T.t("Enregistrement…"));
                new Thread(new Runnable() {
                    @Override
                    public void run() {
                        String m;
                        try {
                            apiChoisie().regler(new JSONObject().put("tri", valeur));
                            m = valeur.equals("non") ? T.t("Enregistré : rien ne sera trié.")
                                    : T.t("Enregistré. Les photos déjà rangées par le tri suivront ce choix (dans les 5 minutes).");
                        } catch (Api.ErreurServeur e) {
                            m = e.code == 404 ? T.t("Le serveur du Pi doit d'abord passer à la version 1.15.") : e.getMessage();
                        } catch (Exception e) {
                            m = T.t("Pi injoignable : ") + e.getMessage();
                        }
                        final String msg = m;
                        runOnUiThread(new Runnable() {
                            @Override
                            public void run() {
                                etat.setText(msg);
                            }
                        });
                    }
                }).start();
            }
        });
        new Thread(new Runnable() {
            @Override
            public void run() {
                JSONObject r = null;
                String erreur = null;
                try {
                    r = apiChoisie().reglages();
                } catch (Api.ErreurServeur e) {
                    erreur = e.code == 404 ? T.t("Le serveur du Pi doit d'abord passer à la version 1.15.") : e.getMessage();
                } catch (Exception e) {
                    erreur = T.t("Pi injoignable pour l'instant.");
                }
                final JSONObject res = r;
                final String err = erreur;
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        if (res == null) {
                            etat.setText(err);
                            return;
                        }
                        String v = res.optString("tri", "pays");
                        for (int i = 0; i < choix.length; i++) {
                            g.getChildAt(i).setEnabled(true);
                            if (choix[i][0].equals(v)) g.check(100 + i);
                        }
                        pret[0] = true;
                        etat.setText(res.optBoolean("tri_serveur", true) ? ""
                                : T.t("Le tri est arrêté pour tout le monde dans la Console Pi."));
                    }
                });
            }
        }).start();
    }

    /** Compte d'abord (sans rien changer), demande confirmation, puis copie. */
    private void importerDonnees(final android.accounts.Account compte, final boolean faire, final Button bouton) {
        new Thread(new Runnable() {
            @Override
            public void run() {
                io.github.syncmaison.android.dav.Importer.Bilan b = new io.github.syncmaison.android.dav.Importer.Bilan();
                String erreur = null;
                try {
                    io.github.syncmaison.android.dav.Importer.contacts(Principale.this, compte, faire, b);
                    io.github.syncmaison.android.dav.Importer.evenements(Principale.this, compte, faire, b);
                    if (faire) io.github.syncmaison.android.dav.Compte.synchroniser(compte);
                } catch (Exception e) {
                    erreur = detail(e);
                }
                final String err = erreur;
                final io.github.syncmaison.android.dav.Importer.Bilan bilan = b;
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        bouton.setEnabled(true);
                        AlertDialog.Builder d = new AlertDialog.Builder(Principale.this);
                        if (err != null) {
                            d.setTitle(T.t("Copie impossible")).setMessage(err).setPositiveButton("OK", null).show();
                            return;
                        }
                        String agenda = bilan.agenda == null
                                ? T.t("\n\nAucun agenda SyncMaison encore : touche « Synchroniser », attends un peu, puis recommence pour les événements.")
                                : "";
                        String exceptions = bilan.exceptions > 0 ? "\n\n" + bilan.exceptions
                                + T.t(" changement(s) d'une seule date dans des événements répétés ne seront pas copiés.") : "";
                        if (faire) {
                            d.setTitle(T.t("C'est copié")).setMessage(bilan.contacts + " contact(s) et " + bilan.evenements
                                    + T.t(" événement(s) copiés. Ils partent vers le NAS avec la synchro.") + agenda)
                                    .setPositiveButton("OK", null).show();
                            construire();
                        } else if (bilan.contacts == 0 && bilan.evenements == 0) {
                            d.setTitle(T.t("Rien à copier")).setMessage(T.t("Tout est déjà dans SyncMaison.") + agenda)
                                    .setPositiveButton("OK", null).show();
                        } else {
                            d.setTitle(T.t("Copier dans SyncMaison ?"))
                                    .setMessage(bilan.contacts + " contact(s) et " + bilan.evenements + T.t(" événement(s)")
                                            + (bilan.agenda != null ? T.t(" (dans l'agenda « ") + bilan.agenda + " »)" : "")
                                            + T.t(" seront copiés dans SyncMaison et envoyés sur le NAS.\n\n")
                                            + T.t("Les originaux ne sont pas touchés. Android relie la copie à l'original : ")
                                            + T.t("pas de contact en double à l'écran.") + agenda + exceptions)
                                    .setNegativeButton(T.t("Annuler"), null)
                                    .setPositiveButton(T.t("Copier"), new DialogInterface.OnClickListener() {
                                        @Override
                                        public void onClick(DialogInterface di, int w) {
                                            bouton.setEnabled(false);
                                            importerDonnees(compte, true, bouton);
                                        }
                                    }).show();
                        }
                    }
                });
            }
        }).start();
    }

    // -- Internet du téléphone -------------------------------------------------------
    private void construirePartage(LinearLayout p) {
        LinearLayout c = carte(p, T.t("Internet mobile"));
        if (reglages.fernet() == null) {
            c.addView(texte(T.t("Entre d'abord ta phrase secrète (carte « Wi-Fi et Bluetooth de tes PC »)."), 14, cDiscret, false));
            return;
        }
        if (!BluetoothLocal.permis(this)) {
            Button b = bouton(T.t("Autoriser le Bluetooth"), true);
            ligneBoutons(c, T.t("Bluetooth nécessaire"), T.t("Pour parler à ton téléphone, ta tablette et tes PC."), b);
            b.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    demanderBluetooth();
                }
            });
            return;
        }
        // 1. Ce téléphone partage sa connexion
        boolean partage = ServicePartage.voulu(this);
        ligneInterrupteur(c, T.t("Partager la connexion de cet appareil"),
                T.t("Ta tablette et tes PC pourront l'allumer par Bluetooth, sans que tu touches le téléphone."),
                partage, new CompoundButton.OnCheckedChangeListener() {
                    @Override
                    public void onCheckedChanged(CompoundButton b, boolean actif) {
                        reglages.p.edit().putBoolean("partage_telephone", actif).apply();
                        if (actif) {
                            if (Build.VERSION.SDK_INT >= 33)
                                requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, 5);
                            ServicePartage.demarrerSiVoulu(Principale.this);
                        } else {
                            ServicePartage.arreter(Principale.this);
                        }
                        construire();
                    }
                });
        if (partage) {
            ServicePartage.demarrerSiVoulu(this);
            final boolean routine = reglages.p.getBoolean("partage_routine", false);
            ligneInterrupteur(c, T.t("Une routine Samsung allume le point d'accès"),
                    T.t("Modes et routines : notification « Internet demandé » de SyncMaison -> Point d'accès mobile Activé ; ")
                            + T.t("notification « Internet terminé » -> Désactivé. Pas besoin de Shizuku."),
                    routine, new CompoundButton.OnCheckedChangeListener() {
                        @Override
                        public void onCheckedChanged(CompoundButton b, boolean actif) {
                            reglages.p.edit().putBoolean("partage_routine", actif).apply();
                            construire();
                        }
                    });
            if (routine) {
                // rien d'autre à installer
            } else if (!ShizukuPont.installe(this)) {
                Button b = bouton(T.t("Installer"), false);
                ligneBoutons(c, T.t("Shizuku manquant"), T.t("Shizuku permet d'allumer le point d'accès tout seul. ")
                        + T.t("Sans lui, le téléphone te demandera de toucher une notification."), b);
                b.setOnClickListener(new View.OnClickListener() {
                    @Override
                    public void onClick(View v) {
                        ouvrir("market://details?id=" + ShizukuPont.PAQUET,
                                "https://play.google.com/store/apps/details?id=" + ShizukuPont.PAQUET);
                    }
                });
            } else if (!ShizukuPont.pret(300)) {
                Button b = bouton(T.t("Ouvrir"), false);
                ligneBoutons(c, T.t("Shizuku est arrêté"), T.t("Ouvre Shizuku et touche « Démarrer » (à refaire après ")
                        + T.t("chaque redémarrage du téléphone)."), b);
                b.setOnClickListener(new View.OnClickListener() {
                    @Override
                    public void onClick(View v) {
                        Intent i = getPackageManager().getLaunchIntentForPackage(ShizukuPont.PAQUET);
                        if (i != null) startActivity(i);
                    }
                });
            } else if (!ShizukuPont.permis()) {
                Button b = bouton(T.t("Autoriser"), true);
                ligneBoutons(c, T.t("Autorisation de Shizuku"), T.t("Une seule fois."), b);
                b.setOnClickListener(new View.OnClickListener() {
                    @Override
                    public void onClick(View v) {
                        rikka.shizuku.Shizuku.addRequestPermissionResultListener(
                                new rikka.shizuku.Shizuku.OnRequestPermissionResultListener() {
                                    @Override
                                    public void onRequestPermissionResult(int code, int resultat) {
                                        rikka.shizuku.Shizuku.removeRequestPermissionResultListener(this);
                                        runOnUiThread(new Runnable() {
                                            @Override
                                            public void run() {
                                                construire();
                                            }
                                        });
                                    }
                                });
                        ShizukuPont.demanderPermission(7);
                    }
                });
            } else {
                c.addView(texte(T.t("✓ Shizuku est prêt : le partage s'allume tout seul."), 14, cTexte, false));
            }
            String ssid = reglages.p.getString("partage_ssid", "");
            Button m = bouton(T.t("Modifier"), false);
            ligneBoutons(c, T.t("Point d'accès"), ssid.isEmpty() ? T.t("Lu automatiquement avec Shizuku, ou entre-le à la main.")
                    : "« " + ssid + " »", m);
            m.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    modifierPointAcces();
                }
            });
        }
        // 2. Utiliser Internet du téléphone (tablette)
        String manque = reglages.p.getString("partage_manque", "");
        if (!manque.isEmpty()) {
            TextView t = texte("⚠ " + manque, 14, cAccent, true);
            t.setPadding(0, dp(8), 0, dp(4));
            c.addView(t);
            reglages.p.edit().remove("partage_manque").apply();
        }
        String mac = reglages.p.getString("partage_mac", "");
        String nom = reglages.p.getString("partage_nom", "");
        Button choisir = bouton(mac.isEmpty() ? "Choisir" : "Changer", false);
        ligneBoutons(c, T.t("Téléphone qui partage"), mac.isEmpty() ? T.t("Aucun choisi") : nom, choisir);
        choisir.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                choisirTelephone();
            }
        });
        if (!mac.isEmpty()) {
            ligneInterrupteur(c, T.t("Seulement envoyer le signal"),
                    T.t("La tuile envoie juste le signal au téléphone (sa routine allume ou éteint le point d'accès). ")
                            + T.t("Cet appareil ne s'y connecte pas tout seul."),
                    InternetTelephone.signalSeul(this), new CompoundButton.OnCheckedChangeListener() {
                        @Override
                        public void onCheckedChanged(CompoundButton b, boolean actif) {
                            reglages.p.edit().putBoolean("partage_signal_seul", actif).apply();
                        }
                    });
            final boolean dejaActif = InternetTelephone.actif(this);
            final Button go = bouton(dejaActif ? "Couper" : "Connecter", true);
            final LinearLayout l = ligneBoutons(c, T.t("Internet mobile par le téléphone"),
                    T.t("Ajoute aussi la tuile « Internet mobile » dans ton panneau rapide."), go);
            go.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    go.setEnabled(false);
                    final boolean couperMaintenant = InternetTelephone.actif(Principale.this);
                    final TextView suivi = (TextView) ((LinearLayout) l.getChildAt(0)).getChildAt(1);
                    new Thread(new Runnable() {
                        @Override
                        public void run() {
                            String m;
                            try {
                                if (couperMaintenant) m = InternetTelephone.couper(getApplicationContext());
                                else m = InternetTelephone.connecter(getApplicationContext(), new InternetTelephone.Suivi() {
                                    @Override
                                    public void etape(final String t) {
                                        runOnUiThread(new Runnable() {
                                            @Override
                                            public void run() {
                                                suivi.setText(t);
                                            }
                                        });
                                    }
                                });
                            } catch (Exception e) {
                                m = e.getMessage();
                            }
                            final String fin = m;
                            runOnUiThread(new Runnable() {
                                @Override
                                public void run() {
                                    go.setEnabled(true);
                                    go.setText(InternetTelephone.actif(Principale.this) ? "Couper" : "Connecter");
                                    suivi.setText(fin);
                                }
                            });
                        }
                    }, "internet-telephone").start();
                }
            });
        }
    }

    private void ouvrir(String uri, String secours) {
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(uri)));
        } catch (Exception e) {
            startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(secours)));
        }
    }

    private void choisirTelephone() {
        final List<String[]> l = InternetTelephone.jumeles(this);
        if (l.isEmpty()) {
            new AlertDialog.Builder(this).setMessage(T.t("Jumelle d'abord ton téléphone en Bluetooth avec cet appareil."))
                    .setPositiveButton("OK", null).show();
            return;
        }
        String[] noms = new String[l.size()];
        for (int i = 0; i < noms.length; i++) noms[i] = l.get(i)[1];
        new AlertDialog.Builder(this).setTitle(T.t("Quel téléphone partage sa connexion ?"))
                .setItems(noms, new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface d, int i) {
                        reglages.p.edit().putString("partage_mac", l.get(i)[0]).putString("partage_nom", l.get(i)[1]).apply();
                        construire();
                    }
                }).show();
    }

    private void modifierPointAcces() {
        LinearLayout f = new LinearLayout(this);
        f.setOrientation(LinearLayout.VERTICAL);
        f.setPadding(dp(20), dp(8), dp(20), 0);
        final EditText ssid = new EditText(this);
        ssid.setHint(T.t("Nom du point d'accès"));
        ssid.setSingleLine(true);
        ssid.setText(reglages.p.getString("partage_ssid", ""));
        final EditText mdp = new EditText(this);
        mdp.setHint(T.t("Mot de passe"));
        mdp.setSingleLine(true);
        mdp.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        f.addView(ssid);
        f.addView(mdp);
        new AlertDialog.Builder(this).setTitle(T.t("Point d'accès de ce téléphone"))
                .setMessage(T.t("Tu le trouves dans Réglages > Point d'accès Wi-Fi. Avec Shizuku, c'est lu tout seul."))
                .setView(f).setNegativeButton(T.t("Annuler"), null)
                .setPositiveButton(T.t("Enregistrer"), new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface d, int i) {
                        SharedPreferences.Editor e = reglages.p.edit()
                                .putString("partage_ssid", ssid.getText().toString().trim());
                        if (mdp.getText().length() > 0) e.putString("partage_mdp", mdp.getText().toString());
                        e.apply();
                        construire();
                    }
                }).show();
    }

    private void demanderBluetooth() {
        if (!BluetoothLocal.permis(this)) requestPermissions(BluetoothLocal.permissions(), 3);
    }

    private Set<String> wifiAjoutes() {
        return new HashSet<>(reglages.p.getStringSet("wifi_ajoutes", new HashSet<String>()));
    }

    private JSONObject etatBt() {
        try {
            return new JSONObject(Moteur.statut(this).getString("bluetooth", "{}"));
        } catch (Exception e) {
            return new JSONObject();
        }
    }

    private void majBtWifi() {
        if (boiteBt == null || boiteWifi == null) return;
        SharedPreferences s = Moteur.statut(this);
        String cle = s.getString("bluetooth", "") + "|" + s.getString("wifi", "") + "|" + wifiAjoutes()
                + reglages.p.getBoolean("sync_bluetooth", true) + reglages.p.getBoolean("sync_wifi", true);
        if (cle.equals(cleBtWifi)) return;
        cleBtWifi = cle;
        boiteBt.removeAllViews();
        boiteWifi.removeAllViews();

        JSONArray attente = etatBt().optJSONArray("en_attente");
        if (reglages.p.getBoolean("sync_bluetooth", true) && attente != null && attente.length() > 0) {
            TextView t = texte(T.t("À jumeler (mets l'appareil en mode jumelage)"), 14, cAccent, true);
            t.setPadding(0, dp(12), 0, 0);
            boiteBt.addView(t);
            for (int i = 0; i < attente.length(); i++) {
                final JSONObject a = attente.optJSONObject(i);
                Button ignorer = bouton(T.t("Ignorer"), false);
                final Button jumeler = bouton(T.t("Jumeler"), true);
                ligneBoutons(boiteBt, a.optString("nom"), T.t("Jumelé sur ") + a.optString("appareil"), ignorer, jumeler);
                ignorer.setOnClickListener(new View.OnClickListener() {
                    @Override
                    public void onClick(View v) {
                        retirerBt(a.optString("ident"), true);
                    }
                });
                jumeler.setOnClickListener(new View.OnClickListener() {
                    @Override
                    public void onClick(View v) {
                        if (!BluetoothLocal.permis(Principale.this)) {
                            demanderBluetooth();
                            return;
                        }
                        jumeler.setEnabled(false);
                        jumeler.setText(T.t("Recherche…"));
                        BluetoothLocal.jumeler(Principale.this, a.optString("mac"), new BluetoothLocal.Resultat() {
                            @Override
                            public void fini(boolean ok, String message) {
                                if (ok) {
                                    retirerBt(a.optString("ident"), false);
                                    maintenant();
                                } else {
                                    jumeler.setEnabled(true);
                                    jumeler.setText(T.t("Réessayer"));
                                    new AlertDialog.Builder(Principale.this).setTitle(a.optString("nom"))
                                            .setMessage(message).setPositiveButton("OK", null).show();
                                }
                            }
                        });
                    }
                });
            }
        }

        if (!reglages.p.getBoolean("sync_wifi", true)) return;
        final List<String> nouveaux = new ArrayList<>();
        JSONArray reseaux;
        try {
            reseaux = new JSONArray(s.getString("wifi", "[]"));
        } catch (Exception e) {
            reseaux = new JSONArray();
        }
        Set<String> ajoutes = wifiAjoutes();
        for (int i = 0; i < reseaux.length(); i++) {
            JSONObject r = reseaux.optJSONObject(i);
            if (!ajoutes.contains(r.optString("ident"))) nouveaux.add(r.optString("ident"));
        }
        if (nouveaux.isEmpty()) return;
        LinearLayout titre = new LinearLayout(this);
        titre.setGravity(Gravity.CENTER_VERTICAL);
        titre.setPadding(0, dp(12), 0, 0);
        titre.addView(texte(T.t("Réseaux Wi-Fi à ajouter"), 14, cAccent, true),
                new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));
        Button tout = bouton(T.t("Tout ajouter"), false);
        titre.addView(tout);
        boiteWifi.addView(titre);
        tout.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                ajouterWifi(nouveaux);
            }
        });
        for (int i = 0; i < reseaux.length(); i++) {
            final JSONObject r = reseaux.optJSONObject(i);
            if (ajoutes.contains(r.optString("ident"))) continue;
            Button ignorer = bouton(T.t("Ignorer"), false);
            Button ajouter = bouton(T.t("Ajouter"), true);
            ligneBoutons(boiteWifi, r.optString("ssid"), r.optString("securite").isEmpty() ? T.t("Réseau ouvert") : null,
                    ignorer, ajouter);
            ignorer.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    marquerWifi(java.util.Collections.singletonList(r.optString("ident")));
                }
            });
            ajouter.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    ajouterWifi(java.util.Collections.singletonList(r.optString("ident")));
                }
            });
        }
    }

    private void retirerBt(String ident, boolean refuser) {
        try {
            JSONObject e = etatBt();
            JSONArray attente = e.optJSONArray("en_attente"), garde = new JSONArray();
            for (int i = 0; attente != null && i < attente.length(); i++)
                if (!ident.equals(attente.getJSONObject(i).optString("ident"))) garde.put(attente.get(i));
            e.put("en_attente", garde);
            if (refuser) {
                JSONArray ref = e.optJSONArray("refuses");
                if (ref == null) ref = new JSONArray();
                ref.put(ident);
                e.put("refuses", ref);
            }
            Moteur.statut(this).edit().putString("bluetooth", e.toString()).apply();
        } catch (Exception ignore) {
            // rien de grave : la liste sera refaite à la prochaine synchro
        }
    }

    private void marquerWifi(List<String> idents) {
        Set<String> a = wifiAjoutes();
        a.addAll(idents);
        reglages.p.edit().putStringSet("wifi_ajoutes", a).apply();
        majEtat();
    }

    /** Récupère les mots de passe sur le serveur, puis demande à Android d'enregistrer les réseaux. */
    private void ajouterWifi(final List<String> idents) {
        final Fernet f = reglages.fernet();
        if (f == null) return;
        new Thread(new Runnable() {
            @Override
            public void run() {
                final List<JSONObject> choisis = new ArrayList<>();
                String erreur = null;
                try {
                    Api api = new Api(reglages.serveur(), reglages.jeton(), reglages.adresseLocale());
                    api.choisir();
                    for (JSONObject r : WifiLocal.reseaux(api, f))
                        if (idents.contains(r.optString("ident")) && choisis.size() < 5) choisis.add(r);
                } catch (Exception e) {
                    erreur = T.t("Serveur injoignable.\n\n") + detail(e);
                }
                final String message = erreur;
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        if (message != null) {
                            new AlertDialog.Builder(Principale.this).setTitle("Wi-Fi").setMessage(message)
                                    .setPositiveButton("OK", null).show();
                            return;
                        }
                        enregistrerWifi(choisis);
                    }
                });
            }
        }).start();
    }

    private void enregistrerWifi(List<JSONObject> reseaux) {
        if (reseaux.isEmpty()) return;
        wifiEnCours = new ArrayList<>();
        for (JSONObject r : reseaux) wifiEnCours.add(r.optString("ident"));
        if (Build.VERSION.SDK_INT >= 30) {
            ArrayList<android.net.wifi.WifiNetworkSuggestion> liste = new ArrayList<>();
            for (JSONObject r : reseaux) liste.add(WifiLocal.suggestion(r));
            Intent i = new Intent(Settings.ACTION_WIFI_ADD_NETWORKS);
            i.putParcelableArrayListExtra(Settings.EXTRA_WIFI_NETWORK_LIST, liste);
            try {
                startActivityForResult(i, 4);  // Android demande « Enregistrer ces réseaux ? »
            } catch (Exception e) {
                if (WifiLocal.proposerAndroid10(this, reseaux)) marquerWifi(wifiEnCours);
            }
        } else if (Build.VERSION.SDK_INT == 29) {
            if (WifiLocal.proposerAndroid10(this, reseaux)) {
                marquerWifi(wifiEnCours);
                new AlertDialog.Builder(this).setTitle("Wi-Fi")
                        .setMessage(T.t("Accepte la notification d'Android pour autoriser ces réseaux."))
                        .setPositiveButton("OK", null).show();
            }
        } else {
            for (JSONObject r : reseaux) WifiLocal.ajouterAncien(this, r);
            marquerWifi(wifiEnCours);
        }
    }

    @Override
    protected void onActivityResult(int code, int resultat, Intent donnees) {
        super.onActivityResult(code, resultat, donnees);
        if (espaces != null && espaces.resultat(code, resultat, donnees)) return;
        if (code == 4 && resultat == RESULT_OK) marquerWifi(wifiEnCours);
    }

    // -- mises à jour --------------------------------------------------------------
    @SuppressWarnings("deprecation")
    private int monCode() {
        try {
            return getPackageManager().getPackageInfo(getPackageName(), 0).versionCode;
        } catch (Exception e) {
            return 0;
        }
    }

    private void montrerMaj() {
        if (tMaj == null) return;
        if (majDispo != null) {
            tMaj.setText("Version " + majDispo.optString("version") + T.t(" disponible (tu as la ") + VERSION + ")");
            bMaj.setText(T.t("Installer"));
        } else {
            tMaj.setText("Version " + VERSION + T.t(" installée · à jour"));
            bMaj.setText(T.t("Vérifier"));
        }
        bMaj.setEnabled(true);
    }

    /** Demande au Pi s'il y a un APK plus récent dans le zip déposé sur le NAS. */
    private void verifierMaj(final boolean afficherErreur) {
        if (bMaj != null) {
            bMaj.setEnabled(false);
            tMaj.setText(T.t("Vérification…"));
        }
        new Thread(new Runnable() {
            @Override
            public void run() {
                String erreur = null;
                JSONObject trouve = null;
                try {
                    Api api = new Api(reglages.serveur(), reglages.jeton(), reglages.adresseLocale());
                    api.choisir();
                    JSONObject a = api.misesAJour().optJSONObject("android");
                    if (a != null && a.optInt("code") > monCode()) trouve = a;
                } catch (Api.ErreurServeur e) {
                    erreur = e.code == 404 ? T.t("Le serveur du Pi doit d'abord être mis à jour (version 1.8).") : e.getMessage();
                } catch (Exception e) {
                    erreur = T.t("Serveur injoignable.\n\n") + detail(e);
                }
                final String message = erreur;
                final JSONObject resultat = trouve;
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        majDispo = resultat;
                        montrerMaj();
                        if (message != null && afficherErreur)
                            new AlertDialog.Builder(Principale.this).setTitle(T.t("Mises à jour")).setMessage(message)
                                    .setPositiveButton("OK", null).show();
                    }
                });
            }
        }).start();
    }

    private void installerMaj() {
        if (Build.VERSION.SDK_INT >= 26 && !getPackageManager().canRequestPackageInstalls()) {
            new AlertDialog.Builder(this).setTitle(T.t("Une permission à donner"))
                    .setMessage(T.t("Active « Autoriser depuis cette source » pour SyncMaison, puis reviens et touche ")
                            + T.t("« Installer » de nouveau."))
                    .setPositiveButton(T.t("Ouvrir les réglages"), new DialogInterface.OnClickListener() {
                        @Override
                        public void onClick(DialogInterface d, int i) {
                            startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                                    Uri.parse("package:" + getPackageName())));
                        }
                    }).setNegativeButton(T.t("Annuler"), null).show();
            return;
        }
        bMaj.setEnabled(false);
        tMaj.setText(T.t("Téléchargement…"));
        new Thread(new Runnable() {
            @Override
            public void run() {
                String erreur = null;
                try {
                    Api api = new Api(reglages.serveur(), reglages.jeton(), reglages.adresseLocale());
                    api.choisir();
                    java.io.File apk = new java.io.File(getCacheDir(), "maj.apk");
                    api.telechargerApk(apk);
                    android.content.pm.PackageInstaller pi = getPackageManager().getPackageInstaller();
                    android.content.pm.PackageInstaller.SessionParams params =
                            new android.content.pm.PackageInstaller.SessionParams(
                                    android.content.pm.PackageInstaller.SessionParams.MODE_FULL_INSTALL);
                    int id = pi.createSession(params);
                    android.content.pm.PackageInstaller.Session session = pi.openSession(id);
                    java.io.OutputStream out = session.openWrite("SyncMaison.apk", 0, apk.length());
                    java.io.InputStream in = new java.io.FileInputStream(apk);
                    byte[] tampon = new byte[256 * 1024];
                    int n;
                    while ((n = in.read(tampon)) > 0) out.write(tampon, 0, n);
                    in.close();
                    session.fsync(out);
                    out.close();
                    Intent retour = new Intent(Principale.this, Principale.class).setAction(ACTION_MAJ);
                    int drapeaux = android.app.PendingIntent.FLAG_UPDATE_CURRENT
                            | (Build.VERSION.SDK_INT >= 31 ? android.app.PendingIntent.FLAG_MUTABLE : 0);
                    android.app.PendingIntent pi2 = android.app.PendingIntent.getActivity(Principale.this, 7, retour, drapeaux);
                    session.commit(pi2.getIntentSender());
                    session.close();
                    apk.delete();
                } catch (Exception e) {
                    erreur = detail(e);
                }
                final String message = erreur;
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        if (message != null) {
                            montrerMaj();
                            new AlertDialog.Builder(Principale.this).setTitle(T.t("Mise à jour impossible"))
                                    .setMessage(message).setPositiveButton("OK", null).show();
                        } else {
                            tMaj.setText(T.t("Confirme l'installation…"));
                        }
                    }
                });
            }
        }).start();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        if (Intent.ACTION_VIEW.equals(intent.getAction())) {
            lireLien(intent);
            if (!reglages.relie()) construire();
            return;
        }
        if (!ACTION_MAJ.equals(intent.getAction())) return;
        int statut = intent.getIntExtra(android.content.pm.PackageInstaller.EXTRA_STATUS, -999);
        if (statut == android.content.pm.PackageInstaller.STATUS_PENDING_USER_ACTION) {
            Intent confirmer = intent.getParcelableExtra(Intent.EXTRA_INTENT);
            if (confirmer != null) startActivity(confirmer);  // fenêtre « Mettre à jour cette app ? » d'Android
        } else if (statut != android.content.pm.PackageInstaller.STATUS_SUCCESS) {
            montrerMaj();
            String m = intent.getStringExtra(android.content.pm.PackageInstaller.EXTRA_STATUS_MESSAGE);
            new AlertDialog.Builder(this).setTitle(T.t("Mise à jour annulée"))
                    .setMessage(m != null ? m : T.t("L'installation n'a pas été faite.")).setPositiveButton("OK", null).show();
        }
    }

    CompoundButton.OnCheckedChangeListener basculer(final String cle) {
        return new CompoundButton.OnCheckedChangeListener() {
            @Override
            public void onCheckedChanged(CompoundButton b, boolean actif) {
                reglages.p.edit().putBoolean(cle, actif).apply();
                if (cle.equals("wifi_seulement")) Moteur.planifier(Principale.this);
                if (cle.startsWith("sync_")) majEtat();
            }
        };
    }

    void lancerSynchro() {
        maintenant();
    }

    private void demanderAcces() {
        if (Moteur.accesFichiers(this)) return;
        if (Build.VERSION.SDK_INT >= 30) {
            Intent i = new Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                    Uri.parse("package:" + getPackageName()));
            try {
                startActivity(i);
            } catch (Exception e) {
                startActivity(new Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION));
            }
        } else {
            requestPermissions(new String[]{Manifest.permission.READ_EXTERNAL_STORAGE,
                    Manifest.permission.WRITE_EXTERNAL_STORAGE}, 1);
        }
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] permissions, int[] resultats) {
        construire();
        if (code == 7 && permisDav()) {
            android.accounts.Account a = io.github.syncmaison.android.dav.Compte.compte(this);
            if (a != null) io.github.syncmaison.android.dav.Compte.synchroniser(a);
        }
        if (Moteur.accesFichiers(this)) maintenant();
    }

    private void maintenant() {
        if (Moteur.enCours()) return;
        new Thread(new Runnable() {
            @Override
            public void run() {
                Moteur.lancer(getApplicationContext());
            }
        }, "syncmaison").start();
    }

    private void majEtat() {
        if (!reglages.relie()) return;
        majBtWifi();
        SharedPreferences s = Moteur.statut(this);
        if (tEtat != null) majBandeau(s);
        if (boiteJournal != null) majJournal(s);
    }

    private void majBandeau(SharedPreferences s) {
        String etat = s.getString("etat", "");
        String connexion = s.getString("connexion", "");
        String route = "maison".equals(connexion) ? T.t("à la maison")
                : "distance".equals(connexion) ? T.t("à distance (DuckDNS)") : T.t("connecté");
        long derniere = s.getLong("derniere", 0);
        String heure = derniere > 0 ? new SimpleDateFormat("HH:mm", Locale.ROOT).format(new Date(derniere)) : "";
        if (Moteur.enCours() || "synchronisation".equals(etat)) {
            tEtat.setText(T.t("Synchronisation en cours…"));
            tEtatDetail.setText(connexion.isEmpty() ? T.t("Recherche du serveur") : route);
        } else if ("a_jour".equals(etat)) {
            tEtat.setText(T.t("Tout est à jour"));
            tEtatDetail.setText(T.t("Dernière synchro à ") + heure + " · " + route);
        } else if ("hors_ligne".equals(etat)) {
            tEtat.setText(T.t("Hors ligne"));
            tEtatDetail.setText(T.t("Tes fichiers seront envoyés dès le retour de la connexion.\n")
                    + s.getString("erreur", ""));
        } else if ("permission".equals(etat)) {
            tEtat.setText(T.t("Permission nécessaire"));
            tEtatDetail.setText(T.t("Autorise l'accès aux fichiers ci-dessous."));
        } else if ("en_pause".equals(etat)) {
            tEtat.setText(T.t("En pause"));
            tEtatDetail.setText(T.t("La synchro reprendra toute seule bientôt."));
        } else {
            tEtat.setText(T.t("Prêt"));
            tEtatDetail.setText(T.t("Première synchro bientôt"));
        }
        boolean vert = "a_jour".equals(etat) || Moteur.enCours() || "synchronisation".equals(etat);
        boolean orange = "hors_ligne".equals(etat) || "permission".equals(etat);
        if (fondEtat != null) fondEtat.setColor(vert ? 0xFF1A7F44 : orange ? 0xFFB45309 : 0xFF1D5BC7);
        if ("a_jour".equals(etat)) tEtat.setText("✓ " + T.t("Tout est à jour"));
        bMaintenant.setEnabled(!Moteur.enCours());
        bMaintenant.setAlpha(Moteur.enCours() ? 0.5f : 1f);
    }

    private void majJournal(SharedPreferences s) {
        boiteJournal.removeAllViews();
        JSONArray j;
        try {
            j = new JSONArray(s.getString("journal", "[]"));
        } catch (Exception e) {
            j = new JSONArray();
        }
        if (j.length() == 0) {
            TextView t = texte(T.t("Rien pour l'instant"), 14, cDiscret, false);
            t.setPadding(0, dp(8), 0, dp(8));
            boiteJournal.addView(t);
        }
        for (int i = j.length() - 1; i >= Math.max(0, j.length() - 12); i--) {
            TextView t = texte(j.optString(i), 13, cTexte, false);
            t.setPadding(0, dp(4), 0, dp(4));
            boiteJournal.addView(t);
        }
    }
}
