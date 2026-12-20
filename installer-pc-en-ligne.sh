#!/bin/bash
# Installe (ou met à jour) l'app SyncMaison sur un PC Linux (Ubuntu, GNOME), directement depuis GitHub :
#   curl -fsSL https://raw.githubusercontent.com/alexgiroux/syncmaison/main/installer-pc-en-ligne.sh | bash
set -euo pipefail
DEPOT="${SYNCMAISON_DEPOT:-alexgiroux/syncmaison}"
[ "$(id -u)" -ne 0 ] || { echo "Sans sudo / without sudo / sin sudo"; exit 1; }
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
TAG="$(curl -fsSL "https://api.github.com/repos/$DEPOT/releases/latest" 2>/dev/null \
  | python3 -c 'import json, sys; print(json.load(sys.stdin).get("tag_name", ""))' 2>/dev/null || true)"
if [ -n "$TAG" ]; then URL="https://codeload.github.com/$DEPOT/tar.gz/refs/tags/$TAG"
else URL="https://codeload.github.com/$DEPOT/tar.gz/refs/heads/main"; fi
echo "↓ $DEPOT ${TAG:-main}"
curl -fsSL "$URL" | tar -xz -C "$T" --strip-components=1
chmod +x "$T/syncmaison/client/installer-pc.sh"
"$T/syncmaison/client/installer-pc.sh" < /dev/tty
