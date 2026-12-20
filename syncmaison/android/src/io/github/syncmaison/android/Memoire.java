package io.github.syncmaison.android;

import java.util.Map;

/** Ce que l'appareil sait du serveur, fichier par fichier. */
public interface Memoire {
    final class Connu {
        public final String hash;
        public final long taille;
        public final long mtime;   // millisecondes
        public final long version;
        /** Fichier « à la demande » : seule une petite marque « .enligne » est sur l'appareil. */
        public final boolean enligne;

        public Connu(String hash, long taille, long mtime, long version) {
            this(hash, taille, mtime, version, false);
        }

        public Connu(String hash, long taille, long mtime, long version, boolean enligne) {
            this.hash = hash;
            this.taille = taille;
            this.mtime = mtime;
            this.version = version;
            this.enligne = enligne;
        }
    }

    Map<String, Connu> fichiers(String id);

    Connu un(String id, String chemin);

    void noter(String id, String chemin, Connu c);

    void oublier(String id, String chemin);

    long curseur(String id);

    void avancer(String id, long seq);
}
