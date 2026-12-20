"""Entoure les textes français d'un fichier Java par T.t(...). Usage : envelopper_java.py [--sec] fichier..."""
import json, re, sys

FR = re.compile(r"[A-Za-zÀ-ÿ]{2}")
UI = re.compile(r"(bouton|carte|champ|texte|titre|setText|setTitle|setMessage|setPositiveButton|setNegativeButton|"
                r"setNeutralButton|makeText|setContentTitle|setContentText|setHint|toast|ligne|interrupteur|"
                r"setLabel|setSubtitle|notifier|choix|radio|option|add)\(\s*(?:[\w.]+\s*,\s*)*$")
EXCLU_AVANT = re.compile(r"(case\s+|equals(IgnoreCase)?\(\s*|Log\.\w\([^;]*|getString\(\s*|putString\(\s*|"
                         r"getBoolean\(\s*|putBoolean\(\s*|getInt\(\s*|putInt\(\s*|getLong\(\s*|putLong\(\s*|"
                         r"getStringSet\(\s*|putStringSet\(\s*|@\w+\(\s*|startsWith\(\s*|endsWith\(\s*|contains\(\s*|"
                         r"indexOf\(\s*|split\(\s*|replace(All)?\([^;]*|matches\(\s*|compile\(\s*|optString\(\s*|"
                         r"getJSON\w*\(\s*|opt\w*\(\s*|put\(\s*|has\(\s*|T\.t\(\s*|exec\w*\(\s*|rawQuery\(\s*|"
                         r"query\([^;]*|Uri\.parse\(\s*|new Intent\(\s*|setAction\(\s*|getUserData\(\s*|setUserData\(\s*)$")
CODE = re.compile(r"SELECT |INSERT |CREATE |UPDATE |DELETE |PRAGMA|^\s*[-/.~]|^https?://|%[sd]|\\u|"
                  r"^[\w.-]+\.(py|sh|json|toml|zip|db|apk)$|Content-|application/|text/|BEGIN:|END:|"
                  r"^[A-Z_]+$|android\.|^\w+=|=\?")
SAUTER = {"SyncMaison partage", "ERREUR La phrase secrète n'est pas la même que sur le téléphone.",
          "MM-dd HH:mm:ss.SSS", "yyyy-MM-dd HHmm", " IS NULL", " IS NULL)", "arrêt demandé", "d MMM HH:mm"}


def francais(t, avant):
    if t in SAUTER or CODE.search(t):
        return False
    if re.search(r"[A-Za-zÀ-ÿ]\s+[A-Za-zÀ-ÿ«»(]", t) or re.search(r"[À-ÿ]", t) \
            or re.search(r"[A-Za-zÀ-ÿ]{3}.*[.…!?»]\s*$", t):
        return bool(FR.search(t))
    return bool(UI.search(avant)) and bool(re.fullmatch(r"[A-ZÀ-Ý][a-zà-ÿ-]{2,}…?", t))


def lits(src):
    """(debut, fin, valeur) des chaînes hors commentaires."""
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if src.startswith("//", i):
            i = src.find("\n", i); i = n if i < 0 else i
        elif src.startswith("/*", i):
            i = src.find("*/", i) + 2
        elif c == "'":
            j = i + 1
            while src[j] != "'":
                j += 2 if src[j] == "\\" else 1
            i = j + 1
        elif c == '"':
            j = i + 1
            while src[j] != '"':
                j += 2 if src[j] == "\\" else 1
            yield i, j + 1, src[i + 1:j]
            i = j + 1
        else:
            i += 1


def traiter(chemin, ecrire):
    src = open(chemin, encoding="utf-8").read()
    cibles, cles = [], []
    for d, f, v in lits(src):
        debut_ligne = src.rfind("\n", 0, d) + 1
        avant = src[max(debut_ligne - 200, 0):d]
        avant_l = src[debut_ligne:d]
        apres = src[f:f + 20]
        if re.search(r"static\s+final\s+String\s+\w+\s*=\s*$", avant_l) and " " not in v:
            continue
        if EXCLU_AVANT.search(avant.replace("\n", " ")) or re.match(r"\s*\.(equals|startsWith|endsWith|contains)", apres):
            continue
        if re.match(r"\s*[,)]\s*$", "") and False:
            continue
        valeur = bytes(v, "utf-8").decode("unicode_escape").encode("latin-1").decode("utf-8") if "\\" in v else v
        if not francais(valeur, avant_l):
            continue
        cibles.append((d, f)); cles.append(valeur)
    if ecrire and cibles:
        for d, f in reversed(cibles):
            src = src[:d] + "T.t(" + src[d:f] + ")" + src[f:]
        open(chemin, "w", encoding="utf-8").write(src)
    return cles


if __name__ == "__main__":
    sec = "--sec" in sys.argv
    tout = {}
    for fch in [a for a in sys.argv[1:] if not a.startswith("--")]:
        for c in traiter(fch, not sec):
            tout.setdefault(c, fch.split("/")[-1])
    json.dump(tout, sys.stdout, ensure_ascii=False, indent=0)
