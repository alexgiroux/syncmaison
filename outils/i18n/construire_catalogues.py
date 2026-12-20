import json, glob
from pathlib import Path
ICI = Path(__file__).parent
cles = json.load(open(ICI / "toutes_cles.json"))
liste = list(cles)
maitre = {}
def dec(s): return s.replace("\\n", "\n")
for f in sorted(glob.glob(str(ICI / "trad/*.tsv"))):
    for ligne in open(f, encoding="utf-8").read().split("\n"):
        if not ligne.strip():
            continue
        p = ligne.split("\t")
        if p[0] == "X":
            fr, en, es = p[1], p[2], p[3]
            comps = ["pc", "android", "console"]
        else:
            i = int(p[0]); fr = liste[i]; en, es = p[1], p[2]
            comps = cles[fr]
        maitre[fr] = {"en": dec(en), "es": dec(es), "comps": comps}
manque = [k for k in liste if k not in maitre]
print("sans traduction :", len(manque), manque[:5])
json.dump({k: {"en": v["en"], "es": v["es"]} for k, v in maitre.items()},
          open(ICI / "traductions.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
cibles = {"pc": "/home/user/syncmaison/client/syncmaison/langues", "android": "/home/user/syncmaison/android/langues",
          "console": "/home/user/pa/langues"}
for comp, dossier in cibles.items():
    Path(dossier).mkdir(exist_ok=True)
    for lg in ("en", "es"):
        d = {k: v[lg] for k, v in maitre.items() if comp in v["comps"] and v[lg]}
        # vérifie le nombre de {}
        for k, t in d.items():
            import re
            if k.count("{}") != len(re.findall(r"\{\d*\}", t)):
                print("ATTENTION {}", comp, lg, repr(k), repr(t))
        Path(dossier, f"{lg}.json").write_text(json.dumps(d, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print(comp, lg, len(d))
