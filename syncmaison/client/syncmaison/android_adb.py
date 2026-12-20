"""Donne au téléphone / à la tablette la permission du presse-papier automatique, par ADB (une seule fois)."""
from __future__ import annotations
from .langue import T

import shutil
import subprocess

PAQUET = "io.github.syncmaison.android"
COMMANDES = [
    ["shell", "pm", "grant", PAQUET, "android.permission.READ_LOGS"],
    ["shell", "appops", "set", PAQUET, "SYSTEM_ALERT_WINDOW", "allow"],
    ["shell", "am", "force-stop", PAQUET],
]
SERVICE_ACCESSIBILITE = PAQUET + "/.AutoriserJournal"


def activer_accessibilite(adb: str, serie: str, lancer=subprocess.run) -> bool:
    """Active le petit service qui accepte tout seul l'accès au journal après un redémarrage."""
    def sh(*c):
        return lancer([adb, "-s", serie, "shell", *c], capture_output=True, text=True, timeout=30)
    sh("appops", "set", PAQUET, "ACCESS_RESTRICTED_SETTINGS", "allow")  # app installée hors Play Store
    actuels = sh("settings", "get", "secure", "enabled_accessibility_services").stdout.strip()
    liste = [x for x in actuels.split(":") if x and x != "null"]
    if SERVICE_ACCESSIBILITE not in liste:
        liste.append(SERVICE_ACCESSIBILITE)
    r = sh("settings", "put", "secure", "enabled_accessibility_services", ":".join(liste))
    sh("settings", "put", "secure", "accessibility_enabled", "1")
    return r.returncode == 0


def appareils(adb: str, lancer=subprocess.run) -> list[tuple[str, str]]:
    r = lancer([adb, "devices", "-l"], capture_output=True, text=True, timeout=20)
    sortie = []
    for ligne in r.stdout.splitlines()[1:]:
        morceaux = ligne.split()
        if len(morceaux) >= 2:
            modele = next((m.split(":", 1)[1] for m in morceaux if m.startswith("model:")), morceaux[0])
            sortie.append((morceaux[0], morceaux[1] if morceaux[1] != "device" else modele))
    return sortie


def main(lancer=subprocess.run, quel=shutil.which) -> int:
    adb = quel("adb")
    if not adb:
        print(T("ADB n'est pas installé. Installe-le avec :\n  sudo apt install adb\npuis relance cette commande."))
        return 1
    liste = appareils(adb, lancer)
    prets = [(s, m) for s, m in liste if m not in ("unauthorized", "offline", "no", "authorizing")]
    if not liste:
        print(T("Aucun appareil trouvé. Branche le téléphone (ou la tablette) en USB et active :\n"
              "  Paramètres > À propos du téléphone > Informations sur le logiciel > touche 7 fois « Numéro de version »\n"
              "  puis Paramètres > Options de développement > Débogage USB."))
        return 1
    if not prets:
        print(T("Sur l'appareil, accepte la fenêtre « Autoriser le débogage USB ? », puis relance la commande."))
        return 1
    ok = True
    for serie, modele in prets:
        print(f"→ {modele} ({serie})")
        for c in COMMANDES:
            r = lancer([adb, "-s", serie, *c], capture_output=True, text=True, timeout=30)
            if r.returncode != 0 or "Exception" in (r.stdout + r.stderr):
                ok = False
                print("  ✗", " ".join(c[1:]), "\n   ", (r.stderr or r.stdout).strip())
                if "Unknown package" in (r.stderr + r.stdout) or "not installed" in (r.stderr + r.stdout):
                    print(T("    Installe d'abord SyncMaison 1.11 ou plus sur cet appareil."))
                break
        else:
            print(T("  ✓ Permission donnée."))
            if activer_accessibilite(adb, serie, lancer):
                print(T("  ✓ Accès au journal accepté tout seul après un redémarrage (Accessibilité >"
                      " SyncMaison : autoriser le journal)."))
            print(T("  Ouvre SyncMaison sur l'appareil une fois."))
    if ok:
        print(T("Tu peux débrancher et désactiver le débogage USB : la permission reste."))
    return 0 if ok else 1
