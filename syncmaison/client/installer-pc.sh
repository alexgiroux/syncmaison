#!/bin/bash
# Installe SyncMaison sur un PC Ubuntu. À lancer SANS sudo : ./installer-pc.sh
# (le script demandera ton mot de passe quand il en a besoin).
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/langue.sh"

if [ "$(id -u)" -eq 0 ]; then echo "$(t "Lance-moi sans sudo : ./installer-pc.sh")"; exit 1; fi
ICI="$(cd "$(dirname "$0")" && pwd)"

echo "$(t "=== Installation de SyncMaison sur ce PC ===")"
sudo apt-get update -q
sudo apt-get install -y -q python3 python3-requests python3-cryptography python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 \
  zenity libnotify-bin dconf-cli network-manager xdg-user-dirs dpkg-repack fakeroot bluez

# Assistant d'installation des apps (appelé avec pkexec, il demande ton mot de passe à chaque fois).
sudo install -d -m 755 /usr/local/lib/syncmaison
sudo install -m 755 -o root -g root "$ICI/installer-apps" /usr/local/lib/syncmaison/installer-apps

# Le programme lui-même.
DEST="$HOME/.local/lib/syncmaison"
mkdir -p "$DEST" "$HOME/.local/bin" "$HOME/.config/systemd/user"
rm -rf "$DEST/syncmaison"
cp -r "$ICI/syncmaison" "$DEST/"
cat > "$HOME/.local/bin/syncmaison" <<EOF
#!/bin/sh
PYTHONPATH="$DEST" exec /usr/bin/python3 -P -m syncmaison "\$@"
EOF
chmod 755 "$HOME/.local/bin/syncmaison"

# Icône et raccourci dans la liste des applications.
install -D -m 644 "$ICI/donnees/io.github.syncmaison.SyncMaison.svg" \
  "$HOME/.local/share/icons/hicolor/scalable/apps/io.github.syncmaison.SyncMaison.svg"
mkdir -p "$HOME/.local/share/applications"
# Chemin complet de l'icône : elle s'affiche tout de suite, sans dépendre du cache d'icônes.
sed -e "s|@BIN@|$HOME/.local/bin/syncmaison|" \
    -e "s|@ICONE@|$HOME/.local/share/icons/hicolor/scalable/apps/io.github.syncmaison.SyncMaison.svg|" \
  "$ICI/donnees/io.github.syncmaison.SyncMaison.desktop" \
  > "$HOME/.local/share/applications/io.github.syncmaison.SyncMaison.desktop"
gtk-update-icon-cache -q "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
update-desktop-database -q "$HOME/.local/share/applications" 2>/dev/null || true

# Tuile « Internet mobile » dans les réglages rapides (visible après une reconnexion).
PYTHONPATH="$DEST" /usr/bin/python3 -c 'import sys; from pathlib import Path; from syncmaison.majs import installer_extension; installer_extension(Path(sys.argv[1]))' "$ICI" || true

# Service qui tourne en arrière-plan dès que tu ouvres ta session.
install -m 644 "$ICI/syncmaison.service" "$HOME/.config/systemd/user/syncmaison.service"
systemctl --user daemon-reload
if [ -f "$HOME/.config/syncmaison/config.toml" ]; then
  systemctl --user enable --now syncmaison.service
  systemctl --user restart syncmaison.service
fi

VERSION_SM=$("$HOME/.local/bin/syncmaison" version | cut -d' ' -f2)
echo
echo "$(t "=== SyncMaison %s est installé ! ===" "$VERSION_SM")"
echo "$(t "Ouvre « SyncMaison » dans la liste de tes applications.")"
echo "$(t "La première fois, entre le code de jumelage affiché par la Console Pi (SyncMaison › Relier un nouvel appareil › Linux).")"
echo "$(t "Ensuite, la synchronisation démarre toute seule en arrière-plan.")"
echo "$(t "Tuile « Internet mobile » : déconnecte-toi puis reconnecte-toi une fois pour la voir.")"
# Ouvre l'application tout de suite.
(nohup "$HOME/.local/bin/syncmaison" fenetre >/dev/null 2>&1 &)
