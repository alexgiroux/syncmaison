"""Écrit Langues.java (les fichiers langues/*.json dans le code de l'app). Usage : vers_java.py DOSSIER_SORTIE"""
import json, sys
from pathlib import Path

ICI = Path(__file__).parent
cas = []
for f in sorted(ICI.glob("*.json")):
    texte = json.dumps(json.loads(f.read_text(encoding="utf-8")), ensure_ascii=True, separators=(",", ":"))
    morceaux = [texte[i:i + 20000] for i in range(0, len(texte), 20000)]
    corps = "".join(f".append({json.dumps(m)})" for m in morceaux)
    cas.append(f'            case "{f.stem}": return new StringBuilder(){corps}.toString();')
src = """package io.github.syncmaison.android;

/** Généré par android/langues/vers_java.py : ne pas modifier à la main. */
final class Langues {
    private Langues() {}

    static String json(String code) {
        switch (code) {
%s
            default: return null;
        }
    }
}
""" % "\n".join(cas)
sortie = Path(sys.argv[1]) / "io/github/syncmaison/android"
sortie.mkdir(parents=True, exist_ok=True)
(sortie / "Langues.java").write_text(src, encoding="utf-8")
