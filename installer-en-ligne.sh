#!/bin/bash
# Installe (ou met à jour) SyncMaison et la Console Pi sur un Raspberry Pi, directement depuis GitHub :
#   curl -fsSL https://raw.githubusercontent.com/alexgiroux/syncmaison/main/installer-en-ligne.sh | sudo bash
# Le code est téléchargé depuis la dernière version publiée, puis ./installer.sh est lancé.
set -euo pipefail
DEPOT="${SYNCMAISON_DEPOT:-alexgiroux/syncmaison}"
[ "$(id -u)" -eq 0 ] || { echo "sudo bash, please / avec sudo, s'il te plaît"; exit 1; }
command -v curl >/dev/null || apt-get install -y -q curl >/dev/null
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
TAG="$(curl -fsSL "https://api.github.com/repos/$DEPOT/releases/latest" 2>/dev/null \
  | python3 -c 'import json, sys; print(json.load(sys.stdin).get("tag_name", ""))' 2>/dev/null || true)"
if [ -n "$TAG" ]; then URL="https://codeload.github.com/$DEPOT/tar.gz/refs/tags/$TAG"
else URL="https://codeload.github.com/$DEPOT/tar.gz/refs/heads/main"; fi
echo "↓ $DEPOT ${TAG:-main}"
curl -fsSL "$URL" | tar -xz -C "$T" --strip-components=1
chmod +x "$T/installer.sh"
"$T/installer.sh" < /dev/tty
