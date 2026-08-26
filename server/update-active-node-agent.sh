#!/bin/sh
set -eu

umask 0077

SERVICE_USER=sam-node-agent
SERVICE=sam-node-agent.service
CONFIG_DIR=/etc/sam-node-agent
STATE_DIR=/var/lib/sam-node-agent
TRANSITION_DIR=/var/lib/sam-node-transition
APP_DIR=/usr/local/lib/sam-node-agent
CONFIG=$CONFIG_DIR/config.json
APP=$APP_DIR/node_agent.py
ROLLBACK=$APP.rollback
ACTIVE=$CONFIG_DIR/active
SOURCE_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
CANDIDATE=$SOURCE_DIR/node_agent.py
CENTRAL_URL=${CENTRAL_URL:-https://samutcheck.pro}

if [ "$(id -u)" -ne 0 ]; then
  echo "run as root" >&2
  exit 1
fi
: "${NODE_ID:?set NODE_ID}"
case "$NODE_ID" in
  [a-z0-9]* ) ;;
  * ) echo "invalid NODE_ID" >&2; exit 1 ;;
esac
case "$NODE_ID" in
  *[!a-z0-9_-]* ) echo "invalid NODE_ID" >&2; exit 1 ;;
esac
if [ ${#NODE_ID} -gt 64 ]; then
  echo "invalid NODE_ID" >&2
  exit 1
fi

for command in flock install mktemp mv python3 runuser systemctl; do
  command -v "$command" >/dev/null 2>&1 || {
    echo "$command is required" >&2
    exit 1
  }
done
if ! id "$SERVICE_USER" >/dev/null 2>&1; then
  echo "node Agent service user not found" >&2
  exit 1
fi
if [ ! -d "$APP_DIR" ] || [ -L "$APP_DIR" ]; then
  echo "invalid node Agent application directory" >&2
  exit 1
fi
exec 9>"$APP_DIR/.update.lock"
flock -n 9 || {
  echo "another node Agent update is running" >&2
  exit 1
}
for path in "$CONFIG" "$APP" "$CANDIDATE" "$ACTIVE"; do
  if [ ! -f "$path" ] || [ -L "$path" ]; then
    echo "required regular file missing: $path" >&2
    exit 1
  fi
done
if [ -e "$ROLLBACK" ] && { [ ! -f "$ROLLBACK" ] || [ -L "$ROLLBACK" ]; }; then
  echo "invalid rollback file: $ROLLBACK" >&2
  exit 1
fi
check_transition_clear() {
  for marker in \
    "$CONFIG_DIR/rollback" \
    "$TRANSITION_DIR/restore-agent-active" \
    "$TRANSITION_DIR/discard-old-stats" \
    "$TRANSITION_DIR/requires-remigration" \
    "$TRANSITION_DIR/final-snapshot-seal" \
    "$STATE_DIR/activation-baseline-seed.json"
  do
    if [ -e "$marker" ]; then
      echo "Auth transition is incomplete: $marker" >&2
      return 1
    fi
  done
}
check_transition_clear

/usr/bin/python3 - "$CONFIG" "$NODE_ID" "$CENTRAL_URL" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as source:
    config = json.load(source)
if (
    config.get("node_id") != sys.argv[2]
    or config.get("central_url", "").rstrip("/") != sys.argv[3].rstrip("/")
):
    raise SystemExit("existing node configuration does not match")
PY

status_ok() {
  runuser -u "$SERVICE_USER" -- /usr/bin/python3 "$1" \
    --config "$CONFIG" status | /usr/bin/python3 -c '
import json, sys
status = json.load(sys.stdin)
raise SystemExit(0 if status.get("mode") == "active" and status.get("cache_fresh") is True else 1)
'
}

auth_ok() {
  runuser -u "$SERVICE_USER" -- /usr/bin/python3 "$1" \
    --config "$CONFIG" check-auth >/dev/null
}

ready() {
  systemctl is-active --quiet "$SERVICE" && status_ok "$1" && auth_ok "$1"
}

wait_ready() {
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    if ready "$1" >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done
  return 1
}

ready "$APP" || {
  echo "current active Agent, Auth, or cache is unhealthy" >&2
  exit 1
}

candidate_tmp=$(mktemp "$APP_DIR/.node-agent.XXXXXX")
rollback_tmp=$(mktemp "$APP_DIR/.node-agent-rollback.XXXXXX")
restore_tmp=
replaced=0

finish() {
  result=$?
  trap - EXIT HUP INT TERM
  rm -f "$candidate_tmp" "$rollback_tmp" || true
  if [ "$result" -ne 0 ] && [ "$replaced" -eq 1 ]; then
    restore_tmp=$(mktemp "$APP_DIR/.node-agent-restore.XXXXXX") || restore_tmp=
    if [ -n "$restore_tmp" ] && \
       install -m 0755 -o root -g root "$ROLLBACK" "$restore_tmp" && \
       mv -f "$restore_tmp" "$APP" && \
       systemctl restart "$SERVICE" && wait_ready "$APP"; then
      echo "update failed; previous node Agent restored" >&2
    else
      echo "CRITICAL: update failed and previous node Agent could not be restored" >&2
      result=1
    fi
  fi
  [ -z "$restore_tmp" ] || rm -f "$restore_tmp" || true
  exit "$result"
}
trap finish EXIT
trap 'exit 130' HUP INT TERM

install -m 0755 -o root -g root "$CANDIDATE" "$candidate_tmp"
/usr/bin/python3 "$candidate_tmp" self-test
ready "$candidate_tmp" || {
  echo "candidate cannot read the active Agent state or serve Auth" >&2
  exit 1
}
check_transition_clear
install -m 0755 -o root -g root "$APP" "$rollback_tmp"
mv -f "$rollback_tmp" "$ROLLBACK"
replaced=1
mv -f "$candidate_tmp" "$APP"

systemctl restart "$SERVICE"
wait_ready "$APP" || {
  echo "updated node Agent did not become healthy within 10 seconds" >&2
  exit 1
}

replaced=0
echo "active node Agent updated"
