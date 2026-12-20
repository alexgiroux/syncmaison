#!/bin/bash
# Chiffre le dossier de SyncMaison sur le NAS avec gocryptfs (chiffrement « au repos »).
#
#   sudo /opt/syncmaison/chiffrer-nas.sh          (questions à l'écran)
#   sudo /opt/syncmaison/chiffrer-nas.sh --oui    (sans questions : utilisé par la Console Pi)
#   sudo /opt/syncmaison/chiffrer-nas.sh --etat   (affiche l'état)
#
# Sur le NAS, il ne reste que des fichiers chiffrés (noms compris) dans « .<dossier>-chiffre ».
# Le Pi les déchiffre au vol et les montre au même endroit qu'avant : SyncMaison, Plex, Immich…
# continuent de fonctionner sans rien changer. Si quelqu'un vole le NAS ou ses disques, il ne
# peut rien lire. La clé est gardée sur le Pi (/etc/syncmaison/nas.cle, lisible par root seulement).
#
# Rien n'est effacé : l'ancien dossier en clair est renommé « <dossier>.avant-chiffrement ».
# Tu le supprimes toi-même quand tout fonctionne.
set -euo pipefail
. "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/langue.sh"

ETC="${SYNCMAISON_ETC:-/etc/syncmaison}"
CONF="$ETC/serveur.toml"
CLE="$ETC/nas.cle"
MAITRE="$ETC/nas-cle-maitre.txt"
UNITE=syncmaison-nas-chiffre.service
OUI=0; ETAT=0
for a in "$@"; do case "$a" in --oui) OUI=1 ;; --etat) ETAT=1 ;; esac; done

[ "$(id -u)" -eq 0 ] || { t "Lance-moi avec sudo.\n"; exit 1; }
[ -f "$CONF" ] || { t "SyncMaison n'est pas installé (%s absent).\n" "$CONF"; exit 1; }

lire() {  # valeur d'une clé de serveur.toml (avec les défauts de SyncMaison)
  python3 - "$CONF" "$1" <<'PY'
import sys, tomllib
from pathlib import Path
d = tomllib.load(open(sys.argv[1], "rb"))
st = Path(d.get("stockage", "/srv/syncmaison/synchronisation/principal"))
racine = Path(d["racine"]) if "racine" in d else (st.parent if st.parent.name == "synchronisation" else st.parent / "synchronisation")
print({"racine": racine, "stockage": st, "point": d.get("point_de_montage", ""), "service": d.get("service", "syncmaison-serveur")}[sys.argv[2]])
PY
}
RACINE="$(lire racine)"
STOCKAGE="$(lire stockage)"
SERVICE="$(lire service)"
CHIFFRE="$(dirname "$RACINE")/.$(basename "$RACINE")-chiffre"

if [ "$ETAT" = 1 ]; then
  if [ -f "$CHIFFRE/gocryptfs.conf" ]; then
    if mountpoint -q "$RACINE"; then printf "chiffre-monte\n"; else printf "chiffre-non-monte\n"; fi
  else printf "non-chiffre\n"; fi
  exit 0
fi

if [ -f "$CHIFFRE/gocryptfs.conf" ]; then
  t "Déjà chiffré : %s\n" "$CHIFFRE"; exit 0
fi
case "$STOCKAGE" in "$RACINE"/*) ;; *)
  t "Le dossier du propriétaire (%s) n'est pas dans %s : lance d'abord « Déplacer » (Console Pi, Utilisateurs).\n" "$STOCKAGE" "$RACINE"; exit 1 ;;
esac
[ -d "$RACINE" ] || { t "Dossier introuvable : %s\n" "$RACINE"; exit 1; }

DONNEES=$(du -sb "$RACINE" 2>/dev/null | cut -f1)
LIBRE=$(df -B1 --output=avail "$(dirname "$RACINE")" | tail -1 | tr -d ' ')
t "Dossier à chiffrer : %s (%s Mo)\nPlace libre sur le NAS : %s Mo\n" "$RACINE" "$((DONNEES / 1048576))" "$((LIBRE / 1048576))"
if [ "$LIBRE" -lt $((DONNEES + DONNEES / 10 + 1073741824)) ]; then
  t "Pas assez de place : il faut une copie complète le temps de chiffrer (rien n'est effacé).\n"; exit 1
fi
if [ "$OUI" = 0 ]; then
  t "\nLes fichiers seront copiés dans un dossier chiffré, puis l'ancien dossier sera renommé (pas effacé).\nSyncMaison sera arrêté pendant la copie.\n"
  read -rp "$(t "Continuer ? [o/N] ")" r
  case "$r" in o|O|y|Y|s|S) ;; *) t "Rien n'a été changé.\n"; exit 0 ;; esac
fi

if ! command -v gocryptfs >/dev/null || ! command -v rsync >/dev/null; then
  t "Installation de gocryptfs…\n"
  DEBIAN_FRONTEND=noninteractive apt-get install -y gocryptfs rsync >/dev/null
fi

# 1. Clé au hasard, gardée sur le Pi seulement.
umask 077
[ -s "$CLE" ] || head -c 32 /dev/urandom | base64 > "$CLE"
chmod 400 "$CLE"

# 2. Dossier chiffré sur le NAS + clé maîtresse de secours (à noter : sans elle ni nas.cle, tout est perdu).
mkdir -p "$CHIFFRE"
gocryptfs -init -q -passfile "$CLE" "$CHIFFRE"
HEX=$(gocryptfs-xray -dumpmasterkey "$CHIFFRE/gocryptfs.conf" < "$CLE" 2>/dev/null | tail -1 | tr -cd '0-9a-f' || true)
if [ "${#HEX}" -ne 64 ]; then  # sans gocryptfs-xray : la clé s'affiche seulement dans un terminal
  rm -rf "$CHIFFRE"
  t "Impossible de lire la clé maîtresse (gocryptfs-xray manquant ?). Rien n'a été changé.\n"; exit 1
fi
CLE_MAITRE=$(printf '%s' "$HEX" | sed 's/.\{8\}/&-/g; s/-$//')
printf '%s\n' "$CLE_MAITRE" > "$MAITRE"
chmod 400 "$MAITRE"

# 3. Copie vers la vue déchiffrée (SyncMaison arrêté : rien ne bouge pendant la copie).
TEMP=$(mktemp -d /mnt/syncmaison-chiffrement.XXXX)
nettoyer() {  # en cas d'erreur pendant la copie : on remet tout comme avant (l'original n'a pas bougé)
  if mountpoint -q "$TEMP" 2>/dev/null; then fusermount -u "$TEMP" 2>/dev/null || umount "$TEMP" || true; fi
  rmdir "$TEMP" 2>/dev/null || true
  [ -d "$RACINE" ] && systemctl start "$SERVICE" 2>/dev/null || true
}
trap 'nettoyer; t "Erreur : rien n'"'"'a été changé, ton dossier est intact.\n"' ERR
systemctl stop "$SERVICE" 2>/dev/null || true
gocryptfs -q -passfile "$CLE" -allow_other -noprealloc "$CHIFFRE" "$TEMP"
t "Copie et chiffrement des fichiers (peut prendre longtemps)…\n"
rsync -rlt --info=progress2 "$RACINE"/ "$TEMP"/
t "Vérification de la copie (contenu comparé fichier par fichier)…\n"
DIFF=$(rsync -rlt --checksum --dry-run --itemize-changes "$RACINE"/ "$TEMP"/ | grep -c '^[<>c]' || true)
if [ "$DIFF" != 0 ]; then
  fusermount -u "$TEMP" || umount "$TEMP"
  systemctl start "$SERVICE" || true
  t "La vérification a trouvé %s différence(s) : rien n'a été changé, ton dossier est intact.\n" "$DIFF"; exit 1
fi
fusermount -u "$TEMP" || umount "$TEMP"
rmdir "$TEMP"
trap - ERR

# 4. L'ancien dossier en clair est gardé à côté ; la vue déchiffrée prend sa place.
UTIL=$(stat -c %U "$RACINE"); GROUPE=$(stat -c %G "$RACINE")
mv "$RACINE" "$RACINE.avant-chiffrement"
mkdir -p "$RACINE"
cat > "/etc/systemd/system/$UNITE" <<EOF
[Unit]
Description=SyncMaison : dossier du NAS chiffré (gocryptfs)
RequiresMountsFor=$(dirname "$RACINE")
After=network-online.target remote-fs.target
Wants=network-online.target
Before=$SERVICE.service

[Service]
Type=notify
ExecStart=/usr/bin/gocryptfs -fg -notifypid=\$MAINPID -q -passfile "$CLE" -allow_other -noprealloc "$CHIFFRE" "$RACINE"
ExecStop=/bin/fusermount -u "$RACINE"
Restart=on-failure
RestartSec=30

[Install]
WantedBy=multi-user.target
EOF
# gocryptfs ne connaît pas -notifypid sur toutes les versions : alors démarrage simple.
if ! gocryptfs -h 2>&1 | grep -q notifypid; then
  sed -i 's/^Type=notify/Type=simple/; s/ -notifypid=\$MAINPID//' "/etc/systemd/system/$UNITE"
fi
mkdir -p "/etc/systemd/system/$SERVICE.service.d"
cat > "/etc/systemd/system/$SERVICE.service.d/nas-chiffre.conf" <<EOF
[Unit]
Requires=$UNITE
After=$UNITE
EOF
systemctl daemon-reload
systemctl enable --now "$UNITE"
for _ in $(seq 1 20); do mountpoint -q "$RACINE" && break; sleep 1; done
mountpoint -q "$RACINE" || { t "Le dossier chiffré ne s'est pas monté. Ton ancien dossier est intact : %s\n" "$RACINE.avant-chiffrement"; exit 1; }
chown "$UTIL:$GROUPE" "$RACINE" 2>/dev/null || true

# 5. SyncMaison refuse de démarrer si la vue déchiffrée manque (sinon il écrirait en clair sur le NAS).
python3 - "$CONF" "$RACINE" <<'PY'
import re, sys
chemin, racine = sys.argv[1], sys.argv[2]
texte = open(chemin).read()
ligne = "point_de_montage = " + repr(racine).replace("'", '"')
texte = re.sub(r"(?m)^point_de_montage\s*=.*$", ligne, texte) if re.search(r"(?m)^point_de_montage\s*=", texte) \
    else texte.rstrip("\n") + "\n" + ligne + "\n"
open(chemin, "w").write(texte)
PY
systemctl start "$SERVICE"

t "\n✓ Le dossier de SyncMaison est maintenant chiffré sur le NAS : %s\n" "$CHIFFRE"
t "  Le Pi le montre déchiffré au même endroit : %s\n" "$RACINE"
if [ "$OUI" = 1 ]; then  # Console Pi : la clé est montrée à l'écran, jamais écrite dans le journal
  t "\nIMPORTANT : la Console Pi va te montrer la clé maîtresse. Note-la en lieu sûr.\n\n"
else
  t "\nIMPORTANT : note cette clé maîtresse en lieu sûr (papier, gestionnaire de mots de passe).\n"
  t "Si la carte du Pi meurt, c'est le SEUL moyen de relire tes fichiers :\n\n    %s\n\n" "$CLE_MAITRE"
  t "(Une copie est dans %s : efface-la quand elle est notée.)\n" "$MAITRE"
fi
t "L'ancien dossier en clair est gardé ici : %s\n" "$RACINE.avant-chiffrement"
t "Quand tout fonctionne, supprime-le (et vide la corbeille / les instantanés du NAS) pour qu'il ne reste rien en clair.\n"
t "Si Plex ou Immich lisent ce dossier, redémarre-les une fois (Console Pi > Docker).\n"
