import io.github.syncmaison.android.*;

import org.json.JSONArray;
import org.json.JSONObject;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;

/** Outil de test : un tour de « Apps de tes autres appareils » sur la JVM.
 * OutilApps url jeton appareil fichier-etat paquet1,paquet2 table.json [refuser-paquet] */
public class OutilApps {
    public static void main(String[] a) throws Exception {
        Api api = new Api(a[0], a[1], "");
        api.choisir();
        java.nio.file.Path f = Paths.get(a[3]);
        JSONObject etat = new JSONObject(Files.exists(f) ? new String(Files.readAllBytes(f), StandardCharsets.UTF_8) : "{}");
        Set<String> ici = new HashSet<>(a[4].isEmpty() ? Arrays.<String>asList() : Arrays.asList(a[4].split(",")));
        JSONArray table = new JSONArray(new String(Files.readAllBytes(Paths.get(a[5])), StandardCharsets.UTF_8));
        int n = Apps.synchroniser(api, a[2], ici, etat, table);
        if (a.length > 6) Apps.refuser(etat, a[6]);
        Files.write(f, etat.toString().getBytes(StandardCharsets.UTF_8));
        System.out.print(n);
    }
}
