package io.github.syncmaison.android;

import java.io.File;
import java.util.ArrayList;
import java.util.List;

/** Un dossier du téléphone relié à un dossier (ou sous-dossier) du serveur. */
public class Correspondance {
    public final String id;        // clé dans la mémoire locale
    public final String dossier;   // dossier du serveur : documents, images...
    public final String prefixe;   // sous-dossier du serveur ("" = tout le dossier)
    public final File racine;      // dossier sur le téléphone
    public final List<String> exclus = new ArrayList<>();  // sous-dossiers du serveur gérés ailleurs

    public Correspondance(String id, String dossier, String prefixe, File racine) {
        this.id = id;
        this.dossier = dossier;
        this.prefixe = prefixe;
        this.racine = racine;
    }

    /** Chemin du serveur -> chemin relatif ici (null = pas pour ce dossier). */
    String versLocal(String cheminServeur) {
        if (!prefixe.isEmpty()) {
            return cheminServeur.startsWith(prefixe) ? cheminServeur.substring(prefixe.length()) : null;
        }
        for (String e : exclus) if (cheminServeur.startsWith(e)) return null;
        return cheminServeur;
    }

    String versServeur(String rel) {
        return prefixe + rel;
    }
}
