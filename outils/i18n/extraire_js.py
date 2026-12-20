"""Liste les textes visibles d'app.js / page.html (pour les catalogues de la Console). Sortie JSON {clé: fichier}."""
import json, re, sys

FR = re.compile(r"[A-Za-zÀ-ÿ]{2}")


def chaines(src):
    """Chaînes JS ; les ${…} des gabarits deviennent {} (récursif)."""
    out = []

    def gabarit(i):
        # src[i] == '`' ; retourne (texte, fin)
        j, buf = i + 1, []
        while src[j] != "`":
            if src[j] == "\\":
                buf.append({"n": "\n", "t": "\t"}.get(src[j + 1], src[j + 1])); j += 2
            elif src.startswith("${", j):
                prof, k = 1, j + 2
                debut = k
                while prof:
                    c = src[k]
                    if c == "`":
                        t, k = gabarit(k); out.append(t); continue
                    if c in "\"'":
                        k = simple(k); continue
                    prof += c == "{"; prof -= c == "}"
                    k += 1
                buf.append("{}"); j = k
            else:
                buf.append(src[j]); j += 1
        return "".join(buf), j + 1

    def simple(i):
        q, j = src[i], i + 1
        buf = []
        while src[j] != q:
            if src[j] == "\\":
                buf.append({"n": "\n", "t": "\t"}.get(src[j + 1], src[j + 1])); j += 2
            else:
                buf.append(src[j]); j += 1
        out.append("".join(buf))
        return j + 1

    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if src.startswith("//", i) and (i == 0 or src[i - 1] != ":"):
            i = src.find("\n", i); i = n if i < 0 else i
        elif src.startswith("/*", i):
            i = src.find("*/", i) + 2
        elif src.startswith("<!--", i):
            i = src.find("-->", i) + 3
        elif c == "`":
            t, i = gabarit(i); out.append(t)
        elif c in "\"'":
            i = simple(i)
        elif c == "/" and re.search(r"[(,=:!&|?]\s*$", src[max(0, i - 5):i]):  # regex
            j = i + 1
            while src[j] != "/":
                j += 2 if src[j] == "\\" else 1
            i = j + 1
        else:
            i += 1
    return out


def morceaux(t):
    for attr in re.findall(r'(?:placeholder|title|aria-label|alt)="([^"{]*(?:\{\}[^"{]*)*)"', t):
        yield attr
    for seg in re.split(r"<[^>]*>", t):
        seg = re.sub(r"\s+", " ", seg).strip()
        if seg:
            yield seg


def francais(t):
    t2 = re.sub(r"\{\}", "", t)
    if not FR.search(t2) or re.search(r"^[\w.#\[\]=\"-]+$", t2) and not re.search(r"[À-ÿ]", t2):
        return re.fullmatch(r"[A-ZÀ-Ý][a-zà-ÿ]{2,}…?", t2) is not None
    if re.fullmatch(r"[^\s]+", t) and re.search(r"[/?#=]", t):
        return False
    return not re.search(r"^/|^https?:|=>|\(\)|;\s*$|^[a-z]+(-[a-z]+)+$|^#|^[\w-]+=\"", t2)


if __name__ == "__main__":
    tout = {}
    for f in sys.argv[1:]:
        src = open(f, encoding="utf-8").read()
        if f.endswith(".html"):
            src = "`" + src.replace("`", "") + "`"
        for c in chaines(src):
            for m in morceaux(c):
                if francais(m):
                    tout.setdefault(m, f.split("/")[-1])
    json.dump(tout, sys.stdout, ensure_ascii=False, indent=0)
