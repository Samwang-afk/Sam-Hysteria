#!/bin/sh
set -eu

SERVICE_USER=hysteria-control
CONFIG_DIR=/etc/hysteria-control
STATE_DIR=/var/lib/hysteria-control
BACKUP_DIR=/var/backups/hysteria-control
APP_DIR=/usr/local/lib/hysteria-control
DOWNLOAD_DIR=/usr/local/share/sam-hysteria
APK_NAME=Sam-Hysteria-0.2.5-arm64.apk
SOURCE_NAME=Sam-Hysteria-0.2.5-source.zip
DOMAIN=hy2.localhost.gs.cn
SERVER=168.93.198.4
SOURCE_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

if [ "$(id -u)" -ne 0 ]; then
  echo "run as root" >&2
  exit 1
fi
timedatectl set-timezone Asia/Shanghai
umask 0077
if [ ! -s "$SOURCE_DIR/control.py" ]; then
  echo "control.py must be next to install.sh" >&2
  exit 1
fi
if [ ! -s "$SOURCE_DIR/static/admin/tabler.min.css" ] || \
   [ ! -s "$SOURCE_DIR/static/admin/manrope-latin.woff2" ] || \
   [ ! -s "$SOURCE_DIR/THIRD-PARTY-NOTICES.md" ]; then
  echo "administrator static assets and notices are missing" >&2
  exit 1
fi
if [ ! -s "$SOURCE_DIR/$APK_NAME" ] || [ ! -s "$SOURCE_DIR/$SOURCE_NAME" ]; then
  echo "APK and corresponding source archive must be next to install.sh" >&2
  exit 1
fi
if [ ! -s "$SOURCE_DIR/install-hysteria.sh" ] && [ ! -s /root/install-hysteria.sh ]; then
  echo "install-hysteria.sh not found" >&2
  exit 1
fi
apk_sha256=$(sha256sum "$SOURCE_DIR/$APK_NAME" | cut -d ' ' -f 1)
source_sha256=$(sha256sum "$SOURCE_DIR/$SOURCE_NAME" | cut -d ' ' -f 1)
if ! id "$SERVICE_USER" >/dev/null 2>&1; then
  useradd --system --home-dir /nonexistent --shell /usr/sbin/nologin "$SERVICE_USER"
fi

install -d -m 0755 -o root -g root "$APP_DIR"
install -d -m 0755 -o root -g root "$APP_DIR/static/admin"
install -d -m 0755 -o root -g root "$DOWNLOAD_DIR"
install -d -m 0750 -o root -g "$SERVICE_USER" "$CONFIG_DIR"
install -d -m 0750 -o "$SERVICE_USER" -g "$SERVICE_USER" "$STATE_DIR"
install -d -m 0700 -o root -g root "$BACKUP_DIR"
backup_stamp=$(date -u +%Y%m%dT%H%M%SZ)
if [ -s /etc/hysteria/config.yaml ]; then
  install -m 0600 -o root -g root /etc/hysteria/config.yaml \
    "$BACKUP_DIR/hysteria-config.yaml.$backup_stamp.bak"
fi
if [ -s "$STATE_DIR/control.db" ]; then
  backup_db="$BACKUP_DIR/control.db.$backup_stamp.bak"
  /usr/bin/python3 -c 'import sqlite3,sys; source=sqlite3.connect(sys.argv[1]); clean=sqlite3.connect(":memory:"); source.backup(clean); clean.execute("DROP TABLE IF EXISTS domain_observations"); clean.commit(); clean.execute("VACUUM"); target=sqlite3.connect(sys.argv[2]); clean.backup(target); assert target.execute("SELECT name FROM sqlite_master WHERE type=? AND name=?", ("table", "domain_observations")).fetchone() is None; assert target.execute("PRAGMA integrity_check").fetchone() == ("ok",); target.close(); clean.close(); source.close()' \
    "$STATE_DIR/control.db" "$backup_db"
  chmod 0600 "$backup_db"
  chown root:root "$backup_db"
fi
if [ -s "$APP_DIR/control.py" ]; then
  cp -p "$APP_DIR/control.py" "$BACKUP_DIR/control.py.$backup_stamp.bak"
fi
install -m 0755 -o root -g root "$SOURCE_DIR/control.py" "$APP_DIR/control.py"
install -m 0644 -o root -g root "$SOURCE_DIR/portal.py" "$APP_DIR/portal.py"
install -d -m 0755 -o root -g root "$APP_DIR/static/portal"
for file in index.html portal.js Geist-Variable.woff2 Geist-OFL.txt; do
  install -m 0644 -o root -g root "$SOURCE_DIR/static/portal/$file" "$APP_DIR/static/portal/$file"
done
install -m 0644 -o root -g root "$SOURCE_DIR/static/admin/tabler.min.css" \
  "$APP_DIR/static/admin/tabler.min.css"
install -m 0644 -o root -g root "$SOURCE_DIR/static/admin/manrope-latin.woff2" \
  "$APP_DIR/static/admin/manrope-latin.woff2"
install -m 0644 -o root -g root "$SOURCE_DIR/THIRD-PARTY-NOTICES.md" \
  "$APP_DIR/THIRD-PARTY-NOTICES.md"
install -m 0644 -o root -g root "$SOURCE_DIR/$APK_NAME" "$DOWNLOAD_DIR/$APK_NAME"
install -m 0644 -o root -g root "$SOURCE_DIR/$SOURCE_NAME" "$DOWNLOAD_DIR/$SOURCE_NAME"

LE_DIR="/etc/letsencrypt/live/$DOMAIN"
if [ ! -s "$LE_DIR/fullchain.pem" ] || [ ! -s "$LE_DIR/privkey.pem" ]; then
  echo "Let's Encrypt certificate for $DOMAIN not found" >&2
  exit 1
fi
if [ ! -s /etc/hysteria/stats-secret ] || [ ! -s /etc/hysteria/test-password ]; then
  echo "Hysteria secrets not found" >&2
  exit 1
fi

install -m 0640 -o root -g "$SERVICE_USER" "$LE_DIR/fullchain.pem" "$CONFIG_DIR/server.crt"
install -m 0640 -o root -g "$SERVICE_USER" "$LE_DIR/privkey.pem" "$CONFIG_DIR/server.key"
install -m 0640 -o root -g "$SERVICE_USER" /etc/hysteria/stats-secret "$CONFIG_DIR/stats-secret"
if [ ! -s "$CONFIG_DIR/master.key" ]; then
  openssl rand 32 > "$CONFIG_DIR/master.key"
fi
chmod 0640 "$CONFIG_DIR/master.key"
chown root:"$SERVICE_USER" "$CONFIG_DIR/master.key"

cat > "$CONFIG_DIR/config.json" <<EOF
{
  "db": "$STATE_DIR/control.db",
  "master_key": "$CONFIG_DIR/master.key",
  "cert": "$CONFIG_DIR/server.crt",
  "key": "$CONFIG_DIR/server.key",
  "public_listen": "0.0.0.0",
  "public_port": 17748,
  "auth_listen": "127.0.0.1",
  "auth_port": 18080,
  "stats_url": "http://127.0.0.1:9999",
  "stats_secret": "$CONFIG_DIR/stats-secret",
  "server": "$SERVER:17729-17749",
  "sni": "$DOMAIN",
  "download_apk": "$DOWNLOAD_DIR/$APK_NAME",
  "download_apk_sha256": "$apk_sha256",
  "download_source": "$DOWNLOAD_DIR/$SOURCE_NAME",
  "download_source_sha256": "$source_sha256",
  "download_version": "0.2.5"
}
EOF
chmod 0640 "$CONFIG_DIR/config.json"
chown root:"$SERVICE_USER" "$CONFIG_DIR/config.json"

cat > /usr/local/sbin/hyctl <<'EOF'
#!/bin/sh
umask 0077
exec runuser -u hysteria-control -- /usr/bin/python3 /usr/local/lib/hysteria-control/control.py "$@"
EOF
chmod 0750 /usr/local/sbin/hyctl
chown root:root /usr/local/sbin/hyctl

/usr/bin/python3 "$APP_DIR/control.py" self-test
runuser -u "$SERVICE_USER" -- /usr/bin/python3 "$APP_DIR/control.py" init
shared_state=$(runuser -u "$SERVICE_USER" -- /usr/bin/python3 -c \
  'import sqlite3,sys; db=sqlite3.connect(sys.argv[1]); print("exists" if db.execute("SELECT 1 FROM accounts WHERE name=? LIMIT 1", ("shared",)).fetchone() else "missing")' \
  "$STATE_DIR/control.db")
if [ "$shared_state" = missing ]; then
  runuser -u "$SERVICE_USER" -- /usr/bin/python3 "$APP_DIR/control.py" account-add shared
  shared_credential="test:$(cat /etc/hysteria/test-password)"
  printf '%s' "$shared_credential" | runuser -u "$SERVICE_USER" -- \
    /usr/bin/python3 "$APP_DIR/control.py" credential-import shared shadowrocket_shared shadowrocket
  unset shared_credential
fi
unset shared_state

cat > /etc/systemd/system/hysteria-control.service <<'EOF'
[Unit]
Description=Hysteria account and activation control
After=network-online.target
Wants=network-online.target

[Service]
User=hysteria-control
Group=hysteria-control
ExecStart=/usr/bin/python3 /usr/local/lib/hysteria-control/control.py serve
Restart=on-failure
RestartSec=3
UMask=0077
StandardOutput=null
StandardError=journal
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
ReadWritePaths=/var/lib/hysteria-control
RestrictAddressFamilies=AF_INET AF_INET6
LockPersonality=true

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable hysteria-control
systemctl restart hysteria-control
systemctl is-active --quiet hysteria-control
for _ in 1 2 3 4 5; do
  if wget -qO- --header='Content-Type: application/json' \
    --post-data='{"auth":"invalid"}' http://127.0.0.1:18080/auth | grep -q '"ok":false'; then
    break
  fi
  sleep 1
done
wget -qO- --header='Content-Type: application/json' \
  --post-data='{"auth":"invalid"}' http://127.0.0.1:18080/auth | grep -q '"ok":false'

touch "$CONFIG_DIR/enabled"
chmod 0640 "$CONFIG_DIR/enabled"
if [ -s "$SOURCE_DIR/install-hysteria.sh" ]; then
  /bin/sh "$SOURCE_DIR/install-hysteria.sh"
elif [ -s /root/install-hysteria.sh ]; then
  /bin/sh /root/install-hysteria.sh
else
  echo "install-hysteria.sh not found" >&2
  exit 1
fi

echo "Hysteria control is active on TCP 17748"
