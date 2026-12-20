package io.github.syncmaison.android.dav;

import io.github.syncmaison.android.T;
import java.io.IOException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

/**
 * Synchronise une collection (carnet ou agenda) dans les deux sens.
 * Règles : on envoie d'abord ce qui a changé ici ; si la même fiche a aussi changé sur le serveur,
 * c'est le serveur qui gagne (rien n'est supprimé : la version du serveur remplace la version locale).
 * Une fiche modifiée ici mais supprimée sur le serveur est renvoyée (on ne perd pas la modification).
 */
public class Synchro {

    /** Une fiche du côté Android. */
    public static final class FicheLocale {
        public final long id;
        public final String url, etag;
        public final boolean modifiee, supprimee;

        public FicheLocale(long id, String url, String etag, boolean modifiee, boolean supprimee) {
            this.id = id;
            this.url = url;
            this.etag = etag;
            this.modifiee = modifiee;
            this.supprimee = supprimee;
        }
    }

    /** Ce que le côté Android (contacts ou agenda) doit savoir faire. */
    public interface Local {
        List<FicheLocale> lister() throws Exception;

        /** La fiche à envoyer (vCard ou .ics), construite à partir de la version Android. */
        String exporter(FicheLocale f) throws Exception;

        void creer(Dav.Fiche f) throws Exception;

        void remplacer(FicheLocale l, Dav.Fiche f) throws Exception;

        void effacer(FicheLocale l) throws Exception;

        /** Après un envoi réussi : retenir l'adresse, l'etag, et le contenu envoyé ; enlever « modifiée ». */
        void envoyee(FicheLocale l, String url, String etag, String donnees) throws Exception;
    }

    public static final class Bilan {
        public int recues, envoyees, effacees, conflits, erreurs;
        public String derniereErreur;

        @Override
        public String toString() {
            return recues + T.t(" reçues, ") + envoyees + T.t(" envoyées, ") + effacees + T.t(" effacées")
                    + (conflits > 0 ? ", " + conflits + T.t(" conflits (serveur gagnant)") : "")
                    + (erreurs > 0 ? ", " + erreurs + " erreurs : " + derniereErreur : "");
        }
    }

    /** Rend le nouveau ctag ; ctagConnu permet de ne rien télécharger si rien n'a changé là-bas. */
    public static String synchroniser(Dav dav, Dav.Carnet c, Local local, String ctagConnu, Bilan b)
            throws Exception {
        String type = c.genre == Dav.Genre.CONTACTS ? "text/vcard" : "text/calendar";
        String ext = c.genre == Dav.Genre.CONTACTS ? ".vcf" : ".ics";
        List<FicheLocale> fiches = local.lister();
        boolean changementsIci = false;
        for (FicheLocale f : fiches) if (f.modifiee || f.supprimee || f.url == null) changementsIci = true;
        String ctag = dav.ctag(c.url);
        if (!changementsIci && !fiches.isEmpty() && ctag != null && ctag.equals(ctagConnu)) return ctag;

        Map<String, String> distants = dav.etags(c.url);
        Set<String> aTelecharger = new HashSet<>();

        // 1. Envoyer ce qui a changé ici.
        for (FicheLocale f : fiches) {
            try {
                if (f.supprimee) {
                    if (f.url != null && distants.containsKey(f.url)) {
                        try {
                            dav.supprimer(f.url, f.etag);
                            distants.remove(f.url);
                            local.effacer(f);
                            b.effacees++;
                        } catch (Dav.Conflit x) {
                            // Changée là-bas pendant qu'on la supprimait ici : on garde la version du serveur.
                            b.conflits++;
                            aTelecharger.add(f.url);
                        }
                    } else {
                        local.effacer(f);
                    }
                } else if (f.url == null) {
                    String url = c.url + UUID.randomUUID() + ext;
                    String donnees = local.exporter(f);
                    String etag = dav.envoyer(url, donnees, type, null);
                    local.envoyee(f, url, etag, donnees);
                    distants.put(url, etag == null ? "" : etag);  // sans etag : on relira la fiche
                    b.envoyees++;
                } else if (f.modifiee) {
                    String donnees = local.exporter(f);
                    boolean existe = distants.containsKey(f.url);
                    try {
                        String etag = dav.envoyer(f.url, donnees, type, existe ? f.etag : null);
                        local.envoyee(f, f.url, etag, donnees);
                        distants.put(f.url, etag == null ? "" : etag);
                        b.envoyees++;
                    } catch (Dav.Conflit x) {
                        b.conflits++;
                        aTelecharger.add(f.url);
                    }
                }
            } catch (Dav.Conflit x) {
                b.conflits++;
            } catch (Exception e) {
                b.erreurs++;
                b.derniereErreur = e.getMessage();
            }
        }

        // 2. Recevoir ce qui a changé là-bas.
        fiches = local.lister();
        Map<String, FicheLocale> parUrl = new HashMap<>();
        for (FicheLocale f : fiches) if (f.url != null) parUrl.put(f.url, f);
        for (Map.Entry<String, String> e : distants.entrySet()) {
            FicheLocale f = parUrl.get(e.getKey());
            if (f == null || !e.getValue().equals(f.etag)) aTelecharger.add(e.getKey());
        }
        aTelecharger.retainAll(distants.keySet());
        if (!aTelecharger.isEmpty()) {
            for (Dav.Fiche fi : dav.telecharger(c.url, c.genre, aTelecharger)) {
                try {
                    FicheLocale f = parUrl.get(fi.url);
                    if (f == null) local.creer(fi);
                    else local.remplacer(f, fi);
                    b.recues++;
                } catch (Exception x) {
                    b.erreurs++;
                    b.derniereErreur = fi.url + " : " + x.getMessage();
                }
            }
        }
        // 3. Effacer ici ce qui a été supprimé là-bas (sauf si modifié ici entre-temps : déjà renvoyé plus haut).
        for (FicheLocale f : fiches) {
            if (f.url != null && !distants.containsKey(f.url) && !f.modifiee && !aTelecharger.contains(f.url)) {
                local.effacer(f);
                b.effacees++;
            }
        }
        return b.erreurs == 0 ? dav.ctag(c.url) : null;
    }

    static List<String> liste(String... s) {
        List<String> l = new ArrayList<>();
        for (String x : s) l.add(x);
        return l;
    }
}
