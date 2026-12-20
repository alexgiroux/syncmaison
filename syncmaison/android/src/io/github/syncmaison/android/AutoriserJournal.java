package io.github.syncmaison.android;

import android.accessibilityservice.AccessibilityService;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;

import java.util.List;
import java.util.Locale;

/**
 * Touche « Autoriser l'accès unique » dans la fenêtre d'Android qui demande l'accès au journal pour
 * SyncMaison (et seulement pour SyncMaison, seulement juste après que SyncMaison l'a demandé).
 * Ne reçoit que les fenêtres de com.android.systemui (voir res/xml/accessibilite.xml).
 */
public class AutoriserJournal extends AccessibilityService {
    static final String ID_TITRE = "com.android.systemui:id/log_access_dialog_title";
    static final String ID_AUTORISER = "com.android.systemui:id/log_access_dialog_allow_button";

    @Override
    public void onAccessibilityEvent(AccessibilityEvent e) {
        if (System.currentTimeMillis() - ServicePressePapier.demandeJournal > 120000) return;
        AccessibilityNodeInfo racine = getRootInActiveWindow();
        if (racine == null) return;
        String nom = getApplicationInfo().loadLabel(getPackageManager()).toString();
        // 1. La fenêtre d'Android d'origine (identifiants connus).
        List<AccessibilityNodeInfo> titres = racine.findAccessibilityNodeInfosByViewId(ID_TITRE);
        List<AccessibilityNodeInfo> boutons = racine.findAccessibilityNodeInfosByViewId(ID_AUTORISER);
        if (!titres.isEmpty() && !boutons.isEmpty()) {
            CharSequence t = titres.get(0).getText();
            if (t != null && t.toString().contains(nom)) cliquer(boutons.get(0));
            return;
        }
        // 2. Fenêtre redessinée par le fabricant : on cherche le nom de l'app et le bouton « accès unique ».
        if (racine.findAccessibilityNodeInfosByText(nom).isEmpty()) return;
        for (String mot : new String[]{"accès unique", "one-time", "une fois"}) {
            for (AccessibilityNodeInfo n : racine.findAccessibilityNodeInfosByText(mot)) {
                CharSequence t = n.getText();
                if (t != null && t.toString().toLowerCase(Locale.ROOT).contains(mot) && n.isClickable()) {
                    cliquer(n);
                    return;
                }
            }
        }
    }

    private void cliquer(AccessibilityNodeInfo n) {
        if (n.performAction(AccessibilityNodeInfo.ACTION_CLICK)) ServicePressePapier.demandeJournal = 0;
    }

    @Override
    public void onInterrupt() {
    }
}
