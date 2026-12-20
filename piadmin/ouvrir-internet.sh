#!/bin/bash
# Rend la Console Pi accessible hors de la maison (https://console.<ton-domaine>).
# Usage : sudo ./ouvrir-internet.sh
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/langue.sh"
cd "$(dirname "$0")"
[ "$(id -u)" = 0 ] || { echo "$(t "Lance-moi avec sudo : sudo ./ouvrir-internet.sh")"; exit 1; }

echo "$(t "== 1/5 Mise à jour de la console")"
./installer-console.sh >/dev/null
echo "   ok"

echo "$(t "== 2/5 Double authentification (code à 6 chiffres sur ton téléphone)")"
if [ ! -f /etc/piadmin/totp.json ]; then
  piadmin double-auth | grep -v "Redémarre ensuite"
  for essai in 1 2 3; do
    read -rp "$(t "Tape le code à 6 chiffres affiché dans ton app : ")" CODE
    if CODE="$CODE" python3 -c '
import os, sys
sys.path.insert(0, "/opt/piadmin")
import piadmin
from pathlib import Path
sys.exit(0 if piadmin.DoubleAuth(Path("/etc/piadmin/totp.json")).verifier(os.environ["CODE"]) else 1)'; then
      echo "$(t "   ✓ Code bon.")"
      break
    fi
    echo "$(t "   Code refusé (vérifie l'heure du téléphone).")"
    if [ "$essai" = 3 ]; then
      rm -f /etc/piadmin/totp.json
      echo "$(t "Rien n'a été ouvert. Relance le script pour recommencer.")"
      exit 1
    fi
  done
else
  echo "$(t "   déjà active")"
fi

echo "$(t "== 3/5 La console accepte maintenant Internet")"
CONF=/etc/piadmin/config.toml
sed -i '/^reseaux_autorises *=/d' "$CONF"
echo 'reseaux_autorises = ["0.0.0.0/0", "::/0"]' >> "$CONF"

echo "$(t "== 4/5 Caddy laisse passer Internet")"
CADDY=/etc/caddy/Caddyfile
cp "$CADDY" "$CADDY.avant-internet"
sed -i '/Seulement depuis la maison (ou Tailscale)/d; /@dehors/d' "$CADDY"
if caddy validate --adapter caddyfile --config "$CADDY" >/dev/null 2>&1; then
  systemctl reload caddy
  echo "   ok"
else
  cp "$CADDY.avant-internet" "$CADDY"
  echo "$(t "   ⚠ Caddy refuse le fichier : je remets l'ancien, et la console reste « maison seulement ».")"
fi

echo "$(t "== 5/5 fail2ban (bloque 1 jour une adresse après 5 essais ratés)")"
install -m 644 fail2ban/piadmin.conf /etc/fail2ban/filter.d/piadmin.conf
install -m 644 fail2ban/piadmin.local /etc/fail2ban/jail.d/piadmin.local
if fail2ban-client -t >/dev/null 2>&1; then
  systemctl restart fail2ban
  echo "   ok"
else
  rm -f /etc/fail2ban/jail.d/piadmin.local
  echo "$(t "   ⚠ fail2ban refuse la règle, je l'enlève (la console bloque quand même elle-même après 5 essais).")"
fi

systemctl restart piadmin
sleep 2
if systemctl is-active --quiet piadmin; then
  echo
  echo "✓ C'est ouvert : https://$(grep -m1 -oP '^console\.[^ {]+' /etc/caddy/Caddyfile || echo 'console.<ton-domaine>')"
  echo "$(t "  Connexion = mot de passe + code à 6 chiffres de ton app.")"
else
  echo "$(t "⚠ La console ne démarre pas : journalctl -u piadmin -n 20")"
fi
