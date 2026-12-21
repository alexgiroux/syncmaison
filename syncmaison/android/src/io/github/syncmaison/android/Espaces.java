package io.github.syncmaison.android;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.ProgressDialog;
import android.content.ClipData;
import android.content.ClipDescription;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.DialogInterface;
import android.content.Intent;
import android.net.Uri;
import android.os.Environment;
import android.os.PersistableBundle;
import android.provider.DocumentsContract;
import android.text.InputType;
import android.view.View;
import android.widget.Button;
import android.widget.CompoundButton;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.text.DateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.Iterator;
import java.util.List;
import java.util.Map;

/**
 * Cartes « Dossiers partagés », « Coffres chiffrés », « Fichiers à la demande » et « Liens de partage »
 * de l'écran principal (app 1.20).
 */
class Espaces {
    static final int CHOISIR_LIEN = 21, CHOISIR_EDITION = 22, CHOISIR_LIBERER = 23;

    private final Principale a;
    private final Reglages r;

    Espaces(Principale a) {
        this.a = a;
        this.r = a.reglages;
    }

    // -- petits outils ----------------------------------------------------------------
    interface Travail {
        Object faire() throws Exception;

        void fini(Object resultat);
    }

    /** Travail réseau en arrière-plan, avec une petite fenêtre d'attente et l'erreur affichée. */
    private void tache(String attente, final Travail t) {
        final ProgressDialog d = attente == null ? null : ProgressDialog.show(a, null, attente, true);
        new Thread(new Runnable() {
            @Override
            public void run() {
                Object res = null;
                String err = null;
                try {
                    res = t.faire();
                } catch (Api.ErreurServeur e) {
                    err = e.code == 404 ? T.t("Le serveur du Pi doit d'abord passer à la version 1.18.") : e.getMessage();
                } catch (Exception e) {
                    err = e.getMessage() == null ? e.toString() : e.getMessage();
                }
                final Object resultat = res;
                final String erreur = err;
                a.runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        if (d != null) d.dismiss();
                        if (a.isFinishing()) return;
                        if (erreur != null) message(T.t("Erreur"), erreur);
                        else t.fini(resultat);
                    }
                });
            }
        }).start();
    }

    private void message(String titre, String texte) {
        new AlertDialog.Builder(a).setTitle(titre).setMessage(texte).setPositiveButton("OK", null).show();
    }

    private EditText saisie(LinearLayout l, String indice, boolean secret) {
        EditText e = new EditText(a);
        e.setHint(indice);
        e.setSingleLine(true);
        e.setInputType(secret ? InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD : InputType.TYPE_CLASS_TEXT);
        l.addView(e);
        return e;
    }

    private LinearLayout boite() {
        LinearLayout l = new LinearLayout(a);
        l.setOrientation(LinearLayout.VERTICAL);
        l.setPadding(a.dp(20), a.dp(8), a.dp(20), 0);
        return l;
    }

    /** Copie ; « sensible » : Android ne l'affiche pas dans l'aperçu du presse-papier. */
    private void copier(String texte, boolean sensible) {
        ClipData c = ClipData.newPlainText("SyncMaison", texte);
        if (sensible) {
            PersistableBundle b = new PersistableBundle();
            b.putBoolean(ClipDescription.EXTRA_IS_SENSITIVE, true);
            c.getDescription().setExtras(b);
        }
        ((ClipboardManager) a.getSystemService(Context.CLIPBOARD_SERVICE)).setPrimaryClip(c);
    }

    /** Fichier ou dossier choisi dans le sélecteur d'Android -> chemin sur le téléphone (ou null). */
    static File chemin(Uri uri) {
        if (uri == null) return null;
        String id;
        try {
            id = DocumentsContract.isTreeUri(uri) && !DocumentsContract.isDocumentUri(null, uri)
                    ? DocumentsContract.getTreeDocumentId(uri) : DocumentsContract.getDocumentId(uri);
        } catch (Exception e) {
            return null;
        }
        if (id.startsWith("primary:")) return new File(Environment.getExternalStorageDirectory(), id.substring(8));
        if (id.startsWith("raw:")) return new File(id.substring(4));
        return null;
    }

    private Object[] trouver(File f) {
        Object[] t = f == null ? null : Moteur.trouver(r, f);
        if (t == null) message(T.t("Fichier non synchronisé"), T.t("Choisis un fichier dans un dossier synchronisé par SyncMaison (Documents, Images, Dossiers partagés, Coffres…), dans la mémoire du téléphone."));
        return t;
    }

    private void choisir(int code, boolean dossier) {
        Intent i = dossier ? new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE)
                : new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*");
        try {
            a.startActivityForResult(i, code);
        } catch (Exception e) {
            message(T.t("Erreur"), e.getMessage());
        }
    }

    boolean resultat(int code, int res, Intent donnees) {
        if (code != CHOISIR_LIEN && code != CHOISIR_EDITION && code != CHOISIR_LIBERER) return false;
        if (res != Activity.RESULT_OK || donnees == null) return true;
        Object[] t = trouver(chemin(donnees.getData()));
        if (t == null) return true;
        if (code == CHOISIR_LIEN) dialogueLien((Correspondance) t[0], (String) t[1]);
        else if (code == CHOISIR_EDITION) editer((Correspondance) t[0], (String) t[1]);
        else liberer((Correspondance) t[0], (String) t[1]);
        return true;
    }

    // -- construction des cartes -------------------------------------------------------
    void construire(LinearLayout p) {
        construireChiffrement(p);
        construirePartages(p);
        construireCoffres(p);
        construireDemande(p);
        construireLiens(p);
    }

    private void construirePartages(LinearLayout p) {
        LinearLayout c = a.carte(p, T.t("Dossiers partagés"));
        c.addView(a.texte(T.t("Créés sur le serveur (Console Pi) pour partager avec ta famille. Ils sont dans « Dossiers partagés » sur ce téléphone."),
                13, a.cDiscret, false));
        a.ligneInterrupteur(c, T.t("Synchroniser les dossiers partagés"), null, r.syncPartages(), a.basculer("sync_partages"));
        JSONArray ps = r.partages();
        for (int i = 0; i < ps.length(); i++) {
            JSONObject o = ps.optJSONObject(i);
            if (o == null) continue;
            JSONArray m = o.optJSONArray("membres");
            StringBuilder s = new StringBuilder();
            for (int j = 0; m != null && j < m.length(); j++) s.append(j > 0 ? ", " : "").append(m.optString(j));
            c.addView(a.texte("👪 " + o.optString("nom") + "\n" + T.t("Avec : ") + s, 14, a.cTexte, false));
        }
        if (ps.length() == 0) c.addView(a.texte(T.t("Aucun pour l'instant."), 14, a.cDiscret, false));
    }

    // -- coffres ----------------------------------------------------------------------
    // -- chiffrement complet (1.21) ------------------------------------------------------
    private void construireChiffrement(LinearLayout p) {
        final LinearLayout c = a.carte(p, T.t("Chiffrement complet"));
        c.addView(a.texte(T.t("Tes fichiers sont chiffrés sur tes appareils avant d'être envoyés. Le serveur et le disque de stockage ne voient que du charabia. Seuls tes appareils approuvés peuvent les lire."),
                13, a.cDiscret, false));
        final LinearLayout liste = new LinearLayout(a);
        liste.setOrientation(LinearLayout.VERTICAL);
        c.addView(liste);
        majChiffrement(liste);
    }

    private void majChiffrement(final LinearLayout liste) {
        liste.removeAllViews();
        liste.addView(a.texte(T.t("Lecture…"), 13, a.cDiscret, false));
        new Thread(new Runnable() {
            @Override
            public void run() {
                final Object[] res = new Object[3];
                try {
                    Api api = Moteur.api(a);
                    Chiffrement.preparer(a, r, api);
                    res[1] = Chiffrement.cle(a) != null ? Profil.demandes(api, Chiffrement.nom(a, r, api)) : null;
                } catch (Exception e) {
                    res[2] = e.getMessage();
                }
                a.runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        @SuppressWarnings("unchecked")
                        List<Profil.Demande> d = (List<Profil.Demande>) res[1];
                        afficherChiffrement(liste, d, (String) res[2]);
                    }
                });
            }
        }).start();
    }

    private void afficherChiffrement(final LinearLayout liste, List<Profil.Demande> demandes, String erreur) {
        liste.removeAllViews();
        android.content.SharedPreferences s = Chiffrement.etat(a);
        if (erreur != null) liste.addView(a.texte(T.t("Pi injoignable : ") + erreur, 13, a.cDiscret, false));
        if (s.getBoolean("ancien", false)) {
            liste.addView(a.texte(T.t("Le serveur doit être mis à jour (version 1.19 ou plus)"), 14, a.cTexte, false));
            return;
        }
        boolean actif = s.getBoolean("actif", false), aCle = Chiffrement.cle(a) != null;
        if (!actif) {
            Button b = a.bouton(T.t("Activer…"), true);
            a.ligneBoutonsDessous(liste, "🔓 " + T.t("Désactivé"), T.t("Tes fichiers sont envoyés tels quels au serveur."), b);
            b.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    activerChiffrement(liste);
                }
            });
        } else if (!aCle) {
            Button b = a.bouton(T.t("Clé de secours…"), false);
            boolean refuse = s.getBoolean("refuse", false);
            a.ligneBoutonsDessous(liste, refuse ? "⛔ " + T.t("Accès refusé à ce téléphone") : "⏳ " + T.t("Ce téléphone attend d'être approuvé"),
                    refuse ? T.t("Un de tes appareils a refusé. Utilise ta clé de secours si c'était bien toi.")
                            : T.t("Sur un de tes appareils déjà approuvés, vérifie ce code : ") + s.getString("code", "…")
                            + T.t(". Tes dossiers sont en pause d'ici là."), b);
            b.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    dialogueSecoursProfil(liste);
                }
            });
        } else {
            Button eff = a.bouton(T.t("Effacer l'ancien…"), false), des = a.bouton(T.t("Désactiver…"), false);
            a.ligneBoutonsDessous(liste, "🔐 " + T.t("Activé"), T.t("Ce téléphone a la clé. Les photos sont triées ici avant l'envoi."), eff, des);
            eff.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    effacerAncien(liste);
                }
            });
            des.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    desactiverChiffrement(liste);
                }
            });
            Button ns = a.bouton(T.t("Nouvelle clé de secours…"), false);
            a.ligneBoutonsDessous(liste, T.t("Clé de secours"), T.t("Perdue ou jamais notée ? Crée-en une nouvelle."), ns);
            ns.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    nouvelleSecours();
                }
            });
        }
        if (demandes != null) for (final Profil.Demande d : demandes) {
            Button oui = a.bouton(T.t("Approuver"), true), non = a.bouton(T.t("Refuser"), false);
            a.ligneBoutonsDessous(liste, "« " + d.appareil + T.t(" » demande l'accès"),
                    T.t("Code : ") + d.code + T.t(". Approuve seulement si le même code est affiché sur cet appareil."), non, oui);
            oui.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    new AlertDialog.Builder(a).setTitle(T.t("Approuver « ") + d.appareil + " » ?")
                            .setMessage(T.t("Le code affiché sur cet appareil est-il bien ") + d.code + " ?")
                            .setNegativeButton(T.t("Non"), null)
                            .setPositiveButton(T.t("Oui, approuver"), new DialogInterface.OnClickListener() {
                                @Override
                                public void onClick(DialogInterface di, int i) {
                                    repondre(d, true, liste);
                                }
                            }).show();
                }
            });
            non.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    repondre(d, false, liste);
                }
            });
        }
    }

    private void repondre(final Profil.Demande d, final boolean accepter, final LinearLayout liste) {
        tache(null, new Travail() {
            @Override
            public Object faire() throws Exception {
                Profil.repondre(Moteur.api(a), Chiffrement.cle(a), d, accepter);
                return null;
            }

            @Override
            public void fini(Object o) {
                Toast.makeText(a, accepter ? T.t("Appareil approuvé") : T.t("Appareil refusé"), Toast.LENGTH_SHORT).show();
                majChiffrement(liste);
            }
        });
    }

    private static String rapport(Map<String, int[]> r) {
        StringBuilder s = new StringBuilder();
        for (Map.Entry<String, int[]> e : r.entrySet()) {
            s.append(e.getKey()).append(" : ").append(e.getValue()[0]).append(' ').append(T.t("copié(s)"));
            if (e.getValue()[1] > 0) s.append(", ").append(e.getValue()[1]).append(' ').append(T.t("à reprendre"));
            s.append('\n');
        }
        return s.toString();
    }

    /** Dossiers du serveur synchronisés par ce téléphone (pour la recopie). */
    private List<String> dossiersReguliers() {
        List<String> l = new ArrayList<>();
        for (Correspondance c : r.correspondances())
            if (Chiffrement.regulier(c) && !l.contains(c.dossier)) l.add(c.dossier);
        return l;
    }

    /** Recopie dossier par dossier ; un dossier en erreur est compté « à reprendre », les autres continuent. */
    private Map<String, int[]> migrerTout(Api api, byte[] k, boolean versChiffre) throws Exception {
        Map<String, int[]> r2 = new java.util.LinkedHashMap<>();
        for (String d : dossiersReguliers()) {
            int[] r = null;
            for (int essai = 0; essai < 3 && r == null; essai++) {
                try {
                    r = Profil.migrer(api, k, d, versChiffre, new File(a.getCacheDir(), "coffres"));
                } catch (java.io.IOException e) {
                    Moteur.journal(a, T.t("Chiffrement : ") + d + " : " + e.getMessage());
                    Thread.sleep(2000);
                }
            }
            r2.put(d, r != null ? r : new int[]{0, 1});
        }
        return r2;
    }

    private void nouvelleSecours() {
        new AlertDialog.Builder(a).setTitle(T.t("Nouvelle clé de secours ?"))
                .setMessage(T.t("L'ancienne clé de secours ne marchera plus. Tu devras noter la nouvelle sur papier."))
                .setNegativeButton(T.t("Annuler"), null)
                .setPositiveButton(T.t("Créer"), new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface di, int i) {
                        tache(T.t("Création…"), new Travail() {
                            @Override
                            public Object faire() throws Exception {
                                Api api = Moteur.api(a);
                                return Profil.nouvelleSecours(api, Chiffrement.trousseau(a),
                                        api.moi(15000).optString("utilisateur"));
                            }

                            @Override
                            public void fini(Object o) {
                                montrerCleProfil(Profil.afficherSecours((String) o), T.t("L'ancienne clé de secours ne marche plus."));
                            }
                        });
                    }
                }).show();
    }

    private void activerChiffrement(final LinearLayout liste) {
        new AlertDialog.Builder(a).setTitle(T.t("Chiffrer tous tes fichiers ?"))
                .setMessage(T.t("Tes fichiers sur le serveur sont recopiés chiffrés (ça peut être long, reste sur le Wi-Fi). Les copies non chiffrées restent jusqu'à ce que tu choisisses « Effacer l'ancien ». Tu recevras une clé de secours de 64 lettres et chiffres à noter sur papier.\n\nÀ savoir : l'édition dans le navigateur et l'app iPhone ne pourront plus ouvrir ces fichiers. Le tri des photos se fera sur le téléphone."))
                .setNegativeButton(T.t("Annuler"), null)
                .setPositiveButton(T.t("Activer"), new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface di, int i) {
                        tache(T.t("Chiffrement en cours… garde l'app ouverte"), new Travail() {
                            @Override
                            public Object faire() throws Exception {
                                Api api = Moteur.api(a);
                                Profil.Trousseau t = Chiffrement.trousseau(a);
                                // La clé de secours est créée d'abord : elle est montrée même si la suite échoue.
                                String secours = Profil.preparerCle(api, t, api.moi(15000).optString("utilisateur"));
                                Map<String, int[]> rap = new java.util.LinkedHashMap<>();
                                String probleme = null;
                                try {
                                    api.reglerChiffrement(true);
                                    Chiffrement.etat(a).edit().putBoolean("actif", true).apply();
                                    rap = migrerTout(api, t.lire(Profil.NOM_CLE), true);
                                } catch (Exception e) {
                                    if (secours == null) throw e;
                                    probleme = e.getMessage();
                                }
                                return new Object[]{secours, rap, probleme};
                            }

                            @Override
                            @SuppressWarnings("unchecked")
                            public void fini(Object o) {
                                Object[] r2 = (Object[]) o;
                                String rap = rapport((Map<String, int[]>) r2[1])
                                        + (r2[2] != null ? T.t("Erreur : ") + r2[2] : "");
                                if (r2[0] != null) montrerCleProfil(Profil.afficherSecours((String) r2[0]), rap);
                                else message(T.t("Chiffrement activé"), rap);
                                majChiffrement(liste);
                            }
                        });
                    }
                }).show();
    }

    private void montrerCleProfil(final String cle, String rap) {
        LinearLayout l = boite();
        l.addView(a.texte(T.t("Si tous tes appareils sont perdus, c'est le SEUL moyen de relire tes fichiers. Écris-la sur papier et range-la en lieu sûr. Elle ne sera plus jamais affichée."),
                14, a.cTexte, false));
        TextView code = a.texte(cle, 17, a.cAccent, true);
        code.setTypeface(android.graphics.Typeface.MONOSPACE, android.graphics.Typeface.BOLD);
        code.setTextIsSelectable(true);
        code.setPadding(0, a.dp(12), 0, a.dp(4));
        l.addView(code);
        l.addView(a.texte(rap, 12, a.cDiscret, false));
        new AlertDialog.Builder(a).setTitle(T.t("Note ta clé de secours")).setView(l).setCancelable(false)
                .setNeutralButton(T.t("Copier"), new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface di, int i) {
                        copier(cle, true);
                        Toast.makeText(a, T.t("Copié"), Toast.LENGTH_SHORT).show();
                    }
                })
                .setPositiveButton(T.t("Je l'ai noté"), null).show();
    }

    private void desactiverChiffrement(final LinearLayout liste) {
        new AlertDialog.Builder(a).setTitle(T.t("Désactiver le chiffrement ?"))
                .setMessage(T.t("Tes fichiers sont recopiés non chiffrés sur le serveur. Ta clé reste sur tes appareils (pour réactiver plus tard)."))
                .setNegativeButton(T.t("Annuler"), null)
                .setPositiveButton(T.t("Désactiver"), new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface di, int i) {
                        tache(T.t("Recopie en cours… garde l'app ouverte"), new Travail() {
                            @Override
                            public Object faire() throws Exception {
                                Api api = Moteur.api(a);
                                api.reglerChiffrement(false);
                                Chiffrement.etat(a).edit().putBoolean("actif", false).apply();
                                return migrerTout(api, Chiffrement.cle(a), false);
                            }

                            @Override
                            @SuppressWarnings("unchecked")
                            public void fini(Object o) {
                                message(T.t("Chiffrement désactivé"), rapport((Map<String, int[]>) o));
                                majChiffrement(liste);
                            }
                        });
                    }
                }).show();
    }

    private void effacerAncien(final LinearLayout liste) {
        new AlertDialog.Builder(a).setTitle(T.t("Effacer les copies de l'ancien mode ?"))
                .setMessage(T.t("Vérifie d'abord que tes fichiers s'ouvrent bien sur tes appareils. Les copies non chiffrées (fichiers, anciennes versions, fichiers supprimés) seront effacées du serveur pour de bon. Rien n'est effacé si un seul fichier n'a pas encore sa copie chiffrée."))
                .setNegativeButton(T.t("Annuler"), null)
                .setPositiveButton(T.t("Effacer"), new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface di, int i) {
                        tache(T.t("Vérification puis effacement…"), new Travail() {
                            @Override
                            public Object faire() throws Exception {
                                Api api = Moteur.api(a);
                                boolean actif = api.chiffrement().optBoolean("actif");
                                Map<String, int[]> m = migrerTout(api, Chiffrement.cle(a), actif);
                                for (Map.Entry<String, int[]> e : m.entrySet())
                                    if (e.getValue()[1] > 0)
                                        throw new Exception(e.getKey() + " : " + e.getValue()[1]
                                                + T.t(" fichier(s) pas encore recopiés. Rien n'a été effacé."));
                                StringBuilder sb = new StringBuilder();
                                for (String d : m.keySet())
                                    sb.append(d).append(" : ").append(api.purger(d)).append(' ').append(T.t("fichier(s) effacés")).append('\n');
                                return sb.toString();
                            }

                            @Override
                            public void fini(Object o) {
                                message(T.t("Effacement"), (String) o);
                            }
                        });
                    }
                }).show();
    }

    private void dialogueSecoursProfil(final LinearLayout liste) {
        LinearLayout l = boite();
        l.addView(a.texte(T.t("Entre ta clé de secours (les tirets et espaces ne comptent pas)."), 13, a.cDiscret, false));
        final EditText champ = saisie(l, T.t("Clé de secours"), true);
        new AlertDialog.Builder(a).setTitle(T.t("Clé de secours")).setView(l)
                .setNegativeButton(T.t("Annuler"), null)
                .setPositiveButton(T.t("Valider"), new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface di, int i) {
                        final String texte = champ.getText().toString();
                        tache(T.t("Vérification…"), new Travail() {
                            @Override
                            public Object faire() throws Exception {
                                Api api = Moteur.api(a);
                                Profil.ouvrirAvecSecours(api, Chiffrement.trousseau(a), texte,
                                        api.moi(15000).optString("utilisateur"));
                                Chiffrement.etat(a).edit().remove("refuse").remove("code").apply();
                                return null;
                            }

                            @Override
                            public void fini(Object o) {
                                Toast.makeText(a, T.t("Clé retrouvée : ce téléphone peut lire tes fichiers"), Toast.LENGTH_LONG).show();
                                majChiffrement(liste);
                                a.lancerSynchro();
                            }
                        });
                    }
                }).show();
    }

    private void construireCoffres(LinearLayout p) {
        final LinearLayout c = a.carte(p, T.t("Coffres chiffrés"));
        c.addView(a.texte(T.t("Chiffrés sur tes appareils avant l'envoi : ni le serveur ni le NAS ne peuvent lire les noms ou le contenu. Sans la phrase NI le code de secours, personne ne peut les ouvrir."),
                13, a.cDiscret, false));
        final LinearLayout liste = new LinearLayout(a);
        liste.setOrientation(LinearLayout.VERTICAL);
        c.addView(liste);
        Button creer = a.bouton(T.t("Créer un coffre…"), false);
        c.addView(creer);
        creer.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                dialogueCreer();
            }
        });
        majCoffres(liste);
    }

    private void majCoffres(final LinearLayout liste) {
        liste.removeAllViews();
        final TextView attente = a.texte(T.t("Lecture des coffres…"), 13, a.cDiscret, false);
        liste.addView(attente);
        new Thread(new Runnable() {
            @Override
            public void run() {
                Map<String, Api.Objet> objets = null;
                try {
                    objets = Moteur.api(a).objets("coffres");
                } catch (Exception e) {
                    // hors ligne : on montre seulement ceux ouverts ici
                }
                final Map<String, Api.Objet> o = objets;
                a.runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        afficherCoffres(liste, o);
                    }
                });
            }
        }).start();
    }

    private void afficherCoffres(final LinearLayout liste, final Map<String, Api.Objet> objets) {
        liste.removeAllViews();
        JSONObject ici = r.coffres();
        List<String> ids = new ArrayList<>();
        Iterator<String> it = ici.keys();
        while (it.hasNext()) ids.add(it.next());
        if (objets != null) for (String id : objets.keySet()) if (!ids.contains(id)) ids.add(id);
        for (final String id : ids) {
            final JSONObject o = ici.optJSONObject(id);
            Button b = a.bouton(o != null ? T.t("Verrouiller") : T.t("Ouvrir…"), o == null);
            String titre = o != null ? "🔓 " + o.optString("nom") : "🔒 " + T.t("Coffre verrouillé ici");
            String detail = o != null ? "Coffres/" + Reglages.nomSur(o.optString("nom")) : id;
            a.ligneBoutons(liste, titre, detail, b);
            b.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    if (o != null) verrouiller(id, o.optString("nom"), liste);
                    else if (objets != null && objets.containsKey(id))
                        dialogueOuvrir(id, new String(objets.get(id).contenu, java.nio.charset.StandardCharsets.UTF_8), liste);
                }
            });
        }
        if (ids.isEmpty()) liste.addView(a.texte(T.t("Aucun coffre pour l'instant."), 14, a.cDiscret, false));
        else if (objets == null) liste.addView(a.texte(T.t("Pi injoignable : seuls les coffres ouverts ici sont montrés."), 13, a.cDiscret, false));
    }

    private void garderCoffre(String id, String nom, byte[] k) throws Exception {
        JSONObject cs = r.coffres();
        cs.put(id, new JSONObject().put("nom", nom).put("cle", CleLocale.garder(k, id)));
        r.p.edit().putString("coffres", cs.toString()).commit();
        File dossier = new File(Reglages.dossierCoffres(), Reglages.nomSur(nom));
        if (!dossier.exists()) dossier.mkdirs();
    }

    private void dialogueCreer() {
        LinearLayout l = boite();
        l.addView(a.texte(T.t("Choisis une phrase longue que tu n'utilises nulle part ailleurs (10 caractères ou plus)."),
                13, a.cDiscret, false));
        final EditText nom = saisie(l, T.t("Nom du coffre (ex. Papiers importants)"), false);
        final EditText phrase = saisie(l, T.t("Phrase du coffre"), true);
        final EditText encore = saisie(l, T.t("Encore une fois"), true);
        new AlertDialog.Builder(a).setTitle(T.t("Nouveau coffre chiffré")).setView(l)
                .setNegativeButton(T.t("Annuler"), null)
                .setPositiveButton(T.t("Créer"), new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface di, int i) {
                        final String n = nom.getText().toString().trim(), ph = phrase.getText().toString();
                        if (n.isEmpty()) {
                            message(T.t("Coffre non créé"), T.t("Donne un nom au coffre."));
                        } else if (!ph.equals(encore.getText().toString())) {
                            message(T.t("Coffre non créé"), T.t("Les deux phrases sont différentes."));
                        } else {
                            tache(T.t("Création du coffre…"), new Travail() {
                                @Override
                                public Object faire() throws Exception {
                                    String[] c = Coffre.creer(n, ph);
                                    Moteur.api(a).ecrireObjet("coffres", c[0], 0, Coffre.utf8(c[1]));
                                    garderCoffre(c[0], n, Coffre.deb64(c[2]));
                                    return c[3];
                                }

                                @Override
                                public void fini(Object secours) {
                                    montrerSecours((String) secours);
                                }
                            });
                        }
                    }
                }).show();
    }

    private void montrerSecours(final String secours) {
        LinearLayout l = boite();
        l.addView(a.texte(T.t("Si tu oublies la phrase, ce code est le SEUL moyen d'ouvrir le coffre. Écris-le sur papier et range-le en lieu sûr. Il ne sera plus affiché."),
                14, a.cTexte, false));
        TextView code = a.texte(secours, 18, a.cAccent, true);
        code.setTextIsSelectable(true);
        code.setPadding(0, a.dp(12), 0, a.dp(4));
        l.addView(code);
        new AlertDialog.Builder(a).setTitle(T.t("Note ton code de secours")).setView(l).setCancelable(false)
                .setNeutralButton(T.t("Copier"), new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface di, int i) {
                        copier(secours, true);
                        Toast.makeText(a, T.t("Copié"), Toast.LENGTH_SHORT).show();
                        a.recreate();
                    }
                })
                .setPositiveButton(T.t("Je l'ai noté"), new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface di, int i) {
                        a.recreate();
                    }
                }).show();
    }

    private void dialogueOuvrir(final String id, final String objet, final LinearLayout liste) {
        LinearLayout l = boite();
        l.addView(a.texte(T.t("Entre la phrase du coffre, ou ton code de secours."), 13, a.cDiscret, false));
        final EditText phrase = saisie(l, T.t("Phrase ou code de secours (XXXX-XXXX-…)"), true);
        new AlertDialog.Builder(a).setTitle(T.t("Ouvrir le coffre sur ce téléphone")).setView(l)
                .setNegativeButton(T.t("Annuler"), null)
                .setPositiveButton(T.t("Ouvrir"), new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface di, int i) {
                        final String s = phrase.getText().toString();
                        tache(T.t("Ouverture du coffre…"), new Travail() {
                            @Override
                            public Object faire() throws Exception {
                                byte[] k;
                                try {
                                    k = Coffre.ouvrir(id, objet, s, null);
                                } catch (Coffre.Erreur e) {
                                    k = Coffre.ouvrir(id, objet, null, s);  // peut-être le code de secours
                                }
                                String nom = Coffre.nom(id, objet, k);
                                garderCoffre(id, nom, k);
                                return nom;
                            }

                            @Override
                            public void fini(Object nom) {
                                Toast.makeText(a, T.t("Coffre ouvert : ") + nom, Toast.LENGTH_LONG).show();
                                majCoffres(liste);
                                a.lancerSynchro();
                            }
                        });
                    }
                }).show();
    }

    private void verrouiller(final String id, String nom, final LinearLayout liste) {
        new AlertDialog.Builder(a).setTitle(T.t("Verrouiller « ") + nom + " » ?")
                .setMessage(T.t("La clé est oubliée sur ce téléphone et la synchro de ce coffre s'arrête. Les fichiers déjà ici restent dans le dossier Coffres (supprime-les toi-même si tu veux). Pour le rouvrir : la phrase ou le code de secours."))
                .setNegativeButton(T.t("Annuler"), null)
                .setPositiveButton(T.t("Verrouiller"), new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface di, int i) {
                        JSONObject cs = r.coffres();
                        cs.remove(id);
                        r.p.edit().putString("coffres", cs.toString()).commit();
                        majCoffres(liste);
                    }
                }).show();
    }

    // -- fichiers à la demande -------------------------------------------------------------
    private void construireDemande(LinearLayout p) {
        LinearLayout c = a.carte(p, T.t("Fichiers à la demande"));
        c.addView(a.texte(T.t("Les nouveaux fichiers de ces dossiers restent sur le serveur : un petit fichier « .enligne » les remplace. Touche-le dans Mes fichiers (Ouvrir avec SyncMaison) ou utilise « Fichiers en ligne » ci-dessous."),
                13, a.cDiscret, false));
        for (String[] d : Reglages.DOSSIERS) {
            if (r.actif(d[0])) a.ligneInterrupteur(c, d[1], null, r.aLaDemande(d[0]), a.basculer("demande_" + d[0]));
        }
        JSONArray ps = r.partages();
        for (int i = 0; r.syncPartages() && i < ps.length(); i++) {
            JSONObject o = ps.optJSONObject(i);
            if (o != null) a.ligneInterrupteur(c, "👪 " + o.optString("nom"), null, r.aLaDemande(o.optString("id")),
                    a.basculer("demande_" + o.optString("id")));
        }
        Button enLigne = a.bouton(T.t("Fichiers en ligne…"), false);
        Button liberer = a.bouton(T.t("Libérer de l'espace…"), false);
        a.ligneBoutons(c, "", null, enLigne, liberer);
        enLigne.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                listeEnLigne();
            }
        });
        liberer.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                choisir(CHOISIR_LIBERER, true);
            }
        });
    }

    private static void chercherMarques(File d, List<File> sortie, int profondeur) {
        File[] l = d.listFiles();
        if (l == null || profondeur > 12) return;
        for (File f : l) {
            if (sortie.size() >= 500) return;
            if (f.isDirectory() && !f.getName().startsWith(".")) chercherMarques(f, sortie, profondeur + 1);
            else if (f.getName().endsWith(SyncDossier.EXT_EN_LIGNE)) sortie.add(f);
        }
    }

    private void listeEnLigne() {
        final List<File> marques = new ArrayList<>();
        for (Correspondance k : r.correspondances()) chercherMarques(k.racine, marques, 0);
        if (marques.isEmpty()) {
            message(T.t("Fichiers en ligne"), T.t("Aucun fichier à la demande sur ce téléphone."));
            return;
        }
        String[] noms = new String[marques.size()];
        String racine = Environment.getExternalStorageDirectory().getAbsolutePath() + "/";
        for (int i = 0; i < noms.length; i++) {
            String s = marques.get(i).getAbsolutePath();
            s = s.substring(0, s.length() - SyncDossier.EXT_EN_LIGNE.length());
            noms[i] = s.startsWith(racine) ? s.substring(racine.length()) : s;
        }
        new AlertDialog.Builder(a).setTitle(T.t("Toucher pour télécharger et ouvrir"))
                .setItems(noms, new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface di, int i) {
                        rapatrier(marques.get(i));
                    }
                }).setNegativeButton(T.t("Fermer"), null).show();
    }

    private void rapatrier(File marque) {
        final Object[] t = trouver(marque);
        if (t == null) return;
        tache(T.t("Téléchargement…"), new Travail() {
            @Override
            public Object faire() throws Exception {
                MemoireSqlite m = new MemoireSqlite(a);
                try {
                    return Moteur.pour(a, (Correspondance) t[0], Moteur.api(a), m).rapatrier((String) t[1]);
                } finally {
                    m.close();
                }
            }

            @Override
            public void fini(Object f) {
                Fournisseur.ouvrir(a, (File) f);
            }
        });
    }

    private void liberer(final Correspondance c, final String rel) {
        final File base = new File(c.racine, rel);
        tache(T.t("Libération de l'espace…"), new Travail() {
            @Override
            public Object faire() throws Exception {
                MemoireSqlite m = new MemoireSqlite(a);
                int n = 0;
                try {
                    SyncDossier sd = Moteur.pour(a, c, null, m);  // pas besoin du réseau pour libérer
                    String prefixe = rel.isEmpty() ? "" : rel + "/";
                    for (Map.Entry<String, Memoire.Connu> e : m.fichiers(c.id).entrySet()) {
                        String k = e.getKey();
                        if (e.getValue().enligne || !(k.equals(rel) || k.startsWith(prefixe) || rel.isEmpty())) continue;
                        if (sd.liberer(k)) n++;
                    }
                } finally {
                    m.close();
                }
                return n;
            }

            @Override
            public void fini(Object n) {
                message(T.t("Libérer de l'espace"), n + T.t(" fichier(s) libéré(s) : ils restent sur le serveur. ")
                        + T.t("Les fichiers changés ici et pas encore envoyés sont gardés.") + "\n\n" + base.getName());
            }
        });
    }

    // -- liens de partage et édition à plusieurs ---------------------------------------
    private void construireLiens(LinearLayout p) {
        LinearLayout c = a.carte(p, T.t("Liens de partage"));
        c.addView(a.texte(T.t("Pour envoyer un fichier à quelqu'un sans compte : un lien avec date d'expiration et mot de passe au choix. Un fichier de coffre reste chiffré : la clé est dans le lien seulement."),
                13, a.cDiscret, false));
        Button lien = a.bouton(T.t("Partager un fichier…"), true);
        Button mes = a.bouton(T.t("Mes liens"), false);
        a.ligneBoutons(c, "", null, lien, mes);
        lien.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                choisir(CHOISIR_LIEN, false);
            }
        });
        mes.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                mesLiens();
            }
        });
        LinearLayout e = a.carte(p, T.t("Modifier à plusieurs"));
        e.addView(a.texte(T.t("Ouvre un fichier texte ou une note dans le navigateur : les autres membres le modifient en même temps que toi."),
                13, a.cDiscret, false));
        Button ed = a.bouton(T.t("Choisir un fichier texte…"), false);
        a.ligneBoutons(e, "", null, ed);
        ed.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                choisir(CHOISIR_EDITION, false);
            }
        });
    }

    private void dialogueLien(final Correspondance c, final String rel) {
        LinearLayout l = boite();
        l.addView(a.texte(rel, 14, a.cTexte, true));
        l.addView(a.texte(T.t("Valable (jours)"), 13, a.cDiscret, false));
        final EditText jours = saisie(l, "7", false);
        jours.setInputType(InputType.TYPE_CLASS_NUMBER);
        jours.setText("7");
        final EditText mdp = saisie(l, T.t("Mot de passe (facultatif)"), true);
        l.addView(a.texte(T.t("Téléchargements permis (0 = sans limite)"), 13, a.cDiscret, false));
        final EditText max = saisie(l, "0", false);
        max.setInputType(InputType.TYPE_CLASS_NUMBER);
        max.setText("0");
        new AlertDialog.Builder(a).setTitle(T.t("Lien de partage")).setView(l)
                .setNegativeButton(T.t("Annuler"), null)
                .setPositiveButton(T.t("Créer le lien"), new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface di, int i) {
                        final int j = nombre(jours, 7), m = nombre(max, 0);
                        final String motDePasse = mdp.getText().toString();
                        tache(T.t("Création du lien…"), new Travail() {
                            @Override
                            public Object faire() throws Exception {
                                Api api = Moteur.api(a);
                                Distant d = Moteur.distant(a, r, api, c);
                                if (d == null) throw new Exception(T.t("Coffre verrouillé sur ce téléphone."));
                                if (d instanceof ApiCoffre)
                                    return ((ApiCoffre) d).creerLien(c.dossier, c.versServeur(rel), j, motDePasse, m);
                                return api.creerLien(c.dossier, c.versServeur(rel), false, j, motDePasse, m);
                            }

                            @Override
                            public void fini(Object o) {
                                String url = ((JSONObject) o).optString("url");
                                copier(url, url.contains("#k="));
                                Toast.makeText(a, T.t("Lien copié : colle-le dans un courriel ou un message"),
                                        Toast.LENGTH_LONG).show();
                                Intent s = new Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, url);
                                a.startActivity(Intent.createChooser(s, T.t("Lien de partage")));
                            }
                        });
                    }
                }).show();
    }

    private static int nombre(EditText e, int defaut) {
        try {
            return Math.max(0, Integer.parseInt(e.getText().toString().trim()));
        } catch (NumberFormatException x) {
            return defaut;
        }
    }

    private void mesLiens() {
        tache(T.t("Lecture des liens…"), new Travail() {
            @Override
            public Object faire() throws Exception {
                return Moteur.api(a).liens();
            }

            @Override
            public void fini(Object o) {
                final JSONArray l = (JSONArray) o;
                if (l.length() == 0) {
                    message(T.t("Mes liens"), T.t("Aucun lien actif."));
                    return;
                }
                String[] noms = new String[l.length()];
                DateFormat df = DateFormat.getDateInstance(DateFormat.MEDIUM);
                for (int i = 0; i < noms.length; i++) {
                    JSONObject x = l.optJSONObject(i);
                    String nom = x.optBoolean("chiffre") ? T.t("🔐 Fichier d'un coffre") : x.optString("chemin");
                    noms[i] = nom + "\n" + T.t("jusqu’au") + " " + df.format(new Date((long) (x.optDouble("expire") * 1000)))
                            + " · " + x.optInt("nb") + " " + T.t("téléchargement(s)") + (x.optBoolean("mot_de_passe") ? " · 🔑" : "");
                }
                new AlertDialog.Builder(a).setTitle(T.t("Toucher un lien pour le désactiver"))
                        .setItems(noms, new DialogInterface.OnClickListener() {
                            @Override
                            public void onClick(DialogInterface di, int i) {
                                final String id = l.optJSONObject(i).optString("id");
                                tache(null, new Travail() {
                                    @Override
                                    public Object faire() throws Exception {
                                        return Moteur.api(a).retirerLien(id);
                                    }

                                    @Override
                                    public void fini(Object ok) {
                                        Toast.makeText(a, T.t("Lien désactivé."), Toast.LENGTH_SHORT).show();
                                    }
                                });
                            }
                        }).setNegativeButton(T.t("Fermer"), null).show();
            }
        });
    }

    private void editer(final Correspondance c, final String rel) {
        if (c.id.startsWith("coffre-")) {
            message(T.t("Modifier à plusieurs"), T.t("Un fichier de coffre est chiffré : il s'ouvre seulement sur tes appareils."));
            return;
        }
        tache(T.t("Ouverture…"), new Travail() {
            @Override
            public Object faire() throws Exception {
                String url = Moteur.api(a).sessionWeb();
                int k = url.indexOf("#w=");
                String jeton = url.substring(k + 3);
                return url.substring(0, url.indexOf("/app")) + "/app/editeur.html#w=" + jeton + "&d="
                        + Api.encoder(c.dossier) + "&c=" + Api.encoder(c.versServeur(rel));
            }

            @Override
            public void fini(Object url) {
                a.startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse((String) url)));
            }
        });
    }
}
