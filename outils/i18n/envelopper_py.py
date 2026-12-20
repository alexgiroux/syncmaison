"""Entoure les textes français d'un fichier Python par T(...). Usage : envelopper_py.py [--sec] fichier..."""
import ast, json, re, sys

FR = re.compile(r"[A-Za-zÀ-ÿ]{2}")
EXCLU_FONCS = {"run", "Popen", "check_output", "check_call", "call", "compile", "match", "search", "sub", "fullmatch",
               "execute", "executemany", "executescript", "getLogger", "debug", "info", "warning", "exception",
               "startswith", "endswith", "split", "rsplit", "replace", "join", "strftime", "strptime", "encode",
               "decode", "T", "_", "getattr", "hasattr", "setattr", "spawn", "Variant", "call_sync", "new_tuple",
               "add_argument_group", "add_parser", "environ", "lookup", "set_property", "get_value", "get_string",
               "set_string", "set_boolean", "connect", "load_from_data", "add_css_class", "remove_css_class",
               "__new__", "Path", "open", "index", "find", "count", "strip", "rstrip", "lstrip", "isoformat",
               "TemporaryDirectory", "mkdtemp", "glob", "rglob", "sha256", "md5"}
GARDER_KW = {"title", "description", "label", "subtitle", "text", "body", "heading", "placeholder_text",
             "tooltip_text", "help", "message", "secondary_text", "button_label", "description_", "titre", "texte",
             "detail", "erreur", "default_text"}
CODE = re.compile(r"SELECT |INSERT |CREATE |UPDATE |DELETE |PRAGMA|\[Desktop|org\.gnome|org\.freedesktop|gsettings|"
                  r"^\s*[-/.~]|^https?://|%s|\\x|<\?xml|^[\w.-]+\.(py|sh|json|toml|zip|db)$|^\s*\w+\s*=\s*\{|Content-|"
                  r"application/|text/|\{0\}")


SAUTER = {"Téléphone - {}", "ajouté", "retiré", "apt-app:", "cle {} cle{}"}


def francais(t):
    if t in SAUTER or t.lstrip().startswith(("#", "set -e")) or re.search(r"^[\w-]+:\{\}$", t):
        return False
    t2 = re.sub(r"\{[^{}]*\}", "", t)
    return bool(FR.search(t2)) and (re.search(r"[A-Za-zÀ-ÿ]\s+[A-Za-zÀ-ÿ«»(]", t2) or re.search(r"[À-ÿ]", t2)
                                     or re.search(r"[A-Za-zÀ-ÿ]{3}.*[.…!?»]\s*$", t2)) and not CODE.search(t)


def cle_fstring(n, src):
    morceaux = []
    for v in n.values:
        if isinstance(v, ast.Constant):
            morceaux.append(v.value)
        else:
            morceaux.append("{}")
    return "".join(morceaux)


def nom_func(c):
    f = c.func
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""


def traiter(chemin, ecrire=True):
    src = open(chemin, encoding="utf-8").read()
    arbre = ast.parse(src)
    parents = {}
    for p in ast.walk(arbre):
        for e in ast.iter_child_nodes(p):
            parents[e] = p
    docs = set()
    for p in ast.walk(arbre):
        if isinstance(p, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and p.body \
                and isinstance(p.body[0], ast.Expr) and isinstance(p.body[0].value, ast.Constant):
            docs.add(p.body[0].value)
    cibles, cles = [], []
    for n in ast.walk(arbre):
        pk = parents.get(n)
        mot_kw = isinstance(pk, ast.keyword) and pk.arg in GARDER_KW and isinstance(n, ast.Constant) \
            and isinstance(n.value, str) and re.fullmatch(r"[A-ZÀ-Ý][a-zà-ÿ]{2,}…?", n.value) and n.value not in SAUTER
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            if n in docs or isinstance(pk, ast.JoinedStr) or not (mot_kw or francais(n.value)):
                continue
            cle = n.value
        elif isinstance(n, ast.JoinedStr):
            cle = cle_fstring(n, src)
            if not francais(cle):
                continue
        else:
            continue
        p = parents.get(n)
        if isinstance(p, ast.FormattedValue):
            continue
        if isinstance(p, ast.Dict) and n in p.keys:
            continue
        if isinstance(p, (ast.Compare, ast.Subscript, ast.Assert)):
            continue
        if isinstance(p, ast.keyword) and p.arg not in GARDER_KW:
            continue
        if isinstance(p, ast.keyword):
            p = parents.get(p)
        # remonter les listes/tuples jusqu'à l'appel
        q = p
        while isinstance(q, (ast.List, ast.Tuple, ast.Starred)):
            q = parents.get(q)
        if isinstance(q, ast.Call) and nom_func(q) in EXCLU_FONCS:
            continue
        if isinstance(p, ast.Call) and isinstance(p.func, ast.Attribute) and p.func.value is n:
            # "texte".format(...) : on traduit le gabarit
            pass
        cibles.append(n)
        cles.append(cle)
    if ecrire and cibles:
        lignes = src.splitlines(keepends=True)
        decal = [0]
        for l in lignes:
            decal.append(decal[-1] + len(l.encode("utf-8")))
        b = src.encode("utf-8")
        pos = sorted(((decal[n.lineno - 1] + n.col_offset, decal[n.end_lineno - 1] + n.end_col_offset) for n in cibles),
                     reverse=True)
        for d, f in pos:
            b = b[:d] + b"T(" + b[d:f] + b")" + b[f:]
        texte = b.decode("utf-8")
        imp = IMPORT + "\n"
        if imp not in texte:
            l = texte.splitlines(keepends=True)
            i = next((k + 1 for k, x in enumerate(l) if x.startswith("from __future__")), None)
            if i is None:
                i = arbre.body[0].end_lineno if docs and arbre.body and arbre.body[0].value in docs else 0
            l.insert(i, imp)
            texte = "".join(l)
        open(chemin, "w", encoding="utf-8").write(texte)
    return cles


IMPORT = "from .langue import T"

if __name__ == "__main__":
    for a in sys.argv:
        if a.startswith("--import="):
            IMPORT = a[9:]
    sec = "--sec" in sys.argv
    tout = {}
    for f in [a for a in sys.argv[1:] if not a.startswith("--")]:
        for c in traiter(f, not sec):
            tout.setdefault(c, f)
    json.dump(tout, sys.stdout, ensure_ascii=False, indent=0)
