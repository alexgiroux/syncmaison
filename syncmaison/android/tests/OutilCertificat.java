import io.github.syncmaison.android.*;

import org.json.JSONObject;

/** Jumelage avec un serveur au certificat maison : args = url code empreinte. Affiche l'appareil puis « moi ». */
public class OutilCertificat {
    public static void main(String[] a) throws Exception {
        JSONObject r = new Api(a[0], "", null).attendre(a[2]).appairer(a[1]);
        if (r.has("_ca")) CertificatMaison.definir(r.getString("_ca"));
        System.out.println(r.getString("appareil"));
        System.out.println(new Api(a[0], r.getString("jeton"), null).moi(5000).getString("appareil"));
    }
}
