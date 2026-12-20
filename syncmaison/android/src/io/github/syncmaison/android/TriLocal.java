package io.github.syncmaison.android;

import java.io.File;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;

/**
 * Tri des photos fait sur le téléphone (quand le chiffrement complet est activé, le Pi ne voit plus les
 * photos et ne peut plus les ranger). Mêmes règles que tri.py pour le DCIM du téléphone :
 * - les vidéos du DCIM vont dans Vidéos (si ce dossier est synchronisé) ;
 * - les photos avec une position GPS, pas encore rangées, vont dans DCIM/<dossier>/Pays[/Région] ;
 * - les photos sans position et les sous-dossiers faits à la main ne bougent pas.
 * On attend 10 minutes après la dernière modification d'un fichier avant de le ranger.
 */
final class TriLocal {
    static final Set<String> VIDEOS = new HashSet<>(Arrays.asList(
            ".mp4", ".mov", ".m4v", ".3gp", ".mkv", ".avi", ".webm", ".mts", ".m2ts", ".wmv"));
    static final Set<String> PHOTOS = new HashSet<>(Arrays.asList(
            ".jpg", ".jpeg", ".heic", ".heif", ".png", ".webp", ".dng", ".tif", ".tiff"));
    static long attente = 600_000L;

    interface Position {
        /** {lat, lon} ou null. */
        double[] lire(File photo);
    }

    interface FournisseurLieux {
        Lieux lieux() throws Exception;
    }

    private TriLocal() {
    }

    static String extension(String nom) {
        int i = nom.lastIndexOf('.');
        return i < 0 ? "" : nom.substring(i).toLowerCase(Locale.ROOT);
    }

    /** Nom libre dans « dossier » : « x.jpg », sinon « x (2).jpg »… */
    static File libre(File dossier, String nom) {
        File f = new File(dossier, nom);
        String ext = extension(nom), base = nom.substring(0, nom.length() - ext.length());
        for (int i = 2; f.exists(); i++) f = new File(dossier, base + " (" + i + ")" + ext);
        return f;
    }

    private static boolean deplacer(File de, File vers, List<String> changes) {
        File parent = vers.getParentFile();
        if (parent != null && !parent.isDirectory() && !parent.mkdirs()) return false;
        if (!de.renameTo(vers)) return false;
        changes.add(de.getAbsolutePath());
        changes.add(vers.getAbsolutePath());
        return true;
    }

    /**
     * Range les fichiers des dossiers DCIM donnés. mode = pays | region | non ; videos = dossier Vidéos
     * synchronisé (null = les vidéos restent). Rend les chemins changés (anciens et nouveaux, pour la galerie).
     */
    static List<String> trier(List<File> dcim, File videos, String mode, Position position, FournisseurLieux fl,
                              long maintenant) {
        List<String> changes = new ArrayList<>();
        if ("non".equals(mode)) return changes;
        Lieux lieux = null;
        for (File racine : dcim) {
            File[] l = racine.listFiles();
            if (l == null) continue;
            Arrays.sort(l);
            // vidéos : partout dans ce dossier DCIM (comme tri.py)
            if (videos != null) {
                List<File> pile = new ArrayList<>(Arrays.asList(l));
                while (!pile.isEmpty()) {
                    File f = pile.remove(pile.size() - 1);
                    if (f.getName().startsWith(".") || SyncDossier.ignore(f.getName())) continue;
                    if (f.isDirectory()) {
                        File[] s = f.listFiles();
                        if (s != null) pile.addAll(Arrays.asList(s));
                    } else if (VIDEOS.contains(extension(f.getName())) && maintenant - f.lastModified() >= attente) {
                        deplacer(f, libre(videos, f.getName()), changes);
                    }
                }
            }
            // photos à la racine du dossier DCIM seulement (pas encore rangées)
            for (File f : l) {
                if (!f.isFile() || f.getName().startsWith(".") || SyncDossier.ignore(f.getName())) continue;
                if (!PHOTOS.contains(extension(f.getName())) || maintenant - f.lastModified() < attente) continue;
                double[] pos = position.lire(f);
                if (pos == null || (pos[0] == 0 && pos[1] == 0)) continue;
                try {
                    if (lieux == null) lieux = fl.lieux();
                } catch (Exception e) {
                    return changes;
                }
                String[] lieu = lieux.trouver(pos[0], pos[1]);
                if (lieu == null) continue;
                File dest = new File(racine, lieu[0]);
                if ("region".equals(mode) && !lieu[1].isEmpty()) dest = new File(dest, lieu[1]);
                deplacer(f, libre(dest, f.getName()), changes);
            }
        }
        return changes;
    }
}
