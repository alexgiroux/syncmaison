#!/bin/bash
# Installe (ou met à jour) le serveur SyncMaison sur un Raspberry Pi.
# À lancer depuis le dossier « serveur » : sudo ./installer-pi.sh
#
# Si une configuration existe déjà, elle est gardée (proposé par défaut) :
# seul le programme est remplacé. Sinon, un petit menu demande où ranger les
# synchros : stockage interne du Pi, clé ou disque USB, ou partage réseau (NAS).
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/langue.sh"

if [ "$(id -u)" -ne 0 ]; then echo "$(t "Lance-moi avec sudo : sudo ./installer-pi.sh")"; exit 1; fi
ICI="$(cd "$(dirname "$0")" && pwd)"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null || {
  echo "$(t "Il faut Python 3.11 ou plus (Raspberry Pi OS Bookworm ou plus récent).")"; exit 1; }
PORT=8770
CONF=/etc/syncmaison/serveur.toml
TITRE="$(t "Installation de SyncMaison")"

# --------------------------------------------------------------------------
# Petites fenêtres (whiptail s'il est là, sinon de simples questions)
# --------------------------------------------------------------------------
if command -v whiptail >/dev/null && [ -t 0 ] && [ -z "${SANS_FENETRES:-}" ]; then FENETRES=1; else FENETRES=0; fi

dire() {  # $1 = texte
  if [ $FENETRES = 1 ]; then whiptail --title "$TITRE" --msgbox "$1" 16 74; else printf '\n%b\n' "$1"; fi
}
oui_non() {  # $1 = question ; réussit si « oui » (Entrée = oui)
  if [ $FENETRES = 1 ]; then whiptail --title "$TITRE" --yesno "$1" 16 74; return; fi
  local r; printf '\n%b\n' "$1"; read -rp "[O/n] " r; [[ ! "$r" =~ ^[nN] ]]
}
saisir() {  # $1 = question, $2 = valeur par défaut ; affiche la réponse
  local r
  if [ $FENETRES = 1 ]; then
    r=$(whiptail --title "$TITRE" --inputbox "$1" 12 74 "$2" 3>&1 1>&2 2>&3) || exit 1
  else
    printf '%b' "$1" >&2; read -rp " [$2] : " r; r="${r:-$2}"
  fi
  printf '%s' "$r"
}
secret() {  # $1 = question ; mot de passe, jamais affiché
  local r
  if [ $FENETRES = 1 ]; then
    r=$(whiptail --title "$TITRE" --passwordbox "$1" 10 74 3>&1 1>&2 2>&3) || exit 1
  else
    read -rsp "$1 : " r; echo >&2
  fi
  printf '%s' "$r"
}
choisir() {  # $1 = question, puis paires « clé » « texte » ; affiche la clé choisie
  local q="$1"; shift
  if [ $FENETRES = 1 ]; then
    whiptail --title "$TITRE" --menu "$q" 20 76 10 "$@" 3>&1 1>&2 2>&3 || exit 1
    return
  fi
  local cles=() i=1 r
  printf '\n%s\n' "$q" >&2
  while [ $# -gt 0 ]; do printf '  %d) %s\n' "$i" "$2" >&2; cles+=("$1"); shift 2; i=$((i + 1)); done
  read -rp "$(t "Ton choix [1] : ")" r; r="${r:-1}"
  [[ "$r" =~ ^[0-9]+$ ]] && [ "$r" -ge 1 ] && [ "$r" -le ${#cles[@]} ] || { echo "$(t "Choix invalide.")" >&2; exit 1; }
  printf '%s' "${cles[$((r - 1))]}"
}

installer_programme() {
  apt-get install -y -q python3 python3-cryptography libimage-exiftool-perl >/dev/null
  install -d -m 755 /etc/syncmaison /opt/syncmaison /opt/syncmaison/donnees /opt/syncmaison/web /opt/syncmaison/langues
  install -m 755 "$ICI/syncmaison_serveur.py" /opt/syncmaison/syncmaison_serveur.py
  install -m 644 "$ICI/tri.py" "$ICI/qr.py" "$ICI/langue.sh" /opt/syncmaison/
  install -m 755 "$ICI/chiffrer-nas.sh" /opt/syncmaison/chiffrer-nas.sh
  install -m 644 "$ICI"/web/* /opt/syncmaison/web/
  install -m 644 "$ICI"/langues/* /opt/syncmaison/langues/
  install -m 644 "$ICI"/donnees/* /opt/syncmaison/donnees/
  sed -n 's/^VERSION = "\([^"]*\)".*/\1/p' "$ICI/syncmaison_serveur.py" > /opt/syncmaison/VERSION
  cat > /usr/local/bin/syncmaison-serveur <<'EOF'
#!/bin/sh
exec /usr/bin/python3 /opt/syncmaison/syncmaison_serveur.py "$@"
EOF
  chmod 755 /usr/local/bin/syncmaison-serveur
}

# --------------------------------------------------------------------------
# Déjà installé : on garde tout (le stockage, les appareils, les réglages)
# --------------------------------------------------------------------------
if [ -f "$CONF" ] && oui_non "$(t "SyncMaison est déjà configuré sur ce Pi (%s).\n\nGarder la configuration actuelle (recommandé) ?\nSeul le programme sera mis à jour : stockage, appareils et réglages ne changent pas." "$CONF")"; then
  installer_programme
  systemctl restart syncmaison-serveur 2>/dev/null || true
  echo "$(t "✓ Programme mis à jour (version %s). Configuration gardée." "$(cat /opt/syncmaison/VERSION)")"
  exit 0
fi
if [ -f "$CONF" ]; then
  cp "$CONF" "$CONF.avant-$(date +%Y%m%d-%H%M%S)"
  echo "$(t "(Ancienne configuration copiée à côté de %s.)" "$CONF")"
fi

# --------------------------------------------------------------------------
# Qui utilise le serveur
# --------------------------------------------------------------------------
PROPRIO="${SUDO_USER:-}"
[ "$PROPRIO" = "root" ] && PROPRIO=""
UTILISATEUR=$(saisir "$(t "Ton nom d'utilisateur SyncMaison (ton dossier s'appellera comme ça).\nTu pourras ajouter d'autres personnes ensuite dans la Console.")" "${PROPRIO:-moi}")
UTILISATEUR=$(printf '%s' "$UTILISATEUR" | tr -d '/\\' | tr ' ' '-')
[ -n "$UTILISATEUR" ] || { echo "$(t "Nom vide.")"; exit 1; }
# Compte Linux qui fait tourner le service : la personne qui installe, sinon un compte dédié.
if [ -n "$PROPRIO" ] && id "$PROPRIO" >/dev/null 2>&1; then
  UTIL="$PROPRIO"
else
  id syncmaison >/dev/null 2>&1 || useradd --system --home /var/lib/syncmaison --shell /usr/sbin/nologin syncmaison
  UTIL=syncmaison
fi
GROUPE="$(id -gn "$UTIL")"
UID_U="$(id -u "$UTIL")"; GID_U="$(getent group "$GROUPE" | cut -d: -f3)"

# --------------------------------------------------------------------------
# Où ranger les synchros
# --------------------------------------------------------------------------
ajouter_fstab() {  # $1 = ligne, $2 = point de montage
  if grep -qsE "^[^#]*[[:space:]]$(printf '%s' "$2" | sed 's/[]\/$*.^[]/\\&/g')[[:space:]]" /etc/fstab; then
    echo "$(t "  %s est déjà dans /etc/fstab : je n'y touche pas." "$2")"
  else
    cp /etc/fstab "/etc/fstab.avant-syncmaison-$(date +%Y%m%d-%H%M%S)"
    printf '%s\n' "$1" >> /etc/fstab
    echo "$(t "  Ajouté à /etc/fstab (montage automatique au démarrage).")"
  fi
  install -d -m 755 "$2"
  systemctl daemon-reload
  mountpoint -q "$2" || mount "$2"
  mountpoint -q "$2" || { echo "$(t "Le montage de %s a échoué." "$2")"; exit 1; }
}

lister_usb() {  # une ligne par partition USB formatée : chemin|uuid|type|taille|étiquette|montée sur
  python3 - <<'EOF'
import json, subprocess
sortie = subprocess.run(["lsblk", "-J", "-o", "NAME,PATH,TRAN,FSTYPE,SIZE,LABEL,MOUNTPOINT,UUID,TYPE"],
                        capture_output=True, text=True).stdout or "{}"
def voir(n, usb):
    usb = usb or n.get("tran") == "usb"
    if usb and n.get("fstype") and n.get("type") in ("part", "disk") and n.get("fstype") != "swap":
        print("|".join(str(n.get(k) or "") for k in ("path", "uuid", "fstype", "size", "label", "mountpoint")))
    for e in n.get("children") or []:
        voir(e, usb)
for n in json.loads(sortie).get("blockdevices", []):
    voir(n, False)
EOF
}

STOCK=$(choisir "$(t "Où ranger les fichiers synchronisés ?")" \
  interne "$(t "Stockage interne du Pi (carte SD ou SSD)")" \
  usb "$(t "Clé ou disque USB branché sur le Pi")" \
  reseau "$(t "Stockage réseau (NAS : partage SMB ou NFS)")")

MONTAGE=""
case "$STOCK" in
  interne)
    BASE=/srv/syncmaison
    install -d -m 755 "$BASE"
    RW="$BASE"
    dire "$(t "Les synchros iront sur la carte du Pi, dans %s.\n\nAttention : si la carte lâche, tout est perdu. Un disque USB ou un NAS est plus sûr pour une sauvegarde." "$BASE")"
    ;;
  usb)
    mapfile -t DISQUES < <(lister_usb)
    if [ ${#DISQUES[@]} -eq 0 ]; then
      dire "$(t "Aucune clé ou disque USB formaté trouvé.\n\nBranche-le (s'il est neuf, formate-le d'abord en ext4 ou exFAT), puis relance l'installation.")"
      exit 1
    fi
    ARGS=()
    for d in "${DISQUES[@]}"; do
      IFS='|' read -r chemin uuid type taille etiquette monte <<< "$d"
      ARGS+=("$chemin" "$(t "%s · %s · %s%s" "${etiquette:-sans nom}" "$taille" "$type" "${monte:+ · monté sur $monte}")")
    done
    CHOIX=$(choisir "$(t "Quel disque USB ?")" "${ARGS[@]}")
    for d in "${DISQUES[@]}"; do
      IFS='|' read -r chemin uuid type taille etiquette monte <<< "$d"
      [ "$chemin" = "$CHOIX" ] && break
    done
    if [ -n "$monte" ] && [ "$monte" != "/" ]; then
      MONTAGE="$monte"
      echo "$(t "Déjà monté sur %s : je l'utilise tel quel." "$MONTAGE")"
    else
      MONTAGE=/mnt/syncmaison-usb
      OPTS="nofail,x-systemd.device-timeout=10s"
      case "$type" in
        vfat|exfat) OPTS="uid=$UID_U,gid=$GID_U,umask=007,$OPTS" ;;
        ntfs) type=ntfs3; OPTS="uid=$UID_U,gid=$GID_U,umask=007,$OPTS" ;;
        *) OPTS="defaults,$OPTS" ;;
      esac
      [ -n "$uuid" ] || { echo "$(t "Ce disque n'a pas d'identifiant (UUID) : formate-le d'abord.")"; exit 1; }
      [ "$type" = "exfat" ] && apt-get install -y -q exfatprogs >/dev/null 2>&1 || true
      ajouter_fstab "UUID=$uuid $MONTAGE $type $OPTS 0 2" "$MONTAGE"
    fi
    BASE="$MONTAGE"; RW="$MONTAGE"
    ;;
  reseau)
    GENRE=$(choisir "$(t "Quel genre de partage réseau ?")" \
      smb "$(t "SMB / partage Windows (UniFi UNAS, Synology, QNAP, Windows…)")" \
      nfs "NFS" \
      monte "$(t "Il est déjà monté sur ce Pi (je donne son dossier)")")
    case "$GENRE" in
      smb)
        apt-get install -y -q cifs-utils >/dev/null
        HOTE=$(saisir "$(t "Adresse du NAS (ex. 192.168.1.50)")" "")
        PARTAGE=$(saisir "$(t "Nom du partage sur le NAS")" "")
        NOM=$(saisir "$(t "Nom d'utilisateur du NAS")" "")
        MDP=$(secret "$(t "Mot de passe du NAS (gardé seulement sur ce Pi, lisible par root)")")
        [ -n "$HOTE" ] && [ -n "$PARTAGE" ] || { echo "$(t "Il manque l'adresse ou le partage.")"; exit 1; }
        install -d -m 755 /etc/syncmaison
        CRED=/etc/syncmaison/reseau.cred
        ( umask 077; printf 'username=%s\npassword=%s\n' "$NOM" "$MDP" > "$CRED" )
        unset MDP
        MONTAGE=/mnt/syncmaison-reseau
        ajouter_fstab "//$HOTE/$(printf '%s' "$PARTAGE" | sed 's/ /\\040/g') $MONTAGE cifs credentials=$CRED,uid=$UID_U,gid=$GID_U,file_mode=0660,dir_mode=0770,iocharset=utf8,_netdev,nofail 0 0" "$MONTAGE"
        ;;
      nfs)
        apt-get install -y -q nfs-common >/dev/null
        HOTE=$(saisir "$(t "Adresse du NAS (ex. 192.168.1.50)")" "")
        CHEMIN=$(saisir "$(t "Chemin exporté sur le NAS (ex. /volume1/synchro)")" "")
        MONTAGE=/mnt/syncmaison-reseau
        ajouter_fstab "$HOTE:$CHEMIN $MONTAGE nfs defaults,_netdev,nofail 0 0" "$MONTAGE"
        ;;
      monte)
        MONTAGE=$(saisir "$(t "Dossier où le partage est monté (ex. /mnt/nas)")" "/mnt/nas")
        mountpoint -q "$MONTAGE" || { echo "$(t "Rien n'est monté sur %s. Monte-le d'abord, puis relance." "$MONTAGE")"; exit 1; }
        ;;
    esac
    BASE="$MONTAGE"; RW="$MONTAGE"
    ;;
esac

SOUS=$(saisir "$(t "Nom du dossier SyncMaison dans ce stockage (un sous-dossier par utilisateur ira dedans)")" "synchronisation")
RACINE="$BASE/$SOUS"
STOCKAGE="$RACINE/$UTILISATEUR"
install -d "$STOCKAGE" 2>/dev/null || sudo -u "$UTIL" mkdir -p "$STOCKAGE"
chown "$UTIL:$GROUPE" "$RACINE" "$STOCKAGE" 2>/dev/null || true
if ! sudo -u "$UTIL" test -w "$STOCKAGE"; then
  echo "$(t "Le compte %s ne peut pas écrire dans « %s »." "$UTIL" "$STOCKAGE")"
  echo "$(t "Sur un NAS, donne-lui le droit d'écriture sur ce partage, puis relance.")"
  exit 1
fi
echo "$(t "✓ Synchros rangées dans « %s » (compte : %s)" "$STOCKAGE" "$UTIL")"

installer_programme
install -d -o "$UTIL" -g "$GROUPE" -m 750 /var/lib/syncmaison

# --------------------------------------------------------------------------
# Adresse Internet et HTTPS (facultatif)
# --------------------------------------------------------------------------
DOMAINE=$(saisir "$(t "Ton adresse Internet (ex. maison.duckdns.org).\nLaisse vide pour une synchro seulement à la maison.")" "")
CERT=""; CLE=""
copier_cert() {  # $1 = certificat, $2 = clé
  install -d -o "$UTIL" -g "$GROUPE" -m 700 /etc/syncmaison/tls
  cp -L "$1" /etc/syncmaison/tls/fullchain.pem
  cp -L "$2" /etc/syncmaison/tls/privkey.pem
  chown "$UTIL:$GROUPE" /etc/syncmaison/tls/*; chmod 600 /etc/syncmaison/tls/*
  CERT=/etc/syncmaison/tls/fullchain.pem; CLE=/etc/syncmaison/tls/privkey.pem
}
LE="/etc/letsencrypt/live/$DOMAINE"
if [ -n "$DOMAINE" ] && [ -f "$LE/fullchain.pem" ]; then
  copier_cert "$LE/fullchain.pem" "$LE/privkey.pem"
  install -d /etc/letsencrypt/renewal-hooks/deploy
  cat > /etc/letsencrypt/renewal-hooks/deploy/syncmaison.sh <<EOF
#!/bin/sh
cp -L "$LE/fullchain.pem" "$LE/privkey.pem" /etc/syncmaison/tls/
chown "$UTIL:$GROUPE" /etc/syncmaison/tls/*; chmod 600 /etc/syncmaison/tls/*
systemctl restart syncmaison-serveur
EOF
  chmod 755 /etc/letsencrypt/renewal-hooks/deploy/syncmaison.sh
  echo "$(t "✓ Certificat Let's Encrypt de %s réutilisé" "$DOMAINE")"
fi

# --------------------------------------------------------------------------
# Configuration et service
# --------------------------------------------------------------------------
toml() { printf '"%s"' "$(printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g')"; }
cat > "$CONF" <<EOF
# Configuration du serveur SyncMaison (faite par installer-pi.sh, stockage : $STOCK)
adresse = "0.0.0.0"
port = $PORT
racine = $(toml "$RACINE")
utilisateur_principal = $(toml "$UTILISATEUR")
stockage = $(toml "$STOCKAGE")
point_de_montage = $(toml "$MONTAGE")
domaine = $(toml "$DOMAINE")
base = "/var/lib/syncmaison/etat.db"
appareils = "/etc/syncmaison/appareils.json"
jours_versions = 60
certificat = "$CERT"
cle = "$CLE"
# Sans domaine : HTTPS avec un certificat maison, reconnu par les appareils au jumelage.
tls = "$([ -n "$CERT" ] && echo "" || echo auto)"
EOF
[ -s /etc/syncmaison/appareils.json ] || echo '{}' > /etc/syncmaison/appareils.json
chown "$UTIL:$GROUPE" /etc/syncmaison/appareils.json; chmod 600 /etc/syncmaison/appareils.json
chown "$UTIL:$GROUPE" /etc/syncmaison "$CONF"; chmod 750 /etc/syncmaison
[ -f /etc/syncmaison/reseau.cred ] && chown root:root /etc/syncmaison/reseau.cred

sed -e "s|@UTIL@|$UTIL|g" -e "s|@GROUPE@|$GROUPE|g" -e "s|@MONTAGE@|$RW|g" \
  "$ICI/syncmaison-serveur.service" > /etc/systemd/system/syncmaison-serveur.service
systemctl daemon-reload
systemctl enable --now syncmaison-serveur
systemctl restart syncmaison-serveur
sleep 2
systemctl --no-pager status syncmaison-serveur | head -5 || true

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
if [ -n "$CERT" ]; then
  SUITE="$(t "Dans ton routeur, redirige le port TCP %s vers ce Pi (%s) pour la synchro hors de la maison." "$PORT" "$IP")"
elif [ -n "$DOMAINE" ]; then
  SUITE="$(t "HTTPS avec certificat maison : n'ouvre PAS encore le port %s sur ton routeur.\nPour un vrai certificat (hors de la maison) : sudo ./activer-https.sh" "$PORT")"
else
  SUITE="$(t "Synchro à la maison (adresse https://%s:%s, certificat maison reconnu au jumelage)." "$IP" "$PORT")"
fi
dire "$(t "C'est installé !\n\nDossier : %s\n%s\n\nPour relier un appareil : Console Pi › SyncMaison › « Relier un nouvel appareil »\n(ou : sudo syncmaison-serveur ajouter-appareil NOM)." "$STOCKAGE" "$SUITE")"
