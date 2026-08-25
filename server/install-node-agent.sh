#!/bin/sh
set -eu

umask 0077

SERVICE_USER=sam-node-agent
SERVICE=sam-node-agent.service
OLD_SERVICE=hysteria-control.service
COMPAT_SERVICE=sam-node-compat.service
CONFIG_DIR=/etc/sam-node-agent
STATE_DIR=/var/lib/sam-node-agent
TRANSITION_DIR=/var/lib/sam-node-transition
APP_DIR=/usr/local/lib/sam-node-agent
CONFIG=$CONFIG_DIR/config.json
COMPAT_APP=$APP_DIR/compat_proxy.py
COMPAT_CONFIG=/etc/hysteria-control/sam-node-compat.json
LEGACY_CONFIG=/etc/hysteria-control/config.json
COMPAT_CERT=${COMPAT_CERT:-/etc/hysteria-control/server.crt}
COMPAT_KEY=${COMPAT_KEY:-/etc/hysteria-control/server.key}
COMPAT_HOST=${COMPAT_HOST:-}
COMPAT_DOWNLOAD_URL=${COMPAT_DOWNLOAD_URL:-https://download.samutcheck.pro}
ACTIVE_MARKER=$CONFIG_DIR/active
READY_MARKER=$CONFIG_DIR/compatibility-ready
RESTORE_MARKER=$TRANSITION_DIR/restore-agent-active
ROLLBACK_RECORD=$CONFIG_DIR/rollback
SOURCE_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
CENTRAL_URL=${CENTRAL_URL:-https://samutcheck.pro}

if [ "$(id -u)" -ne 0 ]; then
  echo "run as root" >&2
  exit 1
fi
if [ -e "$ACTIVE_MARKER" ]; then
  echo "node agent is active; run sam-node-agentctl rollback-auth before updating" >&2
  exit 1
fi
if [ -e "$RESTORE_MARKER" ] || [ -e "$ROLLBACK_RECORD" ]; then
  echo "Auth transition is incomplete; finish it with sam-node-agentctl before updating" >&2
  exit 1
fi
: "${NODE_ID:?set NODE_ID}"
: "${NODE_KEY_FILE:?set NODE_KEY_FILE to a root-readable key file}"
case "$NODE_ID" in
  *[!a-z0-9_-]*|'') echo "invalid NODE_ID" >&2; exit 1 ;;
esac
case "$NODE_ID" in
  [a-z0-9]*) ;;
  *) echo "invalid NODE_ID" >&2; exit 1 ;;
esac
if [ ${#NODE_ID} -gt 64 ]; then
  echo "invalid NODE_ID" >&2
  exit 1
fi
if [ ! -s "$SOURCE_DIR/node_agent.py" ]; then
  echo "node_agent.py must be next to this script" >&2
  exit 1
fi
if [ ! -s "$SOURCE_DIR/compat_proxy.py" ]; then
  echo "compat_proxy.py must be next to this script" >&2
  exit 1
fi
if [ ! -s "$NODE_KEY_FILE" ]; then
  echo "node key file not found" >&2
  exit 1
fi
if [ ! -s /etc/hysteria/stats-secret ]; then
  echo "Hysteria Stats secret not found" >&2
  exit 1
fi
if ! id hysteria-control >/dev/null 2>&1; then
  echo "legacy Hysteria control user not found" >&2
  exit 1
fi
for path in "$LEGACY_CONFIG" "$COMPAT_CERT" "$COMPAT_KEY"; do
  if [ ! -s "$path" ]; then
    echo "legacy Hysteria control TLS configuration not found" >&2
    exit 1
  fi
done
for command in install python3 runuser systemctl useradd; do
  command -v "$command" >/dev/null 2>&1 || {
    echo "$command is required" >&2
    exit 1
  }
done

/usr/bin/python3 "$SOURCE_DIR/compat_proxy.py" self-test

if ! id "$SERVICE_USER" >/dev/null 2>&1; then
  useradd --system --home-dir /nonexistent --shell /usr/sbin/nologin "$SERVICE_USER"
fi

install -d -m 0755 -o root -g root "$APP_DIR"
install -d -m 0750 -o root -g "$SERVICE_USER" "$CONFIG_DIR"
install -d -m 0700 -o "$SERVICE_USER" -g "$SERVICE_USER" "$STATE_DIR"
install -d -m 0755 -o root -g root "$TRANSITION_DIR"
install -m 0755 -o root -g root "$SOURCE_DIR/node_agent.py" "$APP_DIR/node_agent.py"
rm -f "$READY_MARKER"
install -m 0755 -o root -g root "$SOURCE_DIR/compat_proxy.py" "$COMPAT_APP"

compat_tmp=$(mktemp /etc/hysteria-control/.sam-node-compat.XXXXXX)
trap 'rm -f "$compat_tmp"' EXIT HUP INT TERM
/usr/bin/python3 - "$compat_tmp" "$LEGACY_CONFIG" "$COMPAT_HOST" \
  "$CENTRAL_URL" "$COMPAT_DOWNLOAD_URL" "$COMPAT_CERT" "$COMPAT_KEY" <<'PY'
import json, sys
output, legacy_path, legacy_host, api_origin, download_origin, cert, key = sys.argv[1:]
if not legacy_host:
    with open(legacy_path, encoding="utf-8") as source:
        legacy_host = json.load(source).get("sni", "")
config = {
    "listen": "0.0.0.0",
    "port": 17748,
    "cert": cert,
    "key": key,
    "legacy_host": legacy_host,
    "api_origin": api_origin.rstrip("/"),
    "download_origin": download_origin.rstrip("/"),
}
with open(output, "w", encoding="utf-8") as target:
    json.dump(config, target, separators=(",", ":"))
    target.write("\n")
PY
chmod 0640 "$compat_tmp"
chown root:hysteria-control "$compat_tmp"
mv "$compat_tmp" "$COMPAT_CONFIG"
trap - EXIT HUP INT TERM
runuser -u hysteria-control -- /usr/bin/python3 "$COMPAT_APP" \
  self-test --config "$COMPAT_CONFIG"
install -m 0600 -o root -g root /dev/null "$READY_MARKER"

same_secret() {
  /usr/bin/python3 - "$1" "$2" <<'PY'
import hmac, pathlib, sys
a = pathlib.Path(sys.argv[1]).read_bytes().strip()
b = pathlib.Path(sys.argv[2]).read_bytes().strip()
raise SystemExit(0 if hmac.compare_digest(a, b) else 1)
PY
}

if [ -e "$CONFIG_DIR/node.key" ]; then
  same_secret "$NODE_KEY_FILE" "$CONFIG_DIR/node.key" || {
    echo "installed node key differs; refusing to replace it" >&2
    exit 1
  }
else
  install -m 0600 -o "$SERVICE_USER" -g "$SERVICE_USER" \
    "$NODE_KEY_FILE" "$CONFIG_DIR/node.key"
fi
if [ -e "$CONFIG_DIR/stats.secret" ]; then
  same_secret /etc/hysteria/stats-secret "$CONFIG_DIR/stats.secret" || {
    echo "installed Stats secret differs; reconcile it before reinstalling" >&2
    exit 1
  }
else
  install -m 0600 -o "$SERVICE_USER" -g "$SERVICE_USER" \
    /etc/hysteria/stats-secret "$CONFIG_DIR/stats.secret"
fi

if [ -e "$CONFIG" ]; then
  /usr/bin/python3 - "$CONFIG" "$NODE_ID" "$CENTRAL_URL" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as source:
    config = json.load(source)
if config.get("node_id") != sys.argv[2] or config.get("central_url", "").rstrip("/") != sys.argv[3].rstrip("/"):
    raise SystemExit("existing node configuration does not match")
if config.get("auth_port") not in (18080, 18081):
    raise SystemExit("existing node Auth port is invalid")
PY
else
  config_tmp=$(mktemp "$CONFIG_DIR/.config.XXXXXX")
  trap 'rm -f "$config_tmp"' EXIT HUP INT TERM
  /usr/bin/python3 - "$config_tmp" "$NODE_ID" "$CENTRAL_URL" <<'PY'
import json, sys
config = {
    "db": "/var/lib/sam-node-agent/agent.db",
    "node_id": sys.argv[2],
    "central_url": sys.argv[3].rstrip("/"),
    "node_key": "/etc/sam-node-agent/node.key",
    "auth_listen": "127.0.0.1",
    "auth_port": 18081,
    "stats_url": "http://127.0.0.1:9999",
    "stats_secret": "/etc/sam-node-agent/stats.secret",
}
with open(sys.argv[1], "w", encoding="utf-8") as output:
    json.dump(config, output, separators=(",", ":"))
    output.write("\n")
PY
  chmod 0640 "$config_tmp"
  chown root:"$SERVICE_USER" "$config_tmp"
  mv "$config_tmp" "$CONFIG"
  trap - EXIT HUP INT TERM
fi

cat > /etc/systemd/system/sam-node-agent.service <<'EOF'
[Unit]
Description=Sam Hysteria node agent
After=network-online.target time-sync.target
Wants=network-online.target time-sync.target

[Service]
User=sam-node-agent
Group=sam-node-agent
ExecStartPre=+/usr/local/sbin/sam-node-agentctl reconcile
ExecStart=/usr/bin/python3 /usr/local/lib/sam-node-agent/node_agent.py --config /etc/sam-node-agent/config.json run
Restart=on-failure
RestartSec=3
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
ProtectKernelLogs=true
ProtectClock=true
CapabilityBoundingSet=
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
ReadWritePaths=/var/lib/sam-node-agent /etc/sam-node-agent /var/lib/sam-node-transition
LockPersonality=true
StandardOutput=null
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/sam-node-compat.service <<'EOF'
[Unit]
Description=Sam legacy HTTPS compatibility proxy
After=network-online.target hysteria-control.service
Wants=network-online.target
ConditionPathExists=/etc/sam-node-agent/active
ConditionPathExists=/etc/sam-node-agent/compatibility-ready

[Service]
User=hysteria-control
Group=hysteria-control
ExecStartPre=+/bin/sh -c '! /usr/bin/systemctl is-active --quiet hysteria-control.service'
ExecStart=/usr/bin/python3 /usr/local/lib/sam-node-agent/compat_proxy.py run --config /etc/hysteria-control/sam-node-compat.json
ExecStartPost=/usr/bin/python3 /usr/local/lib/sam-node-agent/compat_proxy.py health-check --config /etc/hysteria-control/sam-node-compat.json
Restart=on-failure
RestartSec=3
TimeoutStartSec=15
UMask=0077
Environment=PYTHONDONTWRITEBYTECODE=1
NoNewPrivileges=true
PrivateTmp=true
PrivateDevices=true
ProtectSystem=strict
ProtectHome=true
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
ProtectKernelLogs=true
ProtectClock=true
CapabilityBoundingSet=
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
LockPersonality=true
StandardOutput=null
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF

install -d -m 0755 -o root -g root /etc/systemd/system/hysteria-control.service.d
cat > /etc/systemd/system/hysteria-control.service.d/90-sam-node-agent.conf <<'EOF'
[Unit]
ConditionPathExists=!/etc/sam-node-agent/active
ConditionPathExists=!/var/lib/sam-node-transition/final-snapshot-seal
EOF

cat > /usr/local/sbin/sam-node-agentctl <<'EOF'
#!/bin/sh
set -eu
umask 0077

SERVICE_USER=sam-node-agent
AGENT=sam-node-agent.service
OLD=hysteria-control.service
COMPAT=sam-node-compat.service
CONFIG=/etc/sam-node-agent/config.json
DB=/var/lib/sam-node-agent/agent.db
ACTIVE=/etc/sam-node-agent/active
READY=/etc/sam-node-agent/compatibility-ready
APP=/usr/local/lib/sam-node-agent/node_agent.py
COMPAT_APP=/usr/local/lib/sam-node-agent/compat_proxy.py
COMPAT_CONFIG=/etc/hysteria-control/sam-node-compat.json
LEGACY_CONTROL=/usr/local/lib/hysteria-control/control.py
LEGACY_DB=/var/lib/hysteria-control/control.db
DISCARD_STATS=/var/lib/sam-node-transition/discard-old-stats
RESTORE_ACTIVE=/var/lib/sam-node-transition/restore-agent-active
REMIGRATION_REQUIRED=/var/lib/sam-node-transition/requires-remigration
FINAL_SNAPSHOT=/var/lib/sam-node-transition/final-snapshot-seal

if [ "$(id -u)" -ne 0 ]; then
  echo "run as root" >&2
  exit 1
fi

agent() {
  runuser -u "$SERVICE_USER" -- /usr/bin/python3 "$APP" --config "$CONFIG" "$@"
}

set_port() {
  /usr/bin/python3 - "$CONFIG" "$1" <<'PY'
import json, os, sys, tempfile
path, port = sys.argv[1], int(sys.argv[2])
with open(path, encoding="utf-8") as source:
    config = json.load(source)
config["auth_port"] = port
details = os.stat(path)
fd, temporary = tempfile.mkstemp(prefix=".config.", dir=os.path.dirname(path))
try:
    with os.fdopen(fd, "w", encoding="utf-8") as output:
        json.dump(config, output, separators=(",", ":"))
        output.write("\n")
        output.flush()
        os.fsync(output.fileno())
    os.chmod(temporary, 0o640)
    os.chown(temporary, details.st_uid, details.st_gid)
    os.replace(temporary, path)
    directory = os.open(os.path.dirname(path), os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
except BaseException:
    try:
        os.unlink(temporary)
    except FileNotFoundError:
        pass
    raise
PY
}

force_shadow() {
  runuser -u "$SERVICE_USER" -- /usr/bin/python3 - "$DB" <<'PY'
import sqlite3, sys
db = sqlite3.connect(sys.argv[1])
db.execute("BEGIN IMMEDIATE")
db.execute("INSERT INTO meta(key,value) VALUES('mode','shadow') ON CONFLICT(key) DO UPDATE SET value='shadow'")
db.commit()
PY
}

recover_active() {
  if [ -e "$RESTORE_ACTIVE" ]; then
    active_restore_matches || return 1
    legacy_discard_pending || return 1
    if check_mode active; then return 0; fi
    check_mode shadow || return 1
    agent resume-active >/dev/null && check_mode active
    return
  fi
  agent recover-active >/dev/null && check_mode active
}

check_cache() {
  agent status | /usr/bin/python3 -c 'import json,sys; raise SystemExit(0 if json.load(sys.stdin)["cache_fresh"] else "Auth cache is not fresh")'
}

check_mode() {
  agent status | /usr/bin/python3 -c 'import json,sys; expected=sys.argv[1]; raise SystemExit(0 if json.load(sys.stdin)["mode"] == expected else 1)' "$1"
}

check_auth_port() {
  /usr/bin/python3 - "$1" <<'PY'
import http.client, json, sys
body = b'{"auth":""}'
connection = http.client.HTTPConnection("127.0.0.1", int(sys.argv[1]), timeout=3)
try:
    connection.request("POST", "/auth", body, {"Content-Type":"application/json", "Content-Length":str(len(body))})
    response = connection.getresponse()
    payload = json.loads(response.read())
    if response.status != 200 or payload != {"ok": False, "id": ""}:
        raise SystemExit("local Auth check failed")
finally:
    connection.close()
PY
}

check_listener() {
  /usr/bin/python3 - "$1" <<'PY'
import socket, sys
with socket.create_connection(("127.0.0.1", int(sys.argv[1])), timeout=3):
    pass
PY
}

wait_old_auth() {
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    if old_auth_healthy >/dev/null 2>&1; then return 0; fi
    sleep 1
  done
  return 1
}

wait_compat() {
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    if systemctl is-active --quiet "$COMPAT" && \
       check_listener 17748 >/dev/null 2>&1; then return 0; fi
    sleep 1
  done
  return 1
}

stop_service() {
  systemctl stop "$1" && ! systemctl is-active --quiet "$1"
}

old_auth_healthy() {
  systemctl is-active --quiet "$OLD" && check_auth_port 18080
}

old_state_healthy() {
  [ ! -e "$ACTIVE" ] && old_auth_healthy && \
    { ! systemctl is-active --quiet "$AGENT" || check_mode shadow; }
}

auth_url_configured() {
  grep -Eq '^[[:space:]]*url:[[:space:]]*http://127[.]0[.]0[.]1:18080/auth([[:space:]]*(#.*)?)?$' /etc/hysteria/config.yaml
}

legacy_discard_supported() {
  grep -Eq '^LEGACY_STATS_DISCARD_PATH = "/var/lib/sam-node-transition/discard-old-stats"$' "$LEGACY_CONTROL"
}

arm_legacy_discard() {
  legacy_discard_supported || return 1
  /usr/bin/python3 - "$DISCARD_STATS" <<'PY'
import os, secrets, sys, tempfile
path = sys.argv[1]
fd, temporary = tempfile.mkstemp(prefix=".discard.", dir=os.path.dirname(path))
try:
    os.write(fd, (secrets.token_hex(16) + "\n").encode("ascii"))
    os.fchmod(fd, 0o644)
    os.fsync(fd)
finally:
    os.close(fd)
try:
    os.replace(temporary, path)
    directory = os.open(os.path.dirname(path), os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
finally:
    try:
        os.unlink(temporary)
    except FileNotFoundError:
        pass
PY
}

legacy_discard_state() {
  /usr/bin/python3 - "$DISCARD_STATS" "$LEGACY_DB" <<'PY'
import re, sqlite3, sys
try:
    with open(sys.argv[1], encoding="ascii") as marker:
        token = marker.read(65).strip()
except FileNotFoundError:
    print("absent")
    raise SystemExit
if not re.fullmatch(r"[0-9a-f]{32}", token):
    raise SystemExit("invalid legacy Stats discard token")
try:
    db = sqlite3.connect(f"file:{sys.argv[2]}?mode=ro", uri=True, timeout=1)
    row = db.execute(
        "SELECT value FROM meta WHERE key = 'legacy_stats_discard_token_v1'"
    ).fetchone()
finally:
    try:
        db.close()
    except NameError:
        pass
print("consumed" if row and row[0] == token else "pending")
PY
}

legacy_discard_ready() {
  state=$(legacy_discard_state) || return 1
  [ "$state" != pending ]
}

legacy_discard_pending() {
  [ "$(legacy_discard_state)" = pending ]
}

legacy_discard_consumed() {
  [ "$(legacy_discard_state)" = consumed ]
}

wait_legacy_discard() {
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    if legacy_discard_consumed; then return 0; fi
    legacy_discard_pending || return 1
    sleep 1
  done
  return 1
}

write_marker() {
  /usr/bin/python3 - "$1" <<'PY'
import os, sys
path = sys.argv[1]
fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
try:
    os.fchmod(fd, 0o600)
    os.fsync(fd)
finally:
    os.close(fd)
directory = os.open(os.path.dirname(path), os.O_RDONLY)
try:
    os.fsync(directory)
finally:
    os.close(directory)
PY
}

clear_marker() {
  /usr/bin/python3 - "$1" <<'PY'
import os, sys
path = sys.argv[1]
try:
    os.unlink(path)
except FileNotFoundError:
    pass
directory = os.open(os.path.dirname(path), os.O_RDONLY)
try:
    os.fsync(directory)
finally:
    os.close(directory)
PY
}

final_snapshot() {
  /usr/bin/python3 - "$LEGACY_DB" "$FINAL_SNAPSHOT" "$1" <<'PY'
import hashlib, os, sqlite3, stat, sys, tempfile, urllib.parse

database, marker, operation = sys.argv[1:]
if operation not in ("write", "check"):
    raise SystemExit("invalid final snapshot operation")

def check_journals():
    for suffix in ("-wal", "-journal"):
        try:
            if os.path.getsize(database + suffix):
                raise SystemExit("legacy DB has an uncheckpointed journal")
        except FileNotFoundError:
            pass

check_journals()
if operation == "write":
    uri = "file:" + urllib.parse.quote(database, safe="/") + "?mode=ro&immutable=1"
    with sqlite3.connect(uri, uri=True, timeout=1) as db:
        if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise SystemExit("legacy DB quick_check failed")
else:
    details = os.lstat(marker)
    if not stat.S_ISREG(details.st_mode) or details.st_uid != 0 or stat.S_IMODE(details.st_mode) != 0o600:
        raise SystemExit("invalid final snapshot seal")
    with open(marker, "rb") as source:
        sealed = source.read(80)

flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
fd = os.open(database, flags)
try:
    before = os.fstat(fd)
    if not stat.S_ISREG(before.st_mode):
        raise SystemExit("legacy DB is not a regular file")
    digest = hashlib.sha256()
    while chunk := os.read(fd, 1024 * 1024):
        digest.update(chunk)
    after = os.fstat(fd)
finally:
    os.close(fd)
identity = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
if identity(before) != identity(after):
    raise SystemExit("legacy DB changed while sealing")
check_journals()
record = ("sha256:" + digest.hexdigest() + "\n").encode("ascii")

if operation == "check":
    if sealed != record:
        raise SystemExit("final snapshot seal no longer matches the legacy DB")
    raise SystemExit(0)

fd, temporary = tempfile.mkstemp(prefix=".final-snapshot.", dir=os.path.dirname(marker))
try:
    with os.fdopen(fd, "wb") as output:
        output.write(record)
        output.flush()
        os.fsync(output.fileno())
    os.chmod(temporary, 0o600)
    os.chown(temporary, 0, 0)
    os.replace(temporary, marker)
    directory = os.open(os.path.dirname(marker), os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
finally:
    try:
        os.unlink(temporary)
    except FileNotFoundError:
        pass
PY
}

write_final_snapshot() { final_snapshot write; }
final_snapshot_matches() { final_snapshot check; }

sealed_legacy_ready() {
  ! systemctl is-active --quiet "$OLD" && \
    ! check_listener 18080 >/dev/null 2>&1 && final_snapshot_matches
}

legacy_source_ready() {
  old_state_healthy || sealed_legacy_ready
}

legacy_switch_ready() {
  systemctl is-active --quiet "$OLD" || sealed_legacy_ready
}

invalidate_final_snapshot() {
  if [ -e "$FINAL_SNAPSHOT" ]; then
    write_marker "$REMIGRATION_REQUIRED" || return 1
    clear_marker "$FINAL_SNAPSHOT"
  fi
}

seal_final_snapshot() {
  [ ! -e "$ACTIVE" ] && [ ! -e "$RESTORE_ACTIVE" ] && \
    [ ! -e /etc/sam-node-agent/rollback ] || {
      echo "cannot seal during an Auth transition" >&2
      return 1
    }
  ! systemctl is-active --quiet "$OLD" || {
    echo "stop $OLD before sealing the final snapshot" >&2
    return 1
  }
  ! check_listener 18080 >/dev/null 2>&1 || {
    echo "Auth port 18080 is still listening" >&2
    return 1
  }
  systemctl is-active --quiet "$AGENT" && check_mode shadow && check_cache && \
    agent check-auth >/dev/null && legacy_discard_ready || {
      echo "node Agent must be healthy, fresh, and shadow before sealing" >&2
      return 1
    }
  write_final_snapshot
  if ! sealed_legacy_ready || ! check_mode shadow || ! check_cache; then
    clear_marker "$FINAL_SNAPSHOT" || true
    echo "final snapshot state changed while sealing" >&2
    return 1
  fi
  echo "final legacy snapshot sealed; migrate this exact DB before switch-auth"
}

write_active() {
  write_marker "$ACTIVE"
}

clear_active() {
  clear_marker "$ACTIVE"
}

arm_active_restore() {
  status=$(agent status) || return 1
  /usr/bin/python3 - "$ACTIVE" "$RESTORE_ACTIVE" "$status" <<'PY'
import json, os, re, stat, sys, tempfile
active, path, raw = sys.argv[1:]
details = os.lstat(active)
if not stat.S_ISREG(details.st_mode) or details.st_uid != 0:
    raise SystemExit("invalid active marker")
payload = json.loads(raw)
instance = payload.get("instance_id")
if payload.get("mode") != "active" or not isinstance(instance, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", instance):
    raise SystemExit("Agent is not committed active")
fd, temporary = tempfile.mkstemp(prefix=".restore.", dir=os.path.dirname(path))
try:
    with os.fdopen(fd, "wb") as output:
        output.write(("active:" + instance + "\n").encode("ascii"))
        output.flush()
        os.fsync(output.fileno())
    os.chmod(temporary, 0o644)
    os.chown(temporary, 0, 0)
    os.replace(temporary, path)
    directory = os.open(os.path.dirname(path), os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
finally:
    try:
        os.unlink(temporary)
    except FileNotFoundError:
        pass
PY
}

active_restore_matches() {
  status=$(agent status) || return 1
  /usr/bin/python3 - "$RESTORE_ACTIVE" "$status" <<'PY'
import json, os, re, stat, sys
path, raw = sys.argv[1:]
details = os.lstat(path)
if not stat.S_ISREG(details.st_mode) or details.st_uid != 0 or stat.S_IMODE(details.st_mode) != 0o644:
    raise SystemExit("invalid active restore evidence")
with open(path, "rb") as source:
    record = source.read(256)
payload = json.loads(raw)
instance = payload.get("instance_id")
if (
    payload.get("mode") not in ("active", "shadow")
    or not isinstance(instance, str)
    or not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", instance)
    or record != ("active:" + instance + "\n").encode("ascii")
):
    raise SystemExit("active restore evidence does not match this Agent")
PY
}

clear_active_restore() {
  clear_marker "$RESTORE_ACTIVE"
}

mark_roll_forward() {
  if [ -e "$RESTORE_ACTIVE" ]; then
    recover_active || return 1
    write_active || return 1
    systemctl daemon-reload
  else
    write_active || return 1
    systemctl daemon-reload || return 1
    recover_active
  fi
}

try_roll_forward() {
  if [ -e "$RESTORE_ACTIVE" ]; then
    legacy_discard_pending || {
      echo "automatic roll-forward blocked after legacy Stats reset" >&2
      return 1
    }
  fi
  stop_service "$OLD" || return 1
  mark_roll_forward
}

persist_shadow() {
  if agent shadow >/dev/null 2>&1; then
    check_mode shadow
  else
    force_shadow && check_mode shadow
  fi
}

recover_old() {
  agent_safe=1
  preserve_active=0
  if [ -e "$RESTORE_ACTIVE" ]; then
    active_restore_matches || return 1
    if check_mode active; then
      preserve_active=1
    else
      check_mode shadow || return 1
    fi
  fi
  invalidate_final_snapshot || return 1
  old_was_healthy=0
  old_auth_healthy && old_was_healthy=1
  if [ "$old_was_healthy" -eq 0 ]; then
    stop_service "$OLD" || return 1
  fi
  if [ "$preserve_active" -eq 0 ]; then
    persist_shadow || agent_safe=0
  fi
  set_port 18081 || agent_safe=0
  if systemctl cat "$COMPAT" >/dev/null 2>&1; then
    stop_service "$COMPAT" || return 1
  fi
  clear_active || return 1
  systemctl daemon-reload || return 1
  if [ "$old_was_healthy" -eq 0 ]; then
    systemctl start "$OLD" || {
      try_roll_forward || true
      return 1
    }
    wait_old_auth || {
      try_roll_forward || true
      return 1
    }
  fi
  if [ "$preserve_active" -eq 1 ]; then
    wait_legacy_discard || {
      try_roll_forward || true
      return 1
    }
    persist_shadow || agent_safe=0
  fi
  old_state_healthy || {
    try_roll_forward || true
    return 1
  }
  clear_active_restore || return 1
  if [ "$agent_safe" -ne 1 ]; then
    echo "warning: old Auth recovered; node Agent remains stopped" >&2
    return 1
  fi
  return 0
}

reconcile() {
  if [ ! -e "$ACTIVE" ]; then
    if [ -e "$FINAL_SNAPSHOT" ]; then
      [ ! -e "$RESTORE_ACTIVE" ] && sealed_legacy_ready || {
        echo "warning: final snapshot seal is invalid; old Auth remains stopped" >&2
        return 1
      }
      set_port 18081 && persist_shadow && check_cache || return 1
      if systemctl cat "$COMPAT" >/dev/null 2>&1; then
        stop_service "$COMPAT" || return 1
      fi
      return
    fi
    agent_safe=1
    preserve_active=0
    if [ -e "$RESTORE_ACTIVE" ]; then
      active_restore_matches || {
        echo "warning: active restore evidence does not match this Agent" >&2
        return 1
      }
      if check_mode active; then
        preserve_active=1
      else
        check_mode shadow || return 1
      fi
    fi
    set_port 18081 || agent_safe=0
    if [ "$preserve_active" -eq 0 ]; then
      persist_shadow || agent_safe=0
    fi
    if ! old_auth_healthy; then
      if systemctl cat "$COMPAT" >/dev/null 2>&1; then
        stop_service "$COMPAT" || return 1
      fi
      if ! systemctl start "$OLD" || ! wait_old_auth; then
        if [ "$preserve_active" -eq 1 ] || \
           [ -e /etc/sam-node-agent/rollback ] || ! legacy_discard_ready; then
          try_roll_forward || true
        fi
        return 1
      fi
    fi
    if [ "$preserve_active" -eq 1 ]; then
      wait_legacy_discard || {
        try_roll_forward || true
        return 1
      }
      persist_shadow || agent_safe=0
    fi
    old_state_healthy || return 1
    clear_active_restore || return 1
    [ "$agent_safe" -eq 1 ] || return 1
    return
  fi
  if check_mode active; then
    committed=1
  elif check_mode shadow; then
    committed=0
  else
    echo "warning: active convergence cannot determine Agent mode" >&2
    return 1
  fi
  if [ "$committed" -eq 0 ] && ! check_cache; then
    echo "warning: active cache is stale; restoring old Auth" >&2
    recover_old
    return
  fi
  if ! stop_service "$OLD"; then
    echo "warning: active convergence failed while stopping old Auth" >&2
    if [ "$committed" -eq 0 ]; then recover_old; else return 1; fi
    return
  fi
  if ! systemctl start "$COMPAT" || ! wait_compat; then
    echo "warning: active convergence failed at compatibility proxy" >&2
    if [ "$committed" -eq 0 ]; then
      recover_old
      return
    fi
  fi
  if ! set_port 18080; then
    echo "warning: active convergence could not configure Auth port" >&2
    if [ "$committed" -eq 0 ]; then recover_old; else return 1; fi
    return
  fi
  agent activate >/dev/null 2>&1 || true
  if check_mode active; then
    return
  fi
  if ! check_mode shadow; then
    echo "warning: active convergence cannot determine post-activation mode" >&2
    return 1
  fi
  echo "warning: active convergence failed at Agent activation" >&2
  if [ "$committed" -eq 0 ]; then recover_old; else return 1; fi
}

verify_agent_active() {
  [ -e "$ACTIVE" ] && auth_url_configured && \
    systemctl is-active --quiet "$AGENT" && \
    ! systemctl is-active --quiet "$OLD" && \
    check_auth_port 18080 && check_mode active
}

verify_active() {
  verify_agent_active && systemctl is-active --quiet "$COMPAT" && \
    check_listener 17748
}

wait_agent_active() {
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    if verify_agent_active >/dev/null 2>&1; then return 0; fi
    sleep 1
  done
  return 1
}

wait_active() {
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    if verify_active >/dev/null 2>&1; then return 0; fi
    sleep 1
  done
  return 1
}

wait_shadow_agent() {
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    if systemctl is-active --quiet "$AGENT" && \
       agent check-auth >/dev/null 2>&1 && check_mode shadow; then return 0; fi
    sleep 1
  done
  return 1
}

restore_active() {
  stop_service "$AGENT" || return 1
  stop_service "$OLD" || return 1
  mark_roll_forward || return 1
  systemctl start "$AGENT" || return 1
  wait_agent_active || return 1
  clear_active_restore
}

rollback_failed() {
  trap - HUP INT TERM
  if stop_service "$AGENT"; then
    recover_old >/dev/null 2>&1 || true
    if old_state_healthy; then
      echo "rollback failed; healthy old Auth was retained" >&2
      return 1
    fi
  fi
  if restore_active; then
    echo "rollback failed; node Agent was restored active" >&2
  elif old_state_healthy; then
    echo "rollback failed; old Auth was recovered" >&2
  else
    echo "CRITICAL: neither old Auth nor node Agent recovered" >&2
  fi
  return 1
}

rollback_auth() {
  trap 'exit 1' HUP INT TERM
  committed=0
  if [ -e "$ACTIVE" ]; then
    legacy_discard_supported || {
      echo "rollback is unsupported by the installed legacy controller" >&2
      return 1
    }
    if check_mode active; then
      committed=1
      agent checkpoint >/dev/null || {
        echo "rollback preflight could not checkpoint active traffic" >&2
        return 1
      }
      arm_active_restore || {
        echo "rollback preflight could not preserve active state" >&2
        return 1
      }
      write_marker "$REMIGRATION_REQUIRED" || {
        clear_active_restore || true
        echo "rollback preflight could not create the remigration gate" >&2
        return 1
      }
      arm_legacy_discard || {
        clear_active_restore || true
        echo "rollback preflight could not arm the legacy Stats handoff" >&2
        return 1
      }
    elif check_mode shadow; then
      if [ -e "$RESTORE_ACTIVE" ]; then
        echo "rollback transition evidence is inconsistent" >&2
        return 1
      fi
    else
      echo "rollback preflight cannot determine Agent mode" >&2
      return 1
    fi
    trap 'rollback_failed || true; exit 1' HUP INT TERM
    set_port 18081 || {
      rollback_failed
      return 1
    }
    if systemctl cat "$COMPAT" >/dev/null 2>&1; then
      stop_service "$COMPAT" || {
        rollback_failed
        return 1
      }
    fi
    stop_service "$OLD" || {
      rollback_failed
      return 1
    }
    clear_active || {
      rollback_failed
      return 1
    }
    systemctl daemon-reload || {
      rollback_failed
      return 1
    }
  fi
  trap 'rollback_failed || true; exit 1' HUP INT TERM
  invalidate_final_snapshot || {
    rollback_failed
    return 1
  }
  agent_ready=1
  systemctl restart "$AGENT" || agent_ready=0
  if [ "$agent_ready" -eq 1 ]; then
    wait_shadow_agent || agent_ready=0
  fi
  wait_old_auth || {
    rollback_failed
    return 1
  }
  if [ "$committed" -eq 1 ] && ! wait_legacy_discard; then
    rollback_failed
    return 1
  fi
  old_state_healthy || {
    rollback_failed
    return 1
  }
  clear_active_restore || {
    echo "warning: remove $RESTORE_ACTIVE manually" >&2
    return 1
  }
  if [ "$agent_ready" -ne 1 ]; then
    echo "warning: old Auth restored; node Agent remains unavailable" >&2
  else
    echo "old Auth restored; node agent is shadow on 18081"
  fi
  if [ "$committed" -eq 1 ]; then
    echo "central account changes must remain read-only until legacy data is remigrated" >&2
  fi
  trap - HUP INT TERM
  rm -f /etc/sam-node-agent/rollback || \
    echo "warning: remove /etc/sam-node-agent/rollback manually" >&2
}

switch_auth() {
  remigration_ack=0
  if [ -e "$REMIGRATION_REQUIRED" ]; then
    [ "${1:-}" = "remigration-complete" ] || {
      echo "switch blocked: reconcile legacy data into central, then run: sam-node-agentctl switch-auth remigration-complete" >&2
      return 1
    }
    remigration_ack=1
  elif [ -n "${1:-}" ]; then
    echo "usage: sam-node-agentctl switch-auth [remigration-complete]" >&2
    return 2
  fi
  if verify_active; then
    clear_marker "$FINAL_SNAPSHOT" || return 1
    if [ "$remigration_ack" -eq 1 ]; then
      clear_active_restore || return 1
      clear_marker "$REMIGRATION_REQUIRED" || return 1
    fi
    echo "node agent is already active on 18080"
    return
  fi
  if verify_agent_active; then
    systemctl start "$COMPAT" >/dev/null 2>&1 || true
    if wait_active; then
      clear_marker "$FINAL_SNAPSHOT" || return 1
      if [ "$remigration_ack" -eq 1 ]; then
        clear_active_restore || return 1
        clear_marker "$REMIGRATION_REQUIRED" || return 1
      fi
      echo "node agent is already active on 18080"
      return
    fi
    echo "node agent Auth is active; compatibility proxy remains degraded" >&2
    return 1
  fi
  if [ "$remigration_ack" -eq 1 ]; then
    [ ! -e "$RESTORE_ACTIVE" ] && legacy_source_ready || {
      echo "remigration cannot be confirmed during an Auth transition" >&2
      return 1
    }
  fi
  [ -f "$READY" ] || { echo "compatibility proxy is not marked ready" >&2; return 1; }
  systemctl cat "$COMPAT" >/dev/null
  runuser -u hysteria-control -- /usr/bin/python3 "$COMPAT_APP" \
    upstream-health-check --config "$COMPAT_CONFIG" || {
      echo "compatibility proxy upstreams are not ready" >&2
      return 1
    }
  legacy_discard_supported || {
    echo "legacy control must be updated before switching Auth" >&2
    return 1
  }
  legacy_discard_ready || {
    echo "legacy Stats discard is still pending" >&2
    return 1
  }
  auth_url_configured || {
    echo "Hysteria HTTP Auth URL is not the expected production value" >&2
    return 1
  }
  if [ ! -e "$ACTIVE" ]; then
    systemctl is-active --quiet "$AGENT"
    legacy_switch_ready || {
      echo "old Auth must be running or the final snapshot seal must match" >&2
      return 1
    }
    persist_shadow >/dev/null
    check_cache
    agent check-auth >/dev/null
    [ ! -e /etc/sam-node-agent/rollback ] || {
      echo "rollback record already exists; inspect it before switching" >&2
      return 1
    }
    trap 'rollback_auth >/dev/null 2>&1 || true' EXIT
    trap 'exit 1' HUP INT TERM
    (set -C; printf 'created_at=%s\nold_service=%s\n' "$(date -u +%s)" "$OLD" > /etc/sam-node-agent/rollback)
    chmod 0600 /etc/sam-node-agent/rollback
    write_active
    systemctl daemon-reload
  else
    trap 'rollback_auth >/dev/null 2>&1 || true' EXIT
    trap 'exit 1' HUP INT TERM
    echo "resuming interrupted Auth switch" >&2
  fi
  systemctl restart "$AGENT"
  wait_active
  trap - EXIT HUP INT TERM
  clear_marker "$FINAL_SNAPSHOT" || {
    echo "warning: active, but the final snapshot seal could not be cleared" >&2
    return 1
  }
  clear_active_restore || \
    echo "warning: remove $RESTORE_ACTIVE manually" >&2
  if [ "$remigration_ack" -eq 1 ]; then
    clear_marker "$REMIGRATION_REQUIRED" || {
      echo "warning: active, but the remigration gate could not be cleared" >&2
      return 1
    }
  fi
  echo "node agent is active on 18080"
}

case "${1:-}" in
  reconcile) reconcile ;;
  seal-final-snapshot) seal_final_snapshot ;;
  switch-auth) switch_auth "${2:-}" ;;
  rollback-auth) rollback_auth ;;
  status) agent status ;;
  *) echo "usage: sam-node-agentctl {status|seal-final-snapshot|switch-auth [remigration-complete]|rollback-auth}" >&2; exit 2 ;;
esac
EOF
chmod 0750 /usr/local/sbin/sam-node-agentctl
chown root:root /usr/local/sbin/sam-node-agentctl

/usr/bin/python3 "$APP_DIR/node_agent.py" self-test
runuser -u "$SERVICE_USER" -- /usr/bin/python3 "$APP_DIR/node_agent.py" \
  --config "$CONFIG" init >/dev/null
if [ ! -e "$ACTIVE_MARKER" ]; then
  runuser -u "$SERVICE_USER" -- /usr/bin/python3 "$APP_DIR/node_agent.py" \
    --config "$CONFIG" shadow >/dev/null
fi

systemctl daemon-reload
systemctl enable "$OLD_SERVICE"
systemctl enable "$SERVICE"
systemctl enable "$COMPAT_SERVICE"
systemctl restart "$SERVICE"
systemctl is-active --quiet "$SERVICE"
for _ in 1 2 3 4 5; do
  if /usr/local/sbin/sam-node-agentctl status >/dev/null 2>&1 && \
     runuser -u "$SERVICE_USER" -- /usr/bin/python3 "$APP_DIR/node_agent.py" \
       --config "$CONFIG" check-auth >/dev/null 2>&1; then
    break
  fi
  sleep 1
done
runuser -u "$SERVICE_USER" -- /usr/bin/python3 "$APP_DIR/node_agent.py" \
  --config "$CONFIG" check-auth >/dev/null

echo "sam-node-agent installed or updated; shadow mode remains on 127.0.0.1:18081"
echo "switch later with: sam-node-agentctl switch-auth"
