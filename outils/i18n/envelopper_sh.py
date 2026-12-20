"""Entoure les textes français d'un script bash : "texte $X" -> "$(t "texte %s" "$X")". Sortie : clés JSON."""
import json, re, sys

def francais(t):
    t2 = re.sub(r"%s", "", t)
    return (re.search(r"[A-Za-zÀ-ÿ]{2,}\s+[A-Za-zÀ-ÿ«»(]{2,}", t2) or re.search(r"[À-ÿ]", t2)) and not re.search(
        r"_netdev|nofail|^\s*(/|-|\$\()|apt-get|install -|systemctl |chown|chmod|mkdir|cp |sed |python3 -c|\|\s*cut|grep ", t)

def lire_var(s, i):
    """s[i] == '$' ; retourne fin de la référence."""
    if s.startswith("$(", i):
        prof, j = 1, i + 2
        while prof:
            if s[j] == "(":
                prof += 1
            elif s[j] == ")":
                prof -= 1
            elif s[j] == "\\":
                j += 1
            j += 1
        return j
    if s.startswith("${", i):
        return s.index("}", i) + 1
    m = re.match(r"\$([A-Za-z_]\w*|[0-9#?@*$!-])", s[i:])
    return i + m.end() if m else i + 1

def chaines(ligne):
    """(debut, fin, contenu) des chaînes "…" d'une ligne (hors commentaires)."""
    i, n = 0, len(ligne)
    while i < n:
        c = ligne[i]
        if c == "#" and (i == 0 or ligne[i - 1] in " \t;"):
            return
        if c == "'":
            k = ligne.find("'", i + 1)
            if k < 0:
                yield None, None, "OUVERT"
                return
            i = k + 1
            continue
        if c == "\\":
            i += 2
            continue
        if c == '"':
            j = i + 1
            while ligne[j] != '"':
                if ligne[j] == "\\":
                    j += 2
                elif ligne[j] == "$":
                    j = lire_var(ligne, j)
                else:
                    j += 1
            yield i, j + 1, ligne[i + 1:j]
            i = j + 1
            continue
        if c == "$" and ligne.startswith("$(", i):
            i += 2  # on entre dans la sous-commande : ses chaînes sont aussi examinées
            continue
        i += 1

def convertir(contenu):
    morceaux, args, i = [], [], 0
    while i < len(contenu):
        if contenu[i] == "\\":
            morceaux.append(contenu[i:i + 2]); i += 2
        elif contenu[i] == "$":
            j = lire_var(contenu, i)
            if j == i + 1:
                morceaux.append("\\$"); i += 1; continue
            args.append(contenu[i:j]); morceaux.append("%s"); i = j
        elif contenu[i] == "%":
            morceaux.append("%%"); i += 1
        else:
            morceaux.append(contenu[i]); i += 1
    cle = "".join(morceaux)
    return cle, args

def traiter(chemin, ecrire):
    lignes = open(chemin, encoding="utf-8").read().split("\n")
    cles, dans_heredoc, dans_simple = [], None, False
    for n, l in enumerate(lignes):
        if dans_simple:
            if l.count("'") % 2 == 1:
                dans_simple = False
            continue
        if dans_heredoc:
            if l.strip() == dans_heredoc:
                dans_heredoc = None
            continue
        m = re.search(r"<<-?\s*'?(\w+)'?", l)
        if m:
            dans_heredoc = m.group(1)
        if "t()" in l or "grep -v" in l or re.match(r"\s*(local\s+)?[A-Z_]+=\"[^\"]*\"\s*$", l) and not re.search(r"TITRE", l):
            continue
        rempl = []
        for d, f, c in chaines(l):
            if d is None:
                dans_simple = True
                break
            if c.startswith("$(t ") or not francais(c):
                continue
            cle, args = convertir(c)
            # la clé utilise des guillemets doubles : on garde \" et on protège ` 
            cles.append(cle.replace('\\"', '"').replace("\\$", "$").replace("%%", "%"))
            k = cle.replace("`", "\\`")
            rempl.append((d, f, '"$(t "' + k + '"' + "".join(f' "{a}"' for a in args) + ')"'))
        for d, f, r in reversed(rempl):
            l = l[:d] + r + l[f:]
        lignes[n] = l
    if ecrire:
        open(chemin, "w", encoding="utf-8").write("\n".join(lignes))
    return cles

if __name__ == "__main__":
    sec = "--sec" in sys.argv
    tout = []
    for f in [a for a in sys.argv[1:] if not a.startswith("--")]:
        for c in traiter(f, not sec):
            if c not in tout:
                tout.append(c)
    json.dump(tout, sys.stdout, ensure_ascii=False, indent=0)
