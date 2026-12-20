package io.github.syncmaison.android;

import org.json.JSONObject;

import java.io.File;
import java.io.IOException;

/** Ce que la synchro demande au serveur. Api parle au Pi ; ApiCoffre chiffre et déchiffre au passage. */
public interface Distant {
    JSONObject changements(String dossier, long depuis) throws IOException;

    /** Entrée d'un fichier (null s'il est inconnu du serveur). */
    JSONObject entree(String dossier, String chemin) throws IOException;

    /** « ancien » : la copie locale actuelle (pour ne télécharger que les morceaux changés), ou null. */
    void telecharger(String dossier, String chemin, File destination, File ancien) throws IOException;

    JSONObject envoyer(String dossier, String chemin, File fichier, long base, String hash, double mtime)
            throws IOException, Api.Conflit;

    JSONObject supprimer(String dossier, String chemin, long base) throws IOException, Api.Conflit;
}
