#!/bin/bash
# Installe la Console Pi sur le Raspberry Pi 5.   Usage : sudo ./installer-console.sh
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/langue.sh"
cd "$(dirname "$0")"
[ "$(id -u)" = 0 ] || { echo "$(t "Lance-moi avec sudo : sudo ./installer-console.sh")"; exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || { echo "$(t "Il faut Python 3.11 ou plus.")"; exit 1; }

# Lu dans la configuration de SyncMaison si elle existe (installer-pi.sh la remplit).
lire_sm() {  # $1 = clé de /etc/syncmaison/serveur.toml
  python3 -c 'import sys, tomllib; print(tomllib.load(open("/etc/syncmaison/serveur.toml", "rb")).get(sys.argv[1], ""))' "$1" 2>/dev/null || true
}
if [ -z "${DOMAINE_BASE+x}" ]; then
  DOMAINE_BASE="$(lire_sm domaine)"
  if [ -z "$DOMAINE_BASE" ] && [ -t 0 ]; then
    read -rp "$(t "Ton adresse Internet (ex. maison.duckdns.org, vide = console seulement à la maison) : ")" DOMAINE_BASE
  fi
fi
DOMAINE="console.$DOMAINE_BASE"
IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
STOCKAGE_SM="$(lire_sm stockage)"
MONTAGE_SM="$(lire_sm point_de_montage)"
# Sans adresse Internet ou sans Caddy : la console est servie directement sur http://IP:8780 (maison seulement).
if [ -n "$DOMAINE_BASE" ] && command -v caddy >/dev/null; then AVEC_CADDY=1; else AVEC_CADDY=0; fi

echo "$(t "→ Copie des fichiers dans /opt/piadmin")"
install -d -m 755 /opt/piadmin
install -m 755 piadmin.py /opt/piadmin/
install -m 644 page.html app.js style.css icone.svg /opt/piadmin/
install -d -m 755 /opt/piadmin/langues
install -m 644 langues/*.json /opt/piadmin/langues/
cat > /usr/local/bin/piadmin <<'EOS'
#!/bin/sh
exec /usr/bin/python3 /opt/piadmin/piadmin.py "$@"
EOS
chmod 755 /usr/local/bin/piadmin

install -d -m 700 /etc/piadmin
if [ ! -f /etc/piadmin/config.toml ]; then
  cat > /etc/piadmin/config.toml <<EOS
# Configuration de la Console Pi (redémarre-la après un changement : sudo systemctl restart piadmin)
# 127.0.0.1 = seulement par Caddy (https://$DOMAINE). Mets "0.0.0.0" pour aussi l'ouvrir
# directement sur http://IP-du-Pi:8780 (sans HTTPS, à la maison seulement).
adresse = "$([ $AVEC_CADDY = 1 ] && echo 127.0.0.1 || echo 0.0.0.0)"
port = 8780
domaine = "$DOMAINE_BASE"
ip_locale = "$IP"
disques = ["/"$([ -n "$MONTAGE_SM" ] && printf ', "%s"' "$MONTAGE_SM")]
radicale_url = "https://$DOMAINE_BASE/"
couchdb_public = "https://notes.$DOMAINE_BASE"
EOS
  if [ -n "$STOCKAGE_SM" ]; then  # où chercher les zips de mise à jour : dans tes Documents synchronisés
    printf 'mises_a_jour = ["%s/fichiers/documents/Mises à jour Pi", "%s/fichiers/telechargements"]\n' \
      "$STOCKAGE_SM" "$STOCKAGE_SM" >> /etc/piadmin/config.toml
  fi
  chmod 600 /etc/piadmin/config.toml
fi

if [ ! -f /etc/piadmin/motdepasse.json ]; then
  echo
  echo "$(t "→ Choisis le mot de passe de la console (différent de celui du Pi, c'est mieux).")"
  piadmin mot-de-passe
fi

echo "$(t "→ Service systemd")"
install -m 644 piadmin.service /etc/systemd/system/piadmin.service
systemctl daemon-reload
systemctl enable piadmin >/dev/null 2>&1
systemctl restart piadmin

CADDY=/etc/caddy/Caddyfile
if [ $AVEC_CADDY = 0 ]; then
  echo "$(t "→ Pas de Caddy ou pas d'adresse Internet : console sur http://%s:8780 (à la maison seulement)." "$IP")"
elif grep -q "^$DOMAINE" "$CADDY" 2>/dev/null; then
  echo "$(t "→ Caddy : %s déjà présent dans %s, je n'y touche pas." "$DOMAINE" "$CADDY")"
else
  echo "$(t "→ Caddy : https://%s (réservé au réseau de la maison et à Tailscale)" "$DOMAINE")"
  cp "$CADDY" "$CADDY.avant-console"
  cat >> "$CADDY" <<EOS

$DOMAINE {
	# Seulement depuis la maison (ou Tailscale) : tout le reste reçoit « 403 ».
	@dehors not remote_ip 192.168.0.0/16 10.0.0.0/8 172.16.0.0/12 100.64.0.0/10 127.0.0.0/8 fd00::/8 ::1
	respond @dehors "Accès réservé à la maison" 403
	reverse_proxy 127.0.0.1:8780
	header Strict-Transport-Security "max-age=31536000"
}
EOS
  if caddy validate --adapter caddyfile --config "$CADDY" >/dev/null 2>&1; then
    systemctl reload caddy
  else
    echo "$(t "  ⚠ Caddy refuse le nouveau fichier : je remets l'ancien (%s.avant-console)." "$CADDY")"
    cp "$CADDY.avant-console" "$CADDY"
  fi
fi

sleep 2
if systemctl is-active --quiet piadmin; then
  echo
  if [ $AVEC_CADDY = 1 ]; then
    echo "$(t "✓ C'est prêt. Ouvre https://%s (la 1re fois, Caddy prend ~30 s pour le certificat)." "$DOMAINE")"
  else
    echo "$(t "✓ C'est prêt. Ouvre http://%s:8780 depuis un appareil de la maison." "$IP")"
  fi
else
  echo "$(t "⚠ Le service ne démarre pas. Regarde : journalctl -u piadmin -n 30")"
fi
