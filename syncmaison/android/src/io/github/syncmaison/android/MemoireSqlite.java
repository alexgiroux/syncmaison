package io.github.syncmaison.android;

import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;

import java.util.HashMap;
import java.util.Map;

public class MemoireSqlite extends SQLiteOpenHelper implements Memoire {

    public MemoireSqlite(Context ctx) {
        super(ctx, "etat.db", null, 1);
    }

    @Override
    public void onCreate(SQLiteDatabase db) {
        db.execSQL("CREATE TABLE fichiers (dossier TEXT, chemin TEXT, hash TEXT, taille INTEGER, mtime INTEGER,"
                + " version INTEGER, PRIMARY KEY (dossier, chemin))");
        db.execSQL("CREATE TABLE curseurs (dossier TEXT PRIMARY KEY, seq INTEGER)");
    }

    @Override
    public void onUpgrade(SQLiteDatabase db, int ancienne, int nouvelle) {
    }

    @Override
    public Map<String, Connu> fichiers(String id) {
        Map<String, Connu> r = new HashMap<>();
        Cursor c = getReadableDatabase().rawQuery(
                "SELECT chemin, hash, taille, mtime, version FROM fichiers WHERE dossier=?", new String[]{id});
        try {
            while (c.moveToNext())
                r.put(c.getString(0), new Connu(c.getString(1), c.getLong(2), c.getLong(3), c.getLong(4)));
        } finally {
            c.close();
        }
        return r;
    }

    @Override
    public Connu un(String id, String chemin) {
        Cursor c = getReadableDatabase().rawQuery(
                "SELECT hash, taille, mtime, version FROM fichiers WHERE dossier=? AND chemin=?", new String[]{id, chemin});
        try {
            return c.moveToFirst() ? new Connu(c.getString(0), c.getLong(1), c.getLong(2), c.getLong(3)) : null;
        } finally {
            c.close();
        }
    }

    @Override
    public void noter(String id, String chemin, Connu k) {
        ContentValues v = new ContentValues();
        v.put("dossier", id);
        v.put("chemin", chemin);
        v.put("hash", k.hash);
        v.put("taille", k.taille);
        v.put("mtime", k.mtime);
        v.put("version", k.version);
        getWritableDatabase().insertWithOnConflict("fichiers", null, v, SQLiteDatabase.CONFLICT_REPLACE);
    }

    @Override
    public void oublier(String id, String chemin) {
        getWritableDatabase().delete("fichiers", "dossier=? AND chemin=?", new String[]{id, chemin});
    }

    @Override
    public long curseur(String id) {
        Cursor c = getReadableDatabase().rawQuery("SELECT seq FROM curseurs WHERE dossier=?", new String[]{id});
        try {
            return c.moveToFirst() ? c.getLong(0) : 0;
        } finally {
            c.close();
        }
    }

    @Override
    public void avancer(String id, long seq) {
        ContentValues v = new ContentValues();
        v.put("dossier", id);
        v.put("seq", seq);
        getWritableDatabase().insertWithOnConflict("curseurs", null, v, SQLiteDatabase.CONFLICT_REPLACE);
    }

    public void toutOublier() {
        getWritableDatabase().delete("fichiers", null, null);
        getWritableDatabase().delete("curseurs", null, null);
    }
}
