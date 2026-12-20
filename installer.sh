#!/bin/bash
# Installe tout sur le Raspberry Pi : le serveur SyncMaison, puis la Console Pi.
# Décompresse le zip, puis dans ce dossier :  sudo ./installer.sh
# Déjà installé ? Ta configuration est gardée (seul le programme est mis à jour).
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/langue.sh"
[ "$(id -u)" -eq 0 ] || { echo "$(t "Lance-moi avec sudo : sudo ./installer.sh")"; exit 1; }
ICI="$(cd "$(dirname "$0")" && pwd)"
chmod +x "$ICI"/syncmaison/serveur/*.sh "$ICI"/piadmin/*.sh
command -v whiptail >/dev/null || apt-get install -y -q whiptail >/dev/null 2>&1 || true

# Langue de l'installation (et des messages des scripts suivants)
if [ -z "${SM_LANGUE_CHOISIE:-}" ] && command -v whiptail >/dev/null && [ -t 0 ]; then
  defaut="$SM_LANGUE"; case "$defaut" in fr|en|es) ;; *) defaut=en ;; esac
  SM_LANGUE=$(whiptail --title "SyncMaison" --default-item "$defaut" --menu "Langue / Language / Idioma" 12 50 3 \
    fr "Français" en "English" es "Español" 3>&1 1>&2 2>&3) || exit 1
  export SM_LANGUE
fi

echo "$(t "=== 1/2 : serveur SyncMaison ===")"
"$ICI/syncmaison/serveur/installer-pi.sh"

echo
echo "$(t "=== 2/2 : Console Pi (page web pour tout gérer) ===")"
"$ICI/piadmin/installer-console.sh"
