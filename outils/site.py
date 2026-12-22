"""Construit la page web (docs/index.html, GitHub Pages) à partir des trois README.
Usage : python3 outils/site.py   (demande le paquet « markdown » : pip install markdown)"""
import html
import re
from pathlib import Path

import markdown

RACINE = Path(__file__).resolve().parent.parent
LANGUES = [("fr", "README.fr.md", "Français"), ("en", "README.md", "English"), ("es", "README.es.md", "Español")]
TITRES = {"fr": "SyncMaison : votre propre nuage à la maison, sans abonnement, vos données restent chez vous",
          "en": "SyncMaison: your own cloud at home. No subscription, your data stays in your home",
          "es": "SyncMaison: tu propia nube en casa, sin suscripción, tus datos se quedan en tu casa"}

def ancre_github(texte, _sep="-"):
    """Même ancre que GitHub (« Étape 1 — Le serveur » -> « étape-1--le-serveur »)."""
    return re.sub(r"[^\w\- ]", "", texte.strip().lower()).replace(" ", "-")


sections = []
for code, fichier, nom in LANGUES:
    md = (RACINE / fichier).read_text(encoding="utf-8")
    md = re.sub(r"^\*\*.*·.*\*\*\n", "", md, count=1, flags=re.M)          # ligne des langues
    md = re.sub(r"^🌐 .*\n", "", md, flags=re.M)                            # lien vers cette page
    corps = markdown.markdown(md, extensions=["tables", "fenced_code", "toc"],
                              extension_configs={"toc": {"slugify": ancre_github}})
    # liens relatifs du dépôt -> GitHub
    corps = re.sub(r'href="(?!https?://|#)([^"]+)"', r'href="https://github.com/alexgiroux/syncmaison/blob/main/\1"', corps)
    sections.append(f'<article lang="{code}" id="{code}" hidden>\n{corps}\n</article>')

boutons = "".join(f'<button data-l="{c}">{n}</button>' for c, _, n in LANGUES)
page = f"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SyncMaison</title>
<meta name="description" content="{html.escape(TITRES['en'])}">
<link rel="icon" href="icone.svg">
<style>
:root {{ --fond:#fafafb; --carte:#fff; --texte:#1e1e22; --discret:#6e6e76; --accent:#3584e4; --bord:rgba(0,0,0,.08); }}
@media (prefers-color-scheme: dark) {{ :root {{ --fond:#1e1e20; --carte:#2a2a2e; --texte:#f2f2f4; --discret:#a0a0a8; --accent:#78aeed; --bord:rgba(255,255,255,.1); }} }}
* {{ box-sizing: border-box; }}
body {{ margin:0; font:16px/1.6 system-ui, "Cantarell", sans-serif; background:var(--fond); color:var(--texte); }}
header {{ position:sticky; top:0; display:flex; gap:12px; align-items:center; justify-content:space-between; padding:10px 20px;
         background:var(--carte); border-bottom:1px solid var(--bord); z-index:1; }}
header b {{ display:flex; gap:10px; align-items:center; font-size:18px; }}
header button {{ font:inherit; border:1px solid var(--bord); background:none; color:inherit; padding:4px 12px; border-radius:20px; cursor:pointer; }}
header a.don {{ margin-left:8px; text-decoration:none; background:#ff5e5b; color:#fff; padding:5px 12px; border-radius:20px; }}
header button.actif {{ background:var(--accent); color:#fff; border-color:var(--accent); }}
main {{ max-width:960px; margin:0 auto; padding:10px 20px 60px; }}
h1 {{ font-size:40px; margin:30px 0 10px; }} h2 {{ margin-top:48px; border-bottom:1px solid var(--bord); padding-bottom:6px; }}
a {{ color:var(--accent); }}
table {{ border-collapse:collapse; width:100%; background:var(--carte); border-radius:12px; overflow:hidden; box-shadow:0 0 0 1px var(--bord); }}
td, th {{ padding:8px 12px; border-bottom:1px solid var(--bord); text-align:left; vertical-align:top; }}
pre {{ background:#1e1e22; color:#f2f2f4; padding:14px 16px; border-radius:10px; overflow-x:auto; }}
code {{ font-family:ui-monospace, "Source Code Pro", monospace; font-size:.92em; }}
:not(pre) > code {{ background:var(--bord); padding:1px 5px; border-radius:5px; }}
blockquote {{ margin:16px 0; padding:8px 16px; border-left:4px solid var(--accent); background:var(--carte); border-radius:0 10px 10px 0; }}
</style>
</head>
<body>
<header><b><img src="icone.svg" alt="" width="28" height="28"> SyncMaison</b><nav>{boutons} <a class="don" href="https://ko-fi.com/alexgiroux">☕ Don</a></nav></header>
<main>
{chr(10).join(sections)}
</main>
<script>
const dispo = ["fr", "en", "es"];
function montrer(l) {{
  for (const a of document.querySelectorAll("article")) a.hidden = a.lang !== l;
  for (const b of document.querySelectorAll("header button")) b.classList.toggle("actif", b.dataset.l === l);
  document.documentElement.lang = l;
  localStorage.setItem("langue", l);
}}
for (const b of document.querySelectorAll("header button")) b.addEventListener("click", () => montrer(b.dataset.l));
const voulu = (location.hash.slice(1) || localStorage.getItem("langue") || (navigator.language || "en").slice(0, 2)).toLowerCase();
montrer(dispo.includes(voulu) ? voulu : "en");
</script>
</body>
</html>
"""
(RACINE / "docs").mkdir(exist_ok=True)
(RACINE / "docs" / "index.html").write_text(page, encoding="utf-8")
print("docs/index.html")
