package io.github.syncmaison.android;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;
import android.webkit.MimeTypeMap;

import java.io.File;
import java.io.FileNotFoundException;
import java.io.IOException;

/**
 * Donne un fichier synchronisé à une autre app (lecteur PDF, galerie...), en lecture seulement,
 * le temps qu'elle l'ouvre. Non exporté : une app n'y accède que par la permission donnée à l'ouverture.
 */
public class Fournisseur extends ContentProvider {
    static final String AUTORITE = "io.github.syncmaison.android.fichiers";

    static Uri uri(File f) {
        return new Uri.Builder().scheme("content").authority(AUTORITE).path(f.getAbsolutePath()).build();
    }

    static String type(File f) {
        String n = f.getName();
        int i = n.lastIndexOf('.');
        String t = i < 0 ? null : MimeTypeMap.getSingleton().getMimeTypeFromExtension(n.substring(i + 1).toLowerCase(java.util.Locale.ROOT));
        return t != null ? t : "application/octet-stream";
    }

    /** Ouvre le fichier avec l'app choisie par la personne. */
    static void ouvrir(Context ctx, File f) {
        Intent i = new Intent(Intent.ACTION_VIEW).setDataAndType(uri(f), type(f))
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
        ctx.startActivity(Intent.createChooser(i, f.getName()).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
    }

    private File fichier(Uri uri) throws FileNotFoundException {
        File f = new File(uri.getPath());
        try {
            String c = f.getCanonicalPath();
            // Seulement les fichiers des dossiers synchronisés.
            for (Correspondance k : new Reglages(getContext()).correspondances()) {
                if (c.startsWith(k.racine.getCanonicalPath() + "/") && f.isFile()) return f;
            }
        } catch (IOException e) {
            // refusé ci-dessous
        }
        throw new FileNotFoundException(uri.toString());
    }

    @Override
    public boolean onCreate() {
        return true;
    }

    @Override
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        if (!"r".equals(mode)) throw new FileNotFoundException("lecture seulement");
        return ParcelFileDescriptor.open(fichier(uri), ParcelFileDescriptor.MODE_READ_ONLY);
    }

    @Override
    public Cursor query(Uri uri, String[] colonnes, String s, String[] a, String tri) {
        File f;
        try {
            f = fichier(uri);
        } catch (FileNotFoundException e) {
            return null;
        }
        MatrixCursor c = new MatrixCursor(new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE});
        c.addRow(new Object[]{f.getName(), f.length()});
        return c;
    }

    @Override
    public String getType(Uri uri) {
        return type(new File(uri.getPath()));
    }

    @Override
    public Uri insert(Uri uri, ContentValues v) {
        throw new UnsupportedOperationException();
    }

    @Override
    public int delete(Uri uri, String s, String[] a) {
        throw new UnsupportedOperationException();
    }

    @Override
    public int update(Uri uri, ContentValues v, String s, String[] a) {
        throw new UnsupportedOperationException();
    }
}
