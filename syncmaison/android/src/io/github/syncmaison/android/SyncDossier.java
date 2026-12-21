package io.github.syncmaison.android;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.security.MessageDigest;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.HashMap;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * Synchronise un dossier avec le serveur (même logique que le client Ubuntu).
 * Si un fichier a changé des deux côtés, on garde les deux :
 * « nom (conflit APPAREIL date).ext ». Le NAS garde aussi les anciennes versions.
 */
public class SyncDossier {

    /** Ce qui se passe, pour le journal et la galerie. */
    public interface Rappels {
        void journal(String message);

        void fichierChange(File f);
    }

    static final long DELAI_STABLE = 5000;
    static final long MARGE_ESPACE = 500L * 1024 * 1024;  // on garde toujours 500 Mo libres
    static volatile boolean arreter = false;
    /** Fichier « à la demande » : seulement sur le serveur ; cette petite marque le remplace ici. */
    public static final String EXT_EN_LIGNE = ".enligne";

    private static final String[] IGNORES = {
            ".syncmaison-*", "*.part", "*.crdownload", "*.partial", "*.tmp", "*.swp", "*~",
            ".~lock.*#", "~$*", ".goutputstream-*", ".Trash-*", ".DS_Store", "Thumbs.db",
            "desktop.ini", "*.!qB", "*.opdownload", "*.enligne",
            // propres à Android
            ".trashed-*", ".pending-*", ".thumbnails", ".nomedia", ".estrongs", ".face",
    };
    private static final Pattern[] MOTIFS = new Pattern[IGNORES.length];

    static {
        for (int i = 0; i < IGNORES.length; i++) {
            StringBuilder r = new StringBuilder();
            for (char ch : IGNORES[i].toCharArray()) {
                if (ch == '*') r.append(".*");
                else if (ch == '?') r.append('.');
                else r.append(Pattern.quote(String.valueOf(ch)));
            }
            MOTIFS[i] = Pattern.compile(r.toString(), Pattern.DOTALL);
        }
    }

    static boolean ignore(String nom) {
        for (Pattern p : MOTIFS) if (p.matcher(nom).matches()) return true;
        return false;
    }

    static String empreinte(File f) throws IOException {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            InputStream in = new FileInputStream(f);
            try {
                byte[] tampon = new byte[1024 * 1024];
                int n;
                while ((n = in.read(tampon)) > 0) md.update(tampon, 0, n);
            } finally {
                in.close();
            }
            StringBuilder s = new StringBuilder();
            for (byte b : md.digest()) s.append(String.format("%02x", b & 0xff));
            return s.toString();
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IOException(e);
        }
    }

    static final class Local {
        final String hash;
        final long taille;
        final long mtime;

        Local(String hash, long taille, long mtime) {
            this.hash = hash;
            this.taille = taille;
            this.mtime = mtime;
        }
    }

    private final Distant api;
    private boolean aLaDemande = false;
    private final Memoire memoire;
    private final Correspondance c;
    private final String appareil;
    private final Rappels rappels;
    private List<Correspondance> toutes = new ArrayList<>();

    /** Tous les dossiers synchronisés (pour suivre les fichiers rangés par le tri du Pi). */
    public SyncDossier avec(List<Correspondance> toutes) {
        this.toutes = toutes;
        return this;
    }

    /** Dossier local et chemin relatif pour un fichier du serveur, ou null. */
    private Object[] trouver(String dossier, String cheminServeur) {
        for (Correspondance k : toutes) {
            if (!k.dossier.equals(dossier)) continue;
            String rel = k.versLocal(cheminServeur);
            if (rel != null && !rel.isEmpty()) return new Object[]{k, rel};
        }
        return null;
    }

    /** Déplace ici un fichier rangé par le tri, sans le retélécharger. */
    private boolean deplacerLocal(Correspondance cs, String relS, Correspondance cd, String relD, String hash,
                                  long version) {
        Memoire.Connu k = memoire.un(cs.id, relS);
        File src = new File(cs.racine, relS);
        if (k == null || hash == null || !k.hash.equals(hash) || !src.isFile()) return false;
        if (src.length() != k.taille || src.lastModified() != k.mtime) return false;  // modifié ici
        File dest = new File(cd.racine, relD);
        if (dest.exists()) {
            Memoire.Connu kd = memoire.un(cd.id, relD);
            if (kd == null || !kd.hash.equals(hash) || !src.delete()) return false;
        } else {
            File parent = dest.getParentFile();
            if (!parent.isDirectory() && !parent.mkdirs()) return false;
            if (!src.renameTo(dest)) return false;
            memoire.noter(cd.id, relD, new Memoire.Connu(hash, dest.length(), dest.lastModified(), version));
            rappels.fichierChange(dest);
        }
        memoire.oublier(cs.id, relS);
        rappels.fichierChange(src);
        File parent = src.getParentFile();
        while (parent != null && !parent.equals(cs.racine) && parent.getPath().startsWith(cs.racine.getPath())) {
            String[] reste = parent.list();
            if (reste == null || reste.length > 0 || !parent.delete()) break;
            parent = parent.getParentFile();
        }
        rappels.journal("→ " + cs.dossier + "/" + cs.versServeur(relS) + T.t(" rangé dans ") + cd.dossier + "/"
                + cd.versServeur(relD));
        return true;
    }

    public SyncDossier aLaDemande(boolean oui) {
        this.aLaDemande = oui;
        return this;
    }

    public SyncDossier(Distant api, Memoire memoire, Correspondance c, String appareil, Rappels rappels) {
        this.api = api;
        this.memoire = memoire;
        this.c = c;
        this.appareil = appareil;
        this.rappels = rappels;
    }

    private String nomCourt(String rel) {
        return c.dossier + "/" + c.versServeur(rel);
    }

    // -- fichiers à la demande ----------------------------------------------
    File marque(String rel) {
        return new File(c.racine, rel + EXT_EN_LIGNE);
    }

    /** Petite marque « nom.ext.enligne » (même format que sur les PC) : le fichier reste sur le serveur. */
    private void ecrireMarque(String rel, JSONObject d) throws IOException {
        File m = marque(rel);
        File parent = m.getParentFile();
        if (!parent.isDirectory() && !parent.mkdirs()) throw new IOException(T.t("impossible de créer ") + parent);
        String nom = rel.substring(rel.lastIndexOf('/') + 1);
        try {
            JSONObject j = new JSONObject().put("syncmaison", "en-ligne").put("dossier", c.dossier)
                    .put("chemin", c.versServeur(rel)).put("taille", d.optLong("taille", 0)).put("version", d.getLong("version"))
                    .put("aide", "Ouvre ce fichier avec SyncMaison pour télécharger « " + nom + " ».");
            java.io.FileOutputStream out = new java.io.FileOutputStream(m);
            try {
                out.write(j.toString(1).getBytes(java.nio.charset.StandardCharsets.UTF_8));
            } finally {
                out.close();
            }
            if (!d.isNull("mtime") && d.has("mtime")) m.setLastModified((long) (d.optDouble("mtime") * 1000));
            memoire.noter(c.id, rel, new Memoire.Connu(d.optString("hash"), d.optLong("taille", 0), 0,
                    d.getLong("version"), true));
        } catch (org.json.JSONException e) {
            throw new IOException(e);
        }
        rappels.journal("☁ " + nomCourt(rel) + T.t(" (à la demande)"));
    }

    /** Télécharge un fichier « à la demande » et retire sa marque. Rend le fichier. */
    public File rapatrier(String rel) throws IOException {
        JSONObject d = api.entree(c.dossier, c.versServeur(rel));
        if (d == null || d.optBoolean("supprime")) throw new java.io.FileNotFoundException(rel);
        File f = new File(c.racine, rel);
        telecharger(rel, d);
        if (!f.isFile()) throw new IOException(T.t("Téléchargement impossible : ") + rel);
        marque(rel).delete();
        return f;
    }

    /** Remplace un fichier déjà synchronisé par sa marque (libère l'espace). Faux s'il a changé ici. */
    public boolean liberer(String rel) throws IOException {
        File f = new File(c.racine, rel);
        Memoire.Connu k = memoire.un(c.id, rel);
        if (k == null || k.enligne || !f.isFile()) return false;
        if ((f.length() != k.taille || f.lastModified() != k.mtime) && !empreinte(f).equals(k.hash))
            return false;  // changé ici et pas encore envoyé : on garde
        try {
            ecrireMarque(rel, new JSONObject().put("version", k.version).put("hash", k.hash).put("taille", f.length())
                    .put("mtime", f.lastModified() / 1000.0));
        } catch (org.json.JSONException e) {
            throw new IOException(e);
        }
        if (!f.delete()) {
            marque(rel).delete();
            memoire.noter(c.id, rel, k);
            return false;
        }
        rappels.fichierChange(f);
        return true;
    }

    // -- lecture du disque ------------------------------------------------
    private void parcourir(File dossier, String prefixe, Map<String, Memoire.Connu> connus,
                           Map<String, Local> presents, Set<String> instables, long maintenant) {
        File[] liste = dossier.listFiles();
        if (liste == null) return;
        for (File f : liste) {
            String nom = f.getName();
            if (ignore(nom)) continue;
            String rel = prefixe + nom;
            try {
                if (!f.getCanonicalPath().equals(f.getAbsolutePath())) continue;  // lien symbolique
            } catch (IOException e) {
                continue;
            }
            if (f.isDirectory()) {
                parcourir(f, rel + "/", connus, presents, instables, maintenant);
                continue;
            }
            if (!f.isFile()) continue;
            long mtime = f.lastModified();
            long taille = f.length();
            long age = maintenant - mtime;
            if (age >= 0 && age < DELAI_STABLE) {
                instables.add(rel);
                continue;
            }
            Memoire.Connu ancien = connus.get(rel);
            String h;
            if (ancien != null && ancien.taille == taille && ancien.mtime == mtime) {
                h = ancien.hash;  // inchangé : pas besoin de relire le fichier
            } else {
                try {
                    h = empreinte(f);
                } catch (IOException e) {
                    continue;
                }
            }
            presents.put(rel, new Local(h, taille, mtime));
        }
    }

    // -- actions ----------------------------------------------------------
    private void telecharger(String rel, JSONObject d) throws IOException {
        File dest = new File(c.racine, rel);
        File parent = dest.getParentFile();
        if (!parent.isDirectory() && !parent.mkdirs()) throw new IOException(T.t("impossible de créer ") + parent);
        long taille = d.optLong("taille", 0);
        if (parent.getUsableSpace() < taille + MARGE_ESPACE) {
            rappels.journal(T.t("Espace insuffisant pour ") + nomCourt(rel));
            return;
        }
        File tmp = new File(parent, ".syncmaison-" + dest.getName());
        try {
            api.telecharger(c.dossier, c.versServeur(rel), tmp, dest);
            String h = empreinte(tmp);
            String attendu = d.optString("hash", "");
            if (!attendu.isEmpty() && !attendu.equals("null") && !h.equals(attendu)) {
                rappels.journal(T.t("Téléchargement de ") + nomCourt(rel) + T.t(" abîmé, on réessaiera."));
                return;
            }
            if (!d.isNull("mtime")) tmp.setLastModified((long) (d.optDouble("mtime") * 1000));
            if (!tmp.renameTo(dest)) {
                dest.delete();
                if (!tmp.renameTo(dest)) throw new IOException(T.t("impossible d'écrire ") + dest);
            }
            memoire.noter(c.id, rel, new Memoire.Connu(h, dest.length(), dest.lastModified(), d.getLong("version")));
            rappels.fichierChange(dest);
            rappels.journal("↓ " + nomCourt(rel));
        } catch (org.json.JSONException e) {
            throw new IOException(e);
        } finally {
            if (tmp.exists()) tmp.delete();
        }
    }

    private void envoyer(String rel, Local local, long base) throws IOException, Api.Conflit {
        JSONObject r = api.envoyer(c.dossier, c.versServeur(rel), new File(c.racine, rel), base, local.hash,
                local.mtime / 1000.0);
        memoire.noter(c.id, rel, new Memoire.Connu(local.hash, local.taille, local.mtime, r.optLong("version")));
        rappels.journal("↑ " + nomCourt(rel));
    }

    private void supprimerLocal(String rel) {
        File f = new File(c.racine, rel);
        if (f.exists() && f.delete()) {
            rappels.fichierChange(f);
            rappels.journal("✗ " + nomCourt(rel) + T.t(" (supprimé ailleurs)"));
        }
        memoire.oublier(c.id, rel);
        File parent = f.getParentFile();
        while (parent != null && !parent.equals(c.racine) && parent.getPath().startsWith(c.racine.getPath())) {
            String[] reste = parent.list();
            if (reste == null || reste.length > 0 || !parent.delete()) break;
            parent = parent.getParentFile();
        }
    }

    String nomConflit(String rel) {
        int barre = rel.lastIndexOf('/');
        String dossier = barre >= 0 ? rel.substring(0, barre + 1) : "";
        String nom = rel.substring(barre + 1);
        int point = nom.lastIndexOf('.');
        String base = point > 0 ? nom.substring(0, point) : nom;
        String ext = point > 0 ? nom.substring(point) : "";
        String date = new SimpleDateFormat("yyyy-MM-dd HHmm", Locale.ROOT).format(new Date());
        return dossier + base + " (conflit " + appareil + " " + date + ")" + ext;
    }

    /** Le fichier a changé ici ET sur le serveur. */
    private void resoudre(String rel, JSONObject d, Local local) throws IOException, Api.Conflit {
        long version = d.optLong("version");
        if (d.optBoolean("supprime")) {
            if (local == null) memoire.oublier(c.id, rel);
            else envoyer(rel, local, version);  // modifié ici, supprimé ailleurs : on garde la modification
            return;
        }
        if (local == null) {  // supprimé ici, modifié ailleurs : la modification gagne
            telecharger(rel, d);
            return;
        }
        if (local.hash.equals(d.optString("hash"))) {  // même contenu des deux côtés
            memoire.noter(c.id, rel, new Memoire.Connu(local.hash, local.taille, local.mtime, version));
            return;
        }
        // Vrai conflit : on garde les deux versions.
        String copie = nomConflit(rel);
        File source = new File(c.racine, rel);
        File cible = new File(c.racine, copie);
        if (!source.renameTo(cible)) throw new IOException(T.t("impossible de renommer ") + rel);
        rappels.journal(T.t("Conflit sur ") + nomCourt(rel) + T.t(" : ta version est gardée sous « ") + copie + " ».");
        telecharger(rel, d);
        envoyer(copie, new Local(local.hash, cible.length(), cible.lastModified()), 0);
    }

    // -- un cycle complet ---------------------------------------------------
    public void synchroniser() throws IOException {
        if (!c.racine.isDirectory()) {
            // Sécurité : dossier disparu (carte SD retirée...) = on n'annonce surtout pas « tout supprimé ».
            rappels.journal("Dossier " + c.racine + T.t(" introuvable, ignoré."));
            return;
        }
        Map<String, Memoire.Connu> connus = memoire.fichiers(c.id);
        Map<String, Local> presents = new HashMap<>();
        Set<String> instables = new HashSet<>();
        parcourir(c.racine, "", connus, presents, instables, System.currentTimeMillis());
        // À la demande : le fichier est « présent » tant que sa marque l'est.
        Set<String> marques = new HashSet<>();
        for (Map.Entry<String, Memoire.Connu> e : connus.entrySet()) {
            if (!e.getValue().enligne) continue;
            String rel = e.getKey();
            if (presents.containsKey(rel)) marque(rel).delete();  // le vrai fichier est revenu
            else if (marque(rel).exists()) marques.add(rel);
        }

        // Ce qui a changé ici (null = supprimé ici).
        Map<String, Local> locaux = new LinkedHashMap<>();
        for (Map.Entry<String, Local> e : presents.entrySet()) {
            Memoire.Connu k = connus.get(e.getKey());
            Local l = e.getValue();
            if (k == null || !k.hash.equals(l.hash)) locaux.put(e.getKey(), l);
            else if (k.taille != l.taille || k.mtime != l.mtime)
                memoire.noter(c.id, e.getKey(), new Memoire.Connu(l.hash, l.taille, l.mtime, k.version));
        }
        for (String rel : connus.keySet()) {
            if (marques.contains(rel)) continue;
            if (!presents.containsKey(rel) && !instables.contains(rel) && !new File(c.racine, rel).exists())
                locaux.put(rel, null);
        }

        // Ce qui a changé sur le serveur.
        JSONObject reponse = api.changements(c.dossier, memoire.curseur(c.id));
        Map<String, JSONObject> distants = new LinkedHashMap<>();
        try {
            JSONArray entrees = reponse.getJSONArray("entrees");
            for (int i = 0; i < entrees.length(); i++) {
                JSONObject e = entrees.getJSONObject(i);
                // Entrée chiffrée (« meta ») : seule ApiCoffre, qui l'enlève, sait la lire. Jamais telle quelle.
                if (!e.optString("meta", "").isEmpty()) continue;
                String rel = c.versLocal(e.getString("chemin"));
                if (rel != null && !rel.isEmpty()) distants.put(rel, e);
            }
        } catch (org.json.JSONException e) {
            throw new IOException(e);
        }

        for (Map.Entry<String, JSONObject> e : distants.entrySet()) {
            if (arreter) return;
            String rel = e.getKey();
            JSONObject d = e.getValue();
            if (instables.contains(rel)) continue;  // on y reviendra au prochain tour
            Memoire.Connu connu = connus.get(rel);
            long version = d.optLong("version");
            if (connu != null && connu.version == version) continue;  // notre propre envoi
            try {
                if (locaux.containsKey(rel)) {
                    resoudre(rel, d, locaux.remove(rel));
                } else if (marques.contains(rel)) {
                    if (d.optBoolean("supprime")) {
                        marque(rel).delete();
                        memoire.oublier(c.id, rel);
                    } else {
                        ecrireMarque(rel, d);
                    }
                } else if (d.optBoolean("supprime")) {
                    JSONObject vers = d.optJSONObject("vers");
                    if (vers != null) {
                        Object[] t = trouver(vers.optString("dossier"), vers.optString("chemin"));
                        if (t != null && deplacerLocal(c, rel, (Correspondance) t[0], (String) t[1],
                                vers.optString("hash", null), vers.optLong("version"))) continue;
                        // Sécurité : on n'efface pas l'original tant que la copie rangée n'est pas arrivée ici.
                        if (t != null && !new File(((Correspondance) t[0]).racine, (String) t[1]).exists()) continue;
                    }
                    if (connu != null || new File(c.racine, rel).exists()) supprimerLocal(rel);
                } else if (connu != null && connu.hash.equals(d.optString("hash"))) {
                    memoire.noter(c.id, rel, new Memoire.Connu(connu.hash, connu.taille, connu.mtime, version));
                } else {
                    Memoire.Connu deja = memoire.un(c.id, rel);
                    if (deja != null && deja.version == version) continue;  // déjà rangé ici par le tri
                    JSONObject de = d.optJSONObject("de");
                    if (de != null && !new File(c.racine, rel).exists()) {
                        Object[] t = trouver(de.optString("dossier"), de.optString("chemin"));
                        if (t != null && deplacerLocal((Correspondance) t[0], (String) t[1], c, rel,
                                d.optString("hash", null), version)) continue;
                    }
                    if (aLaDemande && !new File(c.racine, rel).exists()) {
                        ecrireMarque(rel, d);
                        continue;
                    }
                    telecharger(rel, d);
                }
            } catch (Api.Conflit ex) {
                // réglé au prochain tour
            } catch (IOException ex) {
                if (arreter) return;
                rappels.journal(T.t("Erreur sur ") + nomCourt(rel) + " : " + ex.getMessage());
            }
        }

        for (Map.Entry<String, Local> e : locaux.entrySet()) {
            if (arreter) return;
            String rel = e.getKey();
            Local local = e.getValue();
            Memoire.Connu connu = connus.get(rel);
            long base = connu != null ? connu.version : 0;
            try {
                if (local == null) {
                    api.supprimer(c.dossier, c.versServeur(rel), base);
                    memoire.oublier(c.id, rel);
                    rappels.journal("✗ " + nomCourt(rel) + T.t(" (envoyé au serveur)"));
                } else {
                    envoyer(rel, local, base);
                }
            } catch (Api.Conflit ex) {
                // Quelqu'un a changé le fichier entre-temps : on règle ça tout de suite.
                try {
                    resoudre(rel, ex.donnees.getJSONObject("actuel"), local);
                } catch (Exception ex2) {
                    rappels.journal(T.t("Conflit sur ") + nomCourt(rel) + " : " + ex2.getMessage());
                }
            } catch (java.io.FileNotFoundException ex) {
                // disparu pendant l'envoi : prochain tour
            } catch (IOException ex) {
                if (arreter) return;
                rappels.journal(T.t("Erreur sur ") + nomCourt(rel) + " : " + ex.getMessage());
            }
        }

        // On n'avance le curseur que si tous les changements distants sont appliqués.
        Map<String, Memoire.Connu> apres = memoire.fichiers(c.id);
        int enRetard = 0;
        for (Map.Entry<String, JSONObject> e : distants.entrySet()) {
            Memoire.Connu k = apres.get(e.getKey());
            JSONObject d = e.getValue();
            boolean ok = marques.contains(e.getKey()) && d.optBoolean("supprime") ? k == null
                    : (k != null && k.version >= d.optLong("version")) || (d.optBoolean("supprime") && k == null);
            if (!ok) enRetard++;
        }
        if (enRetard == 0) memoire.avancer(c.id, reponse.optLong("seq"));
        else rappels.journal(enRetard + " fichier(s) de " + c.dossier + T.t(" à reprendre au prochain tour."));
    }
}
