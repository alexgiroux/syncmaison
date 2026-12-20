import io.github.syncmaison.android.*;
import io.github.syncmaison.android.OutilCoffreAcces;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;

/** Format des coffres côté Android, comparé au client PC (coffre.py) par test_android.py. */
public class OutilCoffre {
    static String lire(String f) throws Exception {
        return new String(Files.readAllBytes(new File(f).toPath()), StandardCharsets.UTF_8);
    }

    public static void main(String[] a) throws Exception {
        switch (a[0]) {
            case "scrypt": {
                byte[] r = Coffre.scrypt(a[1].getBytes(StandardCharsets.UTF_8), a[2].getBytes(StandardCharsets.UTF_8),
                        Integer.parseInt(a[3]), Integer.parseInt(a[4]), Integer.parseInt(a[5]), 64);
                StringBuilder s = new StringBuilder();
                for (byte b : r) s.append(String.format("%02x", b & 0xff));
                System.out.println(s);
                break;
            }
            case "creer": {  // creer nom phrase N
                OutilCoffreAcces.n(Integer.parseInt(a[3]));
                String[] r = Coffre.creer(a[1], a[2]);
                System.out.println(new JSONArray().put(r[0]).put(r[1]).put(r[2]).put(r[3]));
                break;
            }
            case "ouvrir": {  // ouvrir ident fichier-objet phrase|- [secours]
                byte[] k = Coffre.ouvrir(a[1], lire(a[2]), a[3].equals("-") ? null : a[3], a.length > 4 ? a[4] : null);
                System.out.println(Coffre.b64(k) + "\n" + Coffre.nom(a[1], lire(a[2]), k));
                break;
            }
            case "ident":
                System.out.println(new Coffre.Cle(Coffre.deb64(a[1])).ident(a[2]));
                break;
            case "meta":  // meta k ident json
                System.out.println(new Coffre.Cle(Coffre.deb64(a[1])).chiffrerMeta(a[2], new JSONObject(a[3])));
                break;
            case "demeta":
                System.out.println(new Coffre.Cle(Coffre.deb64(a[1])).dechiffrerMeta(a[2], a[3]));
                break;
            case "chiffrer":
                new Coffre.Cle(Coffre.deb64(a[1])).chiffrer(new File(a[3]), new File(a[4]), a[2]);
                break;
            case "dechiffrer":
                new Coffre.Cle(Coffre.deb64(a[1])).dechiffrer(new File(a[3]), new File(a[4]), a[2]);
                break;
            default:
                throw new IllegalArgumentException(a[0]);
        }
    }
}
