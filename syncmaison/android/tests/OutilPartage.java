import io.github.syncmaison.android.Partage;

import org.json.JSONObject;

import java.net.ServerSocket;
import java.net.Socket;
import java.util.Base64;

/** Outil de test : le protocole de partage de connexion, sur TCP au lieu du Bluetooth. */
public class OutilPartage {
    public static void main(String[] a) throws Exception {
        byte[] cle = Base64.getDecoder().decode(a[2]);
        if (a[0].equals("serveur")) {
            final String reponse = a[3];
            ServerSocket ss = new ServerSocket(Integer.parseInt(a[1]));
            System.out.println("pret");
            System.out.flush();
            Socket s = ss.accept();
            Partage.servir(s.getInputStream(), s.getOutputStream(), cle, new Partage.Action() {
                @Override
                public JSONObject executer(String commande) throws Exception {
                    if (reponse.equals("panne")) throw new IllegalStateException("Shizuku est arrêté");
                    return new JSONObject(reponse).put("commande", commande);
                }
            });
            s.close();
            ss.close();
        } else {
            Socket s = new Socket("127.0.0.1", Integer.parseInt(a[1]));
            try {
                System.out.println(Partage.demander(s.getInputStream(), s.getOutputStream(), cle, a[3]));
            } catch (Exception e) {
                System.out.println("ERREUR " + e.getMessage());
            }
            s.close();
        }
    }
}
