#!/bin/sh
set -eu

umask 0077

API_HOST=${API_HOST:-samutcheck.pro}
ADMIN_HOST=${ADMIN_HOST:-admin.samutcheck.pro}
DOWNLOAD_HOST=${DOWNLOAD_HOST:-download.samutcheck.pro}
LEGACY_SERVER=${LEGACY_SERVER:-hy2.localhost.gs.cn:17729-17749}
LEGACY_SNI=${LEGACY_SNI:-hy2.localhost.gs.cn}
CONTROL_PORT=18090
SERVICE_USER=sam-control
CONFIG_DIR=/etc/sam-control
STATE_DIR=/var/lib/sam-control
APP_DIR=/usr/local/lib/sam-control
DOWNLOAD_DIR=/srv/sam-download
STATUS_ROOT=/opt/samutcheck-status
STATUS_APP=/opt/samutcheck-monitor
STATUS_CONFIG_DIR=/etc/samutcheck-monitor
SOURCE_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
STATUS_SOURCE_DIR=${STATUS_SOURCE_DIR:-$SOURCE_DIR/../sites/sams-system-status}
ARTIFACT_DIR=${ARTIFACT_DIR:-$SOURCE_DIR/artifacts}
PROBE_CONFIG_SOURCE=${PROBE_CONFIG_SOURCE:-}

ANDROID_CURRENT=${ANDROID_CURRENT:-Sam-Hysteria-0.2.10-arm64.apk}
ANDROID_SOURCE_CURRENT=${ANDROID_SOURCE_CURRENT:-Sam-Hysteria-0.2.10-source.zip}
ANDROID_PREVIOUS=${ANDROID_PREVIOUS:-Sam-Hysteria-0.2.9-arm64.apk}
ANDROID_SOURCE_PREVIOUS=${ANDROID_SOURCE_PREVIOUS:-Sam-Hysteria-0.2.9-source.zip}
WINDOWS_CURRENT=${WINDOWS_CURRENT:-Sam-Hysteria2-Windows-0.2.9-x64-setup.exe}
WINDOWS_PREVIOUS=${WINDOWS_PREVIOUS:-Sam-Hysteria2-Windows-0.2.8-x64-setup.exe}
MACOS_CURRENT=${MACOS_CURRENT:-Sam-Hysteria2-macOS-0.2.9-universal.dmg}
MACOS_PREVIOUS=${MACOS_PREVIOUS:-Sam-Hysteria2-macOS-0.2.8-universal.dmg}
DOWNLOAD_VERSION=${DOWNLOAD_VERSION:-0.2.9}
ANDROID_VERSION=${ANDROID_VERSION:-0.2.10}
ANDROID_VERSION_CODE=${ANDROID_VERSION_CODE:-16}
MINIMUM_SUPPORTED_VERSION=${MINIMUM_SUPPORTED_VERSION:-0.2.3}
RELEASE_MANIFEST=$DOWNLOAD_DIR/release.json
[ "$DOWNLOAD_VERSION" = 0.2.9 ] || { echo "DOWNLOAD_VERSION must be 0.2.9" >&2; exit 1; }
[ "$ANDROID_VERSION" = 0.2.10 ] || { echo "ANDROID_VERSION must be 0.2.10" >&2; exit 1; }
[ "$ANDROID_VERSION_CODE" = 16 ] || { echo "ANDROID_VERSION_CODE must be 16" >&2; exit 1; }
[ "$MINIMUM_SUPPORTED_VERSION" = 0.2.3 ] || { echo "MINIMUM_SUPPORTED_VERSION must be 0.2.3" >&2; exit 1; }
[ "$ANDROID_CURRENT" = "Sam-Hysteria-$ANDROID_VERSION-arm64.apk" ] || {
  echo "ANDROID_CURRENT does not match ANDROID_VERSION" >&2; exit 1;
}
[ "$ANDROID_SOURCE_CURRENT" = "Sam-Hysteria-$ANDROID_VERSION-source.zip" ] || {
  echo "ANDROID_SOURCE_CURRENT does not match ANDROID_VERSION" >&2; exit 1;
}
[ "$WINDOWS_CURRENT" = "Sam-Hysteria2-Windows-$DOWNLOAD_VERSION-x64-setup.exe" ] || {
  echo "WINDOWS_CURRENT does not match DOWNLOAD_VERSION" >&2; exit 1;
}
[ "$MACOS_CURRENT" = "Sam-Hysteria2-macOS-$DOWNLOAD_VERSION-universal.dmg" ] || {
  echo "MACOS_CURRENT does not match DOWNLOAD_VERSION" >&2; exit 1;
}
HYSTERIA_VERSION=2.12.1
HYSTERIA_SHA256=ffc032c7ca6b78676d337097ca7f61bebc3a90a4f3a656693adf368f304cdbc7
HYSTERIA_BINARY=$APP_DIR/hysteria-$HYSTERIA_VERSION
SWAP_FILE=/swapfile.sam-control
SWAP_FILE_BYTES=537919488
MIN_SWAP_KIB=524288

fail() {
  echo "$*" >&2
  exit 1
}

usage() {
  echo "usage: install-central.sh [--check|--self-test]"
  echo "optional environment: CERTBOT_EMAIL, ARTIFACT_DIR, STATUS_SOURCE_DIR, PROBE_CONFIG_SOURCE"
}

valid_host() {
  case "$1" in
    ''|.*|*..*|*.|*[!a-z0-9.-]*) return 1 ;;
  esac
}

require_file() {
  [ -s "$1" ] || fail "required file is missing: $1"
}

cleanup_migration() {
  if [ "${migration_critical:-0}" -eq 1 ]; then
    systemctl stop sam-control >/dev/null 2>&1 || true
  fi
  case "${validation_dir:-}" in
    '') ;;
    "$STATE_DIR"/.migration-check.*) rm -rf -- "$validation_dir" ;;
    *) echo "refusing to remove unexpected validation directory" >&2 ;;
  esac
  [ -z "${init_output:-}" ] || rm -f -- "$init_output"
  [ -z "${config_tmp:-}" ] || rm -f -- "$config_tmp"
  [ -z "${manifest_tmp:-}" ] || rm -f -- "$manifest_tmp"
  if [ "${migration_critical:-0}" -eq 1 ]; then
    echo "central upgrade failed; sam-control remains stopped" >&2
  fi
}

self_test() {
  test_root=$(mktemp -d)
  config_tmp=$test_root/config
  init_output=$test_root/init
  test_log=$test_root/systemctl.log
  : > "$config_tmp"
  : > "$init_output"
  cat > "$test_root/systemctl" <<'EOF'
#!/bin/sh
echo "$*" >> "$SAM_INSTALL_TEST_LOG"
EOF
  chmod 0700 "$test_root/systemctl"
  export SAM_INSTALL_TEST_LOG=$test_log
  central_was_active=1
  migration_critical=$central_was_active
  cleanup_message=$(PATH="$test_root:$PATH" cleanup_migration 2>&1)
  [ ! -e "$config_tmp" ] && [ ! -e "$init_output" ] || \
    fail "migration cleanup left temporary files"
  [ "$(cat "$test_log")" = "stop sam-control" ] || \
    fail "migration cleanup did not force sam-control to stop"
  case "$cleanup_message" in
    *"sam-control remains stopped"*) ;;
    *) fail "migration cleanup did not report fail-stop state" ;;
  esac
  signal_log=$test_root/signal.log
  if SAM_SIGNAL_TEST_LOG=$signal_log /bin/sh -c '
    trap "echo cleanup >> \"$SAM_SIGNAL_TEST_LOG\"" EXIT
    trap "exit 1" HUP INT TERM
    kill -TERM "$$"
    echo continued >> "$SAM_SIGNAL_TEST_LOG"
  '; then
    fail "termination signal returned success"
  fi
  [ "$(cat "$signal_log")" = cleanup ] || \
    fail "termination signal continued after cleanup"
  printf stable > "$test_root/source"
  printf stable > "$test_root/destination"
  verify_immutable_destination "$test_root/source" "$test_root/destination"
  printf changed > "$test_root/source"
  if (verify_immutable_destination "$test_root/source" "$test_root/destination") 2>/dev/null; then
    fail "changed artifact destination was accepted"
  fi
  rm -f -- "$test_root/systemctl" "$test_log" "$signal_log" \
    "$test_root/source" "$test_root/destination"
  rmdir "$test_root"

  marker_line() {
    awk -v marker="$1" '$0 == marker { print NR; exit }' \
      "$SOURCE_DIR/install-central.sh"
  }
  marker_line_after() {
    awk -v marker="$1" -v after="$2" \
      'NR > after && $0 == marker { print NR; exit }' \
      "$SOURCE_DIR/install-central.sh"
  }
  validated_self=$(marker_line 'PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 "$SOURCE_DIR/validate-migration.py" --self-test')
  prepared=$(marker_line 'config_tmp=$(mktemp "$CONFIG_DIR/.config.XXXXXX")')
  staged_validation=$(marker_line '  validation_dir=$(mktemp -d "$STATE_DIR/.migration-check.XXXXXX")')
  validated_db=$(marker_line '  runuser -u "$SERVICE_USER" -- env PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 "$validation_dir/validate-migration.py" "$STATE_DIR/control.db" >/dev/null')
  recorded=$(marker_line 'if [ "$central_unit_exists" -eq 1 ] && systemctl is-active --quiet sam-control; then')
  critical=$(marker_line 'migration_critical=1')
  exit_trap=$(marker_line 'trap cleanup_migration EXIT')
  signal_trap=$(marker_line "trap 'exit 1' HUP INT TERM")
  stopped=$(marker_line 'if ! systemctl stop sam-control >/dev/null 2>&1; then')
  confirmed=$(marker_line '  central_state=$(systemctl show -p ActiveState --value sam-control)')
  backed_up=$(marker_line '  /bin/sh "$SOURCE_DIR/backup-control.sh"')
  installed=$(marker_line 'install_atomic "$SOURCE_DIR/control.py" "$APP_DIR/control.py" 0755 root root')
  activated=$(marker_line 'mv -f "$config_tmp" "$CONFIG_DIR/config.json"')
  initialized=$(marker_line '  --config "$CONFIG_DIR/config.json" init > "$init_output"')
  started=$(marker_line '  systemctl start sam-control')
  active=$(marker_line '  systemctl is-active --quiet sam-control || fail "sam-control did not become active"')
  ready=$(marker_line_after '  until ss -ltn | grep -Eq "127[.]0[.]0[.]1:$CONTROL_PORT([[:space:]]|$)"; do' "$active")
  signal_released=$(marker_line 'trap - HUP INT TERM')
  exit_released=$(marker_line 'trap - EXIT')
  cleared=$(marker_line_after 'migration_critical=0' "$exit_released")
  artifacts_verified=$(marker_line 'check_installation 0')
  manifest_published=$(marker_line 'publish_release_manifest')
  manifest_verified=$(marker_line 'check_installation 1')
  [ "$validated_self" -lt "$prepared" ] && \
    [ "$prepared" -lt "$exit_trap" ] && \
    [ "$exit_trap" -lt "$signal_trap" ] && \
    [ "$signal_trap" -lt "$staged_validation" ] && \
    [ "$staged_validation" -lt "$validated_db" ] && \
    [ "$validated_db" -lt "$recorded" ] && \
    [ "$recorded" -lt "$critical" ] && [ "$critical" -lt "$stopped" ] && \
    [ "$stopped" -lt "$confirmed" ] && [ "$confirmed" -lt "$backed_up" ] && \
    [ "$backed_up" -lt "$installed" ] && [ "$installed" -lt "$activated" ] && \
    [ "$activated" -lt "$initialized" ] && [ "$initialized" -lt "$started" ] && \
    [ "$started" -lt "$active" ] && [ "$active" -lt "$ready" ] && \
    [ "$ready" -lt "$signal_released" ] && \
    [ "$signal_released" -lt "$exit_released" ] && \
    [ "$exit_released" -lt "$cleared" ] || \
    fail "central upgrade order is unsafe"
  [ "$artifacts_verified" -lt "$manifest_published" ] && \
    [ "$manifest_published" -lt "$manifest_verified" ] || \
    fail "release manifest publish order is unsafe"
  grep -F 'runuser -u "$SERVICE_USER" -- /usr/bin/python3 - "$CONFIG_DIR/config.json"' \
    "$SOURCE_DIR/install-central.sh" >/dev/null || \
    fail "database check does not run as the service user"
  grep -F 'install_atomic "$SOURCE_DIR/validate-migration.py" "$APP_DIR/validate-migration.py" 0755 root root' \
    "$SOURCE_DIR/install-central.sh" >/dev/null || \
    fail "migration validator is not installed with the control plane"
  grep -F '"version": desktop_version' "$SOURCE_DIR/install-central.sh" >/dev/null && \
    grep -F '"version": android_version' "$SOURCE_DIR/install-central.sh" >/dev/null && \
    grep -F '"download_android_version": sys.argv[15]' \
      "$SOURCE_DIR/install-central.sh" >/dev/null || \
    fail "Android and desktop release versions are not independently published"
  grep -F 'runuser -u "$SERVICE_USER" -- /usr/bin/python3 - "$DATABASE" "$stage/control.db"' \
    "$SOURCE_DIR/backup-control.sh" >/dev/null || \
    fail "database backup does not run as the service user"
  echo "self-test: OK"
}

verify_sidecar() {
  name=$1
  directory=${2:-$ARTIFACT_DIR}
  require_file "$directory/$name"
  require_file "$directory/$name.sha256"
  expected=$(awk 'NR == 1 {print tolower($1)}' "$directory/$name.sha256")
  case "$expected" in
    *[!0-9a-f]*|'') fail "invalid SHA-256 sidecar: $name.sha256" ;;
  esac
  [ "${#expected}" -eq 64 ] || fail "invalid SHA-256 sidecar: $name.sha256"
  actual=$(sha256sum "$directory/$name" | awk '{print $1}')
  [ "$actual" = "$expected" ] || fail "artifact checksum mismatch: $name"
}

verify_immutable_destination() {
  source=$1
  destination=$2
  [ ! -e "$destination" ] || {
    [ -f "$destination" ] &&
      [ "$(sha256sum "$source" | awk '{print $1}')" = "$(sha256sum "$destination" | awk '{print $1}')" ] ||
      fail "refusing to replace changed artifact without a new filename: $(basename -- "$destination")"
  }
}

validate_release_manifest() {
  manifest=$1
  /usr/bin/python3 - "$manifest" "$DOWNLOAD_HOST" "$DOWNLOAD_VERSION" \
    "$ANDROID_VERSION" "$MINIMUM_SUPPORTED_VERSION" "$ANDROID_VERSION_CODE" \
    "$DOWNLOAD_DIR/$ANDROID_CURRENT" "$DOWNLOAD_DIR/$WINDOWS_CURRENT" "$DOWNLOAD_DIR/$MACOS_CURRENT" <<'PY'
import datetime, hashlib, json, os, sys

(
    manifest, host, desktop_version, android_version, minimum, version_code,
    android_path, windows_path, macos_path,
) = sys.argv[1:]
with open(manifest, encoding="utf-8") as source:
    data = json.load(source)
if set(data) != {"schemaVersion", "publishedAt", "platforms"} or data["schemaVersion"] != 1:
    raise SystemExit("invalid release manifest schema")
published = data["publishedAt"]
if not isinstance(published, str) or not published.endswith("Z"):
    raise SystemExit("invalid release manifest timestamp")
try:
    datetime.datetime.fromisoformat(published[:-1] + "+00:00")
except ValueError:
    raise SystemExit("invalid release manifest timestamp") from None
platforms = data["platforms"]
if not isinstance(platforms, dict) or set(platforms) != {"android-arm64", "windows-x64", "macos-universal"}:
    raise SystemExit("invalid release manifest platforms")

def digest(path):
    result = hashlib.sha256()
    with open(path, "rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()

def check(name, path, version, android=False):
    entry = platforms[name]
    keys = {"version", "minimumSupported", "mandatory", "url", "sha256", "notes"}
    if android:
        keys.add("versionCode")
    if not isinstance(entry, dict) or set(entry) != keys:
        raise SystemExit(f"invalid release manifest entry: {name}")
    expected_url = f"https://{host}/files/{os.path.basename(path)}"
    if (
        entry["version"] != version
        or entry["minimumSupported"] != minimum
        or entry["mandatory"] is not False
        or entry["url"] != expected_url
        or entry["sha256"] != digest(path)
        or not isinstance(entry["notes"], str)
        or not 1 <= len(entry["notes"]) <= 512
    ):
        raise SystemExit(f"release manifest mismatch: {name}")
    if android and entry["versionCode"] != int(version_code):
        raise SystemExit("release manifest Android version code mismatch")

check("android-arm64", android_path, android_version, True)
check("windows-x64", windows_path, desktop_version)
check("macos-universal", macos_path, desktop_version)
PY
}

publish_release_manifest() {
  manifest_tmp=$(mktemp "$DOWNLOAD_DIR/.release.json.XXXXXX")
  /usr/bin/python3 - "$manifest_tmp" "$DOWNLOAD_HOST" "$DOWNLOAD_VERSION" \
    "$ANDROID_VERSION" "$MINIMUM_SUPPORTED_VERSION" "$ANDROID_VERSION_CODE" \
    "$DOWNLOAD_DIR/$ANDROID_CURRENT" "$DOWNLOAD_DIR/$WINDOWS_CURRENT" "$DOWNLOAD_DIR/$MACOS_CURRENT" <<'PY'
import datetime, hashlib, json, os, sys

(
    output, host, desktop_version, android_version, minimum, version_code,
    android_path, windows_path, macos_path,
) = sys.argv[1:]

def digest(path):
    result = hashlib.sha256()
    with open(path, "rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()

published = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
data = {
    "schemaVersion": 1,
    "publishedAt": published.isoformat().replace("+00:00", "Z"),
    "platforms": {
        "windows-x64": {
            "version": desktop_version,
            "minimumSupported": minimum,
            "mandatory": False,
            "url": f"https://{host}/files/{os.path.basename(windows_path)}",
            "sha256": digest(windows_path),
            "notes": "统一 Portal 账号、挂载套餐、实时连接图表与设备管理。",
        },
        "android-arm64": {
            "version": android_version,
            "versionCode": int(version_code),
            "minimumSupported": minimum,
            "mandatory": False,
            "url": f"https://{host}/files/{os.path.basename(android_path)}",
            "sha256": digest(android_path),
            "notes": "统一 Portal 账号与挂载套餐，改进后台连接和状态恢复。",
        },
        "macos-universal": {
            "version": desktop_version,
            "minimumSupported": minimum,
            "mandatory": False,
            "url": f"https://{host}/files/{os.path.basename(macos_path)}",
            "sha256": digest(macos_path),
            "notes": "统一 Portal 账号、挂载套餐、实时连接图表与设备管理。",
        },
    },
}
with open(output, "w", encoding="utf-8", newline="\n") as target:
    json.dump(data, target, ensure_ascii=False, separators=(",", ":"))
    target.write("\n")
PY
  validate_release_manifest "$manifest_tmp"
  chmod 0644 "$manifest_tmp"
  chown root:root "$manifest_tmp"
  mv -f "$manifest_tmp" "$RELEASE_MANIFEST"
  manifest_tmp=
}

certificate_ready() {
  host=$1
  lineage=/etc/letsencrypt/live/$host
  [ -s "$lineage/fullchain.pem" ] && [ -s "$lineage/privkey.pem" ] || return 1
  openssl x509 -in "$lineage/fullchain.pem" -noout -checkend 604800 >/dev/null 2>&1 || return 1
  openssl x509 -in "$lineage/fullchain.pem" -noout -checkhost "$host" >/dev/null 2>&1 || return 1
  cert_public=$(openssl x509 -in "$lineage/fullchain.pem" -pubkey -noout 2>/dev/null) || return 1
  key_public=$(openssl pkey -in "$lineage/privkey.pem" -pubout 2>/dev/null) || return 1
  [ -n "$cert_public" ] && [ "$cert_public" = "$key_public" ]
}

validate_certificate() {
  certificate_ready "$1" || fail "certificate is invalid or expires within seven days: $1"
}

check_installation() {
  require_manifest=${1:-1}
  case "$require_manifest" in 0|1) ;; *) fail "invalid manifest check mode" ;; esac
  [ "$(id -u)" -eq 0 ] || fail "run --check as root"
  for command in curl nginx openssl python3 runuser sha256sum ss systemctl; do
    command -v "$command" >/dev/null 2>&1 || fail "missing command: $command"
  done
  require_file "$APP_DIR/control.py"
  require_file "$APP_DIR/probe.py"
  require_file "$CONFIG_DIR/config.json"
  require_file "$CONFIG_DIR/master.key"
  require_file "$STATE_DIR/control.db"
  require_file "$STATUS_ROOT/current/index.html"
  require_file /var/lib/samutcheck-monitor/public/status.json
  for artifact in "$ANDROID_CURRENT" "$ANDROID_SOURCE_CURRENT" \
    "$ANDROID_PREVIOUS" "$ANDROID_SOURCE_PREVIOUS" \
    "$WINDOWS_CURRENT" "$WINDOWS_PREVIOUS" \
    "$MACOS_CURRENT"; do
    verify_sidecar "$artifact" "$DOWNLOAD_DIR"
  done
  [ -z "$MACOS_PREVIOUS" ] || verify_sidecar "$MACOS_PREVIOUS" "$DOWNLOAD_DIR"
  printf '%s  %s\n' "$HYSTERIA_SHA256" "$HYSTERIA_BINARY" | sha256sum -c --status
  runuser -u "$SERVICE_USER" -- /usr/bin/python3 - "$CONFIG_DIR/config.json" /var/lib/samutcheck-monitor/public/status.json \
    "$API_HOST" "$ADMIN_HOST" "$DOWNLOAD_HOST" "$DOWNLOAD_VERSION" \
    "$ANDROID_VERSION" \
    "$ANDROID_CURRENT" "$ANDROID_SOURCE_CURRENT" "$WINDOWS_CURRENT" <<'PY'
import hashlib, json, os, sqlite3, sys
(
    config_path, status_path, api, admin, download, desktop_version,
    android_version,
    android, android_source, windows,
) = sys.argv[1:]
with open(config_path, encoding="utf-8") as source:
    config = json.load(source)
expected = {
    "central_listen": "127.0.0.1",
    "central_port": 18090,
    "api_host": api,
    "admin_host": admin,
    "download_host": download,
    "admin_origin": f"https://{admin}",
    "node_key_dir": "/etc/sam-control/node-keys",
    "download_version": desktop_version,
    "download_android_version": android_version,
    "download_apk": f"/srv/sam-download/{android}",
    "download_source": f"/srv/sam-download/{android_source}",
    "download_windows": f"/srv/sam-download/{windows}",
}
if any(config.get(key) != value for key, value in expected.items()):
    raise SystemExit("installed control configuration does not match")
for path_key, hash_key in (
    ("download_apk", "download_apk_sha256"),
    ("download_source", "download_source_sha256"),
    ("download_windows", "download_windows_sha256"),
):
    digest = hashlib.sha256()
    with open(config[path_key], "rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != config[hash_key]:
        raise SystemExit(f"{path_key} checksum mismatch")
db = sqlite3.connect(config["db"])
try:
    if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
        raise SystemExit("control database integrity check failed")
    if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise SystemExit("control database foreign key check failed")
finally:
    db.close()
with open(status_path, encoding="utf-8") as source:
    status = json.load(source)
components = [component for group in status.get("groups", []) for component in group.get("components", [])]
if len(components) != 8:
    raise SystemExit("public status does not contain eight components")
PY
  for host in "$API_HOST" "$ADMIN_HOST" "$DOWNLOAD_HOST"; do
    validate_certificate "$host"
  done
  nginx -t
  systemctl is-active --quiet nginx
  systemctl is-active --quiet sam-control
  systemctl is-enabled --quiet sam-control
  for timer in sam-control-retention.timer sam-control-backup.timer \
    samutcheck-monitor.timer certbot.timer; do
    systemctl is-enabled --quiet "$timer"
    systemctl is-active --quiet "$timer"
  done
  attempt=0
  until ss -ltn | grep -Eq "127[.]0[.]0[.]1:$CONTROL_PORT([[:space:]]|$)"; do
    attempt=$((attempt + 1))
    [ "$attempt" -lt 10 ] || fail "central control port did not become ready"
    sleep 1
  done
  curl --resolve "$API_HOST:443:127.0.0.1" -fsS --connect-timeout 2 \
    --retry 10 --retry-delay 1 --retry-connrefused --retry-max-time 20 \
    "https://$API_HOST/api/v2/status/auth" >/dev/null
  curl --resolve "$ADMIN_HOST:443:127.0.0.1" -fsS --max-time 10 \
    "https://$ADMIN_HOST/admin/login" >/dev/null
  curl --resolve "$DOWNLOAD_HOST:443:127.0.0.1" -fsSI \
    "https://$DOWNLOAD_HOST/" >/dev/null
  curl --resolve "$DOWNLOAD_HOST:443:127.0.0.1" -fsS \
    "https://$DOWNLOAD_HOST/macos/" >/dev/null
  range_status=$(curl --resolve "$DOWNLOAD_HOST:443:127.0.0.1" -sS \
    -H 'Range: bytes=0-0' -o /dev/null -w '%{http_code}' \
    "https://$DOWNLOAD_HOST/files/$ANDROID_CURRENT")
  [ "$range_status" = 206 ] || fail "download Range check failed"
  range_status=$(curl --resolve "$DOWNLOAD_HOST:443:127.0.0.1" -sS \
    -H 'Range: bytes=0-0' -o /dev/null -w '%{http_code}' \
    "https://$DOWNLOAD_HOST/files/$MACOS_CURRENT")
  [ "$range_status" = 206 ] || fail "macOS download Range check failed"
  if [ "$require_manifest" -eq 1 ]; then
    require_file "$RELEASE_MANIFEST"
    validate_release_manifest "$RELEASE_MANIFEST"
    curl --resolve "$DOWNLOAD_HOST:443:127.0.0.1" -fsS --max-time 10 \
      "https://$DOWNLOAD_HOST/release.json" >/dev/null
  fi
  swap_kib=$(awk '/^SwapTotal:/ {print $2}' /proc/meminfo)
  [ "${swap_kib:-0}" -ge "$MIN_SWAP_KIB" ] || fail "at least 512 MiB swap is required"
  free_kib=$(df -Pk / | awk 'NR == 2 {print $4}')
  [ "${free_kib:-0}" -ge 262144 ] || fail "less than 256 MiB disk space remains"
  if [ -s "$CONFIG_DIR/probe.json" ]; then
    runuser -u "$SERVICE_USER" -- /usr/bin/python3 "$APP_DIR/probe.py" \
      --config "$CONFIG_DIR/probe.json" --check
    systemctl is-enabled --quiet sam-probe.timer
    systemctl is-active --quiet sam-probe.timer
  else
    ! systemctl is-enabled --quiet sam-probe.timer || fail "probe timer is enabled without configuration"
    echo "probe configuration is not installed; timer is disabled"
  fi
  if [ -s "$CONFIG_DIR/backup-recipient.txt" ]; then
    command -v age >/dev/null 2>&1 || fail "age is required by backup-recipient.txt"
  else
    echo "encrypted recovery export is not enabled"
  fi
  /usr/local/sbin/sam-control-backup --check >/dev/null
  echo "check: OK"
}

case "${1:-}" in
  --help|-h) usage; exit 0 ;;
  --check) check_installation; exit 0 ;;
  --self-test) self_test; exit 0 ;;
  '') ;;
  *) usage >&2; exit 2 ;;
esac

[ "$(id -u)" -eq 0 ] || fail "run as root"
valid_host "$API_HOST" || fail "invalid API_HOST"
valid_host "$ADMIN_HOST" || fail "invalid ADMIN_HOST"
valid_host "$DOWNLOAD_HOST" || fail "invalid DOWNLOAD_HOST"
[ "$API_HOST" != "$ADMIN_HOST" ] && [ "$API_HOST" != "$DOWNLOAD_HOST" ] && \
  [ "$ADMIN_HOST" != "$DOWNLOAD_HOST" ] || fail "the three hosts must be distinct"

for file in control.py portal.py check_portal.py probe.py benchmark.py retire_accounts.py validate-migration.py backup-control.sh \
  THIRD-PARTY-NOTICES.md \
  static/portal/index.html static/portal/portal.js static/portal/Geist-Variable.woff2 static/portal/Geist-OFL.txt \
  static/portal/docs.html static/portal/docs.js static/portal/docs.css \
  static/admin/tabler.min.css static/admin/manrope-latin.woff2 \
  deploy/nginx.conf deploy/sam-control.service deploy/sam-probe.service \
  deploy/sam-probe.timer deploy/sam-control-backup.service \
  deploy/sam-control-backup.timer deploy/sam-control-retention.service \
  deploy/sam-control-retention.timer deploy/sam-benchmark.service deploy/sam-benchmark.timer; do
  require_file "$SOURCE_DIR/$file"
done
for file in dist/client/index.html monitor/collector.py monitor/config.example.json \
  deploy/samutcheck-monitor.service deploy/samutcheck-monitor.timer; do
  require_file "$STATUS_SOURCE_DIR/$file"
done
for artifact in "$ANDROID_CURRENT" "$ANDROID_SOURCE_CURRENT" \
  "$ANDROID_PREVIOUS" "$ANDROID_SOURCE_PREVIOUS" \
  "$WINDOWS_CURRENT" "$WINDOWS_PREVIOUS" \
  "$MACOS_CURRENT"; do
  verify_sidecar "$artifact"
done
[ -z "$MACOS_PREVIOUS" ] || verify_sidecar "$MACOS_PREVIOUS"
if [ -n "$PROBE_CONFIG_SOURCE" ]; then
  require_file "$PROBE_CONFIG_SOURCE"
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y ca-certificates certbot curl iproute2 nginx openssl python3 util-linux
timedatectl set-timezone Asia/Shanghai

swap_kib=$(awk '/^SwapTotal:/ {print $2}' /proc/meminfo)
if [ "${swap_kib:-0}" -lt "$MIN_SWAP_KIB" ]; then
  if [ -e "$SWAP_FILE" ]; then
    [ -f "$SWAP_FILE" ] && [ "$(stat -c %u "$SWAP_FILE")" -eq 0 ] || \
      fail "existing $SWAP_FILE is unsafe"
    [ "$(stat -c %s "$SWAP_FILE")" -ge "$SWAP_FILE_BYTES" ] || \
      fail "existing $SWAP_FILE is too small to provide 512 MiB usable swap"
  else
    if command -v fallocate >/dev/null 2>&1; then
      fallocate -l 513M "$SWAP_FILE"
    else
      dd if=/dev/zero of="$SWAP_FILE" bs=1M count=513 status=none
    fi
  fi
  chmod 0600 "$SWAP_FILE"
  if ! swapon --show=NAME --noheadings | grep -Fxq "$SWAP_FILE"; then
    mkswap "$SWAP_FILE" >/dev/null
    swapon "$SWAP_FILE"
  fi
  grep -Eq '^/swapfile[.]sam-control[[:space:]]+none[[:space:]]+swap[[:space:]]' /etc/fstab || \
    printf '%s none swap sw 0 0\n' "$SWAP_FILE" >> /etc/fstab
fi

if ! id "$SERVICE_USER" >/dev/null 2>&1; then
  useradd --system --user-group --home-dir /nonexistent --shell /usr/sbin/nologin "$SERVICE_USER"
fi
if ! id samutcheck-monitor >/dev/null 2>&1; then
  useradd --system --user-group --home-dir /nonexistent --shell /usr/sbin/nologin samutcheck-monitor
fi

install -d -m 0755 -o root -g root "$APP_DIR" "$APP_DIR/static/admin" "$APP_DIR/static/portal" "$DOWNLOAD_DIR"
install -d -m 0750 -o root -g "$SERVICE_USER" "$CONFIG_DIR"
install -d -m 0700 -o "$SERVICE_USER" -g "$SERVICE_USER" "$CONFIG_DIR/node-keys" "$STATE_DIR"
install -d -m 0700 -o root -g root /var/backups/sam-control
install -d -m 0755 -o root -g root "$STATUS_ROOT/releases" "$STATUS_APP" /var/www/certbot
install -d -m 0750 -o root -g samutcheck-monitor "$STATUS_CONFIG_DIR"

PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 "$SOURCE_DIR/control.py" self-test
PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 "$SOURCE_DIR/check_portal.py"
PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 "$SOURCE_DIR/probe.py" self-test
PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 "$SOURCE_DIR/validate-migration.py" --self-test

install_atomic() {
  source=$1
  destination=$2
  mode=$3
  owner=$4
  group=$5
  temporary=$(mktemp "$(dirname -- "$destination")/.install.XXXXXX")
  install -m "$mode" -o "$owner" -g "$group" "$source" "$temporary"
  mv -f "$temporary" "$destination"
}

incoming=$(mktemp -d "$DOWNLOAD_DIR/.incoming.XXXXXX")
cleanup_incoming() {
  case "$incoming" in "$DOWNLOAD_DIR"/.incoming.*) rm -rf -- "$incoming" ;; esac
}
trap cleanup_incoming EXIT HUP INT TERM
allowed=
install_artifact() {
  name=$1
  verify_immutable_destination "$ARTIFACT_DIR/$name" "$DOWNLOAD_DIR/$name"
  install -m 0644 -o root -g root "$ARTIFACT_DIR/$name" "$incoming/$name"
  digest=$(sha256sum "$incoming/$name" | awk '{print $1}')
  printf '%s  %s\n' "$digest" "$name" > "$incoming/$name.sha256"
  chmod 0644 "$incoming/$name.sha256"
  allowed="$allowed $name $name.sha256"
}
for artifact in "$ANDROID_CURRENT" "$ANDROID_SOURCE_CURRENT" \
  "$ANDROID_PREVIOUS" "$ANDROID_SOURCE_PREVIOUS" \
  "$WINDOWS_CURRENT" "$WINDOWS_PREVIOUS" \
  "$MACOS_CURRENT"; do
  install_artifact "$artifact"
done
[ -z "$MACOS_PREVIOUS" ] || install_artifact "$MACOS_PREVIOUS"
for staged in "$incoming"/*; do mv -f "$staged" "$DOWNLOAD_DIR/$(basename -- "$staged")"; done
cleanup_incoming
trap - EXIT HUP INT TERM
incoming=

release=$(date -u +%Y%m%dT%H%M%SZ)-$$
release_dir=$STATUS_ROOT/releases/$release
install -d -m 0755 -o root -g root "$release_dir"
cp -R "$STATUS_SOURCE_DIR/dist/client/." "$release_dir/"
find "$release_dir" -type d -exec chmod 0755 '{}' ';'
find "$release_dir" -type f -exec chmod 0644 '{}' ';'
link_tmp=$STATUS_ROOT/.current.$$
ln -s "$release_dir" "$link_tmp"
mv -Tf "$link_tmp" "$STATUS_ROOT/current"

if [ ! -s "$STATUS_CONFIG_DIR/config.json" ]; then
  status_tmp=$(mktemp "$STATUS_CONFIG_DIR/.config.XXXXXX")
  /usr/bin/python3 - "$STATUS_SOURCE_DIR/monitor/config.example.json" "$status_tmp" "$API_HOST" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as source:
    config = json.load(source)
target = f"https://{sys.argv[3]}/api/v2/status/auth"
for component in config["components"]:
    if component["checkType"] == "central-node":
        component["enabled"] = True
        component["target"] = target
with open(sys.argv[2], "w", encoding="utf-8") as output:
    json.dump(config, output, ensure_ascii=False, separators=(",", ":"))
    output.write("\n")
PY
  chmod 0600 "$status_tmp"
  chown root:root "$status_tmp"
  mv "$status_tmp" "$STATUS_CONFIG_DIR/config.json"
fi
chmod 0600 "$STATUS_CONFIG_DIR/config.json"
chown root:root "$STATUS_CONFIG_DIR/config.json"

if [ ! -s "$HYSTERIA_BINARY" ] || ! printf '%s  %s\n' "$HYSTERIA_SHA256" "$HYSTERIA_BINARY" | sha256sum -c --status; then
  [ "$(uname -m)" = x86_64 ] || fail "the pinned probe binary requires x86_64"
  hysteria_tmp=$(mktemp "$APP_DIR/.hysteria.XXXXXX")
  trap 'rm -f -- "$hysteria_tmp"' EXIT HUP INT TERM
  curl --fail --location --retry 3 --output "$hysteria_tmp" \
    "https://github.com/apernet/hysteria/releases/download/app/v$HYSTERIA_VERSION/hysteria-linux-amd64"
  printf '%s  %s\n' "$HYSTERIA_SHA256" "$hysteria_tmp" | sha256sum -c --status
  chmod 0755 "$hysteria_tmp"
  chown root:root "$hysteria_tmp"
  mv -f "$hysteria_tmp" "$HYSTERIA_BINARY"
  trap - EXIT HUP INT TERM
fi

if [ ! -e "$CONFIG_DIR/master.key" ]; then
  openssl rand 32 > "$CONFIG_DIR/master.key"
fi
[ "$(wc -c < "$CONFIG_DIR/master.key")" -eq 32 ] || fail "master.key must contain exactly 32 bytes"
chmod 0640 "$CONFIG_DIR/master.key"
chown root:"$SERVICE_USER" "$CONFIG_DIR/master.key"

apk_sha=$(sha256sum "$DOWNLOAD_DIR/$ANDROID_CURRENT" | awk '{print $1}')
source_sha=$(sha256sum "$DOWNLOAD_DIR/$ANDROID_SOURCE_CURRENT" | awk '{print $1}')
windows_sha=$(sha256sum "$DOWNLOAD_DIR/$WINDOWS_CURRENT" | awk '{print $1}')
config_tmp=$(mktemp "$CONFIG_DIR/.config.XXXXXX")
migration_critical=0
validation_dir=
trap cleanup_migration EXIT
trap 'exit 1' HUP INT TERM
/usr/bin/python3 - "$CONFIG_DIR/config.json" "$config_tmp" \
  "$API_HOST" "$ADMIN_HOST" "$DOWNLOAD_HOST" "$LEGACY_SERVER" "$LEGACY_SNI" \
  "$ANDROID_CURRENT" "$apk_sha" "$ANDROID_SOURCE_CURRENT" "$source_sha" \
  "$WINDOWS_CURRENT" "$windows_sha" "$DOWNLOAD_VERSION" \
  "$ANDROID_VERSION" <<'PY'
import json, os, sys
config = {
    "db": "/var/lib/sam-control/control.db",
    "master_key": "/etc/sam-control/master.key",
    "central_listen": "127.0.0.1",
    "central_port": 18090,
    "api_host": sys.argv[3],
    "admin_host": sys.argv[4],
    "download_host": sys.argv[5],
    "admin_origin": f"https://{sys.argv[4]}",
    "node_key_dir": "/etc/sam-control/node-keys",
    "server": sys.argv[6],
    "sni": sys.argv[7],
    "download_apk": f"/srv/sam-download/{sys.argv[8]}",
    "download_apk_sha256": sys.argv[9],
    "download_source": f"/srv/sam-download/{sys.argv[10]}",
    "download_source_sha256": sys.argv[11],
    "download_windows": f"/srv/sam-download/{sys.argv[12]}",
    "download_windows_sha256": sys.argv[13],
    "download_version": sys.argv[14],
    "download_android_version": sys.argv[15],
}
if os.path.exists(sys.argv[1]):
    with open(sys.argv[1], encoding="utf-8") as source:
        current = json.load(source)
    mutable = {
        "download_apk", "download_apk_sha256", "download_source",
        "download_source_sha256", "download_windows",
        "download_windows_sha256", "download_version",
        "download_android_version",
    }
    windows_optional = {"download_windows", "download_windows_sha256"}
    android_version_optional = {"download_android_version"}
    portal_options = {"portal_origin", "support_email", "mail", "resend_receive"}
    compatible_keys = {
        frozenset(config) - missing
        for missing in (
            set(), windows_optional, android_version_optional,
            windows_optional | android_version_optional,
        )
    }
    if frozenset(current.keys() - portal_options) not in compatible_keys or any(
        current[key] != value
        for key, value in config.items()
        if key not in mutable and key in current
    ):
        raise SystemExit("existing central config has incompatible settings")
    config.update({key: current[key] for key in portal_options if key in current})
with open(sys.argv[2], "w", encoding="utf-8") as output:
    json.dump(config, output, separators=(",", ":"))
    output.write("\n")
PY
chmod 0640 "$config_tmp"
chown root:"$SERVICE_USER" "$config_tmp"

if [ -s "$STATE_DIR/control.db" ]; then
  validation_dir=$(mktemp -d "$STATE_DIR/.migration-check.XXXXXX")
  chown "$SERVICE_USER":"$SERVICE_USER" "$validation_dir"
  install -m 0600 -o "$SERVICE_USER" -g "$SERVICE_USER" \
    "$SOURCE_DIR/control.py" "$validation_dir/control.py"
  install -m 0600 -o "$SERVICE_USER" -g "$SERVICE_USER" \
    "$SOURCE_DIR/validate-migration.py" "$validation_dir/validate-migration.py"
  install -m 0644 "$SOURCE_DIR/portal.py" "$validation_dir/portal.py"
  runuser -u "$SERVICE_USER" -- env PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 "$validation_dir/validate-migration.py" "$STATE_DIR/control.db" >/dev/null
  rm -rf -- "$validation_dir"
  validation_dir=
fi

central_load_state=$(systemctl show -p LoadState --value sam-control 2>/dev/null || true)
central_unit_exists=0
case "$central_load_state" in
  loaded) central_unit_exists=1 ;;
  not-found)
    [ ! -e "$APP_DIR/control.py" ] && [ ! -e "$CONFIG_DIR/config.json" ] && \
      [ ! -e "$STATE_DIR/control.db" ] || fail "sam-control unit is missing"
    ;;
  *) fail "cannot determine sam-control unit state" ;;
esac
central_was_active=0
if [ "$central_unit_exists" -eq 1 ] && systemctl is-active --quiet sam-control; then
  central_was_active=1
fi
migration_critical=1
if ! systemctl stop sam-control >/dev/null 2>&1; then
  [ "$central_unit_exists" -eq 0 ] || fail "failed to stop sam-control"
fi
if [ "$central_unit_exists" -eq 1 ]; then
  central_state=$(systemctl show -p ActiveState --value sam-control)
  case "$central_state" in
    inactive|failed) ;;
    *) fail "sam-control did not stop" ;;
  esac
fi

if [ -s "$STATE_DIR/control.db" ]; then
  /bin/sh "$SOURCE_DIR/backup-control.sh"
  chown "$SERVICE_USER":"$SERVICE_USER" "$STATE_DIR/control.db"
  [ ! -e "$STATE_DIR/control.db-wal" ] || chown "$SERVICE_USER":"$SERVICE_USER" "$STATE_DIR/control.db-wal"
  [ ! -e "$STATE_DIR/control.db-shm" ] || chown "$SERVICE_USER":"$SERVICE_USER" "$STATE_DIR/control.db-shm"
elif [ -e /root/sam-control-initial-admin.txt ]; then
  fail "remove or secure the stale initial administrator password file before creating a new database"
fi

install_atomic "$SOURCE_DIR/control.py" "$APP_DIR/control.py" 0755 root root
install_atomic "$SOURCE_DIR/portal.py" "$APP_DIR/portal.py" 0644 root root
for file in index.html portal.js Geist-Variable.woff2 Geist-OFL.txt docs.html docs.js docs.css; do
  install_atomic "$SOURCE_DIR/static/portal/$file" "$APP_DIR/static/portal/$file" 0644 root root
done
install_atomic "$SOURCE_DIR/probe.py" "$APP_DIR/probe.py" 0755 root root
install_atomic "$SOURCE_DIR/benchmark.py" "$APP_DIR/benchmark.py" 0755 root root
if [ ! -s "$DOWNLOAD_DIR/benchmark.bin" ]; then
  head -c 1048576 /dev/urandom > "$DOWNLOAD_DIR/benchmark.bin"
  chmod 0644 "$DOWNLOAD_DIR/benchmark.bin"
fi
install_atomic "$SOURCE_DIR/validate-migration.py" "$APP_DIR/validate-migration.py" 0755 root root
install_atomic "$SOURCE_DIR/retire_accounts.py" "$APP_DIR/retire_accounts.py" 0755 root root
install_atomic "$SOURCE_DIR/static/admin/tabler.min.css" "$APP_DIR/static/admin/tabler.min.css" 0644 root root
install_atomic "$SOURCE_DIR/static/admin/manrope-latin.woff2" "$APP_DIR/static/admin/manrope-latin.woff2" 0644 root root
install_atomic "$SOURCE_DIR/THIRD-PARTY-NOTICES.md" "$APP_DIR/THIRD-PARTY-NOTICES.md" 0644 root root
install_atomic "$SOURCE_DIR/backup-control.sh" /usr/local/sbin/sam-control-backup 0750 root root
install_atomic "$SOURCE_DIR/install-central.sh" "$APP_DIR/install-central.sh" 0750 root root
install_atomic "$STATUS_SOURCE_DIR/monitor/collector.py" "$STATUS_APP/collector.py" 0755 root root
mv -f "$config_tmp" "$CONFIG_DIR/config.json"
config_tmp=

init_output=$(mktemp /root/.sam-control-init.XXXXXX)
runuser -u "$SERVICE_USER" -- /usr/bin/python3 "$APP_DIR/control.py" \
  --config "$CONFIG_DIR/config.json" init > "$init_output"
if [ -s "$init_output" ]; then
  install -m 0600 -o root -g root "$init_output" /root/sam-control-initial-admin.txt
fi
rm -f -- "$init_output"
init_output=

if [ "$central_unit_exists" -eq 1 ]; then
  systemctl start sam-control
  systemctl is-active --quiet sam-control || fail "sam-control did not become active"
  attempt=0
  until ss -ltn | grep -Eq "127[.]0[.]0[.]1:$CONTROL_PORT([[:space:]]|$)"; do
    attempt=$((attempt + 1))
    [ "$attempt" -lt 10 ] || fail "central control port did not become ready"
    sleep 1
  done
fi
trap - HUP INT TERM
trap - EXIT
migration_critical=0
central_was_active=0

if [ -n "$PROBE_CONFIG_SOURCE" ]; then
  if [ -e "$CONFIG_DIR/probe.json" ]; then
    /usr/bin/python3 - "$PROBE_CONFIG_SOURCE" "$CONFIG_DIR/probe.json" <<'PY'
import hmac, pathlib, sys
left = pathlib.Path(sys.argv[1]).read_bytes()
right = pathlib.Path(sys.argv[2]).read_bytes()
raise SystemExit(0 if hmac.compare_digest(left, right) else "existing probe config differs")
PY
  else
    install -m 0600 -o "$SERVICE_USER" -g "$SERVICE_USER" \
      "$PROBE_CONFIG_SOURCE" "$CONFIG_DIR/probe.json"
  fi
fi
if [ -e "$CONFIG_DIR/probe.json" ]; then
  chmod 0600 "$CONFIG_DIR/probe.json"
  chown "$SERVICE_USER":"$SERVICE_USER" "$CONFIG_DIR/probe.json"
fi

cat > /usr/local/sbin/samctl <<'EOF'
#!/bin/sh
umask 0077
exec runuser -u sam-control -- /usr/bin/python3 /usr/local/lib/sam-control/control.py --config /etc/sam-control/config.json "$@"
EOF
chmod 0750 /usr/local/sbin/samctl
chown root:root /usr/local/sbin/samctl

for unit in sam-control.service sam-probe.service sam-probe.timer \
  sam-control-backup.service sam-control-backup.timer \
  sam-control-retention.service sam-control-retention.timer \
  sam-benchmark.service sam-benchmark.timer; do
  install_atomic "$SOURCE_DIR/deploy/$unit" "/etc/systemd/system/$unit" 0644 root root
done
install_atomic "$STATUS_SOURCE_DIR/deploy/samutcheck-monitor.service" \
  /etc/systemd/system/samutcheck-monitor.service 0644 root root
install_atomic "$STATUS_SOURCE_DIR/deploy/samutcheck-monitor.timer" \
  /etc/systemd/system/samutcheck-monitor.timer 0644 root root

bootstrap=/etc/nginx/sites-available/samutcheck-bootstrap
need_bootstrap=0
for host in "$API_HOST" "$ADMIN_HOST" "$DOWNLOAD_HOST"; do
  if ! certificate_ready "$host"; then
    need_bootstrap=1
  fi
done
if [ "$need_bootstrap" -eq 1 ]; then
  cat > "$bootstrap" <<EOF
server { listen 80 default_server; listen [::]:80 default_server; server_name _; return 444; }
server {
  listen 80;
  listen [::]:80;
  server_name $API_HOST $ADMIN_HOST $DOWNLOAD_HOST;
  location ^~ /.well-known/acme-challenge/ { root /var/www/certbot; try_files \$uri =404; }
  location / { return 308 https://\$host\$request_uri; }
}
EOF
  rm -f /etc/nginx/sites-enabled/samutcheck
  ln -sfn "$bootstrap" /etc/nginx/sites-enabled/samutcheck-bootstrap
  rm -f /etc/nginx/sites-enabled/default
  nginx -t
  systemctl enable --now nginx
  systemctl reload nginx
fi

for host in "$API_HOST" "$ADMIN_HOST" "$DOWNLOAD_HOST"; do
  if ! certificate_ready "$host"; then
    if [ -n "${CERTBOT_EMAIL:-}" ]; then
      certbot certonly --non-interactive --agree-tos --force-renewal --email "$CERTBOT_EMAIL" \
        --webroot -w /var/www/certbot --cert-name "$host" -d "$host"
    else
      certbot certonly --non-interactive --agree-tos --force-renewal \
        --register-unsafely-without-email \
        --webroot -w /var/www/certbot --cert-name "$host" -d "$host"
    fi
  fi
  validate_certificate "$host"
done

rendered=$(mktemp /etc/nginx/sites-available/.samutcheck.XXXXXX)
sed -e "s/__API_HOST__/$API_HOST/g" -e "s/__ADMIN_HOST__/$ADMIN_HOST/g" \
  -e "s/__DOWNLOAD_HOST__/$DOWNLOAD_HOST/g" "$SOURCE_DIR/deploy/nginx.conf" > "$rendered"
chmod 0644 "$rendered"
chown root:root "$rendered"
mv -f "$rendered" /etc/nginx/sites-available/samutcheck
ln -sfn /etc/nginx/sites-available/samutcheck /etc/nginx/sites-enabled/samutcheck
rm -f /etc/nginx/sites-enabled/samutcheck-bootstrap /etc/nginx/sites-enabled/default
cat > /etc/letsencrypt/renewal-hooks/deploy/reload-nginx <<'EOF'
#!/bin/sh
exec systemctl reload nginx
EOF
chmod 0755 /etc/letsencrypt/renewal-hooks/deploy/reload-nginx
nginx -t
systemctl enable --now nginx

systemctl daemon-reload
systemctl enable sam-control sam-control-retention.timer sam-control-backup.timer \
  samutcheck-monitor.timer certbot.timer
systemctl restart sam-control
systemctl start sam-control-retention.service
systemctl start samutcheck-monitor.service
systemctl restart sam-control-retention.timer sam-control-backup.timer \
  samutcheck-monitor.timer certbot.timer
if [ -s "$CONFIG_DIR/probe.json" ]; then
  runuser -u "$SERVICE_USER" -- /usr/bin/python3 "$APP_DIR/probe.py" \
    --config "$CONFIG_DIR/probe.json" --check
  systemctl enable sam-probe.timer sam-benchmark.timer
  systemctl restart sam-probe.timer sam-benchmark.timer
else
  systemctl disable --now sam-probe.timer sam-benchmark.timer >/dev/null 2>&1 || true
fi
systemctl start sam-control-backup.service
systemctl reload nginx
check_installation 0
publish_release_manifest
check_installation 1
for installed in "$DOWNLOAD_DIR"/Sam-Hysteria*; do
  [ -e "$installed" ] || continue
  base=$(basename -- "$installed")
  keep=0
  for name in $allowed; do [ "$base" = "$name" ] && keep=1; done
  [ "$keep" -eq 1 ] || rm -f -- "$installed"
done

echo "central control package installed"
echo "read and then delete any new /root/sam-control-initial-*.txt files"
echo "verify with: $APP_DIR/install-central.sh --check"
