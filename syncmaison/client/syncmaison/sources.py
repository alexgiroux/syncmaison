"""Apps hors Ubuntu : dépôts APT tiers et fichiers .deb installés à la main.

Sur le PC qui a l'app : on regarde d'où elle vient.
  - d'un dépôt tiers (ex. Zoom, ProtonVPN) : on publie le fichier du dépôt et sa clé ;
  - d'un fichier .deb : on retrouve le .deb (Téléchargements, cache apt) ou on le
    reconstruit avec dpkg-repack, puis on l'envoie sur le serveur (dossier « paquets »).
Sur l'autre PC : on prépare l'installation. Un dépôt n'est ajouté qu'après ta
confirmation, avec son adresse affichée.
"""
from __future__ import annotations
from .langue import T

import base64
import glob
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from .api import Api, Conflit

log = logging.getLogger("syncmaison.sources")
ESPACE = "apps-sources"
DOSSIER_PAQUETS = "paquets"
HOTES_UBUNTU = re.compile(r"https?://([a-z0-9.-]*\.)?(ubuntu\.com|canonical\.com|launchpadcontent\.net)/")
DOSSIERS_CLES = ("/etc/apt/keyrings/", "/usr/share/keyrings/", "/etc/apt/trusted.gpg.d/")
NOM_SUR = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")


def _lancer(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    env = {**os.environ, "LC_ALL": "C"}  # sorties en anglais, faciles à lire pour le programme
    try:
        return subprocess.run(cmd, capture_output=True, text=True, env=env, **kw)
    except (OSError, subprocess.SubprocessError) as e:
        return subprocess.CompletedProcess(cmd, 1, "", str(e))


# --------------------------------------------------------------------------
# Côté PC qui possède l'app
# --------------------------------------------------------------------------
def origine(paquet: str) -> dict:
    """{"type": "ubuntu"} | {"type": "depot", "url": ...} | {"type": "deb", "version": ...}"""
    sortie = _lancer(["apt-cache", "policy", paquet]).stdout
    m = re.search(r"Installed: (\S+)", sortie)
    if not m or m.group(1) == "(none)":
        return {"type": "absent"}
    version = m.group(1)
    urls, dans_version = [], False
    for ligne in sortie.splitlines():
        if re.match(r"^\s+(\*\*\*\s+)?\S+\s+-?\d+$", ligne):  # ligne « version priorité »
            dans_version = ligne.strip().startswith("***")
        elif dans_version:
            m2 = re.search(r"(https?://\S+)", ligne)
            if m2:
                urls.append(m2.group(1))
    if not urls:
        return {"type": "deb", "version": version}
    tiers = [u for u in urls if not HOTES_UBUNTU.match(u)]
    if not tiers:
        return {"type": "ubuntu", "version": version}
    return {"type": "depot", "url": tiers[0], "version": version}


def _fichiers_depot(url: str) -> list[Path]:
    base = url.rstrip("/")
    trouves = []
    for f in glob.glob("/etc/apt/sources.list.d/*.list") + glob.glob("/etc/apt/sources.list.d/*.sources"):
        try:
            if base in Path(f).read_text(errors="ignore"):
                trouves.append(Path(f))
        except OSError:
            pass
    return trouves


def _cles(texte: str) -> list[str]:
    cles = re.findall(r"signed-by=([^\s\]]+)", texte) + re.findall(r"^Signed-By:\s*(/\S+)", texte, re.M)
    return [c for c in cles if c.startswith(DOSSIERS_CLES)]


def _cle_de_signature(url: str) -> bytes | None:
    """Pour un dépôt sans « signed-by » (ancienne méthode, ex. NordVPN) : retrouve
    la clé qui signe son fichier InRelease parmi les trousseaux d'apt, et l'exporte."""
    if not shutil.which("gpg"):
        return None
    prefixe = re.sub(r"^https?://", "", url.rstrip("/")).replace("/", "_")
    releases = glob.glob(f"/var/lib/apt/lists/{prefixe}_dists_*InRelease")
    if not releases:
        return None
    with tempfile.TemporaryDirectory() as home:
        r = _lancer(["gpg", "--homedir", home, "--batch", "--status-fd", "1", "--verify", releases[0]])
        ids = re.findall(r"(?:ERRSIG|NO_PUBKEY) ([0-9A-F]{16})", r.stdout)
        if not ids:
            return None
        trousseaux = (glob.glob("/etc/apt/trusted.gpg.d/*") + glob.glob("/etc/apt/keyrings/*")
                      + glob.glob("/usr/share/keyrings/*") + ["/etc/apt/trusted.gpg"])
        for t in trousseaux:
            if not os.path.isfile(t):
                continue
            liste = _lancer(["gpg", "--homedir", home, "--batch", "--with-colons", "--show-keys", t]).stdout
            if ids[0] in liste:
                _lancer(["gpg", "--homedir", home, "--batch", "--import", t])
                cle = subprocess.run(["gpg", "--homedir", home, "--batch", "--export", ids[0]],
                                     capture_output=True).stdout
                if cle:
                    return cle
    return None


def decrire_depot(url: str) -> dict | None:
    fichiers = _fichiers_depot(url)
    if not fichiers:
        return None
    resultat = {"type": "depot", "url": url, "fichiers": [], "cles": []}
    for f in fichiers:
        texte = f.read_text(errors="ignore")
        cles = _cles(texte)
        if not cles and f.suffix == ".list" and "signed-by" not in texte:
            # Ancienne méthode : la clé est dans un trousseau global. On l'exporte et on
            # réécrit le dépôt avec « signed-by » pour l'autre PC.
            cle = _cle_de_signature(url)
            if cle is None:
                log.warning("Clé du dépôt %s introuvable : il ne sera pas partagé.", url)
                return None
            chemin = f"/etc/apt/keyrings/syncmaison-{re.sub(r'[^A-Za-z0-9]+', '-', f.stem)}.gpg"
            texte = re.sub(r"^(\s*deb(?:-src)?)\s+(?!\[)", rf"\1 [signed-by={chemin}] ", texte, flags=re.M)
            texte = re.sub(r"^(\s*deb(?:-src)?)\s+\[(?![^\]]*signed-by)", rf"\1 [signed-by={chemin} ", texte, flags=re.M)
            resultat["cles"].append({"chemin": chemin, "contenu": base64.b64encode(cle).decode()})
        else:
            for cle in cles:
                try:
                    resultat["cles"].append({"chemin": cle, "contenu": base64.b64encode(Path(cle).read_bytes()).decode()})
                except OSError:
                    log.warning("Clé %s illisible : le dépôt %s ne sera pas partagé.", cle, url)
                    return None
        resultat["fichiers"].append({"nom": f.name, "contenu": "# Ajouté par SyncMaison\n" + texte})
    if not resultat["cles"] and not any("Signed-By:" in f["contenu"] for f in resultat["fichiers"]):
        log.warning("Le dépôt %s n'a pas de clé : il ne sera pas partagé.", url)
        return None
    return resultat


def trouver_deb(paquet: str, version: str | None) -> Path | None:
    """Cherche un .deb de ce paquet : cache apt, puis Téléchargements (synchronisé
    entre les PC !). Avec version=None, prend le plus récent, quelle que soit sa version."""
    if version:
        v = version.replace(":", "%3a")
        for f in glob.glob(f"/var/cache/apt/archives/{paquet}_{v}_*.deb"):
            return Path(f)
    candidats = []
    for d in (Path.home() / T("Téléchargements"), Path.home() / "Downloads"):
        if not d.is_dir():
            continue
        for f in d.rglob("*.deb"):
            r = _lancer(["dpkg-deb", "-f", str(f), "Package", "Version"])
            champs = dict(l.split(": ", 1) for l in r.stdout.splitlines() if ": " in l)
            if champs.get("Package") == paquet and (version is None or champs.get("Version") == version):
                candidats.append(f)
    return max(candidats, key=lambda f: f.stat().st_mtime) if candidats else None


def reconstruire_deb(paquet: str, dossier: Path) -> Path | None:
    """Recrée le .deb à partir de l'app installée (dpkg-repack), en corrigeant au passage
    les défauts fréquents des paquets faits à la main :
    - scripts d'installation sans droit d'exécution (ex. wifiman-desktop) ;
    - fichiers de configuration illisibles sans être administrateur (ex. unifi-endpoint)."""
    if not shutil.which("dpkg-repack") or not shutil.which("fakeroot"):
        return None
    script = r"""
set -e
dpkg-repack --generate "$1" >/dev/null
d=$(ls -d dpkg-repack."$1".* | head -1)
for s in preinst postinst prerm postrm config; do
  [ -f "$d/DEBIAN/$s" ] && chmod 0755 "$d/DEBIAN/$s"
done
if [ -f "$d/DEBIAN/conffiles" ]; then
  while read -r ligne; do
    c="${ligne##* }"
    if [ -e "$d$c" ]; then echo "$ligne"; else echo "fichier ignoré (illisible) : $c" >&2; fi
  done < "$d/DEBIAN/conffiles" > "$d/DEBIAN/conffiles.nouveau"
  mv "$d/DEBIAN/conffiles.nouveau" "$d/DEBIAN/conffiles"
  [ -s "$d/DEBIAN/conffiles" ] || rm "$d/DEBIAN/conffiles"
fi
dpkg-deb --build "$d" . >/dev/null
rm -rf "$d"
"""
    r = _lancer(["fakeroot", "-u", "sh", "-c", script, "repack", paquet], cwd=dossier, timeout=900)
    debs = list(dossier.glob(f"{paquet}_*.deb"))
    if r.returncode != 0 or not debs:
        log.warning("Reconstruction de %s impossible : %s", paquet, r.stderr.strip()[-300:])
        return None
    if "ignoré" in r.stderr:
        log.warning("%s reconstruit sans certains fichiers : %s", paquet, r.stderr.strip()[-300:])
    return debs[0]


def _envoyer_deb(api: Api, paquet: str, version: str) -> str | None:
    """Envoie le .deb du paquet dans « paquets » sur le serveur. Retourne son nom."""
    nom = f"{paquet}_{version.replace(':', '_')}.deb"
    entree = api.entree(DOSSIER_PAQUETS, nom)
    if entree and not entree.get("supprime"):
        return nom  # déjà sur le serveur
    with tempfile.TemporaryDirectory() as tmp:
        deb = trouver_deb(paquet, version) or reconstruire_deb(paquet, Path(tmp))
        if deb is None:
            return None
        from .fichiers import empreinte
        try:
            api.envoyer(DOSSIER_PAQUETS, nom, deb, 0, empreinte(deb), deb.stat().st_mtime)
        except Conflit:
            pass
    return nom


def dependances_hors_depots(paquet: str, vus: set | None = None) -> list[str]:
    """Dépendances installées qui viennent elles aussi d'un .deb (récursif)."""
    vus = vus if vus is not None else {paquet}
    sortie = _lancer(["dpkg-query", "-W", "-f=${Depends}, ${Pre-Depends}", paquet]).stdout
    resultat = []
    for groupe in sortie.split(","):
        for choix in groupe.split("|"):
            nom = choix.strip().split(" ")[0].split(":")[0]
            if not nom or nom in vus:
                continue
            o = origine(nom)
            if o["type"] == "absent":
                continue  # alternative non installée : on essaie la suivante
            vus.add(nom)
            if o["type"] == "deb":
                resultat.append(nom)
                resultat += dependances_hors_depots(nom, vus)
            break
    return resultat


def publier(api: Api, paquet: str, deja: dict) -> dict | None:
    """Publie la source d'une app sur le serveur si elle ne vient pas d'Ubuntu.
    « deja » = {paquet: version publiée}, pour ne pas refaire le travail."""
    o = origine(paquet)
    if o["type"] in ("ubuntu", "absent"):
        return None
    precedent = deja.get(paquet)
    if precedent == o.get("version"):
        return None  # déjà publié pour cette version
    if isinstance(precedent, dict) and precedent.get("version") == o.get("version") \
            and time.time() - precedent.get("echec", 0) < 6 * 3600:
        return None  # échec récent : on réessaiera plus tard
    info = decrire_depot(o["url"]) if o["type"] == "depot" else None
    if info is None:  # .deb installé à la main (ou dépôt introuvable)
        chemin = _envoyer_deb(api, paquet, o["version"])
        if chemin is None:
            log.warning("Pas de .deb trouvé pour %s : il ne pourra pas être installé ailleurs.", paquet)
            deja[paquet] = {"version": o["version"], "echec": time.time()}  # nouvel essai dans 6 h
            return None
        # Ses dépendances qui ne viennent pas non plus d'un dépôt (ex. coolercontrol → coolercontrold).
        dependances = []
        for dep in dependances_hors_depots(paquet):
            c = _envoyer_deb(api, dep, origine(dep)["version"])
            if c is None:
                log.warning("Dépendance %s de %s introuvable.", dep, paquet)
                deja[paquet] = {"version": o["version"], "echec": time.time()}
                return None
            dependances.append(c)
        info = {"type": "deb", "chemin": chemin, "dependances": dependances}
    info["version"] = o["version"]
    existants = api.objets(ESPACE)
    base = existants[paquet]["version"] if paquet in existants else 0
    try:
        api.ecrire_objet(ESPACE, paquet, base, json.dumps(info).encode())
    except Conflit:
        return None
    deja[paquet] = o["version"]
    log.info("Source de %s publiée (%s).", paquet, info["type"])
    return info


# --------------------------------------------------------------------------
# Côté PC qui installe
# --------------------------------------------------------------------------
def dans_depots(paquet: str) -> bool:
    r = _lancer(["apt-cache", "show", "--", paquet])
    return r.returncode == 0 and bool(r.stdout.strip())


def planifier(api: Api, apps: list[dict]) -> list[dict]:
    """Pour chaque app, comment l'installer ici. Ajoute « plan » (et « url » pour un dépôt)."""
    sources = None
    plans = []
    for a in apps:
        p = dict(a)
        if a["source"] not in ("apt", "apt-app") or dans_depots(a["nom"]):
            p["plan"] = "normal"
        else:
            if sources is None:
                try:
                    sources = {k: json.loads(v["contenu"]) for k, v in api.objets(ESPACE).items()}
                except Exception as e:
                    log.warning("Sources d'apps indisponibles : %s", e)
                    sources = {}
            info = sources.get(a["nom"])
            local = trouver_deb(a["nom"], None) if info is None else None
            if local is not None:  # ex. le .deb téléchargé sur l'autre PC, arrivé dans Téléchargements
                p["plan"] = "deb_local"
                p["fichier"] = str(local)
            elif info is None:
                p["plan"] = "introuvable"
            elif info["type"] == "depot" and not info.get("cles") and \
                    not any("Signed-By:" in f["contenu"] for f in info.get("fichiers", [])):
                p["plan"] = "sans_cle"
                p["url"] = info.get("url", "")
            else:
                p["plan"] = info["type"]
                p["info"] = info
                p["url"] = info.get("url", "")
        plans.append(p)
    return plans


def preparer(api: Api, plans: list[dict], dossier: Path) -> tuple[list[str], list[str]]:
    """Prépare les fichiers dans « dossier ». Retourne (arguments pour l'assistant root, erreurs)."""
    args, erreurs = [], []
    for i, p in enumerate(plans):
        if p["plan"] == "normal":
            args.append(f"{'apt' if p['source'] == 'apt-app' else p['source']}:{p['nom']}")
        elif p["plan"] == "depot":
            d = dossier / f"depot{i}"
            d.mkdir()
            manifeste = []
            for f in p["info"]["fichiers"]:
                if NOM_SUR.match(f["nom"]) and f["nom"].endswith((".list", ".sources")):
                    (d / f["nom"]).write_text(f["contenu"])
                    manifeste.append(f"source {f['nom']}")
            for j, c in enumerate(p["info"]["cles"]):
                if c["chemin"].startswith(DOSSIERS_CLES) and NOM_SUR.match(Path(c["chemin"]).name):
                    (d / f"cle{j}").write_bytes(base64.b64decode(c["contenu"]))
                    manifeste.append(f"cle {c['chemin']} cle{j}")
            (d / "manifeste").write_text("\n".join(manifeste) + "\n")
            args.append(f"depot:{d}")
            args.append(f"apt:{p['nom']}")
        elif p["plan"] == "deb_local":
            dest = dossier / Path(p["fichier"]).name
            shutil.copy2(p["fichier"], dest)  # copie : l'administrateur doit pouvoir le lire
            args.append(f"deb:{dest}")
        elif p["plan"] == "deb":
            noms = [p["info"]["chemin"]] + list(p["info"].get("dependances", []))
            try:
                for nom in noms:
                    dest = dossier / nom
                    if not dest.exists():
                        api.telecharger(DOSSIER_PAQUETS, nom, dest)
                    args.append(f"deb:{dest}")
            except Exception as e:
                erreurs.append(T(f"« {p['nom']} » : téléchargement du .deb impossible ({e})."))
        elif p["plan"] == "sans_cle":
            erreurs.append(T(f"« {p['nom']} » : l'autre PC a partagé le dépôt {p['url']} sans sa clé de sécurité. "
                           "Mets SyncMaison à jour sur l'autre PC, attends 5 minutes, puis réessaie."))
        else:
            erreurs.append(T(f"« {p['nom']} » n'est pas dans les dépôts de ce PC, et l'autre PC n'a pas encore "
                           "partagé sa source. Réessaie dans quelques minutes."))
    os.chmod(dossier, 0o755)
    return args, erreurs
