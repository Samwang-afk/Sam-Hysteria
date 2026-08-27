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
  echo "node agent is active; this installer only supports the first shadow migration" >&2
  echo "deploy the update on a new node and switch that node from central control" >&2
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
HYSTERIA=hysteria-server.service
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
ACTIVATION_SEED=/var/lib/sam-node-agent/activation-baseline-seed.json
ROLLBACK=/etc/sam-node-agent/rollback
ROLLBACK_WINDOW_SECONDS=600
ROLLBACK_COMPLETION_MARGIN_SECONDS=120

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
  [ -e "$RESTORE_ACTIVE" ] || return 1
  active_restore_matches || return 1
  ! systemctl is-active --quiet "$OLD" || return 1
  ! check_listener 18080 >/dev/null 2>&1 || return 1
  if check_mode active; then
    handoff_is_clear && set_port 18080
    return
  fi
  check_mode shadow || return 1
  ! check_listener 18080 >/dev/null 2>&1 || return 1
  sequence=$(handoff_sequence) || return 1
  if [ -n "$sequence" ]; then
    discard_state=$(legacy_discard_state) || return 1
    case "$discard_state" in
      absent) ;;
      pending) clear_marker "$DISCARD_STATS" || return 1 ;;
      consumed)
        echo "legacy Stats handoff was consumed; Agent cannot resume without remigration" >&2
        return 1
        ;;
      *) return 1 ;;
    esac
    agent cancel-handoff >/dev/null || return 1
  else
    agent resume-active >/dev/null || return 1
  fi
  set_port 18080 || return 1
  check_mode active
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
  grep -Fq 'def read_legacy_handoff_marker(' "$LEGACY_CONTROL" && \
    grep -Eq '^LEGACY_STATS_DISCARD_PATH = "/var/lib/sam-node-transition/discard-old-stats"$' "$LEGACY_CONTROL" && \
    grep -Eq '^LEGACY_STATS_HANDOFF_SCHEMA = "v2-sequence-usage-identity"$' "$LEGACY_CONTROL" && \
    grep -Fq 'sub.add_parser("stats-checkpoint")' "$LEGACY_CONTROL" && \
    grep -Fq 'sub.add_parser("cancel-handoff")' "$APP"
}

arm_legacy_discard() {
  legacy_discard_supported || return 1
  /usr/bin/python3 - "$DISCARD_STATS" "$(id -g hysteria-control)" "$1" <<'PY'
import json, os, re, secrets, stat, sys, tempfile
path, group, handoff_path = sys.argv[1], int(sys.argv[2]), sys.argv[3]
try:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    handoff_fd = os.open(handoff_path, flags)
    try:
        details = os.fstat(handoff_fd)
        if not stat.S_ISREG(details.st_mode) or stat.S_IMODE(details.st_mode) != 0o600:
            raise SystemExit("invalid Agent handoff file")
        raw = os.read(handoff_fd, 1024 * 1024 + 1)
    finally:
        os.close(handoff_fd)
    if not raw or len(raw) > 1024 * 1024:
        raise SystemExit("invalid Agent handoff file")
    handoff = json.loads(raw)
except (OSError, UnicodeError, json.JSONDecodeError):
    raise SystemExit("invalid Agent handoff") from None
if (
    not isinstance(handoff, dict)
    or set(handoff) != {"hysteria_identity", "sequence", "traffic", "usage"}
    or isinstance(handoff["sequence"], bool)
    or not isinstance(handoff["sequence"], int)
    or not 0 <= handoff["sequence"] < 1 << 63
):
    raise SystemExit("invalid Agent handoff")

def validate_counters_by_device(value):
    if not isinstance(value, dict) or len(value) > 4096:
        raise SystemExit("invalid Agent handoff")
    for device_id, counters in value.items():
        if (
            not isinstance(device_id, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", device_id)
            or not isinstance(counters, dict)
            or set(counters) != {"tx", "rx"}
            or any(
                isinstance(counters[name], bool)
                or not isinstance(counters[name], int)
                or not 0 <= counters[name] < 1 << 63
                for name in ("tx", "rx")
            )
        ):
            raise SystemExit("invalid Agent handoff")

validate_counters_by_device(handoff["traffic"])
validate_counters_by_device(handoff["usage"])
identity = handoff["hysteria_identity"]
if (
    not isinstance(identity, dict)
    or set(identity) != {"boot_id", "pid", "start_ticks"}
    or not isinstance(identity["boot_id"], str)
    or not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", identity["boot_id"])
    or isinstance(identity["pid"], bool)
    or not isinstance(identity["pid"], int)
    or not 0 < identity["pid"] < 1 << 31
    or isinstance(identity["start_ticks"], bool)
    or not isinstance(identity["start_ticks"], int)
    or not 0 < identity["start_ticks"] < 1 << 63
):
    raise SystemExit("invalid Agent handoff")

def read_existing():
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        details = os.fstat(fd)
        if (
            not stat.S_ISREG(details.st_mode)
            or details.st_uid != 0
            or details.st_gid != group
            or stat.S_IMODE(details.st_mode) != 0o640
        ):
            raise SystemExit("invalid legacy Stats handoff marker")
        document = json.loads(os.read(fd, 1024 * 1024 + 1))
    finally:
        os.close(fd)
    if (
        not isinstance(document, dict)
        or set(document) != {"hysteria_identity", "sequence", "token", "traffic", "usage"}
        or not isinstance(document["token"], str)
        or not re.fullmatch(r"[0-9a-f]{32}", document["token"])
        or document["sequence"] != handoff["sequence"]
        or document["traffic"] != handoff["traffic"]
        or document["usage"] != handoff["usage"]
        or document["hysteria_identity"] != handoff["hysteria_identity"]
    ):
        raise SystemExit("legacy Stats handoff marker conflicts with Agent checkpoint")
    return document

try:
    existing = read_existing()
except FileNotFoundError:
    existing = None
if existing is not None:
    print(existing["token"])
    raise SystemExit

document = {
    "hysteria_identity": handoff["hysteria_identity"],
    "sequence": handoff["sequence"],
    "token": secrets.token_hex(16),
    "traffic": handoff["traffic"],
    "usage": handoff["usage"],
}
fd, temporary = tempfile.mkstemp(prefix=".discard.", dir=os.path.dirname(path))
try:
    payload = (json.dumps(document, separators=(",", ":"), sort_keys=True) + "\n").encode("ascii")
    with os.fdopen(fd, "wb") as output:
        output.write(payload)
        output.flush()
        os.fchmod(output.fileno(), 0o640)
        os.fchown(output.fileno(), 0, group)
        os.fsync(output.fileno())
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
print(document["token"])
PY
}

legacy_discard_state() {
  runuser -u hysteria-control -- /usr/bin/python3 - \
    "$DISCARD_STATS" "$LEGACY_DB" "$(id -g hysteria-control)" <<'PY'
import json, os, re, sqlite3, stat, sys
try:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(sys.argv[1], flags)
except FileNotFoundError:
    print("absent")
    raise SystemExit
try:
    details = os.fstat(fd)
    if (
        not stat.S_ISREG(details.st_mode)
        or details.st_uid != 0
        or details.st_gid != int(sys.argv[3])
        or stat.S_IMODE(details.st_mode) != 0o640
    ):
        raise SystemExit("invalid legacy Stats handoff marker")
    raw = os.read(fd, 1024 * 1024 + 1)
finally:
    os.close(fd)
try:
    document = json.loads(raw)
except (UnicodeError, json.JSONDecodeError):
    raise SystemExit("invalid legacy Stats handoff marker") from None
if (
    not isinstance(document, dict)
    or set(document) != {"hysteria_identity", "sequence", "token", "traffic", "usage"}
    or not isinstance(document["token"], str)
    or not re.fullmatch(r"[0-9a-f]{32}", document["token"])
    or isinstance(document["sequence"], bool)
    or not isinstance(document["sequence"], int)
    or not 0 <= document["sequence"] < 1 << 63
):
    raise SystemExit("invalid legacy Stats discard token")
for field in ("traffic", "usage"):
    value = document[field]
    if not isinstance(value, dict) or len(value) > 4096:
        raise SystemExit("invalid legacy Stats discard token")
    for device_id, counters in value.items():
        if (
            not isinstance(device_id, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", device_id)
            or not isinstance(counters, dict)
            or set(counters) != {"tx", "rx"}
            or any(
                isinstance(counters[name], bool)
                or not isinstance(counters[name], int)
                or not 0 <= counters[name] < 1 << 63
                for name in ("tx", "rx")
            )
        ):
            raise SystemExit("invalid legacy Stats discard token")
identity = document["hysteria_identity"]
if (
    not isinstance(identity, dict)
    or set(identity) != {"boot_id", "pid", "start_ticks"}
    or not isinstance(identity["boot_id"], str)
    or not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", identity["boot_id"])
    or isinstance(identity["pid"], bool)
    or not isinstance(identity["pid"], int)
    or not 0 < identity["pid"] < 1 << 31
    or isinstance(identity["start_ticks"], bool)
    or not isinstance(identity["start_ticks"], int)
    or not 0 < identity["start_ticks"] < 1 << 63
):
    raise SystemExit("invalid legacy Stats discard token")
token = document["token"]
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
  for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 \
           21 22 23 24 25 26 27 28 29 30 31 32 33 34 35 36 37 38 39 40 \
           41 42 43 44 45 46 47 48 49 50 51 52 53 54 55 56 57 58 59 60; do
    if legacy_discard_consumed; then return 0; fi
    legacy_discard_pending || return 1
    sleep 1
  done
  return 1
}

handoff_sequence() {
  agent status | /usr/bin/python3 -c '
import json, sys
status = json.load(sys.stdin)
sequence = status.get("handoff_sequence")
if sequence is None:
    print("")
elif isinstance(sequence, bool) or not isinstance(sequence, int) or not 0 <= sequence < 1 << 63:
    raise SystemExit("invalid Agent handoff sequence")
else:
    print(sequence)
'
}

handoff_is_clear() {
  agent status | /usr/bin/python3 -c '
import json, sys
status = json.load(sys.stdin)
raise SystemExit(0 if (
    status.get("handoff_sequence") is None
    and status.get("handoff_traffic") is None
    and status.get("handoff_usage") is None
    and status.get("handoff_hysteria_identity") is None
    and status.get("handoff_pending") is None
) else 1)
'
}

wait_handoff_ack() {
  expected=$1
  for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 \
           21 22 23 24 25 26 27 28 29 30 31 32 33 34 35 36 37 38 39 40 \
           41 42 43 44 45 46 47 48 49 50 51 52 53 54 55 56 57 58 59 60; do
    if agent status | /usr/bin/python3 -c '
import json, sys
expected = int(sys.argv[1])
status = json.load(sys.stdin)
raise SystemExit(0 if (
    status.get("handoff_sequence") == expected
    and status.get("handoff_pending") is False
    and status.get("pending_events") == 0
) else 1)
' "$expected"; then
      return 0
    fi
    sleep 1
  done
  return 1
}

handoff_file_sequence() {
  /usr/bin/python3 - "$1" <<'PY'
import json, os, re, stat, sys
flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
fd = os.open(sys.argv[1], flags)
try:
    details = os.fstat(fd)
    if not stat.S_ISREG(details.st_mode) or stat.S_IMODE(details.st_mode) != 0o600:
        raise SystemExit("invalid Agent handoff file")
    raw = os.read(fd, 1024 * 1024 + 1)
finally:
    os.close(fd)
document = json.loads(raw)
if (
    not isinstance(document, dict)
    or set(document) != {"hysteria_identity", "sequence", "traffic", "usage"}
):
    raise SystemExit("invalid Agent handoff file")
sequence = document["sequence"]
if isinstance(sequence, bool) or not isinstance(sequence, int) or not 0 <= sequence < 1 << 63:
    raise SystemExit("invalid Agent handoff sequence")
for field in ("traffic", "usage"):
    value = document[field]
    if not isinstance(value, dict) or len(value) > 4096:
        raise SystemExit("invalid Agent handoff file")
    for device_id, counters in value.items():
        if (
            not isinstance(device_id, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", device_id)
            or not isinstance(counters, dict)
            or set(counters) != {"tx", "rx"}
            or any(
                isinstance(counters[name], bool)
                or not isinstance(counters[name], int)
                or not 0 <= counters[name] < 1 << 63
                for name in ("tx", "rx")
            )
        ):
            raise SystemExit("invalid Agent handoff file")
identity = document["hysteria_identity"]
if (
    not isinstance(identity, dict)
    or set(identity) != {"boot_id", "pid", "start_ticks"}
    or not isinstance(identity["boot_id"], str)
    or not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", identity["boot_id"])
    or isinstance(identity["pid"], bool)
    or not isinstance(identity["pid"], int)
    or not 0 < identity["pid"] < 1 << 31
    or isinstance(identity["start_ticks"], bool)
    or not isinstance(identity["start_ticks"], int)
    or not 0 < identity["start_ticks"] < 1 << 63
):
    raise SystemExit("invalid Agent handoff file")
print(sequence)
PY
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

rollback_record_valid() {
  phase=${1:-sealed}
  status=$(agent status) || return 1
  /usr/bin/python3 - "$ROLLBACK" "$FINAL_SNAPSHOT" "$OLD" \
    "$ROLLBACK_WINDOW_SECONDS" "$status" "$phase" \
    "$REMIGRATION_REQUIRED" "$DISCARD_STATS" \
    "$(id -g hysteria-control)" <<'PY'
import json, os, re, stat, sys
(
    record_path, seal_path, service, ttl, status_raw, phase,
    remigration_path, discard_path, discard_gid,
) = sys.argv[1:]
ttl = int(ttl)
discard_gid = int(discard_gid)
if phase not in ("sealed", "invalidated"):
    raise SystemExit("invalid rollback validation phase")

def read_record(path, mode, expected, gid=0, limit=65536):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        details = os.fstat(fd)
        if (
            not stat.S_ISREG(details.st_mode)
            or details.st_uid != 0
            or details.st_gid != gid
            or stat.S_IMODE(details.st_mode) != mode
        ):
            raise SystemExit("invalid rollback window evidence")
        raw = os.read(fd, limit + 1)
    finally:
        os.close(fd)
    if not raw or len(raw) > limit:
        raise SystemExit("invalid rollback window evidence")
    try:
        value = json.loads(raw)
    except (UnicodeError, json.JSONDecodeError):
        raise SystemExit("invalid rollback window evidence") from None
    if not isinstance(value, dict) or set(value) != expected:
        raise SystemExit("invalid rollback window evidence")
    return value

def valid_identity(value):
    return (
        isinstance(value, dict)
        and set(value) == {"boot_id", "pid", "start_ticks"}
        and isinstance(value["boot_id"], str)
        and re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", value["boot_id"])
        and not isinstance(value["pid"], bool)
        and isinstance(value["pid"], int)
        and 0 < value["pid"] < 1 << 31
        and not isinstance(value["start_ticks"], bool)
        and isinstance(value["start_ticks"], int)
        and 0 < value["start_ticks"] < 1 << 63
    )

def valid_counters(value):
    return (
        isinstance(value, dict)
        and len(value) <= 4096
        and all(
            isinstance(device_id, str)
            and re.fullmatch(r"[A-Za-z0-9_-]{16,128}", device_id)
            and isinstance(counters, dict)
            and set(counters) == {"tx", "rx"}
            and all(
                not isinstance(counters[name], bool)
                and isinstance(counters[name], int)
                and 0 <= counters[name] < 1 << 63
                for name in ("tx", "rx")
            )
            for device_id, counters in value.items()
        )
    )

try:
    status = json.loads(status_raw)
except json.JSONDecodeError:
    raise SystemExit("invalid Agent rollback state") from None
record = read_record(
    record_path, 0o600,
    {
        "agent_instance_id", "created_at", "expires_at", "hour_start",
        "hysteria_identity", "old_service", "source_sha256",
    },
)
if phase == "sealed":
    seal = read_record(
        seal_path, 0o600,
        {"database_sha256", "hysteria_identity", "traffic"},
    )
    handoff_matches = True
else:
    try:
        os.lstat(seal_path)
    except FileNotFoundError:
        pass
    else:
        raise SystemExit("final snapshot is still present")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    marker_fd = os.open(remigration_path, flags)
    try:
        details = os.fstat(marker_fd)
        if (
            not stat.S_ISREG(details.st_mode)
            or details.st_uid != 0
            or details.st_gid != 0
            or stat.S_IMODE(details.st_mode) != 0o600
            or os.read(marker_fd, 1)
        ):
            raise SystemExit("invalid remigration evidence")
    finally:
        os.close(marker_fd)
    discard = read_record(
        discard_path, 0o640,
        {"hysteria_identity", "sequence", "token", "traffic", "usage"},
        discard_gid, 1024 * 1024,
    )
    handoff_matches = (
        isinstance(discard["token"], str)
        and re.fullmatch(r"[0-9a-f]{32}", discard["token"])
        and not isinstance(discard["sequence"], bool)
        and isinstance(discard["sequence"], int)
        and 0 <= discard["sequence"] < 1 << 63
        and valid_identity(discard["hysteria_identity"])
        and valid_counters(discard["traffic"])
        and valid_counters(discard["usage"])
        and discard["hysteria_identity"] == status.get("handoff_hysteria_identity")
        and discard["sequence"] == status.get("handoff_sequence")
        and discard["traffic"] == status.get("handoff_traffic")
        and discard["usage"] == status.get("handoff_usage")
        and status.get("handoff_pending") is False
    )
    seal = None
sealed_source_matches = (
    record["source_sha256"] == seal.get("database_sha256")
    and record["hysteria_identity"] == seal.get("hysteria_identity")
) if seal is not None else True
if (
    isinstance(record["created_at"], bool)
    or not isinstance(record["created_at"], int)
    or not 0 < record["created_at"] < 1 << 63
    or isinstance(record["expires_at"], bool)
    or not isinstance(record["expires_at"], int)
    or record["expires_at"] != record["created_at"] + ttl
    or isinstance(record["hour_start"], bool)
    or not isinstance(record["hour_start"], int)
    or record["hour_start"] != record["created_at"] - record["created_at"] % 3600
    or record["expires_at"] >= record["hour_start"] + 3600
    or record["old_service"] != service
    or not isinstance(record["agent_instance_id"], str)
    or not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", record["agent_instance_id"])
    or not isinstance(record["source_sha256"], str)
    or not re.fullmatch(r"[0-9a-f]{64}", record["source_sha256"])
    or not valid_identity(record["hysteria_identity"])
    or not sealed_source_matches
    or not handoff_matches
    or status.get("instance_id") != record["agent_instance_id"]
    or status.get("migration_source_sha256") != record["source_sha256"]
):
    raise SystemExit("rollback window evidence does not match current state")
PY
}

rollback_record_eligible() {
  minimum_remaining=${1:-0}
  phase=${2:-sealed}
  case "$minimum_remaining" in
    ''|*[!0-9]*) return 1 ;;
  esac
  rollback_record_valid "$phase" || return 1
  /usr/bin/python3 - "$ROLLBACK" "$minimum_remaining" <<'PY'
import json, os, stat, sys, time
path, minimum_remaining = sys.argv[1], int(sys.argv[2])
flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
fd = os.open(path, flags)
try:
    details = os.fstat(fd)
    if (
        not stat.S_ISREG(details.st_mode)
        or details.st_uid != 0
        or details.st_gid != 0
        or stat.S_IMODE(details.st_mode) != 0o600
    ):
        raise SystemExit("invalid rollback window evidence")
    raw = os.read(fd, 65537)
finally:
    os.close(fd)
if not raw or len(raw) > 65536:
    raise SystemExit("invalid rollback window evidence")
try:
    record = json.loads(raw)
except (UnicodeError, json.JSONDecodeError):
    raise SystemExit("invalid rollback window evidence") from None
now = int(time.time())
if (
    not isinstance(record, dict)
    or type(record.get("created_at")) is not int
    or type(record.get("expires_at")) is not int
    or type(record.get("hour_start")) is not int
    or not record["created_at"] <= now <= record["expires_at"]
    or now - now % 3600 != record["hour_start"]
    or now + minimum_remaining > record["expires_at"]
    or now + minimum_remaining >= record["hour_start"] + 3600
):
    raise SystemExit("rollback window expired")
PY
}

write_rollback_record() {
  status=$(agent status) || return 1
  /usr/bin/python3 - "$ROLLBACK" "$FINAL_SNAPSHOT" "$OLD" \
    "$ROLLBACK_WINDOW_SECONDS" "$status" <<'PY'
import json, os, re, stat, sys, tempfile, time
path, seal_path, service, ttl, status_raw = sys.argv[1:]
ttl = int(ttl)
try:
    os.lstat(path)
except FileNotFoundError:
    pass
else:
    raise SystemExit("rollback window record already exists")
try:
    status = json.loads(status_raw)
except json.JSONDecodeError:
    raise SystemExit("invalid Agent rollback state") from None
flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
seal_fd = os.open(seal_path, flags)
try:
    details = os.fstat(seal_fd)
    if (
        not stat.S_ISREG(details.st_mode)
        or details.st_uid != 0
        or details.st_gid != 0
        or stat.S_IMODE(details.st_mode) != 0o600
    ):
        raise SystemExit("invalid final snapshot evidence")
    raw = os.read(seal_fd, 65537)
finally:
    os.close(seal_fd)
if not raw or len(raw) > 65536:
    raise SystemExit("invalid final snapshot evidence")
try:
    seal = json.loads(raw)
except (UnicodeError, json.JSONDecodeError):
    raise SystemExit("invalid final snapshot evidence") from None
identity = seal.get("hysteria_identity") if isinstance(seal, dict) else None
source = seal.get("database_sha256") if isinstance(seal, dict) else None
instance = status.get("instance_id") if isinstance(status, dict) else None
identity_valid = (
    isinstance(identity, dict)
    and set(identity) == {"boot_id", "pid", "start_ticks"}
    and isinstance(identity["boot_id"], str)
    and re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", identity["boot_id"])
    and not isinstance(identity["pid"], bool)
    and isinstance(identity["pid"], int)
    and 0 < identity["pid"] < 1 << 31
    and not isinstance(identity["start_ticks"], bool)
    and isinstance(identity["start_ticks"], int)
    and 0 < identity["start_ticks"] < 1 << 63
)
if (
    not isinstance(seal, dict)
    or set(seal) != {"database_sha256", "hysteria_identity", "traffic"}
    or not isinstance(source, str)
    or not re.fullmatch(r"[0-9a-f]{64}", source)
    or not identity_valid
    or not isinstance(instance, str)
    or not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", instance)
    or status.get("mode") != "shadow"
    or status.get("pending_events") != 0
    or status.get("migration_source_sha256") != source
    or status.get("activation_baseline_source_sha256") != source
):
    raise SystemExit("rollback window source does not match current Agent")
created_at = int(time.time())
hour_start = created_at - created_at % 3600
expires_at = created_at + ttl
if expires_at >= hour_start + 3600:
    raise SystemExit("rollback window would cross the next UTC+8 billing hour; retry after the hour changes")
document = {
    "agent_instance_id": instance,
    "created_at": created_at,
    "expires_at": expires_at,
    "hour_start": hour_start,
    "hysteria_identity": identity,
    "old_service": service,
    "source_sha256": source,
}
fd, temporary = tempfile.mkstemp(prefix=".rollback.", dir=os.path.dirname(path))
try:
    payload = (json.dumps(document, separators=(",", ":"), sort_keys=True) + "\n").encode("ascii")
    with os.fdopen(fd, "wb") as output:
        output.write(payload)
        output.flush()
        os.fchmod(output.fileno(), 0o600)
        os.fchown(output.fileno(), 0, 0)
        os.fsync(output.fileno())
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
  rollback_record_valid
}

rollback_window_ready() {
  [ -e "$ACTIVE" ] && [ -e "$FINAL_SNAPSHOT" ] && \
    [ -e "$ACTIVATION_SEED" ] && [ -e "$ROLLBACK" ] && \
    rollback_record_eligible "$ROLLBACK_COMPLETION_MARGIN_SECONDS" && \
    final_snapshot_source_matches
}

hysteria_instance() {
  /usr/bin/python3 - "$HYSTERIA" <<'PY'
import json, re, subprocess, sys

service = sys.argv[1]

def active():
    return subprocess.run(
        ["/usr/bin/systemctl", "is-active", "--quiet", service],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=3,
        check=False,
    ).returncode == 0

def boot_id():
    with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as source:
        value = source.read(64).strip()
    if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", value):
        raise SystemExit("invalid kernel boot identity")
    return value

def main_pid():
    result = subprocess.run(
        ["/usr/bin/systemctl", "show", "--property=MainPID", "--value", service],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=3,
        check=False,
        text=True,
    )
    value = result.stdout.strip()
    if result.returncode or not re.fullmatch(r"[1-9][0-9]{0,9}", value):
        raise SystemExit("Hysteria service has no stable MainPID")
    return int(value)

def start_ticks(pid):
    with open(f"/proc/{pid}/stat", "rb") as source:
        raw = source.read(65537)
    closing = raw.rfind(b") ")
    fields = raw[closing + 2:].split() if closing >= 0 else []
    if (
        not raw.startswith(f"{pid} (".encode("ascii"))
        or len(fields) < 20
        or not fields[19].isdigit()
    ):
        raise SystemExit("invalid Hysteria process identity")
    value = int(fields[19])
    if not 0 < value < 1 << 63:
        raise SystemExit("invalid Hysteria process identity")
    return value

if not active():
    raise SystemExit("Hysteria service is not active")
before_boot = boot_id()
before_pid = main_pid()
before_ticks = start_ticks(before_pid)
after_pid = main_pid()
after_ticks = start_ticks(after_pid)
after_boot = boot_id()
if (
    not active()
    or (before_boot, before_pid, before_ticks) != (after_boot, after_pid, after_ticks)
):
    raise SystemExit("Hysteria instance changed while inspecting it")
print(json.dumps({
    "boot_id": before_boot,
    "pid": before_pid,
    "start_ticks": before_ticks,
}, separators=(",", ":"), sort_keys=True))
PY
}

final_snapshot() {
  operation=$1
  expected_instance=${2:-}
  current_instance=
  if [ "$operation" != source-check ]; then
    current_instance=$(hysteria_instance) || return 1
    if [ -n "$expected_instance" ] && [ "$current_instance" != "$expected_instance" ]; then
      echo "Hysteria instance changed before the final snapshot was sealed" >&2
      return 1
    fi
  fi
  /usr/bin/python3 - "$LEGACY_DB" "$FINAL_SNAPSHOT" "$ACTIVATION_SEED" \
    "$(id -u "$SERVICE_USER")" "$(id -g "$SERVICE_USER")" "$operation" \
    "$current_instance" <<'PY'
import hashlib, json, os, re, sqlite3, stat, sys, tempfile, urllib.parse

database, marker, seed, service_uid, service_gid, operation, instance_raw = sys.argv[1:]
service_uid, service_gid = int(service_uid), int(service_gid)
if operation not in ("write", "check", "source-check"):
    raise SystemExit("invalid final snapshot operation")

def validate_identity(value):
    if (
        not isinstance(value, dict)
        or set(value) != {"boot_id", "pid", "start_ticks"}
        or not isinstance(value["boot_id"], str)
        or not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", value["boot_id"])
        or isinstance(value["pid"], bool)
        or not isinstance(value["pid"], int)
        or not 0 < value["pid"] < 1 << 31
        or isinstance(value["start_ticks"], bool)
        or not isinstance(value["start_ticks"], int)
        or not 0 < value["start_ticks"] < 1 << 63
    ):
        raise SystemExit("invalid Hysteria instance identity")
    return value

current_identity = None
if operation != "source-check":
    try:
        current_identity = validate_identity(json.loads(instance_raw))
    except json.JSONDecodeError:
        raise SystemExit("invalid Hysteria instance identity") from None

def validate_traffic(traffic):
    if not isinstance(traffic, dict) or len(traffic) > 4096:
        raise SystemExit("invalid legacy Stats checkpoint")
    clean = {}
    for device_id, counters in traffic.items():
        if (
            not isinstance(device_id, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", device_id)
            or not isinstance(counters, dict)
            or set(counters) != {"tx", "rx"}
            or any(
                isinstance(counters[name], bool)
                or not isinstance(counters[name], int)
                or not 0 <= counters[name] < 1 << 63
                for name in ("tx", "rx")
            )
        ):
            raise SystemExit("invalid legacy Stats checkpoint")
        clean[device_id] = {"tx": counters["tx"], "rx": counters["rx"]}
    return clean

def read_record(path, uid, gid, mode, expected):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        details = os.fstat(fd)
        if (
            not stat.S_ISREG(details.st_mode)
            or details.st_uid != uid
            or details.st_gid != gid
            or stat.S_IMODE(details.st_mode) != mode
        ):
            raise SystemExit("invalid final snapshot evidence")
        raw = os.read(fd, 1024 * 1024 + 1)
    finally:
        os.close(fd)
    if not raw or len(raw) > 1024 * 1024:
        raise SystemExit("invalid final snapshot evidence")
    try:
        document = json.loads(raw)
    except (UnicodeError, json.JSONDecodeError):
        raise SystemExit("invalid final snapshot evidence") from None
    if not isinstance(document, dict) or set(document) != expected:
        raise SystemExit("invalid final snapshot evidence")
    return document

def atomic_record(path, document, uid, gid, mode):
    fd, temporary = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "wb") as output:
            output.write((json.dumps(document, separators=(",", ":"), sort_keys=True) + "\n").encode("ascii"))
            output.flush()
            os.fsync(output.fileno())
        os.chmod(temporary, mode)
        os.chown(temporary, uid, gid)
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

def check_journals():
    for suffix in ("-wal", "-journal"):
        try:
            if os.path.getsize(database + suffix):
                raise SystemExit("legacy DB has an uncheckpointed journal")
        except FileNotFoundError:
            pass

check_journals()
flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
fd = os.open(database, flags)
try:
    before = os.fstat(fd)
    if not stat.S_ISREG(before.st_mode):
        raise SystemExit("legacy DB is not a regular file")
    uri = "file:" + urllib.parse.quote(f"/proc/self/fd/{fd}", safe="/") + "?mode=ro&immutable=1"
    with sqlite3.connect(uri, uri=True, timeout=1) as db:
        if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise SystemExit("legacy DB quick_check failed")
        baseline = {
            row[0]: {"tx": row[1], "rx": row[2]}
            for row in db.execute(
                "SELECT device_id, tx, rx FROM legacy_stats_baseline"
            )
        }
    baseline = validate_traffic(baseline)
    os.lseek(fd, 0, os.SEEK_SET)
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
database_sha256 = digest.hexdigest()

if operation in ("check", "source-check"):
    sealed = read_record(
        marker, 0, 0, 0o600,
        {"database_sha256", "hysteria_identity", "traffic"},
    )
    seeded = read_record(
        seed, service_uid, service_gid, 0o600,
        {"hysteria_identity", "source_sha256", "traffic"},
    )
    if (
        sealed.get("database_sha256") != database_sha256
        or (
            operation == "check"
            and validate_identity(sealed.get("hysteria_identity")) != current_identity
        )
        or validate_traffic(sealed.get("traffic")) != baseline
        or seeded.get("source_sha256") != database_sha256
        or validate_identity(seeded.get("hysteria_identity"))
            != validate_identity(sealed.get("hysteria_identity"))
        or validate_traffic(seeded.get("traffic")) != baseline
    ):
        raise SystemExit("final snapshot seal no longer matches the legacy DB")
    raise SystemExit(0)

atomic_record(
    seed,
    {
        "hysteria_identity": current_identity,
        "source_sha256": database_sha256,
        "traffic": baseline,
    },
    service_uid,
    service_gid,
    0o600,
)
atomic_record(
    marker,
    {
        "database_sha256": database_sha256,
        "hysteria_identity": current_identity,
        "traffic": baseline,
    },
    0,
    0,
    0o600,
)
PY
  if [ "$operation" != source-check ]; then
    next_instance=$(hysteria_instance) || return 1
    if [ "$current_instance" != "$next_instance" ]; then
      echo "Hysteria instance changed while sealing the final snapshot" >&2
      return 1
    fi
  fi
}

write_final_snapshot() { final_snapshot write "$1"; }
final_snapshot_matches() { final_snapshot check; }
final_snapshot_source_matches() { final_snapshot source-check; }

sealed_legacy_ready() {
  ! systemctl is-active --quiet "$OLD" && \
    ! check_listener 18080 >/dev/null 2>&1 && final_snapshot_matches
}

sealed_legacy_source_ready() {
  ! systemctl is-active --quiet "$OLD" && \
    ! check_listener 18080 >/dev/null 2>&1 && final_snapshot_source_matches
}

invalidate_final_snapshot() {
  if [ -e "$FINAL_SNAPSHOT" ]; then
    write_marker "$REMIGRATION_REQUIRED" || return 1
    clear_marker "$FINAL_SNAPSHOT"
  fi
  clear_marker "$ACTIVATION_SEED"
}

agent_seal_ready() {
  systemctl is-active --quiet "$AGENT" && check_mode shadow && check_cache && \
    agent check-auth >/dev/null && \
    agent status | /usr/bin/python3 -c '
import json, sys
status = json.load(sys.stdin)
raise SystemExit(0 if (
    status.get("pending_events") == 0
    and status.get("handoff_traffic") is None
    and status.get("handoff_usage") is None
    and status.get("handoff_hysteria_identity") is None
    and status.get("handoff_sequence") is None
    and status.get("handoff_pending") is None
) else 1)
'
}

recover_failed_seal() (
  failed=0
  echo "final snapshot is not valid; restoring old Auth" >&2
  write_marker "$REMIGRATION_REQUIRED" || failed=1
  clear_marker "$FINAL_SNAPSHOT" || failed=1
  clear_marker "$ACTIVATION_SEED" || failed=1
  set_port 18081 || failed=1
  if ! persist_shadow; then
    echo "warning: node Agent could not return to shadow" >&2
    failed=1
    if systemctl is-active --quiet "$AGENT"; then
      stop_service "$AGENT" || failed=1
    fi
  fi
  if systemctl is-active --quiet "$COMPAT"; then
    stop_service "$COMPAT" || failed=1
  fi
  systemctl daemon-reload || failed=1
  if ! systemctl start "$OLD" || ! wait_old_auth || ! old_state_healthy; then
    echo "CRITICAL: old Auth could not be restored after final snapshot failure" >&2
    return 1
  fi
  echo "old Auth restored and healthy after final snapshot failure" >&2
  [ "$failed" -eq 0 ] || {
    echo "CRITICAL: old Auth is healthy, but transition cleanup is incomplete" >&2
    return 1
  }
)

seal_exit() {
  code=$1
  trap - EXIT HUP INT TERM
  if ! recover_failed_seal; then
    echo "CRITICAL: final snapshot failed without a recoverable Auth endpoint" >&2
  fi
  exit "$code"
}

seal_final_snapshot() {
  [ ! -e "$ACTIVE" ] && [ ! -e "$RESTORE_ACTIVE" ] && \
    [ ! -e /etc/sam-node-agent/rollback ] || {
      echo "cannot seal during an Auth transition" >&2
      return 1
    }
  central_transition_gate || {
    echo "central maintenance must be active and this node inactive before sealing" >&2
    return 1
  }
  if [ -e "$FINAL_SNAPSHOT" ] && sealed_legacy_ready; then
    echo "final legacy snapshot is already sealed"
    return
  fi
  old_auth_healthy || {
    echo "old Auth is not healthy before final snapshot preflight" >&2
    recover_failed_seal || true
    return 1
  }
  agent_seal_ready || {
    echo "node Agent must be healthy, fresh, and shadow before sealing" >&2
    return 1
  }
  legacy_discard_supported && legacy_discard_ready && auth_url_configured || {
    echo "legacy Auth transition support is not ready" >&2
    return 1
  }
  hysteria_before=$(hysteria_instance) || return 1
  clear_marker "$FINAL_SNAPSHOT" || return 1
  clear_marker "$ACTIVATION_SEED" || return 1
  central_transition_gate || {
    echo "central transition gate changed during final snapshot preflight" >&2
    return 1
  }
  trap 'seal_exit $?' EXIT
  trap 'exit 130' HUP INT TERM
  stop_service "$OLD" || {
    echo "could not stop $OLD before sealing the final snapshot" >&2
    return 1
  }
  ! check_listener 18080 >/dev/null 2>&1 || {
    echo "Auth port 18080 is still listening" >&2
    return 1
  }
  runuser -u hysteria-control -- \
    /usr/bin/python3 "$LEGACY_CONTROL" stats-checkpoint >/dev/null || {
      echo "legacy Stats checkpoint failed" >&2
      return 1
    }
  write_final_snapshot "$hysteria_before"
  if ! sealed_legacy_ready || ! agent_seal_ready || ! central_transition_gate; then
    echo "final snapshot state changed while sealing" >&2
    return 1
  fi
  trap - EXIT HUP INT TERM
  echo "final legacy snapshot sealed; migrate this exact DB before switch-auth"
}

transition_gate() {
  if [ "$1" = strict ] || [ "$1" = committed ] || \
     [ "$1" = rollback-window ] || [ "$1" = shadow-recovery ]; then
    status=$(agent status) || return 1
  else
    status='{}'
  fi
  /usr/bin/python3 - "$1" "$CONFIG" "$FINAL_SNAPSHOT" "$ACTIVATION_SEED" \
    "$(id -u "$SERVICE_USER")" "$(id -g "$SERVICE_USER")" "$status" <<'PY'
import json, os, re, ssl, stat, sys, urllib.error, urllib.parse, urllib.request

operation, config_path, seal_path, seed_path, service_uid, service_gid, agent_raw = sys.argv[1:]
service_uid, service_gid = int(service_uid), int(service_gid)
if operation not in {
    "strict", "committed", "rollback", "rollback-window", "shadow-recovery"
}:
    raise SystemExit("invalid transition gate")
try:
    agent = json.loads(agent_raw)
    with open(config_path, encoding="utf-8") as source:
        config = json.load(source)
except (OSError, UnicodeError, json.JSONDecodeError):
    raise SystemExit("invalid local transition state") from None
node_id = config.get("node_id")
origin = config.get("central_url")
if (
    not isinstance(node_id, str)
    or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", node_id)
    or not isinstance(origin, str)
):
    raise SystemExit("invalid node configuration")
parsed = urllib.parse.urlsplit(origin)
if (
    parsed.scheme != "https"
    or not parsed.hostname
    or parsed.username is not None
    or parsed.password is not None
    or parsed.path not in ("", "/")
    or parsed.query
    or parsed.fragment
):
    raise SystemExit("central URL must be HTTPS")
url = origin.rstrip("/") + "/api/v2/status/auth"
request = urllib.request.Request(url, headers={"Accept": "application/json"})
try:
    with urllib.request.urlopen(
        request, timeout=5, context=ssl.create_default_context()
    ) as response:
        if response.status != 200 or response.geturl() != url:
            raise SystemExit("central transition status is unavailable")
        raw = response.read(65537)
except (OSError, urllib.error.URLError):
    raise SystemExit("central transition status is unavailable") from None
if not raw or len(raw) > 65536:
    raise SystemExit("invalid central transition status")
try:
    central = json.loads(raw)
except (UnicodeError, json.JSONDecodeError):
    raise SystemExit("invalid central transition status") from None
if (
    not isinstance(central, dict)
    or set(central) != {"maintenance", "migration_source_sha256", "nodes"}
    or central["maintenance"] is not True
    or not isinstance(central["nodes"], list)
):
    raise SystemExit("central maintenance gate is closed")
nodes = [item for item in central["nodes"] if isinstance(item, dict) and item.get("id") == node_id]
if (
    len(nodes) != 1
    or nodes[0].get("active") is not False
    or nodes[0].get("selectable") is not False
    or nodes[0].get("drain_ready") is not True
):
    raise SystemExit("central node must be inactive, closed, and drained during Auth transition")
if operation == "rollback":
    raise SystemExit(0)
if nodes[0].get("cache_sync") != "ok":
    raise SystemExit("central node cache is not synchronized")

def read_record(path, uid, gid, mode, expected):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        details = os.fstat(fd)
        if (
            not stat.S_ISREG(details.st_mode)
            or details.st_uid != uid
            or details.st_gid != gid
            or stat.S_IMODE(details.st_mode) != mode
        ):
            raise SystemExit("invalid local transition evidence")
        raw = os.read(fd, 1024 * 1024 + 1)
    finally:
        os.close(fd)
    if not raw or len(raw) > 1024 * 1024:
        raise SystemExit("invalid local transition evidence")
    try:
        document = json.loads(raw)
    except (UnicodeError, json.JSONDecodeError):
        raise SystemExit("invalid local transition evidence") from None
    if not isinstance(document, dict) or set(document) != expected:
        raise SystemExit("invalid local transition evidence")
    return document

seal = read_record(
    seal_path, 0, 0, 0o600,
    {"database_sha256", "hysteria_identity", "traffic"},
)
seed = read_record(
    seed_path, service_uid, service_gid, 0o600,
    {"hysteria_identity", "source_sha256", "traffic"},
)
digest = seal.get("database_sha256")
age = agent.get("cache_age_seconds")
common_invalid = (
    not isinstance(digest, str)
    or not re.fullmatch(r"[0-9a-f]{64}", digest)
    or seal.get("traffic") != seed.get("traffic")
    or seal.get("hysteria_identity") != seed.get("hysteria_identity")
    or seed.get("source_sha256") != digest
    or central.get("migration_source_sha256") != digest
    or agent.get("migration_source_sha256") != digest
    or agent.get("cache_fresh") is not True
    or isinstance(age, bool)
    or not isinstance(age, (int, float))
    or not 0 <= age <= 90
    or agent.get("handoff_traffic") is not None
    or agent.get("handoff_usage") is not None
    or agent.get("handoff_hysteria_identity") is not None
    or agent.get("handoff_sequence") is not None
    or agent.get("handoff_pending") is not None
)
if common_invalid:
    raise SystemExit("strict Auth transition gate is closed")
if operation == "strict" and (
    agent.get("mode") != "shadow"
    or agent.get("activation_baseline_source_sha256") != digest
    or agent.get("pending_events") != 0
):
    raise SystemExit("strict Auth transition gate is closed")
if operation == "committed" and (
    agent.get("mode") != "active"
    or agent.get("activation_baseline_source_sha256") is not None
    or agent.get("pending_events") != 0
):
    raise SystemExit("committed Auth transition gate is closed")
if operation == "rollback-window" and (
    agent.get("mode") != "active"
    or agent.get("activation_baseline_source_sha256") is not None
    or agent.get("pending_events") != 0
):
    raise SystemExit("rollback window gate is closed")
if operation == "shadow-recovery" and (
    agent.get("mode") != "shadow"
    or agent.get("activation_baseline_source_sha256") != digest
    or agent.get("pending_events") != 0
):
    raise SystemExit("shadow recovery gate is closed")
PY
}

central_transition_gate() { transition_gate rollback; }
strict_transition_gate() { final_snapshot_matches && transition_gate strict; }
committed_transition_gate() { final_snapshot_matches && transition_gate committed; }
rollback_transition_gate() { final_snapshot_source_matches && transition_gate rollback-window; }
shadow_recovery_transition_gate() { final_snapshot_source_matches && transition_gate shadow-recovery; }

seed_activation_baseline() {
  sealed_legacy_ready || return 1
  agent seed-activation-baseline "$ACTIVATION_SEED" >/dev/null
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
  status_file=$(mktemp /var/lib/sam-node-transition/.agent-status.XXXXXX)
  if ! agent status > "$status_file"; then
    rm -f "$status_file"
    return 1
  fi
  if /usr/bin/python3 - "$RESTORE_ACTIVE" "$status_file" <<'PY'
import json, os, re, stat, sys
path, status_path = sys.argv[1:]
details = os.lstat(path)
if not stat.S_ISREG(details.st_mode) or details.st_uid != 0 or stat.S_IMODE(details.st_mode) != 0o644:
    raise SystemExit("invalid active restore evidence")
with open(path, "rb") as source:
    record = source.read(256)
with open(status_path, encoding="utf-8") as source:
    payload = json.load(source)
instance = payload.get("instance_id")
if (
    payload.get("mode") not in ("active", "shadow")
    or not isinstance(instance, str)
    or not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", instance)
    or record != ("active:" + instance + "\n").encode("ascii")
):
    raise SystemExit("active restore evidence does not match this Agent")
PY
  then
    result=0
  else
    result=$?
  fi
  rm -f "$status_file"
  return "$result"
}

clear_active_restore() {
  clear_marker "$RESTORE_ACTIVE"
}

persist_shadow() {
  if agent shadow >/dev/null 2>&1; then
    check_mode shadow
  else
    force_shadow && check_mode shadow
  fi
}

clear_handoff_after_legacy() {
  sequence=$(handoff_sequence) || return 1
  legacy_discard_consumed || return 1
  if [ -n "$sequence" ]; then
    agent flush-events >/dev/null || return 1
    wait_handoff_ack "$sequence" || return 1
    agent clear-handoff "$sequence" >/dev/null || return 1
  fi
  handoff_is_clear
}

try_roll_forward() {
  [ -e "$RESTORE_ACTIVE" ] && active_restore_matches || return 1
  discard_state=$(legacy_discard_state) || return 1
  case "$discard_state" in
    absent) ;;
    pending) ;;
    consumed)
      echo "automatic roll-forward blocked after legacy Stats handoff was consumed" >&2
      return 1
      ;;
    *) return 1 ;;
  esac
  stop_service "$OLD" || return 1
  ! check_listener 18080 >/dev/null 2>&1 || return 1
  if systemctl cat "$COMPAT" >/dev/null 2>&1; then
    stop_service "$COMPAT" || return 1
  fi
  [ "$(legacy_discard_state)" = "$discard_state" ] || return 1
  if [ -e "$FINAL_SNAPSHOT" ]; then
    rollback_record_valid && final_snapshot_source_matches || return 1
  fi
  if [ "$discard_state" = pending ]; then
    clear_marker "$DISCARD_STATS" || return 1
  fi
  recover_active || return 1
  write_active || return 1
  systemctl daemon-reload || return 1
  systemctl restart "$AGENT" || return 1
  wait_agent_active || return 1
  if ! systemctl start "$COMPAT" || ! wait_compat; then
    echo "warning: node Agent recovered; compatibility proxy will retry in the background" >&2
  fi
  if [ -e "$FINAL_SNAPSHOT" ]; then
    rollback_record_valid || return 1
  else
    clear_marker "$ROLLBACK" || return 1
  fi
  clear_active_restore || return 1
  clear_marker "$REMIGRATION_REQUIRED" || return 1
}

recover_uncommitted_switch() {
  central_transition_gate || return 1
  [ -e "$ACTIVE" ] && [ ! -e "$RESTORE_ACTIVE" ] && check_mode shadow || return 1
  write_marker "$REMIGRATION_REQUIRED" || return 1
  invalidate_final_snapshot || return 1
  set_port 18081 || return 1
  if systemctl cat "$COMPAT" >/dev/null 2>&1; then
    stop_service "$COMPAT" || return 1
  fi
  stop_service "$OLD" || return 1
  clear_active || return 1
  systemctl daemon-reload || return 1
  if [ "$1" = restart ]; then
    systemctl restart "$AGENT" || return 1
    wait_shadow_agent || return 1
  fi
  systemctl start "$OLD" || return 1
  wait_old_auth || return 1
  old_state_healthy || return 1
  clear_marker "$ROLLBACK"
}

recover_sealed_hold() {
  central_transition_gate || return 1
  [ ! -e "$ACTIVE" ] && [ ! -e "$RESTORE_ACTIVE" ] && sealed_legacy_ready || return 1
  write_marker "$REMIGRATION_REQUIRED" || return 1
  invalidate_final_snapshot || return 1
  set_port 18081 || return 1
  persist_shadow || return 1
  if systemctl cat "$COMPAT" >/dev/null 2>&1; then
    stop_service "$COMPAT" || return 1
  fi
  systemctl daemon-reload || return 1
  if [ "$1" = restart ]; then
    systemctl restart "$AGENT" || return 1
    wait_shadow_agent || return 1
  fi
  systemctl start "$OLD" || return 1
  wait_old_auth || return 1
  old_state_healthy || return 1
  clear_marker "$ROLLBACK"
}

recover_legacy_hold() {
  central_transition_gate || return 1
  [ ! -e "$ACTIVE" ] && [ ! -e "$RESTORE_ACTIVE" ] && \
    [ ! -e "$FINAL_SNAPSHOT" ] && [ -e "$REMIGRATION_REQUIRED" ] && \
    check_mode shadow && handoff_is_clear || return 1
  discard_state=$(legacy_discard_state) || return 1
  case "$discard_state" in
    absent) ;;
    consumed) clear_marker "$DISCARD_STATS" || return 1 ;;
    *) return 1 ;;
  esac
  set_port 18081 || return 1
  if systemctl cat "$COMPAT" >/dev/null 2>&1; then
    stop_service "$COMPAT" || return 1
  fi
  systemctl daemon-reload || return 1
  if [ "$1" = restart ]; then
    systemctl restart "$AGENT" || return 1
    wait_shadow_agent || return 1
  fi
  systemctl start "$OLD" || return 1
  wait_old_auth || return 1
  old_state_healthy || return 1
  clear_marker "$ROLLBACK"
}

complete_rollback() {
  restart_agent=$1
  [ -e "$RESTORE_ACTIVE" ] && [ -e "$DISCARD_STATS" ] || return 1
  active_restore_matches || return 1
  check_mode shadow || return 1
  discard_state=$(legacy_discard_state) || return 1
  case "$discard_state" in
    pending)
      sequence=$(handoff_sequence) || return 1
      [ -n "$sequence" ] || return 1
      agent flush-events >/dev/null || return 1
      wait_handoff_ack "$sequence" || return 1
      if [ -e "$FINAL_SNAPSHOT" ]; then
        central_transition_gate || return 1
        rollback_record_eligible "$ROLLBACK_COMPLETION_MARGIN_SECONDS" || return 1
        write_marker "$REMIGRATION_REQUIRED" || return 1
        set_port 18081 || return 1
        if systemctl cat "$COMPAT" >/dev/null 2>&1; then
          stop_service "$COMPAT" || return 1
        fi
        stop_service "$OLD" || return 1
        rollback_record_eligible "$ROLLBACK_COMPLETION_MARGIN_SECONDS" || return 1
        invalidate_final_snapshot || return 1
      else
        rollback_record_eligible "$ROLLBACK_COMPLETION_MARGIN_SECONDS" \
          invalidated || return 1
        clear_marker "$ACTIVATION_SEED" || return 1
        set_port 18081 || return 1
        if systemctl cat "$COMPAT" >/dev/null 2>&1; then
          stop_service "$COMPAT" || return 1
        fi
        stop_service "$OLD" || return 1
      fi
      clear_active || return 1
      ;;
    consumed)
      [ ! -e "$ACTIVE" ] && [ ! -e "$FINAL_SNAPSHOT" ] && \
        [ -e "$REMIGRATION_REQUIRED" ] || return 1
      set_port 18081 || return 1
      if systemctl cat "$COMPAT" >/dev/null 2>&1; then
        stop_service "$COMPAT" || return 1
      fi
      ;;
    *) return 1 ;;
  esac
  if [ "$discard_state" = pending ]; then
    systemctl daemon-reload || return 1
  else
    systemctl daemon-reload || \
      echo "warning: old Auth recovery is using the loaded systemd unit" >&2
  fi
  systemctl start "$OLD" || return 1
  wait_old_auth || return 1
  if [ "$discard_state" = pending ]; then
    wait_legacy_discard || return 1
  fi
  clear_handoff_after_legacy || return 1
  old_state_healthy || return 1
  clear_active_restore || return 1
  clear_marker "$DISCARD_STATS" || return 1
  clear_marker "$ROLLBACK" || return 1
  if [ "$restart_agent" = restart ]; then
    if ! systemctl restart "$AGENT" || ! wait_shadow_agent; then
      echo "warning: old Auth restored; node Agent remains unavailable" >&2
    fi
  fi
  old_state_healthy
}

resume_active_in_reconcile() {
  discard_state=$(legacy_discard_state) || return 1
  case "$discard_state" in
    absent|pending) ;;
    *) return 1 ;;
  esac
  stop_service "$OLD" || return 1
  ! check_listener 18080 >/dev/null 2>&1 || return 1
  if systemctl cat "$COMPAT" >/dev/null 2>&1; then
    stop_service "$COMPAT" || return 1
  fi
  [ "$(legacy_discard_state)" = "$discard_state" ] || return 1
  if [ -e "$FINAL_SNAPSHOT" ]; then
    rollback_record_valid && final_snapshot_source_matches || return 1
  fi
  if [ "$discard_state" = pending ]; then
    clear_marker "$DISCARD_STATS" || return 1
  fi
  recover_active || return 1
  write_active || return 1
  systemctl daemon-reload || return 1
  if ! systemctl start "$COMPAT" || ! wait_compat; then
    echo "warning: node Agent will start; compatibility proxy will retry in the background" >&2
  fi
  if [ -e "$FINAL_SNAPSHOT" ]; then
    rollback_record_valid || return 1
  else
    clear_marker "$ROLLBACK" || return 1
  fi
  clear_active_restore || return 1
  clear_marker "$REMIGRATION_REQUIRED"
}

reconcile() {
  if [ -e "$RESTORE_ACTIVE" ]; then
    active_restore_matches || {
      echo "warning: active restore evidence does not match this Agent" >&2
      return 1
    }
    if [ -e "$DISCARD_STATS" ]; then
      if legacy_discard_pending; then
        if resume_active_in_reconcile; then
          return
        fi
      fi
      complete_rollback no-restart || {
        echo "warning: interrupted rollback remains fail-closed" >&2
        return 1
      }
      return
    fi
    resume_active_in_reconcile
    return
  fi

  if [ ! -e "$ACTIVE" ]; then
    if [ -e "$FINAL_SNAPSHOT" ]; then
      sealed_legacy_ready || {
        echo "warning: final snapshot seal is invalid; restoring old Auth" >&2
        recover_failed_seal || {
          echo "CRITICAL: invalid final snapshot could not restore old Auth" >&2
          return 1
        }
        return
      }
      set_port 18081 && persist_shadow && check_cache || return 1
      if systemctl cat "$COMPAT" >/dev/null 2>&1; then
        stop_service "$COMPAT" || return 1
      fi
      return
    fi
    discard_state=$(legacy_discard_state) || return 1
    case "$discard_state" in
      absent) ;;
      consumed) clear_marker "$DISCARD_STATS" || return 1 ;;
      pending)
        echo "warning: orphaned legacy Stats handoff marker" >&2
        return 1
        ;;
      *) return 1 ;;
    esac
    set_port 18081 || return 1
    persist_shadow || return 1
    if systemctl cat "$COMPAT" >/dev/null 2>&1; then
      stop_service "$COMPAT" || return 1
    fi
    if ! old_auth_healthy; then
      systemctl start "$OLD" || return 1
      wait_old_auth || return 1
    fi
    old_state_healthy || return 1
    clear_marker "$ROLLBACK"
    return
  fi

  if check_mode active; then
    if [ -e "$FINAL_SNAPSHOT" ]; then
      rollback_record_valid || return 1
      final_snapshot_source_matches || return 1
    fi
    stop_service "$OLD" || return 1
    set_port 18080 || return 1
    if ! systemctl start "$COMPAT" || ! wait_compat; then
      echo "warning: node Agent will start; compatibility proxy will retry in the background" >&2
    fi
    return
  fi
  check_mode shadow || {
    echo "warning: active convergence cannot determine Agent mode" >&2
    return 1
  }
  rollback_record_valid || return 1
  if ! sealed_legacy_ready || ! strict_transition_gate; then
    sealed_legacy_source_ready && shadow_recovery_transition_gate || return 1
    echo "warning: Hysteria changed before Agent activation; restoring old Auth for remigration" >&2
    recover_uncommitted_switch no-restart
    return
  fi
  stop_service "$OLD" || return 1
  systemctl start "$COMPAT" || return 1
  wait_compat || return 1
  set_port 18080 || return 1
  agent activate >/dev/null || return 1
  check_mode active || return 1
  agent flush-events >/dev/null || return 1
  committed_transition_gate || return 1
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
  try_roll_forward
}

rollback_failed() {
  trap - EXIT HUP INT TERM
  if old_state_healthy; then
    echo "rollback failed; healthy old Auth was retained" >&2
    return 1
  fi
  if [ -e "$RESTORE_ACTIVE" ] && restore_active; then
    echo "rollback failed; node Agent was restored active" >&2
    return 1
  fi
  echo "CRITICAL: neither old Auth nor node Agent recovered" >&2
  return 1
}

rollback_exit() {
  code=$1
  temporary=$2
  trap - EXIT HUP INT TERM
  rm -f "$temporary"
  echo "rollback interrupted; attempting fail-safe recovery" >&2
  rollback_failed || recovery_status=$?
  : "${recovery_status:=0}"
  exit "$code"
}

rollback_auth() {
  if [ -e "$RESTORE_ACTIVE" ] && [ -e "$DISCARD_STATS" ] && \
     [ ! -e "$FINAL_SNAPSHOT" ]; then
    legacy_discard_supported || {
      echo "rollback is unsupported by the installed legacy controller" >&2
      return 1
    }
    complete_rollback restart || {
      rollback_failed
      return 1
    }
    echo "old Auth restored; node Agent is shadow on 18081"
    return
  fi

  central_transition_gate || return 1

  if [ ! -e "$ACTIVE" ]; then
    if [ -e "$FINAL_SNAPSHOT" ] && [ ! -e "$RESTORE_ACTIVE" ]; then
      if sealed_legacy_ready; then
        recover_sealed_hold restart || {
          rollback_failed
          return 1
        }
        echo "old Auth restored from the sealed migration hold"
      else
        recover_failed_seal || return 1
        echo "old Auth restored after invalidating a stale migration seal"
      fi
      return
    fi
    legacy_discard_supported || {
      echo "rollback is unsupported by the installed legacy controller" >&2
      return 1
    }
    if [ -e "$REMIGRATION_REQUIRED" ] && [ ! -e "$RESTORE_ACTIVE" ] && \
       [ ! -e "$FINAL_SNAPSHOT" ] && check_mode shadow && handoff_is_clear; then
      recover_legacy_hold restart || {
        rollback_failed
        return 1
      }
      echo "old Auth restored from an interrupted migration hold"
      return
    fi
    if old_state_healthy; then
      echo "old Auth is already active"
      return
    fi
    echo "rollback state is incomplete" >&2
    return 1
  fi

  rollback_window_ready || {
    echo "old DB rollback is unavailable or its rollback window has expired; run commit-auth" >&2
    return 1
  }
  legacy_discard_supported || {
    echo "rollback is unsupported by the installed legacy controller" >&2
    return 1
  }

  if check_mode shadow && [ ! -e "$RESTORE_ACTIVE" ]; then
    stop_service "$AGENT" || return 1
    agent flush-events >/dev/null || return 1
    shadow_recovery_transition_gate || return 1
    recover_uncommitted_switch restart || {
      rollback_failed
      return 1
    }
    echo "old Auth restored from an uncommitted switch"
    return
  fi
  if [ -e "$RESTORE_ACTIVE" ] && [ -e "$DISCARD_STATS" ] && \
     legacy_discard_pending && handoff_is_clear; then
    if try_roll_forward; then
      echo "rollback was cancelled because its handoff had already been cleared" >&2
    else
      echo "CRITICAL: cleared rollback handoff could not restore the node Agent" >&2
    fi
    return 1
  fi
  check_mode active || {
    [ -e "$RESTORE_ACTIVE" ] && check_mode shadow || {
      echo "rollback preflight cannot determine Agent mode" >&2
      return 1
    }
  }
  if [ ! -e "$RESTORE_ACTIVE" ]; then
    agent flush-events >/dev/null || return 1
    rollback_transition_gate || return 1
    arm_active_restore || {
      echo "rollback preflight could not preserve active state" >&2
      return 1
    }
  else
    active_restore_matches || return 1
  fi

  handoff_file=$(mktemp /var/lib/sam-node-transition/.agent-handoff.XXXXXX)
  trap 'rollback_exit $? "$handoff_file"' EXIT
  trap 'exit 130' HUP INT TERM
  stop_service "$AGENT" || return 1
  agent checkpoint-handoff > "$handoff_file" || return 1
  chmod 0600 "$handoff_file" || return 1
  sequence=$(handoff_file_sequence "$handoff_file") || return 1
  agent flush-events >/dev/null || return 1
  wait_handoff_ack "$sequence" || return 1
  arm_legacy_discard "$handoff_file" >/dev/null || return 1
  rm -f "$handoff_file" || return 1
  central_transition_gate || return 1
  complete_rollback restart || return 1
  trap - EXIT HUP INT TERM
  echo "old Auth restored; node Agent is shadow on 18081"
  echo "central account changes must remain read-only until legacy data is remigrated" >&2
}

switch_exit() {
  code=$1
  trap - EXIT HUP INT TERM
  echo "Auth switch failed; attempting explicit rollback" >&2
  if "$0" rollback-auth; then
    echo "Auth switch failed; old Auth was restored" >&2
  else
    echo "CRITICAL: Auth switch failed and rollback did not recover a healthy endpoint" >&2
  fi
  exit "$code"
}

switch_prepare_exit() {
  code=$1
  trap - EXIT HUP INT TERM
  failed=0
  clear_active || failed=1
  clear_marker "$ROLLBACK" || failed=1
  if [ "$failed" -eq 0 ] && systemctl start "$AGENT" && wait_shadow_agent; then
    echo "Auth switch preflight failed; node Agent was restored shadow" >&2
  else
    echo "CRITICAL: Auth switch preflight failed and shadow Agent did not recover" >&2
  fi
  exit "$code"
}

switch_auth() {
  remigration_ack=0
  fresh_switch=0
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
    if [ -e "$FINAL_SNAPSHOT" ]; then
      rollback_record_valid || return 1
      agent flush-events >/dev/null || return 1
      rollback_transition_gate || return 1
    fi
    if [ "$remigration_ack" -eq 1 ]; then
      clear_marker "$REMIGRATION_REQUIRED" || return 1
    fi
    echo "node agent is active on 18080"
    [ ! -e "$FINAL_SNAPSHOT" ] || echo "rollback window is open; run commit-auth after verification"
    return
  fi
  if verify_agent_active; then
    if [ -e "$FINAL_SNAPSHOT" ]; then
      rollback_record_valid || return 1
      agent flush-events >/dev/null || return 1
      rollback_transition_gate || return 1
    fi
    systemctl start "$COMPAT"
    wait_active || {
      echo "node agent Auth is active; compatibility proxy remains degraded" >&2
      return 1
    }
    if [ "$remigration_ack" -eq 1 ]; then
      clear_marker "$REMIGRATION_REQUIRED" || return 1
    fi
    echo "node agent is active on 18080"
    [ ! -e "$FINAL_SNAPSHOT" ] || echo "rollback window is open; run commit-auth after verification"
    return
  fi
  if [ "$remigration_ack" -eq 1 ]; then
    [ ! -e "$RESTORE_ACTIVE" ] && sealed_legacy_ready || {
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
  discard_state=$(legacy_discard_state) || return 1
  if [ "$discard_state" = consumed ]; then
    clear_marker "$DISCARD_STATS" || return 1
  fi
  if [ ! -e "$ACTIVE" ]; then
    fresh_switch=1
    systemctl is-active --quiet "$AGENT"
    sealed_legacy_ready || {
      echo "switch requires a matching stopped final snapshot seal" >&2
      return 1
    }
    persist_shadow >/dev/null
    agent check-auth >/dev/null
    seed_activation_baseline
    [ ! -e "$ROLLBACK" ] || {
      echo "rollback record already exists; inspect it before switching" >&2
      return 1
    }
  else
    [ ! -e "$RESTORE_ACTIVE" ] && sealed_legacy_ready && check_mode shadow || {
      echo "interrupted switch evidence is inconsistent" >&2
      return 1
    }
    seed_activation_baseline
    echo "resuming interrupted Auth switch" >&2
  fi
  if [ "$fresh_switch" -eq 1 ]; then
    trap 'switch_prepare_exit $?' EXIT
  else
    trap 'switch_exit $?' EXIT
  fi
  trap 'exit 130' HUP INT TERM
  stop_service "$AGENT"
  agent flush-events >/dev/null
  strict_transition_gate
  if [ "$fresh_switch" -eq 1 ]; then
    write_rollback_record
    write_active
    trap 'switch_exit $?' EXIT
  fi
  systemctl daemon-reload
  systemctl restart "$AGENT"
  wait_active
  agent flush-events >/dev/null
  committed_transition_gate
  if [ "$remigration_ack" -eq 1 ]; then
    clear_marker "$REMIGRATION_REQUIRED" || {
      echo "active, but the remigration gate could not be cleared" >&2
      return 1
    }
  fi
  trap - EXIT HUP INT TERM
  echo "node agent is active on 18080"
  echo "rollback window is open; run commit-auth after verification"
}

commit_auth() {
  central_transition_gate || {
    echo "central maintenance must be active and this node inactive before commit" >&2
    return 1
  }
  [ -e "$ACTIVE" ] && [ ! -e "$RESTORE_ACTIVE" ] && \
    [ ! -e "$DISCARD_STATS" ] && [ ! -e "$REMIGRATION_REQUIRED" ] && \
    verify_active || {
      echo "node Agent is not ready for a permanent Auth commit" >&2
      return 1
    }
  if [ ! -e "$FINAL_SNAPSHOT" ]; then
    clear_marker "$ACTIVATION_SEED" || return 1
    clear_marker "$ROLLBACK" || return 1
    echo "Auth migration is already permanently committed; old DB rollback is unavailable"
    return
  fi
  [ -e "$ACTIVATION_SEED" ] && rollback_record_valid || {
    echo "rollback window evidence is incomplete" >&2
    return 1
  }
  agent flush-events >/dev/null || return 1
  rollback_transition_gate || return 1
  clear_marker "$FINAL_SNAPSHOT" || return 1
  if ! clear_marker "$ACTIVATION_SEED" || ! clear_marker "$ROLLBACK"; then
    echo "Auth is committed, but rollback-window cleanup is incomplete" >&2
    return 1
  fi
  echo "Auth migration permanently committed; old DB rollback is now unavailable"
}

case "${1:-}" in
  reconcile) reconcile ;;
  seal-final-snapshot) seal_final_snapshot ;;
  switch-auth) switch_auth "${2:-}" ;;
  rollback-auth) rollback_auth ;;
  commit-auth) commit_auth ;;
  status) agent status ;;
  *) echo "usage: sam-node-agentctl {status|seal-final-snapshot|switch-auth [remigration-complete]|rollback-auth|commit-auth}" >&2; exit 2 ;;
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

echo "sam-node-agent first-migration install completed"
echo "inspect local state with: sam-node-agentctl status"
echo "when the shadow migration is ready, switch with: sam-node-agentctl switch-auth"
