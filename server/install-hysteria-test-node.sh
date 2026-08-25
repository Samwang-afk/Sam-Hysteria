#!/bin/sh
set -eu

VERSION=2.12.1
SHA256=ffc032c7ca6b78676d337097ca7f61bebc3a90a4f3a656693adf368f304cdbc7
PORT=17744
PORT_RANGE=17729-17749

: "${DOMAIN:?set DOMAIN to the certificate domain}"
: "${NODE_ID:?set NODE_ID to a short node name}"

case "$DOMAIN" in
  ''|.*|*..*|*.|*[!a-z0-9.-]*) echo "invalid DOMAIN" >&2; exit 1 ;;
esac
case "$NODE_ID" in
  ''|*[!a-z0-9_]*) echo "invalid NODE_ID" >&2; exit 1 ;;
esac

if [ "$(id -u)" -ne 0 ]; then
  echo "run as root" >&2
  exit 1
fi
if [ "$(uname -m)" != x86_64 ]; then
  echo "x86_64 is required" >&2
  exit 1
fi

for command in getent install nft openssl sha256sum systemctl useradd wget; do
  command -v "$command" >/dev/null 2>&1 || {
    echo "missing command: $command" >&2
    exit 1
  }
done

SERVICE="hysteria-${NODE_ID}-test"
HOP_SERVICE="${SERVICE}-port-hopping"
USER_NAME="$SERVICE"
CONFIG_DIR="/etc/$SERVICE"
MASQ_DIR="/var/lib/$SERVICE/masquerade"
CLIENT_FILE="/root/${SERVICE}-client.yaml"
TABLE_NAME="hysteria_${NODE_ID}_test_hop"
BIN="/usr/local/bin/hysteria-$VERSION"
LINEAGE="/etc/letsencrypt/live/$DOMAIN"

test -s "$LINEAGE/fullchain.pem"
test -s "$LINEAGE/privkey.pem"
openssl x509 -in "$LINEAGE/fullchain.pem" -noout -checkend 2592000
openssl x509 -in "$LINEAGE/fullchain.pem" -noout -ext subjectAltName | grep -Fq "DNS:$DOMAIN"
cert_pub=$(openssl x509 -in "$LINEAGE/fullchain.pem" -pubkey -noout | sha256sum | cut -d' ' -f1)
key_pub=$(openssl pkey -in "$LINEAGE/privkey.pem" -pubout | sha256sum | cut -d' ' -f1)
test "$cert_pub" = "$key_pub"

if ! id "$USER_NAME" >/dev/null 2>&1; then
  useradd --system --user-group --home-dir /nonexistent --shell /usr/sbin/nologin "$USER_NAME"
fi

if [ ! -x "$BIN" ] || ! printf '%s  %s\n' "$SHA256" "$BIN" | sha256sum -c --status; then
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  wget -q --tries=3 -O "$tmp/hysteria" \
    "https://github.com/apernet/hysteria/releases/download/app/v$VERSION/hysteria-linux-amd64"
  printf '%s  %s\n' "$SHA256" "$tmp/hysteria" | sha256sum -c -
  install -m 0755 "$tmp/hysteria" "$BIN"
fi

install -d -m 0750 -o root -g "$USER_NAME" "$CONFIG_DIR"
install -m 0640 -o root -g "$USER_NAME" "$LINEAGE/fullchain.pem" "$CONFIG_DIR/server.crt"
install -m 0640 -o root -g "$USER_NAME" "$LINEAGE/privkey.pem" "$CONFIG_DIR/server.key"

if [ ! -s "$CONFIG_DIR/test-password" ]; then
  openssl rand -hex 24 > "$CONFIG_DIR/test-password"
fi
if [ ! -s "$CONFIG_DIR/stats-secret" ]; then
  openssl rand -hex 24 > "$CONFIG_DIR/stats-secret"
fi
chmod 0640 "$CONFIG_DIR/test-password" "$CONFIG_DIR/stats-secret"
chown root:"$USER_NAME" "$CONFIG_DIR/test-password" "$CONFIG_DIR/stats-secret"

install -d -m 0755 -o root -g "$USER_NAME" "$MASQ_DIR"
cat > "$MASQ_DIR/index.html" <<'EOF'
<!doctype html>
<html lang="en"><meta charset="utf-8"><title>Welcome</title><h1>Welcome</h1></html>
EOF
chmod 0644 "$MASQ_DIR/index.html"
chown root:"$USER_NAME" "$MASQ_DIR/index.html"

password=$(cat "$CONFIG_DIR/test-password")
stats_secret=$(cat "$CONFIG_DIR/stats-secret")
cat > "$CONFIG_DIR/config.yaml" <<EOF
listen: :$PORT

tls:
  cert: $CONFIG_DIR/server.crt
  key: $CONFIG_DIR/server.key
  sniGuard: strict

auth:
  type: userpass
  userpass:
    test: "$password"

acl:
  inline:
    - "reject(0.0.0.0/8)"
    - "reject(10.0.0.0/8)"
    - "reject(100.64.0.0/10)"
    - "reject(127.0.0.0/8)"
    - "reject(169.254.0.0/16)"
    - "reject(172.16.0.0/12)"
    - "reject(192.168.0.0/16)"
    - "reject(224.0.0.0/3)"
    - "reject(::/128)"
    - "reject(::1/128)"
    - "reject(::ffff:0:0/96)"
    - "reject(fc00::/7)"
    - "reject(fe80::/10)"
    - "reject(ff00::/8)"
    - "reject(all, tcp/25)"
    - "reject(all, tcp/465)"
    - "reject(all, tcp/587)"

trafficStats:
  listen: 127.0.0.1:9999
  secret: "$stats_secret"

masquerade:
  type: file
  file:
    dir: $MASQ_DIR
EOF
chmod 0640 "$CONFIG_DIR/config.yaml"
chown root:"$USER_NAME" "$CONFIG_DIR/config.yaml"

cat > "$CONFIG_DIR/port-hopping.nft" <<EOF
table inet $TABLE_NAME {
  chain prerouting {
    type nat hook prerouting priority dstnat; policy accept;
    udp dport $PORT_RANGE counter redirect to :$PORT
  }
}
EOF
chmod 0644 "$CONFIG_DIR/port-hopping.nft"

cat > "/etc/systemd/system/$HOP_SERVICE.service" <<EOF
[Unit]
Description=Hysteria $NODE_ID test node UDP port hopping
Before=$SERVICE.service

[Service]
Type=oneshot
RemainAfterExit=true
ExecStartPre=-/usr/sbin/nft delete table inet $TABLE_NAME
ExecStart=/usr/sbin/nft -f $CONFIG_DIR/port-hopping.nft
ExecStop=-/usr/sbin/nft delete table inet $TABLE_NAME

[Install]
WantedBy=multi-user.target
EOF

cat > "/etc/systemd/system/$SERVICE.service" <<EOF
[Unit]
Description=Hysteria 2 $NODE_ID test node
After=network-online.target $HOP_SERVICE.service
Wants=network-online.target
Requires=$HOP_SERVICE.service

[Service]
User=$USER_NAME
Group=$USER_NAME
ExecStart=$BIN server -c $CONFIG_DIR/config.yaml --disable-update-check --log-level info
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
RestrictAddressFamilies=AF_INET AF_INET6
LockPersonality=true

[Install]
WantedBy=multi-user.target
EOF

hook="/etc/letsencrypt/renewal-hooks/deploy/$SERVICE"
install -d -m 0755 /etc/letsencrypt/renewal-hooks/deploy
cat > "$hook" <<EOF
#!/bin/sh
set -eu
[ "\${RENEWED_LINEAGE:-}" = "$LINEAGE" ] || exit 0
install -m 0640 -o root -g $USER_NAME "\$RENEWED_LINEAGE/fullchain.pem" $CONFIG_DIR/server.crt
install -m 0640 -o root -g $USER_NAME "\$RENEWED_LINEAGE/privkey.pem" $CONFIG_DIR/server.key
systemctl try-restart $SERVICE.service
EOF
chmod 0755 "$hook"

cat > "$CLIENT_FILE" <<EOF
server: $DOMAIN:$PORT_RANGE
auth: "test:$password"
tls:
  sni: $DOMAIN
EOF
chmod 0600 "$CLIENT_FILE"

systemctl stop "$SERVICE.service" "$HOP_SERVICE.service" 2>/dev/null || true
nft delete table inet "$TABLE_NAME" 2>/dev/null || true
nft -c -f "$CONFIG_DIR/port-hopping.nft"
systemd-analyze verify "/etc/systemd/system/$SERVICE.service" "/etc/systemd/system/$HOP_SERVICE.service"
systemctl daemon-reload
systemctl enable --now "$HOP_SERVICE.service"
systemctl enable --now "$SERVICE.service"
systemctl is-active --quiet "$HOP_SERVICE.service"
systemctl is-active --quiet "$SERVICE.service"
nft list table inet "$TABLE_NAME" >/dev/null

i=0
while [ "$i" -lt 10 ]; do
  if wget -qO- --header="Authorization: $stats_secret" http://127.0.0.1:9999/online >/dev/null; then
    echo "$SERVICE is ready"
    exit 0
  fi
  i=$((i + 1))
  sleep 1
done

echo "$SERVICE stats endpoint did not become ready" >&2
exit 1
