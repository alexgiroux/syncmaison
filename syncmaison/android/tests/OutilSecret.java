import io.github.syncmaison.android.*;

import org.json.JSONObject;

import java.nio.charset.StandardCharsets;
import java.util.Iterator;
import java.util.Map;
import java.util.TreeMap;

/** Outils de test : Fernet et liste Bluetooth, sur la JVM. */
public class OutilSecret {
    public static void main(String[] a) throws Exception {
        Fernet f = new Fernet(Fernet.deriver(a[1]));
        switch (a[0]) {
            case "dechiffrer":
                System.out.print(new String(f.dechiffrer(a[2]), StandardCharsets.UTF_8));
                break;
            case "chiffrer":
                System.out.print(f.chiffrer(a[2].getBytes(StandardCharsets.UTF_8)));
                break;
            case "bt": {  // bt phrase url jeton moi {mac: {...}} etat
                Api api = new Api(a[2], a[3], "");
                api.choisir();
                JSONObject locauxJ = new JSONObject(a[5]);
                Map<String, JSONObject> locaux = new TreeMap<>();
                Iterator<String> it = locauxJ.keys();
                while (it.hasNext()) {
                    String k = it.next();
                    locaux.put(k, locauxJ.getJSONObject(k));
                }
                System.out.print(ListeBluetooth.synchroniser(api, f, a[4], locaux, new JSONObject(a[6])));
                break;
            }
            case "wifi": {  // wifi phrase url jeton
                Api api = new Api(a[2], a[3], "");
                api.choisir();
                System.out.print(WifiLocal.sansMotsDePasse(WifiLocal.reseaux(api, f)));
                break;
            }
            case "pp-envoyer": {  // pp-envoyer phrase url jeton appareil texte
                Api api = new Api(a[2], a[3], "");
                api.choisir();
                PressePapier.envoyer(api, f, a[4], a[5]);
                break;
            }
            case "pp-dernier": {  // pp-dernier phrase url jeton appareil
                Api api = new Api(a[2], a[3], "");
                api.choisir();
                PressePapier.Recu r = PressePapier.dernier(api, f, a[4]);
                System.out.print(r == null ? "{}" : new JSONObject().put("texte", r.texte).put("de", r.de)
                        .put("quand", r.quand).toString());
                break;
            }
            default:
                throw new IllegalArgumentException(a[0]);
        }
    }
}
