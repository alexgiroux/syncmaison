package io.github.syncmaison.android;

import org.json.JSONObject;

import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.Iterator;

/**
 * Pour les tests (JVM) : le chiffrement complet du téléphone face au serveur et aux PC.
 * args : commande url jeton trousseau.json appareil [autres]
 *   demander | recuperer | approuver | refuser | activer UTILISATEUR | secours UTILISATEUR CLE
 *   cle-dossier DOSSIER | migrer DOSSIER 1|0 TMP | lieux DONNEES LAT LON | tri DONNEES MODE DCIM VIDEOS LAT LON
 */
public final class OutilProfil {
    static Profil.Trousseau trousseau(final File f) throws Exception {
        final JSONObject j = f.exists() ? new JSONObject(new String(Files.readAllBytes(f.toPath()), StandardCharsets.UTF_8))
                : new JSONObject();
        return new Profil.Trousseau() {
            public byte[] lire(String nom) {
                return j.has(nom) ? Coffre.deb64(j.optString(nom)) : null;
            }

            public void garder(String nom, byte[] v) {
                try {
                    j.put(nom, Coffre.b64(v));
                    Files.write(f.toPath(), j.toString().getBytes(StandardCharsets.UTF_8));
                } catch (Exception e) {
                    throw new RuntimeException(e);
                }
            }
        };
    }

    static String lire(String chemin) throws Exception {
        return new String(Files.readAllBytes(new File(chemin).toPath()), StandardCharsets.UTF_8);
    }

    public static void main(String[] a) throws Exception {
        Coffre.scryptN = 1 << 12;
        Profil.scryptN = 1 << 12;
        String c = a[0];
        if (c.equals("lieux") || c.equals("tri")) {
            final File d = new File(a[1]);
            final Lieux l = new Lieux(new java.io.FileInputStream(new File(d, "lieux.csv.gz")),
                    lire(new File(d, "pays_fr.json").getPath()), lire(new File(d, "regions_fr.json").getPath()));
            if (c.equals("lieux")) {
                String[] r = l.trouver(Double.parseDouble(a[2]), Double.parseDouble(a[3]));
                System.out.println(r == null ? "aucun" : r[0] + "|" + r[1]);
                return;
            }
            final double[] pos = {Double.parseDouble(a[5]), Double.parseDouble(a[6])};
            TriLocal.attente = 0;
            java.util.List<String> ch = TriLocal.trier(java.util.Collections.singletonList(new File(a[3])),
                    a[4].equals("-") ? null : new File(a[4]), a[2], new TriLocal.Position() {
                        public double[] lire(File photo) {
                            return photo.getName().contains("gps") ? pos : null;
                        }
                    }, new TriLocal.FournisseurLieux() {
                        public Lieux lieux() {
                            return l;
                        }
                    }, System.currentTimeMillis());
            System.out.println(ch.size() / 2);
            return;
        }
        Api api = new Api(a[1], a[2], "");
        api.choisir();
        Profil.Trousseau t = trousseau(new File(a[3]));
        String moi = a[4];
        switch (c) {
            case "demander":
                System.out.println(Profil.demanderAcces(api, t, moi));
                break;
            case "recuperer": {
                byte[] k = Profil.recupererAcces(api, t, moi);
                System.out.println(k == null ? "aucune" : Coffre.b64(k));
                break;
            }
            case "approuver":
            case "refuser": {
                byte[] k = t.lire(Profil.NOM_CLE);
                for (Profil.Demande d : Profil.demandes(api, moi)) {
                    Profil.repondre(api, k, d, c.equals("approuver"));
                    System.out.println(d.appareil + "|" + d.code);
                }
                break;
            }
            case "activer":
                System.out.println(Profil.activer(api, t, a[5]));
                break;
            case "secours":
                System.out.println(Coffre.b64(Profil.ouvrirAvecSecours(api, t, a[6], a[5])));
                break;
            case "cle-dossier":
                System.out.println(Coffre.b64(Profil.cleDossier(t.lire(Profil.NOM_CLE), a[5])));
                break;
            case "migrer": {
                int[] r = Profil.migrer(api, t.lire(Profil.NOM_CLE), a[5], a[6].equals("1"), new File(a[7]));
                System.out.println(r[0] + " " + r[1]);
                break;
            }
            default:
                throw new IllegalArgumentException(c);
        }
    }
}
