#!/bin/sh
set -eu

umask 0077

STATE_DIR=/var/lib/sam-control
CONFIG_DIR=/etc/sam-control
BACKUP_DIR=/var/backups/sam-control
DATABASE=$STATE_DIR/control.db
SERVICE_USER=sam-control
NODE_KEY_DIR=$CONFIG_DIR/node-keys
RECIPIENT_FILE=$CONFIG_DIR/backup-recipient.txt

fail() {
  echo "$*" >&2
  exit 1
}

safe_remove_tree() {
  case "$1" in
    "$STATE_DIR"/.backup.*|"$BACKUP_DIR"/.backup.*|"$BACKUP_DIR"/.restore.*|"$BACKUP_DIR"/20??????T??????Z)
      rm -rf -- "$1"
      ;;
    *) fail "refusing to remove unexpected path: $1" ;;
  esac
}

latest_backup() {
  find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d \
    -name '20??????T??????Z' -print | sort | tail -n 1
}

check_backup() {
  backup=${1:-$(latest_backup)}
  [ -n "$backup" ] && [ -d "$backup" ] || fail "backup not found"
  case "$backup" in
    "$BACKUP_DIR"/20??????T??????Z) ;;
    *) fail "backup must be inside $BACKUP_DIR" ;;
  esac
  [ -s "$backup/control.db" ] || fail "backup database is missing"
  [ -s "$backup/master.key" ] || fail "backup master key is missing"
  restore=$(mktemp -d "$BACKUP_DIR/.restore.XXXXXX")
  trap 'safe_remove_tree "$restore"' EXIT HUP INT TERM
  /usr/bin/python3 - "$backup/control.db" "$restore/control.db" <<'PY'
import sqlite3, sys
source = sqlite3.connect(sys.argv[1])
db = sqlite3.connect(sys.argv[2])
try:
    source.backup(db)
    if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
        raise SystemExit("backup integrity check failed")
    if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise SystemExit("backup foreign key check failed")
    db.execute("SELECT count(*) FROM accounts").fetchone()
    db.execute("SELECT count(*) FROM devices").fetchone()
finally:
    db.close()
    source.close()
PY
  safe_remove_tree "$restore"
  trap - EXIT HUP INT TERM
  echo "backup check passed: $backup"
}

if [ "${1:-}" = "--check" ]; then
  check_backup "${2:-}"
  exit 0
fi
[ "$#" -eq 0 ] || fail "usage: backup-control.sh [--check [backup-directory]]"
[ "$(id -u)" -eq 0 ] || fail "run as root"
[ -s "$DATABASE" ] || fail "control database not found"
[ -s "$CONFIG_DIR/master.key" ] || fail "master key not found"

install -d -m 0700 -o root -g root "$BACKUP_DIR" "$BACKUP_DIR/encrypted"
/usr/bin/python3 - "$DATABASE" "$BACKUP_DIR" <<'PY'
import os, shutil, sys
required = max(os.path.getsize(sys.argv[1]) * 3, 64 * 1024 * 1024)
if shutil.disk_usage(sys.argv[2]).free < required:
    raise SystemExit("not enough free space for a verified backup")
PY
stage=$(mktemp -d "$STATE_DIR/.backup.XXXXXX")
work=
cleanup_backup() {
  [ -z "$stage" ] || safe_remove_tree "$stage"
  [ -z "$work" ] || safe_remove_tree "$work"
}
trap cleanup_backup EXIT HUP INT TERM
chown "$SERVICE_USER":"$SERVICE_USER" "$stage"

runuser -u "$SERVICE_USER" -- /usr/bin/python3 - "$DATABASE" "$stage/control.db" <<'PY'
import pathlib, sqlite3, sys, urllib.parse
uri = "file:" + urllib.parse.quote(str(pathlib.Path(sys.argv[1]).resolve())) + "?mode=ro"
source = sqlite3.connect(uri, timeout=30, uri=True)
target = sqlite3.connect(sys.argv[2])
try:
    source.backup(target)
    target.execute("PRAGMA secure_delete=ON")
    if target.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='domain_observations'"
    ).fetchone():
        target.execute("DELETE FROM domain_observations")
        target.commit()
        target.execute("VACUUM")
    target.execute("PRAGMA journal_mode=DELETE")
    if target.execute("PRAGMA integrity_check").fetchone() != ("ok",):
        raise SystemExit("backup integrity check failed")
    if target.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise SystemExit("backup foreign key check failed")
finally:
    target.close()
    source.close()
PY
work=$(mktemp -d "$BACKUP_DIR/.backup.XXXXXX")
install -m 0600 -o root -g root "$stage/control.db" "$work/control.db"
safe_remove_tree "$stage"
stage=

install -m 0600 -o root -g root "$CONFIG_DIR/master.key" "$work/master.key"
install -m 0600 -o root -g root "$CONFIG_DIR/config.json" "$work/config.json"
install -d -m 0700 -o root -g root "$work/node-keys"
if [ -d "$NODE_KEY_DIR" ]; then
  find "$NODE_KEY_DIR" -mindepth 1 -maxdepth 1 -type f -name '*.key' \
    -exec install -m 0600 -o root -g root '{}' "$work/node-keys/" ';'
fi

/usr/bin/python3 - "$work" <<'PY'
import os, pathlib, sys
root = pathlib.Path(sys.argv[1])
for path in root.rglob("*"):
    if path.is_file():
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
for path in sorted((item for item in root.rglob("*") if item.is_dir()), reverse=True):
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
descriptor = os.open(root, os.O_RDONLY)
try:
    os.fsync(descriptor)
finally:
    os.close(descriptor)
PY

stamp=$(date -u +%Y%m%dT%H%M%SZ)
final=$BACKUP_DIR/$stamp
[ ! -e "$final" ] || fail "backup already exists: $final"
mv "$work" "$final"
work=
trap - EXIT HUP INT TERM

if [ -s "$RECIPIENT_FILE" ]; then
  command -v age >/dev/null 2>&1 || fail "age is required for encrypted backups"
  archive=$(mktemp "$BACKUP_DIR/.archive.XXXXXX")
  encrypted_tmp=$(mktemp "$BACKUP_DIR/encrypted/.backup.XXXXXX")
  trap 'rm -f -- "$archive" "$encrypted_tmp"' EXIT HUP INT TERM
  tar -C "$final" -cf "$archive" .
  age -R "$RECIPIENT_FILE" -o "$encrypted_tmp" "$archive"
  mv "$encrypted_tmp" "$BACKUP_DIR/encrypted/$stamp.tar.age"
  rm -f -- "$archive"
  trap - EXIT HUP INT TERM
fi

set -- $(find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d \
  -name '20??????T??????Z' -print | sort)
while [ "$#" -gt 7 ]; do
  old=$1
  shift
  safe_remove_tree "$old"
done

set -- $(find "$BACKUP_DIR/encrypted" -mindepth 1 -maxdepth 1 -type f \
  -name '20??????T??????Z.tar.age' -print | sort)
while [ "$#" -gt 7 ]; do
  old=$1
  shift
  case "$old" in
    "$BACKUP_DIR"/encrypted/20??????T??????Z.tar.age) rm -f -- "$old" ;;
    *) fail "refusing to remove unexpected encrypted backup: $old" ;;
  esac
done

check_backup "$final"
