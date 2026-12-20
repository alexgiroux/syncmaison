#!/bin/bash
# Active le HTTPS pour SyncMaison avec un certificat Let's Encrypt gratuit,
# obtenu par le « défi DNS » de DuckDNS. Aucun port à ouvrir pour ça
# (pas besoin du port 80), et le certificat se renouvelle tout seul.
# À lancer sur le Pi : sudo ./activer-https.sh
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/langue.sh"

if [ "$(id -u)" -ne 0 ]; then echo "$(t "Lance-moi avec sudo : sudo ./activer-https.sh")"; exit 1; fi
CONFIG=/etc/syncmaison/serveur.toml
if [ ! -f "$CONFIG" ]; then echo "$(t "Installe d'abord le serveur : sudo ./installer-pi.sh")"; exit 1; fi

echo "$(t "=== HTTPS pour SyncMaison ===")"
DEFAUT=$(python3 -c 'import tomllib;print(tomllib.load(open("/etc/syncmaison/serveur.toml","rb")).get("domaine",""))' 2>/dev/null || true)
read -rp "$(t "Ton adresse DuckDNS (ex. maison.duckdns.org) [%s] : " "${DEFAUT}")" DOMAINE
DOMAINE="${DOMAINE:-$DEFAUT}"
[ -n "$DOMAINE" ] || { echo "$(t "Adresse obligatoire.")"; exit 1; }
echo "$(t "Ton jeton DuckDNS est affiché en haut de la page https://www.duckdns.org quand tu es connecté.")"
read -rsp "$(t "Jeton DuckDNS (« token ») : ")" DuckDNS_Token; echo
export DuckDNS_Token

ACME_HOME=/root/.acme.sh
ACME="$ACME_HOME/acme.sh"
TLS=/etc/syncmaison/tls
UTIL="$(systemctl show -p User --value syncmaison-serveur)"; UTIL="${UTIL:-root}"
GROUPE="$(id -gn "$UTIL")"

# 1. Outil acme.sh (client Let's Encrypt léger, gère DuckDNS directement).
if [ ! -x "$ACME" ]; then
  apt-get install -y -q git curl >/dev/null
  SRC="$(mktemp -d)"
  git clone -q --depth 1 https://github.com/acmesh-official/acme.sh "$SRC"
  (cd "$SRC" && ./acme.sh --install --home "$ACME_HOME" --nocron)
  rm -rf "$SRC"
fi

# 2. Demande du certificat (prend 2 à 3 minutes : on attend que DuckDNS publie le défi).
set +e
"$ACME" --home "$ACME_HOME" --issue --server letsencrypt --dns dns_duckdns \
  --dnssleep 120 --keylength ec-384 -d "$DOMAINE"
code=$?
set -e
if [ $code -ne 0 ] && [ $code -ne 2 ]; then   # 2 = certificat déjà valide, rien à faire
  echo "$(t "✗ Le certificat n'a pas pu être obtenu (voir les messages ci-dessus). Tu peux relancer ce script sans risque.")"; exit 1
fi

# 3. Copie pour SyncMaison (et redémarrage automatique à chaque renouvellement).
install -d -o "$UTIL" -g "$GROUPE" -m 700 "$TLS"
"$ACME" --home "$ACME_HOME" --install-cert -d "$DOMAINE" --ecc \
  --fullchain-file "$TLS/fullchain.pem" --key-file "$TLS/privkey.pem" \
  --reloadcmd "chown $UTIL:$GROUPE $TLS/fullchain.pem $TLS/privkey.pem; chmod 600 $TLS/fullchain.pem $TLS/privkey.pem; systemctl restart syncmaison-serveur"

sed -i "s|^certificat = .*|certificat = \"$TLS/fullchain.pem\"|; s|^cle = .*|cle = \"$TLS/privkey.pem\"|" "$CONFIG"

# 4. Renouvellement automatique (vérifié chaque jour, renouvelé tous les ~60 jours).
cat > /etc/systemd/system/syncmaison-certificat.service <<EOF
[Unit]
Description=Renouvelle le certificat HTTPS de SyncMaison
[Service]
Type=oneshot
ExecStart=$ACME --cron --home $ACME_HOME
EOF
cat > /etc/systemd/system/syncmaison-certificat.timer <<EOF
[Unit]
Description=Vérifie chaque jour le certificat HTTPS de SyncMaison
[Timer]
OnCalendar=daily
RandomizedDelaySec=1h
Persistent=true
[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
systemctl enable --now syncmaison-certificat.timer
systemctl restart syncmaison-serveur
sleep 2

if curl -fsS --max-time 10 --resolve "$DOMAINE:8770:127.0.0.1" "https://$DOMAINE:8770/" >/dev/null 2>&1; then
  echo "$(t "✓ HTTPS actif et certificat valide")"
else
  echo "⚠ Vérification impossible, regarde : systemctl status syncmaison-serveur"
fi

cat <<EOF

=== HTTPS activé ! ===
1. Dans ton routeur UniFi, redirige le port TCP 8770 vers ce Pi ($(hostname -I | cut -d" " -f1)).
2. Dans l'app SyncMaison de chaque PC, l'adresse publique devient :
     https://$DOMAINE:8770
   (dans la section « Connexion » de l'app, modifie « Adresse publique » puis ✓)
EOF
