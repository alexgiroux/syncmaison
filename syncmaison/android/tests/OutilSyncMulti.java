import io.github.syncmaison.android.*;

import java.io.File;
import java.util.ArrayList;
import java.util.List;

/** Synchro de plusieurs dossiers à la fois (comme le Moteur). args : url jeton memoire appareil spec... */
public class OutilSyncMulti {
    public static void main(String[] a) throws Exception {
        Api api = new Api(a[0], a[1], "");
        api.choisir();
        OutilSync.MemoireFichier m = new OutilSync.MemoireFichier(new File(a[2]));
        List<Correspondance> toutes = new ArrayList<>();
        for (int i = 4; i < a.length; i++) {  // id|dossier|prefixe|racine|exclus
            String[] p = a[i].split("\\|", -1);
            Correspondance c = new Correspondance(p[0], p[1], p[2], new File(p[3]));
            if (!p[4].isEmpty()) c.exclus.add(p[4]);
            toutes.add(c);
        }
        for (Correspondance c : toutes) {
            new SyncDossier(api, m, c, a[3], new SyncDossier.Rappels() {
                public void journal(String msg) { System.out.println(msg); }
                public void fichierChange(File f) { }
            }).avec(toutes).synchroniser();
        }
    }
}
