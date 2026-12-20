import io.github.syncmaison.android.dav.*;

import android.content.ContentValues;
import android.provider.CalendarContract.Events;

import org.json.JSONArray;
import org.json.JSONObject;

import java.nio.file.Files;
import java.nio.file.Paths;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

/** Outils de test du client CardDAV/CalDAV, sur la JVM, contre un vrai Radicale. */
public class OutilDav {
    /** Côté « appareil » simulé : les fiches sont gardées en mémoire, dans un fichier JSON entre deux appels. */
    static class Faux implements Synchro.Local {
        final JSONObject etat;

        Faux(JSONObject etat) {
            this.etat = etat;
        }

        JSONObject fiches() throws Exception {
            if (!etat.has("fiches")) etat.put("fiches", new JSONObject());
            return etat.getJSONObject("fiches");
        }

        public List<Synchro.FicheLocale> lister() throws Exception {
            List<Synchro.FicheLocale> l = new ArrayList<>();
            JSONObject f = fiches();
            for (java.util.Iterator<String> it = f.keys(); it.hasNext(); ) {
                String id = it.next();
                JSONObject x = f.getJSONObject(id);
                l.add(new Synchro.FicheLocale(Long.parseLong(id), x.optString("url", null), x.optString("etag", null),
                        x.optBoolean("modifiee"), x.optBoolean("supprimee")));
            }
            return l;
        }

        public String exporter(Synchro.FicheLocale f) throws Exception {
            return fiches().getJSONObject(Long.toString(f.id)).getString("donnees");
        }

        public void creer(Dav.Fiche f) throws Exception {
            long id = etat.optLong("prochain", 1);
            etat.put("prochain", id + 1);
            fiches().put(Long.toString(id), new JSONObject().put("url", f.url).put("etag", f.etag).put("donnees", f.donnees));
        }

        public void remplacer(Synchro.FicheLocale l, Dav.Fiche f) throws Exception {
            fiches().put(Long.toString(l.id), new JSONObject().put("url", f.url).put("etag", f.etag).put("donnees", f.donnees));
        }

        public void effacer(Synchro.FicheLocale l) throws Exception {
            fiches().remove(Long.toString(l.id));
        }

        public void envoyee(Synchro.FicheLocale l, String url, String etag, String donnees) throws Exception {
            JSONObject x = fiches().getJSONObject(Long.toString(l.id));
            x.put("url", url).put("etag", etag).put("donnees", donnees).put("modifiee", false);
        }
    }

    public static void main(String[] a) throws Exception {
        switch (a[0]) {
            case "collections": {  // url user mdp
                JSONArray r = new JSONArray();
                for (Dav.Carnet c : new Dav(a[1], a[2], a[3]).collections())
                    r.put(new JSONObject().put("url", c.url).put("genre", c.genre.name()).put("nom", c.nom)
                            .put("couleur", c.couleur == null ? "" : c.couleur).put("evenements", c.evenements));
                System.out.print(r);
                break;
            }
            case "synchro": {  // url user mdp urlCarnet genre fichierEtat
                Dav dav = new Dav(a[1], a[2], a[3]);
                Dav.Carnet carnet = null;
                for (Dav.Carnet c : dav.collections()) if (c.url.equals(a[4])) carnet = c;
                String etatTexte = new String(Files.readAllBytes(Paths.get(a[6])), StandardCharsets.UTF_8);
                JSONObject etat = new JSONObject(etatTexte.isEmpty() ? "{}" : etatTexte);
                Synchro.Bilan b = new Synchro.Bilan();
                String ctag = Synchro.synchroniser(dav, carnet, new Faux(etat), etat.optString("ctag", null), b);
                etat.put("ctag", ctag);
                Files.write(Paths.get(a[6]), etat.toString().getBytes(StandardCharsets.UTF_8));
                System.out.print(new JSONObject().put("recues", b.recues).put("envoyees", b.envoyees)
                        .put("effacees", b.effacees).put("conflits", b.conflits).put("erreurs", b.erreurs)
                        .put("erreur", b.derniereErreur == null ? "" : b.derniereErreur));
                break;
            }
            case "vcard": {  // fichier : vCard -> lignes Android -> vCard
                String v = new String(Files.readAllBytes(Paths.get(a[1])), StandardCharsets.UTF_8);
                List<ContentValues> l = Contacts.lignes(Composant.lire(v));
                JSONArray lignes = new JSONArray();
                for (ContentValues c : l) {
                    JSONObject o = new JSONObject();
                    for (String k : new TreeMap<>(cles(c)).keySet())
                        o.put(k, c.get(k) instanceof byte[] ? "octets:" + ((byte[]) c.get(k)).length : c.get(k));
                    lignes.put(o);
                }
                // Simule une modif sur l'appareil : nouveau numéro de téléphone.
                if (a.length > 2) {
                    ContentValues t = new ContentValues();
                    t.put("mimetype", "vnd.android.cursor.item/phone_v2");
                    t.put("data1", a[2]);
                    t.put("data2", 2);
                    l.add(t);
                }
                System.out.print(new JSONObject().put("lignes", lignes).put("vcard", Contacts.vcard(v, null, l)));
                break;
            }
            case "ics": {  // fichier [nouveauTitre] : .ics -> colonnes Android -> .ics
                String v = new String(Files.readAllBytes(Paths.get(a[1])), StandardCharsets.UTF_8);
                Composant cal = Composant.lire(v);
                Composant ev = null;
                for (Composant e : cal.enfants("VEVENT")) if (e.prop("RECURRENCE-ID") == null) ev = e;
                ContentValues m = Agenda.valeurs(ev, false);
                List<Integer> rappels = Agenda.minutesRappels(ev, m);
                if (a.length > 2) m.put(Events.TITLE, a[2]);
                JSONObject cols = new JSONObject();
                for (String k : new TreeMap<>(cles(m)).keySet()) cols.put(k, m.get(k) == null ? JSONObject.NULL : m.get(k));
                System.out.print(new JSONObject().put("colonnes", cols).put("rappels", new JSONArray(rappels))
                        .put("ics", Agenda.ics(v, m, rappels, new ArrayList<ContentValues>())));
                break;
            }
            case "import": {  // dtstart dtend rrule journee : colonnes copiées d'un événement de l'appareil
                android.database.MatrixCursor c = new android.database.MatrixCursor(
                        io.github.syncmaison.android.dav.Importer.COLONNES);
                Object[] l = new Object[io.github.syncmaison.android.dav.Importer.COLONNES.length];
                l[0] = 5L; l[1] = 2L; l[2] = "Souper"; l[5] = Long.parseLong(a[1]);
                l[6] = a[2].isEmpty() ? null : Long.parseLong(a[2]); l[7] = null; l[8] = Long.parseLong(a[4]);
                l[9] = "America/Toronto"; l[11] = a[3].isEmpty() ? null : a[3]; l[17] = 1L;
                c.addRow(l);
                c.moveToFirst();
                ContentValues v = io.github.syncmaison.android.dav.Importer.valeurs(c, 9);
                JSONObject o = new JSONObject();
                for (String k : v.keySet()) o.put(k, v.get(k));
                o.put("cle_tel", io.github.syncmaison.android.dav.Importer.cle(
                        "vnd.android.cursor.item/phone_v2", "+1 (514) 555-1234"));
                System.out.print(o.toString());
                break;
            }
            case "ics-neuf": {  // tz debutMs finMs rrule titre : événement créé sur l'appareil
                ContentValues m = new ContentValues();
                m.put(Events.TITLE, a[5]);
                m.put(Events.EVENT_TIMEZONE, a[1]);
                m.put(Events.DTSTART, Long.parseLong(a[2]));
                if (a[4].isEmpty()) m.put(Events.DTEND, Long.parseLong(a[3]));
                else {
                    m.put(Events.RRULE, a[4]);
                    m.put(Events.DURATION, "P" + ((Long.parseLong(a[3]) - Long.parseLong(a[2])) / 1000) + "S");
                }
                List<Integer> r = new ArrayList<>();
                r.add(10);
                System.out.print(Agenda.ics(null, m, r, new ArrayList<ContentValues>()));
                break;
            }
            default:
                throw new IllegalArgumentException(a[0]);
        }
    }

    static Map<String, Object> cles(ContentValues c) {
        Map<String, Object> m = new TreeMap<>();
        for (String k : c.keySet()) m.put(k, c.get(k));
        return m;
    }
}
