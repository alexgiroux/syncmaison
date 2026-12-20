import io.github.syncmaison.android.*;

import org.json.JSONObject;

import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.HashMap;
import java.util.Iterator;
import java.util.Map;

/** Lance une synchro du moteur Android sur la JVM (pour les tests). Mémoire = fichier JSON. */
public class OutilSync {
    static class MemoireFichier implements Memoire {
        final File f;
        JSONObject j;

        MemoireFichier(File f) throws Exception {
            this.f = f;
            j = f.exists() ? new JSONObject(new String(Files.readAllBytes(f.toPath()), StandardCharsets.UTF_8))
                    : new JSONObject();
        }

        void sauver() {
            try {
                Files.write(f.toPath(), j.toString().getBytes(StandardCharsets.UTF_8));
            } catch (Exception e) {
                throw new RuntimeException(e);
            }
        }

        JSONObject sous(String nom) {
            JSONObject o = j.optJSONObject(nom);
            if (o == null) {
                o = new JSONObject();
                try { j.put(nom, o); } catch (Exception e) { throw new RuntimeException(e); }
            }
            return o;
        }

        public Map<String, Connu> fichiers(String id) {
            Map<String, Connu> r = new HashMap<>();
            JSONObject o = sous("f:" + id);
            Iterator<String> it = o.keys();
            while (it.hasNext()) {
                String k = it.next();
                JSONObject v = o.optJSONObject(k);
                r.put(k, new Connu(v.optString("h"), v.optLong("t"), v.optLong("m"), v.optLong("v"), v.optBoolean("e")));
            }
            return r;
        }

        public Connu un(String id, String chemin) {
            return fichiers(id).get(chemin);
        }

        public void noter(String id, String chemin, Connu c) {
            try {
                sous("f:" + id).put(chemin, new JSONObject().put("h", c.hash).put("t", c.taille).put("m", c.mtime).put("v", c.version).put("e", c.enligne));
            } catch (Exception e) { throw new RuntimeException(e); }
            sauver();
        }

        public void oublier(String id, String chemin) {
            sous("f:" + id).remove(chemin);
            sauver();
        }

        public long curseur(String id) {
            return sous("curseurs").optLong(id, 0);
        }

        public void avancer(String id, long seq) {
            try { sous("curseurs").put(id, seq); } catch (Exception e) { throw new RuntimeException(e); }
            sauver();
        }
    }

    // args : url jeton memoire.json id dossier prefixe racine appareil [exclus...]
    // options : --coffre=<clé b64> --demande --rapatrier=<chemin> --liberer=<chemin> --scrypt=<N>
    public static void main(String[] a) throws Exception {
        Api api = new Api(a[0], a[1], "");
        System.out.println("mode " + api.choisir());
        Correspondance c = new Correspondance(a[3], a[4], a[5], new File(a[6]));
        Distant distant = api;
        boolean demande = false;
        String rapatrier = null, liberer = null;
        for (int i = 8; i < a.length; i++) {
            if (a[i].startsWith("--coffre=")) {
                distant = new ApiCoffre(api, new Coffre.Cle(Coffre.deb64(a[i].substring(9))),
                        new File(a[2] + ".tmp"));
            } else if (a[i].equals("--demande")) {
                demande = true;
            } else if (a[i].startsWith("--rapatrier=")) {
                rapatrier = a[i].substring(12);
            } else if (a[i].startsWith("--liberer=")) {
                liberer = a[i].substring(10);
            } else {
                c.exclus.add(a[i]);
            }
        }
        SyncDossier sd = new SyncDossier(distant, new MemoireFichier(new File(a[2])), c, a[7], new SyncDossier.Rappels() {
            public void journal(String m) { System.out.println(m); }
            public void fichierChange(File f) { }
        }).aLaDemande(demande);
        if (rapatrier != null) System.out.println("rapatrie " + sd.rapatrier(rapatrier));
        else if (liberer != null) System.out.println("libere " + sd.liberer(liberer));
        else sd.synchroniser();
    }
}
