#!/bin/sh
set -eu

VERSION=2.12.1
SHA256=ffc032c7ca6b78676d337097ca7f61bebc3a90a4f3a656693adf368f304cdbc7
DOMAIN=hy2.localhost.gs.cn
PORT=17744
PORT_RANGE=17729-17749
PUBLIC_HTTPS_PORT=17748
CONFIG_DIR=/etc/hysteria
CLIENT_FILE=/root/hysteria-client.yaml
MASQ_DIR=/var/lib/hysteria/masquerade

if [ "$(id -u)" -ne 0 ]; then
  echo "run as root" >&2
  exit 1
fi

if ! id hysteria >/dev/null 2>&1; then
  useradd --system --home-dir /nonexistent --shell /usr/sbin/nologin hysteria
fi

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
wget -q --tries=3 -O "$tmp/hysteria" \
  "https://github.com/apernet/hysteria/releases/download/app/v${VERSION}/hysteria-linux-amd64"
echo "$SHA256  $tmp/hysteria" | sha256sum -c -
install -m 0755 "$tmp/hysteria" /usr/local/bin/hysteria

install -d -m 0750 -o root -g hysteria "$CONFIG_DIR"
LE_DIR="/etc/letsencrypt/live/$DOMAIN"
public_cert=false
if [ -s "$LE_DIR/fullchain.pem" ] && [ -s "$LE_DIR/privkey.pem" ]; then
  install -m 0640 -o root -g hysteria "$LE_DIR/fullchain.pem" "$CONFIG_DIR/server.crt"
  install -m 0640 -o root -g hysteria "$LE_DIR/privkey.pem" "$CONFIG_DIR/server.key"
  public_cert=true
elif [ ! -s "$CONFIG_DIR/server.key" ] || ! openssl x509 -in "$CONFIG_DIR/server.crt" -noout -ext subjectAltName 2>/dev/null | grep -Fq "DNS:$DOMAIN"; then
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes \
    -days 825 -subj "/CN=$DOMAIN" -addext "subjectAltName=DNS:$DOMAIN" \
    -keyout "$CONFIG_DIR/server.key" -out "$CONFIG_DIR/server.crt"
fi
chmod 0640 "$CONFIG_DIR/server.key" "$CONFIG_DIR/server.crt"
chown root:hysteria "$CONFIG_DIR/server.key" "$CONFIG_DIR/server.crt"

if [ ! -s "$CONFIG_DIR/test-password" ]; then
  openssl rand -hex 24 > "$CONFIG_DIR/test-password"
fi
if [ ! -s "$CONFIG_DIR/stats-secret" ]; then
  openssl rand -hex 24 > "$CONFIG_DIR/stats-secret"
fi
chmod 0640 "$CONFIG_DIR/test-password" "$CONFIG_DIR/stats-secret"
chown root:hysteria "$CONFIG_DIR/test-password" "$CONFIG_DIR/stats-secret"

install -d -m 0755 -o root -g hysteria "$MASQ_DIR"
cat > "$MASQ_DIR/index.html" <<'EOF'
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Welcome</title>
  <style>
    body { max-width: 42rem; margin: 15vh auto; padding: 0 1.5rem; color: #202124; font: 16px/1.6 system-ui, sans-serif; }
    h1 { font-size: 2rem; font-weight: 600; }
  </style>
</head>
<body>
  <h1>Welcome</h1>
  <p>This site is online.</p>
</body>
</html>
EOF
printf 'User-agent: *\nDisallow: /\n' > "$MASQ_DIR/robots.txt"
chmod 0644 "$MASQ_DIR/index.html" "$MASQ_DIR/robots.txt"
chown root:hysteria "$MASQ_DIR/index.html" "$MASQ_DIR/robots.txt"

password=$(cat "$CONFIG_DIR/test-password")
stats_secret=$(cat "$CONFIG_DIR/stats-secret")
fingerprint=$(openssl x509 -noout -fingerprint -sha256 -in "$CONFIG_DIR/server.crt" | cut -d= -f2)

cat > "$CONFIG_DIR/config.yaml" <<EOF
listen: :$PORT

tls:
  cert: $CONFIG_DIR/server.crt
  key: $CONFIG_DIR/server.key
  sniGuard: strict
EOF

if [ -f /etc/hysteria-control/enabled ]; then
  cat >> "$CONFIG_DIR/config.yaml" <<'EOF'
auth:
  type: http
  http:
    url: http://127.0.0.1:18080/auth
    insecure: false
EOF
else
  cat >> "$CONFIG_DIR/config.yaml" <<EOF
auth:
  type: userpass
  userpass:
    test: "$password"
EOF
fi

cat >> "$CONFIG_DIR/config.yaml" <<EOF
sniff:
  enable: true
  timeout: 2s
  rewriteDomain: false
  tcpPorts: 80,443
  udpPorts: "0" # ponytail: 2.12.1 has no "none" value; replace when upstream adds one.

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
chown root:hysteria "$CONFIG_DIR/config.yaml"

if [ "$public_cert" = true ]; then
  install -d -m 0755 /etc/letsencrypt/renewal-hooks/deploy
  cat > /etc/letsencrypt/renewal-hooks/deploy/hysteria-server <<'EOF'
#!/bin/sh
[ "$RENEWED_LINEAGE" = "/etc/letsencrypt/live/hy2.localhost.gs.cn" ] || exit 0
install -m 0640 -o root -g hysteria "$RENEWED_LINEAGE/fullchain.pem" /etc/hysteria/server.crt
install -m 0640 -o root -g hysteria "$RENEWED_LINEAGE/privkey.pem" /etc/hysteria/server.key
systemctl try-restart hysteria-server
if id hysteria-control >/dev/null 2>&1 && [ -d /etc/hysteria-control ]; then
  install -m 0640 -o root -g hysteria-control "$RENEWED_LINEAGE/fullchain.pem" /etc/hysteria-control/server.crt
  install -m 0640 -o root -g hysteria-control "$RENEWED_LINEAGE/privkey.pem" /etc/hysteria-control/server.key
  systemctl try-restart hysteria-control
fi
EOF
  chmod 0755 /etc/letsencrypt/renewal-hooks/deploy/hysteria-server
fi

cat > "$CONFIG_DIR/port-hopping.nft" <<EOF
table inet hysteria_port_hopping {
  chain prerouting {
    type nat hook prerouting priority dstnat; policy accept;
    udp dport $PORT_RANGE redirect to :$PORT
    tcp dport 443 redirect to :$PUBLIC_HTTPS_PORT
  }
}
EOF
chmod 0644 "$CONFIG_DIR/port-hopping.nft"

cat > /etc/systemd/system/hysteria-port-hopping.service <<'EOF'
[Unit]
Description=Hysteria UDP port hopping and public HTTPS redirect
After=nftables.service
Before=hysteria-server.service

[Service]
Type=oneshot
RemainAfterExit=true
ExecStartPre=/bin/sh -c '/usr/sbin/nft delete table inet hysteria_port_hopping 2>/dev/null || true'
ExecStart=/usr/sbin/nft -f /etc/hysteria/port-hopping.nft
ExecStop=/bin/sh -c '/usr/sbin/nft delete table inet hysteria_port_hopping 2>/dev/null || true'

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/hysteria-server.service <<'EOF'
[Unit]
Description=Hysteria 2 server
After=network-online.target
Wants=network-online.target hysteria-port-hopping.service
After=hysteria-port-hopping.service

[Service]
User=hysteria
Group=hysteria
ExecStart=/usr/local/bin/hysteria server -c /etc/hysteria/config.yaml --disable-update-check --log-level warn
Restart=on-failure
RestartSec=3
StandardOutput=null
StandardError=null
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

systemctl daemon-reload
systemctl enable hysteria-port-hopping
systemctl restart hysteria-port-hopping
systemctl is-active --quiet hysteria-port-hopping
nft list table inet hysteria_port_hopping >/dev/null
systemctl enable hysteria-server
systemctl restart hysteria-server
systemctl is-active --quiet hysteria-server
for _ in 1 2 3 4 5; do
  if wget -qO- --header="Authorization: $stats_secret" http://127.0.0.1:9999/online >/dev/null; then
    break
  fi
  sleep 1
done
wget -qO- --header="Authorization: $stats_secret" http://127.0.0.1:9999/online >/dev/null

cat > "$CLIENT_FILE" <<EOF
server: $DOMAIN:$PORT_RANGE
auth: "test:$password"
tls:
  sni: $DOMAIN
EOF
if [ "$public_cert" = false ]; then
  cat >> "$CLIENT_FILE" <<EOF
  pinSHA256: "$fingerprint"
  ca: server.crt
EOF
fi
cat >> "$CLIENT_FILE" <<EOF
socks5:
  listen: 127.0.0.1:1080
http:
  listen: 127.0.0.1:1081
EOF
chmod 0600 "$CLIENT_FILE"

echo "Hysteria $VERSION is active on UDP $PORT_RANGE"
