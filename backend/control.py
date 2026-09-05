#!/usr/bin/env python3
import argparse
import base64
import binascii
import datetime
import hashlib
import hmac
import html
import http.client
import http.cookies
import http.server
import io
import ipaddress
import json
import os
import re
import secrets
import socket
import sqlite3
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import portal
from contextlib import closing, contextmanager


ACCOUNT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$")
ACCOUNT_TAG_RE = re.compile(r"^[A-Za-z0-9]{4}$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
DEVICE_AUTH_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
CLIENT_VERSION_RE = re.compile(r"^[A-Za-z0-9._+-]{1,64}$")
NUMERIC_VERSION_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
NODE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
HOST_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
BOOT_ID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
PLATFORMS = {"windows", "android", "ios", "macos"}
OFFICIAL_CLAIM_PLATFORMS = {"windows", "android"}
MAX_BODY = 4096
DEFAULT_QUOTA_BYTES = 200 * 1024 ** 3
OWNER_QUOTA_BYTES = 2 * 1024 ** 4
OWNER_ACCOUNT = ("sammod", "6738")
ACCOUNT_TERM_SECONDS = 30 * 86400
ACCOUNT_SESSION_SECONDS = 30 * 86400
MIGRATION_CODE_SECONDS = 24 * 3600
PASSWORD_HASH_SLOTS = threading.BoundedSemaphore(2)
ADMIN_USERNAME = "samwangafk"
ADMIN_SESSION_SECONDS = 8 * 3600
ADMIN_FAILURE_WINDOW = 15 * 60
ADMIN_STATIC_FILES = {
    "/admin/static/tabler-1.4.0.min.css": (
        "tabler.min.css",
        "text/css; charset=utf-8",
        "7ef750bd10546a695d0b12767ad8048bd8f3ec5de7daefb1067f9d0daa3d1c9a",
    ),
    "/admin/static/manrope-v20-latin.woff2": (
        "manrope-latin.woff2",
        "font/woff2",
        "a30ddcd349703aff7464c34bef3fffdff405ee50c113440d7c8693c02d210972",
    ),
}
DOMAIN_RETENTION_SECONDS = 24 * 3600
DOMAIN_BUCKET_HOST_LIMIT = 256
DOMAIN_ADMIN_ROW_LIMIT = 5000
PUBLIC_HEADER_DEADLINE_SECONDS = 10
PUBLIC_BODY_DEADLINE_SECONDS = 10
NODE_MAX_BODY = 1024 * 1024
NODE_SIGNATURE_WINDOW_SECONDS = 60
NODE_EVENT_RETENTION_SECONDS = 300
NODE_HEARTBEAT_FRESH_SECONDS = 45
NODE_RATE_MIN_NOTICE_SECONDS = 300
THIRD_PARTY_PORT = 17744
MAX_SQLITE_INTEGER = (1 << 63) - 1
BEIJING_TZ = datetime.timezone(datetime.timedelta(hours=8))
BILLING_TIMEZONE_MIGRATION_KEY = "billing_timezone_utc8_v1"
LEGACY_STATS_DISCARD_PATH = "/var/lib/sam-node-transition/discard-old-stats"
LEGACY_STATS_DISCARD_META = "legacy_stats_discard_token_v1"
LEGACY_STATS_HANDOFF_SCHEMA = "v2-sequence-usage-identity"
LEGACY_STATS_HYSTERIA_IDENTITY_META = "legacy_stats_hysteria_identity_v1"
HYSTERIA_SERVICE = "hysteria-server.service"
MAINTENANCE_META = "maintenance_mode_v1"
MIGRATION_SOURCE_SHA256_META = "migration_source_sha256_v1"
AUTH_REVISION_META = "auth_revision"
MINIMUM_CLIENT_VERSION_META = {
    "android": "minimum_client_version_android",
    "windows": "minimum_client_version_windows",
}
MINIMUM_NODE_AGENT_VERSION = (0, 2, 0)
CLIENT_RELEASE_VERSION = "0.2.7"
ANDROID_RELEASE_VERSION = "0.2.7"
MACOS_RELEASE_FILENAME = (
    f"Sam-Hysteria2-macOS-{CLIENT_RELEASE_VERSION}-universal.dmg"
)
SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  tag TEXT NOT NULL UNIQUE CHECK (length(tag) = 4),
  account_uid TEXT NOT NULL,
  quota_bytes INTEGER NOT NULL CHECK (quota_bytes > 0),
  enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
  created_at INTEGER NOT NULL,
  disabled_at INTEGER,
  disabled_revision INTEGER,
  expires_at INTEGER,
  bonus_period_start INTEGER,
  bonus_bytes INTEGER NOT NULL DEFAULT 0 CHECK (bonus_bytes >= 0),
  password_salt BLOB,
  password_hash BLOB,
  password_set_at INTEGER
);
CREATE TABLE IF NOT EXISTS nodes (
  id TEXT PRIMARY KEY,
  display_name TEXT NOT NULL,
  server_host TEXT NOT NULL,
  port_start INTEGER NOT NULL CHECK (port_start BETWEEN 1 AND 65535),
  port_end INTEGER NOT NULL CHECK (port_end BETWEEN port_start AND 65535),
  sni TEXT NOT NULL,
  priority INTEGER NOT NULL DEFAULT 100 CHECK (priority >= 0),
  active INTEGER NOT NULL DEFAULT 0 CHECK (active IN (0, 1)),
  enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
  selectable INTEGER NOT NULL DEFAULT 0 CHECK (selectable IN (0, 1)),
  line_description TEXT NOT NULL DEFAULT '',
  accent_token TEXT NOT NULL DEFAULT 'blue'
    CHECK (accent_token IN ('gold', 'blue', 'orange')),
  usage_multiplier_tenths INTEGER NOT NULL DEFAULT 10
    CHECK (usage_multiplier_tenths BETWEEN 1 AND 1000),
  usage_multiplier_effective_at INTEGER,
  usage_multiplier_locked_at INTEGER,
  drain_started_at INTEGER,
  config_version INTEGER NOT NULL DEFAULT 1 CHECK (config_version > 0),
  key_ref TEXT NOT NULL UNIQUE,
  probe_credential_hash BLOB CHECK (
    probe_credential_hash IS NULL OR length(probe_credential_hash) = 32
  ),
  probe_device_id TEXT,
  last_seen_at INTEGER,
  health_status TEXT NOT NULL DEFAULT 'unknown'
    CHECK (health_status IN ('unknown', 'ok', 'degraded', 'down')),
  health_json TEXT,
  required_auth_revision INTEGER,
  CHECK (active <= enabled),
  CHECK (selectable <= enabled),
  CHECK (active <= selectable),
  CHECK ((probe_credential_hash IS NULL) = (probe_device_id IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS nodes_one_active
  ON nodes(active) WHERE active = 1;
CREATE TABLE IF NOT EXISTS node_usage_rates (
  node_id TEXT NOT NULL REFERENCES nodes(id),
  effective_at INTEGER NOT NULL CHECK (effective_at >= 0),
  multiplier_tenths INTEGER NOT NULL
    CHECK (multiplier_tenths BETWEEN 1 AND 1000),
  created_at INTEGER NOT NULL,
  first_applied_at INTEGER,
  cancelled_at INTEGER,
  PRIMARY KEY (node_id, effective_at)
);
CREATE TABLE IF NOT EXISTS devices (
  id TEXT PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  platform TEXT NOT NULL,
  credential_hash BLOB NOT NULL UNIQUE,
  enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
  activated_at INTEGER NOT NULL,
  last_seen_at INTEGER,
  client_version TEXT,
  last_node_id TEXT REFERENCES nodes(id) ON DELETE SET NULL,
  last_profile_at INTEGER
);
CREATE UNIQUE INDEX IF NOT EXISTS devices_id_account_id
  ON devices(id, account_id);
CREATE TABLE IF NOT EXISTS activation_codes (
  code_hash BLOB PRIMARY KEY,
  account_id INTEGER REFERENCES accounts(id),
  quota_bytes INTEGER NOT NULL CHECK (quota_bytes > 0),
  expires_at INTEGER NOT NULL,
  used_at INTEGER,
  device_id TEXT REFERENCES devices(id)
);
CREATE TABLE IF NOT EXISTS usage_hourly (
  device_id TEXT NOT NULL REFERENCES devices(id),
  hour INTEGER NOT NULL,
  tx INTEGER NOT NULL DEFAULT 0,
  rx INTEGER NOT NULL DEFAULT 0,
  online_seconds INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (device_id, hour)
);
CREATE TABLE IF NOT EXISTS usage_hourly_nodes (
  device_id TEXT NOT NULL REFERENCES devices(id),
  node_id TEXT NOT NULL CHECK (length(node_id) BETWEEN 1 AND 64),
  hour INTEGER NOT NULL,
  tx INTEGER NOT NULL DEFAULT 0,
  rx INTEGER NOT NULL DEFAULT 0,
  online_seconds INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (device_id, node_id, hour)
);
CREATE INDEX IF NOT EXISTS usage_hourly_nodes_hour
  ON usage_hourly_nodes(hour);
CREATE TABLE IF NOT EXISTS usage_monthly (
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  period_start INTEGER NOT NULL,
  tx INTEGER NOT NULL DEFAULT 0,
  rx INTEGER NOT NULL DEFAULT 0,
  charged_decibytes INTEGER NOT NULL DEFAULT 0 CHECK (charged_decibytes >= 0),
  PRIMARY KEY (account_id, period_start)
);
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS legacy_stats_baseline (
  device_id TEXT PRIMARY KEY,
  tx INTEGER NOT NULL CHECK (tx >= 0),
  rx INTEGER NOT NULL CHECK (rx >= 0)
);
CREATE TABLE IF NOT EXISTS domain_observations (
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  bucket_start INTEGER NOT NULL,
  node_id TEXT NOT NULL DEFAULT '',
  hostname TEXT NOT NULL,
  observed_seconds INTEGER NOT NULL CHECK (observed_seconds >= 0),
  PRIMARY KEY (account_id, bucket_start, node_id, hostname)
);
CREATE INDEX IF NOT EXISTS domain_observations_bucket_start
  ON domain_observations(bucket_start);
CREATE TABLE IF NOT EXISTS account_sessions (
  token_hash BLOB PRIMARY KEY CHECK (length(token_hash) = 32),
  account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  device_id TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL CHECK (expires_at > created_at),
  FOREIGN KEY (device_id, account_id)
    REFERENCES devices(id, account_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS account_sessions_account_id
  ON account_sessions(account_id);
CREATE TABLE IF NOT EXISTS migration_codes (
  code_hash BLOB PRIMARY KEY CHECK (length(code_hash) = 32),
  account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  expires_at INTEGER NOT NULL,
  used_at INTEGER
);
CREATE INDEX IF NOT EXISTS migration_codes_unused_account
  ON migration_codes(account_id) WHERE used_at IS NULL;
CREATE TABLE IF NOT EXISTS node_events (
  node_id TEXT NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
  instance_id TEXT NOT NULL,
  sequence INTEGER NOT NULL CHECK (sequence >= 0),
  method TEXT NOT NULL,
  path TEXT NOT NULL,
  body_hash BLOB NOT NULL CHECK (length(body_hash) = 32),
  received_at INTEGER NOT NULL,
  response_status INTEGER NOT NULL,
  response_body BLOB NOT NULL,
  PRIMARY KEY (node_id, instance_id, sequence)
);
CREATE INDEX IF NOT EXISTS node_events_received_at
  ON node_events(received_at);
"""


class ActivationError(Exception):
    pass


class ClientUpdateRequired(Exception):
    def __init__(self, platform, minimum_version):
        super().__init__(f"{platform} client {minimum_version} or newer is required")
        self.platform = platform
        self.minimum_version = minimum_version


class NodeAuthError(Exception):
    pass


class NodeConflict(Exception):
    pass


class NodeUnavailable(Exception):
    pass


class ConnectionsIncomplete(OSError):
    pass


class RequestReadAborted(Exception):
    pass


def now_ts():
    return int(time.time())


def secret_hash(value):
    return hashlib.sha256(value.encode("utf-8")).digest()


def meta_value(db, key):
    row = db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return None if not row else row["value"]


def set_meta(db, key, value):
    db.execute(
        """INSERT INTO meta (key, value) VALUES (?, ?)
           ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
        (key, str(value)),
    )


def auth_revision(db):
    raw = meta_value(db, AUTH_REVISION_META)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise sqlite3.IntegrityError("invalid auth revision") from None
    if str(value) != raw or not 1 <= value <= MAX_SQLITE_INTEGER:
        raise sqlite3.IntegrityError("invalid auth revision")
    return value


def next_auth_revision(db):
    value = auth_revision(db)
    if value == MAX_SQLITE_INTEGER:
        raise sqlite3.IntegrityError("auth revision exhausted")
    value += 1
    set_meta(db, AUTH_REVISION_META, value)
    return value


def new_account_uid(db):
    while True:
        value = secrets.token_hex(16)
        if not db.execute(
            "SELECT 1 FROM accounts WHERE account_uid = ?", (value,)
        ).fetchone():
            return value


def numeric_version(value):
    if not isinstance(value, str) or not 5 <= len(value) <= 64:
        return None
    match = NUMERIC_VERSION_RE.fullmatch(value)
    return None if match is None else tuple(int(part) for part in match.groups())


def supported_node_agent_version(value):
    parsed = numeric_version(value)
    return parsed is not None and parsed >= MINIMUM_NODE_AGENT_VERSION


def minimum_client_version(db, platform):
    key = MINIMUM_CLIENT_VERSION_META.get(platform)
    if key is None:
        return None
    value = meta_value(db, key)
    if value in {None, "off"}:
        return None
    if numeric_version(value) is None:
        raise ValueError("invalid minimum client version")
    return value


def require_minimum_client_version(db, platform, client_version):
    minimum = minimum_client_version(db, platform)
    if minimum is not None and (
        numeric_version(client_version) is None
        or numeric_version(client_version) < numeric_version(minimum)
    ):
        raise ClientUpdateRequired(platform, minimum)
    return minimum


def minimum_client_version_set(db_path, platform, version):
    if platform not in MINIMUM_CLIENT_VERSION_META:
        raise ValueError("unsupported client platform")
    if version != "off" and numeric_version(version) is None:
        raise ValueError("version must be x.y.z or off")
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        set_meta(db, MINIMUM_CLIENT_VERSION_META[platform], version)
        db.commit()
    return version


def maintenance_enabled(db):
    value = meta_value(db, MAINTENANCE_META)
    if value not in {None, "0", "1"}:
        raise ValueError("invalid maintenance state")
    return value == "1"


def migration_source_sha256(db):
    value = meta_value(db, MIGRATION_SOURCE_SHA256_META)
    if value is not None and not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("invalid migration source digest")
    return value


@contextmanager
def maintenance_lock(db_path, exclusive):
    path = os.path.abspath(db_path) + ".maintenance.lock"
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0) | getattr(
        os, "O_NOFOLLOW", 0
    )
    descriptor = os.open(path, flags, 0o600)
    locked = False
    try:
        details = os.fstat(descriptor)
        if not stat.S_ISREG(details.st_mode) or os.name != "nt" and (
            details.st_uid != os.geteuid() or stat.S_IMODE(details.st_mode) & 0o077
        ):
            raise ValueError("insecure maintenance lock")
        if os.name == "nt":
            import msvcrt
            if details.st_size == 0:
                os.write(descriptor, b"\0")
            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(
                descriptor, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
            )
        locked = True
        yield
    finally:
        if locked:
            if os.name == "nt":
                import msvcrt
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def verified_sidecar_sha256(path):
    try:
        with open(f"{path}.sha256", encoding="ascii") as source:
            lines = source.read().splitlines()
    except (OSError, UnicodeError):
        raise ValueError("release artifact sidecar mismatch") from None
    match = re.fullmatch(r"([0-9a-fA-F]{64})  ([^\r\n]+)", lines[0]) if len(lines) == 1 else None
    if not match or match.group(2) != os.path.basename(path) or not os.path.isfile(path):
        raise ValueError("release artifact sidecar mismatch")
    digest = match.group(1).lower()
    if not hmac.compare_digest(file_sha256(path), digest):
        raise ValueError("release artifact sidecar mismatch")
    return digest


def validate_download_artifacts(cfg, require_windows=False):
    desktop_version = cfg.get("download_version")
    if desktop_version != CLIENT_RELEASE_VERSION:
        raise ValueError("download version is not the coordinated client release")
    android_version = cfg.get("download_android_version", desktop_version)
    if (
        "download_android_version" in cfg
        and android_version != ANDROID_RELEASE_VERSION
    ):
        raise ValueError("Android download version is not supported")
    expected = (
        (
            "download_apk", "download_apk_sha256",
            f"Sam-Hysteria-{android_version}-arm64.apk",
        ),
        (
            "download_source", "download_source_sha256",
            f"Sam-Hysteria-{android_version}-source.zip",
        ),
    )
    if require_windows:
        expected += ((
            "download_windows", "download_windows_sha256",
            f"Sam-Hysteria2-Windows-{desktop_version}-x64-setup.exe",
        ),)
    for path_key, hash_key, filename in expected:
        path = cfg.get(path_key)
        digest = cfg.get(hash_key)
        if (
            not isinstance(path, str)
            or os.path.basename(path) != filename
            or not isinstance(digest, str)
            or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or not os.path.isfile(path)
            or file_sha256(path) != digest
        ):
            raise ValueError(f"{path_key} release artifact mismatch")
    macos_digest = None
    if require_windows:
        macos_path = os.path.join(
            os.path.dirname(cfg["download_apk"]), MACOS_RELEASE_FILENAME
        )
        macos_digest = verified_sidecar_sha256(macos_path)
    return macos_digest


def db_connect(path):
    db = sqlite3.connect(path, timeout=5, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA busy_timeout=5000")
    db.execute("PRAGMA secure_delete=ON")
    return db


def table_columns(db, table):
    return {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}


def require_valid_foreign_keys(db):
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise sqlite3.IntegrityError("database contains invalid foreign keys")


def apply_quota_policy(db):
    key = "quota_policy_200gb_v1"
    if db.execute("SELECT 1 FROM meta WHERE key = ?", (key,)).fetchone():
        return
    db.execute("BEGIN IMMEDIATE")
    try:
        db.execute(
            """UPDATE accounts SET quota_bytes = ?
                 WHERE NOT (name = ? AND tag = ?)""",
            (DEFAULT_QUOTA_BYTES, *OWNER_ACCOUNT),
        )
        db.execute(
            "UPDATE accounts SET quota_bytes = ? WHERE name = ? AND tag = ?",
            (OWNER_QUOTA_BYTES, *OWNER_ACCOUNT),
        )
        db.execute(
            "UPDATE activation_codes SET quota_bytes = ? WHERE used_at IS NULL",
            (DEFAULT_QUOTA_BYTES,),
        )
        db.execute("INSERT INTO meta (key, value) VALUES (?, ?)", (key, str(now_ts())))
        db.commit()
    except Exception:
        db.rollback()
        raise


def execute_schema(db):
    for statement in SCHEMA.split(";"):
        if statement.strip():
            db.execute(statement)


def seed_legacy_node_usage_rates(db):
    for row in db.execute(
        """SELECT id, usage_multiplier_tenths,
                  usage_multiplier_effective_at, usage_multiplier_locked_at
             FROM nodes WHERE usage_multiplier_effective_at IS NOT NULL"""
    ):
        existing = db.execute(
            """SELECT multiplier_tenths, first_applied_at, cancelled_at
                 FROM node_usage_rates
                WHERE node_id = ? AND effective_at = ?""",
            (row["id"], row["usage_multiplier_effective_at"]),
        ).fetchone()
        if existing is None:
            db.execute(
                """INSERT INTO node_usage_rates
                          (node_id, effective_at, multiplier_tenths, created_at,
                           first_applied_at)
                     VALUES (?, ?, ?, ?, ?)""",
                (
                    row["id"], row["usage_multiplier_effective_at"],
                    row["usage_multiplier_tenths"],
                    row["usage_multiplier_effective_at"],
                    row["usage_multiplier_locked_at"],
                ),
            )
        elif (
            existing["multiplier_tenths"] != row["usage_multiplier_tenths"]
            or existing["cancelled_at"] is not None
            or row["usage_multiplier_locked_at"] is not None
            and existing["first_applied_at"] not in {
                None, row["usage_multiplier_locked_at"]
            }
        ):
            raise sqlite3.IntegrityError("conflicting legacy node usage rate")
        elif (
            row["usage_multiplier_locked_at"] is not None
            and existing["first_applied_at"] is None
        ):
            db.execute(
                """UPDATE node_usage_rates SET first_applied_at = ?
                    WHERE node_id = ? AND effective_at = ?""",
                (
                    row["usage_multiplier_locked_at"], row["id"],
                    row["usage_multiplier_effective_at"],
                ),
            )


def apply_current_schema(db):
    execute_schema(db)
    for statement in portal.SCHEMA.split(";"):
        if statement.strip():
            db.execute(statement)
    account_columns = table_columns(db, "accounts")
    additions = {
        "expires_at": "ALTER TABLE accounts ADD COLUMN expires_at INTEGER",
        "bonus_period_start": "ALTER TABLE accounts ADD COLUMN bonus_period_start INTEGER",
        "bonus_bytes": (
            "ALTER TABLE accounts ADD COLUMN bonus_bytes INTEGER NOT NULL DEFAULT 0 "
            "CHECK (bonus_bytes >= 0)"
        ),
        "password_salt": "ALTER TABLE accounts ADD COLUMN password_salt BLOB",
        "password_hash": "ALTER TABLE accounts ADD COLUMN password_hash BLOB",
        "password_set_at": "ALTER TABLE accounts ADD COLUMN password_set_at INTEGER",
        "account_uid": "ALTER TABLE accounts ADD COLUMN account_uid TEXT",
        "disabled_at": "ALTER TABLE accounts ADD COLUMN disabled_at INTEGER",
        "disabled_revision": (
            "ALTER TABLE accounts ADD COLUMN disabled_revision INTEGER"
        ),
    }
    for name, statement in additions.items():
        if name not in account_columns:
            db.execute(statement)
    device_columns = table_columns(db, "devices")
    device_additions = {
        "client_version": "ALTER TABLE devices ADD COLUMN client_version TEXT",
        "last_node_id": (
            "ALTER TABLE devices ADD COLUMN last_node_id TEXT "
            "REFERENCES nodes(id) ON DELETE SET NULL"
        ),
        "last_profile_at": "ALTER TABLE devices ADD COLUMN last_profile_at INTEGER",
    }
    for name, statement in device_additions.items():
        if name not in device_columns:
            db.execute(statement)
    node_columns = table_columns(db, "nodes")
    node_additions = {
        "selectable": (
            "ALTER TABLE nodes ADD COLUMN selectable INTEGER NOT NULL DEFAULT 0 "
            "CHECK (selectable IN (0, 1))"
        ),
        "line_description": (
            "ALTER TABLE nodes ADD COLUMN line_description TEXT NOT NULL DEFAULT ''"
        ),
        "accent_token": (
            "ALTER TABLE nodes ADD COLUMN accent_token TEXT NOT NULL DEFAULT 'blue' "
            "CHECK (accent_token IN ('gold', 'blue', 'orange'))"
        ),
        "usage_multiplier_tenths": (
            "ALTER TABLE nodes ADD COLUMN usage_multiplier_tenths INTEGER NOT NULL "
            "DEFAULT 10 CHECK (usage_multiplier_tenths BETWEEN 1 AND 1000)"
        ),
        "usage_multiplier_effective_at": (
            "ALTER TABLE nodes ADD COLUMN usage_multiplier_effective_at INTEGER"
        ),
        "usage_multiplier_locked_at": (
            "ALTER TABLE nodes ADD COLUMN usage_multiplier_locked_at INTEGER"
        ),
        "drain_started_at": "ALTER TABLE nodes ADD COLUMN drain_started_at INTEGER",
        "required_auth_revision": (
            "ALTER TABLE nodes ADD COLUMN required_auth_revision INTEGER"
        ),
    }
    for name, statement in node_additions.items():
        if name not in node_columns:
            db.execute(statement)
    seed_legacy_node_usage_rates(db)
    db.execute("UPDATE nodes SET selectable = 1 WHERE active = 1")
    for row in db.execute(
        "SELECT id FROM accounts WHERE account_uid IS NULL OR account_uid = ''"
    ):
        db.execute(
            "UPDATE accounts SET account_uid = ? WHERE id = ?",
            (new_account_uid(db), row["id"]),
        )
    db.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS accounts_account_uid ON accounts(account_uid)"
    )
    uid_index = next(
        (
            row for row in db.execute("PRAGMA index_list(accounts)")
            if row["name"] == "accounts_account_uid"
        ),
        None,
    )
    if (
        uid_index is None
        or uid_index["unique"] != 1
        or uid_index["partial"] != 0
        or [row["name"] for row in db.execute(
            "PRAGMA index_info(accounts_account_uid)"
        )] != ["account_uid"]
    ):
        raise sqlite3.IntegrityError("invalid account UID index")
    current_revision = meta_value(db, AUTH_REVISION_META)
    if current_revision is None:
        set_meta(db, AUTH_REVISION_META, 1)
    else:
        auth_revision(db)
    db.execute(
        "UPDATE accounts SET disabled_at = NULL, disabled_revision = NULL WHERE enabled = 1"
    )
    legacy_disabled = db.execute(
        """SELECT 1 FROM accounts
             WHERE enabled = 0
               AND (disabled_at IS NULL OR disabled_revision IS NULL)
             LIMIT 1"""
    ).fetchone()
    if legacy_disabled:
        revision = next_auth_revision(db)
        timestamp = now_ts()
        db.execute(
            """UPDATE accounts SET disabled_at = ?, disabled_revision = ?
                 WHERE enabled = 0
                   AND (disabled_at IS NULL OR disabled_revision IS NULL)""",
            (timestamp, revision),
        )
    current_revision = auth_revision(db)
    if db.execute(
        """SELECT 1 FROM accounts
             WHERE enabled = 0 AND (
               typeof(disabled_at) != 'integer' OR disabled_at < 0 OR
               typeof(disabled_revision) != 'integer' OR
               disabled_revision < 1 OR disabled_revision > ?
             ) LIMIT 1""",
        (current_revision,),
    ).fetchone() or db.execute(
        """SELECT 1 FROM nodes
             WHERE required_auth_revision IS NOT NULL AND (
               typeof(required_auth_revision) != 'integer' OR
               required_auth_revision < 1 OR required_auth_revision > ? OR
               enabled != 1 OR active != 0 OR selectable != 0
             ) LIMIT 1""",
        (current_revision,),
    ).fetchone():
        raise sqlite3.IntegrityError("invalid auth revision state")
    for suffix, operation in (("insert", "INSERT"), ("update", "UPDATE")):
        db.execute(f"DROP TRIGGER IF EXISTS nodes_valid_state_{suffix}")
        reenable_guard = (
            " OR (OLD.enabled = 0 AND NEW.enabled = 1 "
            "AND NEW.required_auth_revision IS NULL)"
            if operation == "UPDATE" else ""
        )
        db.execute(
            f"""CREATE TRIGGER nodes_valid_state_{suffix}
                BEFORE {operation} ON nodes
                WHEN NEW.selectable > NEW.enabled OR NEW.active > NEW.selectable
                  OR (NEW.required_auth_revision IS NOT NULL
                      AND (NEW.enabled = 0 OR NEW.active = 1 OR NEW.selectable = 1))
                  {reenable_guard}
                BEGIN
                  SELECT RAISE(ABORT, 'invalid node state');
                END"""
        )
    usage_columns = table_columns(db, "usage_monthly")
    if "charged_decibytes" not in usage_columns:
        charges = []
        for row in db.execute(
            "SELECT account_id, period_start, tx, rx FROM usage_monthly"
        ):
            tx, rx = row["tx"], row["rx"]
            if type(tx) is not int or type(rx) is not int:
                raise sqlite3.IntegrityError("invalid historical usage")
            charged = (tx + rx) * 10
            if not 0 <= charged <= MAX_SQLITE_INTEGER:
                raise sqlite3.IntegrityError("historical usage is too large")
            charges.append((charged, row["account_id"], row["period_start"]))
        db.execute(
            "ALTER TABLE usage_monthly ADD COLUMN charged_decibytes INTEGER "
            "NOT NULL DEFAULT 0 CHECK (charged_decibytes >= 0)"
        )
        db.executemany(
            """UPDATE usage_monthly SET charged_decibytes = ?
                 WHERE account_id = ? AND period_start = ?""",
            charges,
        )
    domain_columns = table_columns(db, "domain_observations")
    if "node_id" not in domain_columns:
        db.execute(
            """CREATE TABLE domain_observations_new (
                 account_id INTEGER NOT NULL REFERENCES accounts(id),
                 bucket_start INTEGER NOT NULL,
                 node_id TEXT NOT NULL DEFAULT '',
                 hostname TEXT NOT NULL,
                 observed_seconds INTEGER NOT NULL CHECK (observed_seconds >= 0),
                 PRIMARY KEY (account_id, bucket_start, node_id, hostname)
               )"""
        )
        db.execute(
            """INSERT INTO domain_observations_new
                      (account_id, bucket_start, node_id, hostname, observed_seconds)
                 SELECT account_id, bucket_start, '', hostname, observed_seconds
                   FROM domain_observations"""
        )
        db.execute("DROP TABLE domain_observations")
        db.execute("ALTER TABLE domain_observations_new RENAME TO domain_observations")
        db.execute(
            """CREATE INDEX domain_observations_bucket_start
                   ON domain_observations(bucket_start)"""
        )


def ensure_current_schema(db):
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("BEGIN IMMEDIATE")
    try:
        apply_current_schema(db)
        db.commit()
    except Exception:
        db.rollback()
        raise


def migrate_db(path):
    db = db_connect(path)
    try:
        db.execute("PRAGMA journal_mode=WAL")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='accounts'").fetchone():
            ensure_current_schema(db)
            require_valid_foreign_keys(db)
            apply_quota_policy(db)
            return
        account_columns = table_columns(db, "accounts")
        code_columns = table_columns(db, "activation_codes")
        if {"tag", "quota_bytes"}.issubset(account_columns) and "quota_bytes" in code_columns:
            require_valid_foreign_keys(db)
            ensure_current_schema(db)
            require_valid_foreign_keys(db)
            apply_quota_policy(db)
            return
        accounts = list(db.execute("SELECT id, name, enabled, created_at FROM accounts ORDER BY id"))
        codes = list(db.execute(
            "SELECT code_hash, account_id, expires_at, used_at, device_id FROM activation_codes"
        ))
        db.execute("PRAGMA foreign_keys=OFF")
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """CREATE TABLE accounts_new (
                 id INTEGER PRIMARY KEY,
                 name TEXT NOT NULL,
                 tag TEXT NOT NULL UNIQUE CHECK (length(tag) = 4),
                 quota_bytes INTEGER NOT NULL CHECK (quota_bytes > 0),
                 enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
                 created_at INTEGER NOT NULL,
                 expires_at INTEGER,
                 bonus_period_start INTEGER,
                 bonus_bytes INTEGER NOT NULL DEFAULT 0 CHECK (bonus_bytes >= 0)
               )"""
        )
        for index, row in enumerate(accounts):
            db.execute(
                """INSERT INTO accounts_new
                       (id, name, tag, quota_bytes, enabled, created_at)
                     VALUES (?, ?, ?, ?, ?, ?)""",
                (row["id"], row["name"], f"{index:04d}", DEFAULT_QUOTA_BYTES,
                 row["enabled"], row["created_at"]),
            )
        db.execute("DROP TABLE accounts")
        db.execute("ALTER TABLE accounts_new RENAME TO accounts")
        db.execute(
            """CREATE TABLE activation_codes_new (
                 code_hash BLOB PRIMARY KEY,
                 account_id INTEGER REFERENCES accounts(id),
                 quota_bytes INTEGER NOT NULL CHECK (quota_bytes > 0),
                 expires_at INTEGER NOT NULL,
                 used_at INTEGER,
                 device_id TEXT REFERENCES devices(id)
               )"""
        )
        for row in codes:
            db.execute(
                "INSERT INTO activation_codes_new VALUES (?, ?, ?, ?, ?, ?)",
                (row["code_hash"], row["account_id"], DEFAULT_QUOTA_BYTES,
                 row["expires_at"], row["used_at"], row["device_id"]),
            )
        db.execute("DROP TABLE activation_codes")
        db.execute("ALTER TABLE activation_codes_new RENAME TO activation_codes")
        apply_current_schema(db)
        require_valid_foreign_keys(db)
        db.commit()
        db.execute("PRAGMA foreign_keys=ON")
        require_valid_foreign_keys(db)
        apply_quota_policy(db)
    except Exception:
        if db.in_transaction:
            db.rollback()
        raise
    finally:
        db.close()


def init_db(path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    migrate_db(path)
    return ensure_admin_credentials(path)


def password_digest(password, salt):
    with PASSWORD_HASH_SLOTS:
        return hashlib.scrypt(
            password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32
        )


def admin_digest(password, salt):
    return password_digest(password, salt)


def password_record(password):
    if not isinstance(password, str) or not 1 <= len(password) <= 1024:
        raise ValueError("invalid password")
    salt = secrets.token_bytes(16)
    return salt, password_digest(password, salt)


def store_admin_password(db, password):
    salt = secrets.token_bytes(16)
    try:
        version = int(meta_value(db, "admin_version") or "0") + 1
    except ValueError:
        version = 1
    set_meta(db, "admin_salt", base64.urlsafe_b64encode(salt).decode("ascii"))
    set_meta(
        db,
        "admin_hash",
        base64.urlsafe_b64encode(admin_digest(password, salt)).decode("ascii"),
    )
    set_meta(db, "admin_version", version)
    return version


def ensure_admin_credentials(db_path):
    password = secrets.token_urlsafe(18)
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        keys = {
            row["key"]
            for row in db.execute(
                "SELECT key FROM meta WHERE key IN ('admin_salt','admin_hash','admin_version')"
            )
        }
        if len(keys) == 3:
            db.commit()
            return None
        store_admin_password(db, password)
        db.commit()
    return password


def reset_admin_password(db_path):
    password = secrets.token_urlsafe(18)
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """DELETE FROM meta
                 WHERE key IN ('admin_stepup_salt','admin_stepup_hash','admin_nfc_hash')"""
        )
        store_admin_password(db, password)
        db.commit()
    return password


def admin_credential_version(db_path):
    with closing(db_connect(db_path)) as db:
        value = meta_value(db, "admin_version")
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def verify_admin_password(db_path, username, password):
    if not isinstance(username, str) or not isinstance(password, str) or len(password) > 1024:
        return None
    with closing(db_connect(db_path)) as db:
        values = {
            row["key"]: row["value"]
            for row in db.execute(
                """SELECT key, value FROM meta
                    WHERE key IN ('admin_salt','admin_hash','admin_version')"""
            )
        }
    try:
        salt = base64.urlsafe_b64decode(values["admin_salt"].encode("ascii"))
        expected = base64.urlsafe_b64decode(values["admin_hash"].encode("ascii"))
        candidate = admin_digest(password, salt)
        parsed_version = int(values["admin_version"])
    except (AttributeError, KeyError, UnicodeError, ValueError):
        return None
    if username != ADMIN_USERNAME or not hmac.compare_digest(candidate, expected):
        return None
    return parsed_version


def store_account_password(
    db, account_id, salt, digest, timestamp, only_if_unset=False
):
    condition = (
        " AND password_salt IS NULL AND password_hash IS NULL "
        "AND password_set_at IS NULL"
        if only_if_unset
        else ""
    )
    changed = db.execute(
        f"""UPDATE accounts
               SET password_salt = ?, password_hash = ?, password_set_at = ?
             WHERE id = ?{condition}""",
        (salt, digest, timestamp, account_id),
    ).rowcount
    if changed != 1:
        if db.execute(
            "SELECT 1 FROM accounts WHERE id = ?", (account_id,)
        ).fetchone():
            raise ActivationError("password already set")
        raise ActivationError("account not found")
    db.execute("DELETE FROM account_sessions WHERE account_id = ?", (account_id,))
    portal.invalidate(db, account_id)
    db.execute(
        "DELETE FROM migration_codes WHERE account_id = ? AND used_at IS NULL",
        (account_id,),
    )


def account_set_password(
    db_path, account_id, password, timestamp=None, only_if_unset=False
):
    timestamp = now_ts() if timestamp is None else timestamp
    salt, digest = password_record(password)
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            store_account_password(
                db, account_id, salt, digest, timestamp, only_if_unset
            )
            db.commit()
        except Exception:
            db.rollback()
            raise


def account_password_reset(db_path, account_id, timestamp=None):
    password = secrets.token_urlsafe(18)
    account_set_password(db_path, account_id, password, timestamp)
    return password


def account_password_credentials(db_path, name, tag, password):
    if (
        not isinstance(name, str)
        or not isinstance(tag, str)
        or not isinstance(password, str)
        or not 1 <= len(password) <= 1024
    ):
        return None
    with closing(db_connect(db_path)) as db:
        row = db.execute(
            """SELECT id, enabled, password_salt, password_hash
                 FROM accounts WHERE name = ? AND tag = ?""",
            (name, tag),
        ).fetchone()
    valid_record = False
    try:
        salt = bytes(row["password_salt"])
        expected = bytes(row["password_hash"])
        valid_record = len(salt) == 16 and len(expected) == 32
    except (KeyError, TypeError):
        salt = bytes(16)
        expected = bytes(32)
    candidate = password_digest(password, salt)
    matches = hmac.compare_digest(candidate, expected)
    if (
        not row
        or not row["enabled"]
        or not valid_record
        or not matches
    ):
        return None
    return row["id"], expected


def verify_account_password(db_path, name, tag, password):
    credentials = account_password_credentials(db_path, name, tag, password)
    return None if credentials is None else credentials[0]


def load_config(path, required=None):
    with open(path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    required = required or {
        "db",
        "master_key",
        "cert",
        "key",
        "public_listen",
        "public_port",
        "auth_listen",
        "auth_port",
        "stats_url",
        "stats_secret",
        "server",
        "sni",
        "download_apk",
        "download_apk_sha256",
        "download_source",
        "download_source_sha256",
        "download_version",
    }
    if not isinstance(cfg, dict) or not required.issubset(cfg):
        raise ValueError("invalid control configuration")
    return cfg


def read_master_key(path):
    with open(path, "rb") as f:
        key = f.read()
    if len(key) < 32:
        raise ValueError("master key must contain at least 32 bytes")
    return key


def decode_node_key(value):
    if not isinstance(value, str) or not DEVICE_AUTH_RE.fullmatch(value):
        raise ValueError("invalid node key")
    try:
        key = base64.b64decode(value + "=", altchars=b"-_", validate=True)
    except (ValueError, binascii.Error):
        raise ValueError("invalid node key") from None
    if len(key) != 32 or base64.urlsafe_b64encode(key).rstrip(b"=").decode() != value:
        raise ValueError("invalid node key")
    return key


def validate_node_key_dir(path):
    if not isinstance(path, str) or not os.path.isabs(path):
        raise ValueError("invalid node_key_dir")
    key_dir = os.path.realpath(path)
    details = os.stat(key_dir)
    if not stat.S_ISDIR(details.st_mode):
        raise ValueError("invalid node_key_dir")
    if os.name != "nt" and (
        stat.S_IMODE(details.st_mode) != 0o700 or details.st_uid != os.geteuid()
    ):
        raise ValueError("insecure node_key_dir")
    return key_dir


def read_node_key(path, key_dir):
    if not isinstance(path, str) or not os.path.isabs(path):
        raise ValueError("invalid node key path")
    key_dir = validate_node_key_dir(key_dir)
    resolved = os.path.realpath(path)
    if os.path.commonpath((key_dir, resolved)) != key_dir or resolved != os.path.abspath(path):
        raise ValueError("invalid node key path")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(resolved, flags)
    try:
        details = os.fstat(descriptor)
        if not stat.S_ISREG(details.st_mode):
            raise ValueError("invalid node key file")
        if os.name != "nt" and (
            stat.S_IMODE(details.st_mode) != 0o600 or details.st_uid != os.geteuid()
        ):
            raise ValueError("insecure node key file")
        raw = os.read(descriptor, 128)
        if os.read(descriptor, 1):
            raise ValueError("invalid node key file")
    finally:
        os.close(descriptor)
    try:
        text = raw.decode("ascii")
    except UnicodeError:
        raise ValueError("invalid node key file") from None
    if text.endswith("\n"):
        text = text[:-1]
    return decode_node_key(text)


def write_node_key(path, key_dir, value):
    key = decode_node_key(value)
    key_dir = validate_node_key_dir(key_dir)
    target = os.path.realpath(path)
    if not os.path.isabs(path) or os.path.commonpath((key_dir, target)) != key_dir:
        raise ValueError("invalid node key path")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(target, flags, 0o600)
    payload = base64.urlsafe_b64encode(key).rstrip(b"=") + b"\n"
    try:
        if os.write(descriptor, payload) != len(payload):
            raise OSError("short node key write")
        os.close(descriptor)
        descriptor = None
    except Exception:
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError:
                pass
        try:
            os.unlink(target)
        except OSError:
            pass
        raise


def node_request_canonical(node_id, instance_id, sequence, method, path, timestamp, body):
    body_hash = hashlib.sha256(body).hexdigest()
    canonical = "\n".join(
        (
            "SAM-NODE-REQUEST-V1",
            node_id,
            instance_id,
            str(sequence),
            method,
            path,
            str(timestamp),
            body_hash,
        )
    ).encode("ascii")
    return canonical, bytes.fromhex(body_hash)


def node_request_signature(key, node_id, instance_id, sequence, method, path, timestamp, body):
    canonical, _ = node_request_canonical(
        node_id, instance_id, sequence, method, path, timestamp, body
    )
    return hmac.new(key, canonical, hashlib.sha256).hexdigest()


def node_response_signature(
    key, node_id, instance_id, sequence, request_canonical, status, timestamp, body
):
    canonical = "\n".join(
        (
            "SAM-NODE-RESPONSE-V1",
            node_id,
            instance_id,
            str(sequence),
            hashlib.sha256(request_canonical).hexdigest(),
            str(status),
            str(timestamp),
            hashlib.sha256(body).hexdigest(),
        )
    ).encode("ascii")
    return hmac.new(key, canonical, hashlib.sha256).hexdigest()


def verify_node_request(
    db_path, key_dir, node_id, instance_id, sequence_text, timestamp_text,
    signature, method, path, body, timestamp=None,
):
    timestamp = now_ts() if timestamp is None else timestamp
    if (
        not isinstance(node_id, str)
        or not NODE_ID_RE.fullmatch(node_id)
        or not isinstance(instance_id, str)
        or not TOKEN_RE.fullmatch(instance_id)
        or not isinstance(sequence_text, str)
        or not sequence_text.isascii()
        or not sequence_text.isdecimal()
        or not isinstance(timestamp_text, str)
        or not timestamp_text.isascii()
        or not timestamp_text.isdecimal()
        or not isinstance(signature, str)
        or not re.fullmatch(r"[0-9a-f]{64}", signature)
    ):
        raise NodeAuthError
    try:
        sequence = int(sequence_text)
        request_timestamp = int(timestamp_text)
    except ValueError:
        raise NodeAuthError from None
    if (
        not 0 <= sequence <= (1 << 63) - 1
        or str(sequence) != sequence_text
        or not 0 <= request_timestamp <= (1 << 63) - 1
        or str(request_timestamp) != timestamp_text
    ):
        raise NodeAuthError
    with closing(db_connect(db_path)) as db:
        node = db.execute(
            "SELECT key_ref FROM nodes WHERE id = ? AND enabled = 1", (node_id,)
        ).fetchone()
    if not node:
        raise NodeAuthError
    try:
        key = read_node_key(node["key_ref"], key_dir)
    except (OSError, ValueError):
        raise NodeAuthError from None
    canonical, _ = node_request_canonical(
        node_id, instance_id, sequence, method, path, request_timestamp, body
    )
    expected = hmac.new(key, canonical, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise NodeAuthError
    if abs(timestamp - request_timestamp) > NODE_SIGNATURE_WINDOW_SECONDS:
        raise NodeAuthError
    return {
        "node_id": node_id,
        "instance_id": instance_id,
        "sequence": sequence,
        "request_timestamp": request_timestamp,
        "canonical": canonical,
        "key": key,
        "key_ref": node["key_ref"],
    }


def derive_credential(master_key, account_name, code, device_id, platform):
    message = "\0".join((account_name, code, device_id, platform)).encode("utf-8")
    digest = hmac.new(master_key, message, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def validate_activation(data):
    if not isinstance(data, dict):
        raise ActivationError
    account_name = data.get("account_name")
    code = data.get("code")
    device_id = data.get("device_id")
    platform = data.get("platform")
    client_version = data.get("client_version")
    if not isinstance(account_name, str) or not ACCOUNT_RE.fullmatch(account_name):
        raise ActivationError
    if not isinstance(code, str) or not TOKEN_RE.fullmatch(code):
        raise ActivationError
    if not isinstance(device_id, str) or not TOKEN_RE.fullmatch(device_id):
        raise ActivationError
    if platform not in PLATFORMS:
        raise ActivationError
    if client_version is not None and numeric_version(client_version) is None:
        raise ActivationError
    return account_name, code, device_id, platform, client_version


def validate_registration(data):
    values = (data.get("tag"), data.get("password"), data.get("device_auth"))
    if all(value is None for value in values):
        return None
    tag, password, device_auth = values
    if not isinstance(tag, str) or not ACCOUNT_TAG_RE.fullmatch(tag):
        raise ActivationError
    return tag, validate_new_password(password), validate_device_auth(device_auth)


def parse_identity(value):
    if not isinstance(value, str) or "#" not in value:
        raise ActivationError
    name, tag = value.rsplit("#", 1)
    if (
        not ACCOUNT_RE.fullmatch(name)
        or len(tag) != 4
        or any(character == "#" or ord(character) < 33 for character in tag)
    ):
        raise ActivationError
    return name, tag


def validate_device_auth(value):
    if not isinstance(value, str) or not DEVICE_AUTH_RE.fullmatch(value):
        raise ActivationError
    try:
        decoded = base64.urlsafe_b64decode(value + "=")
    except (ValueError, binascii.Error):
        raise ActivationError from None
    if (
        len(decoded) != 32
        or base64.urlsafe_b64encode(decoded).rstrip(b"=").decode("ascii") != value
    ):
        raise ActivationError
    return value


def validate_v2_device(data, require_auth):
    if not isinstance(data, dict):
        raise ActivationError
    device_id = data.get("device_id")
    platform = data.get("platform")
    client_version = data.get("client_version")
    if (
        not isinstance(device_id, str)
        or not TOKEN_RE.fullmatch(device_id)
        or platform not in PLATFORMS
        or numeric_version(client_version) is None
    ):
        raise ActivationError
    device_auth = validate_device_auth(data.get("device_auth")) if require_auth else None
    return device_id, platform, client_version, device_auth


def validate_new_password(value):
    if (
        not isinstance(value, str)
        or not 8 <= len(value) <= 128
        or not value.isprintable()
    ):
        raise ActivationError
    return value


def allocate_tag(db):
    for _ in range(100):
        tag = f"{secrets.randbelow(10_000):04d}"
        if not db.execute("SELECT 1 FROM accounts WHERE tag = ?", (tag,)).fetchone():
            return tag
    raise sqlite3.IntegrityError("unable to allocate account tag")


def timezone_month_bounds(timestamp, timezone):
    current = datetime.datetime.fromtimestamp(timestamp, timezone)
    start = current.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if start.month == 12:
        end = start.replace(year=start.year + 1, month=1)
    else:
        end = start.replace(month=start.month + 1)
    return int(start.timestamp()), int(end.timestamp())


def utc_month_bounds(timestamp):
    return timezone_month_bounds(timestamp, datetime.timezone.utc)


def month_bounds(timestamp):
    return timezone_month_bounds(timestamp, BEIJING_TZ)


def hourly_keep_from(timestamp):
    current_hour = timestamp - timestamp % 3600
    return current_hour - 47 * 3600


def migrate_billing_timezone_utc8(db_path, timestamp=None):
    db = db_connect(db_path)
    try:
        db.execute("BEGIN IMMEDIATE")
        if meta_value(db, BILLING_TIMEZONE_MIGRATION_KEY) is not None:
            db.commit()
            return False
        timestamp = now_ts() if timestamp is None else timestamp
        old_period_start, _ = utc_month_bounds(timestamp)
        new_period_start, _ = month_bounds(timestamp)
        utc_current = datetime.datetime.fromtimestamp(timestamp, datetime.timezone.utc)
        beijing_current = datetime.datetime.fromtimestamp(timestamp, BEIJING_TZ)
        same_calendar_month = (
            utc_current.year, utc_current.month
        ) == (
            beijing_current.year, beijing_current.month
        )
        if (
            db.execute(
                "SELECT 1 FROM usage_monthly WHERE period_start = ? LIMIT 1",
                (new_period_start,),
            ).fetchone()
            or db.execute(
                "SELECT 1 FROM accounts WHERE bonus_period_start = ? LIMIT 1",
                (new_period_start,),
            ).fetchone()
        ):
            raise sqlite3.IntegrityError("UTC+8 billing target month already exists")
        if same_calendar_month:
            db.execute(
                "UPDATE usage_monthly SET period_start = ? WHERE period_start = ?",
                (new_period_start, old_period_start),
            )
            db.execute(
                "UPDATE accounts SET bonus_period_start = ? WHERE bonus_period_start = ?",
                (new_period_start, old_period_start),
            )
        set_meta(db, BILLING_TIMEZONE_MIGRATION_KEY, timestamp)
        require_valid_foreign_keys(db)
        db.commit()
        return True
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def account_billing_state(db, account_id, timestamp):
    account = db.execute(
        """SELECT name, tag, quota_bytes, enabled, expires_at,
                  bonus_period_start, bonus_bytes
             FROM accounts WHERE id = ?""",
        (account_id,),
    ).fetchone()
    if not account:
        raise ActivationError
    period_start, period_end = month_bounds(timestamp)
    usage = db.execute(
        """SELECT tx, rx, charged_decibytes FROM usage_monthly
             WHERE account_id = ? AND period_start = ?""",
        (account_id, period_start),
    ).fetchone()
    tx, rx, charged = (0, 0, 0) if usage is None else tuple(usage)
    bonus = (
        account["bonus_bytes"]
        if account["bonus_period_start"] == period_start
        else 0
    )
    quota = account["quota_bytes"] + bonus
    if not account["enabled"]:
        reason = "disabled"
    elif account["expires_at"] is not None and account["expires_at"] <= timestamp:
        reason = "expired"
    elif charged >= quota * 10:
        reason = "quota_exhausted"
    else:
        reason = None
    return (
        account, period_start, period_end, tx, rx, charged, bonus, quota, reason
    )


def account_limits(db, account_id, timestamp):
    state = account_billing_state(db, account_id, timestamp)
    if state[-1] is not None:
        raise ActivationError
    return state[:-1]


def account_payload(db, account_id, timestamp):
    row, period_start, period_end, _, _, charged, _, quota = account_limits(
        db, account_id, timestamp
    )
    return {
        "account": {
            "name": row["name"],
            "tag": row["tag"],
            "display_name": f"{row['name']} #{row['tag']}",
        },
        "subscription": {
            "used_bytes": charged // 10,
            "quota_bytes": quota,
            "period_start": datetime.datetime.fromtimestamp(
                period_start, BEIJING_TZ
            ).isoformat(),
            "period_end": datetime.datetime.fromtimestamp(
                period_end, BEIJING_TZ
            ).isoformat(),
        },
    }


def subscription_info(db_path, credential, timestamp=None):
    if not isinstance(credential, str) or not 1 <= len(credential) <= 512:
        raise ActivationError
    timestamp = now_ts() if timestamp is None else timestamp
    with closing(db_connect(db_path)) as db:
        row = db.execute(
            """SELECT d.account_id
                 FROM devices d
                WHERE d.credential_hash = ? AND d.enabled = 1""",
            (secret_hash(credential),),
        ).fetchone()
        if not row:
            raise ActivationError
        account, _, period_end, _, _, charged, _, quota = account_limits(
            db, row["account_id"], timestamp
        )
        return {
            "upload": 0,
            "download": charged // 10,
            "total": quota,
            "expire": account["expires_at"] or period_end,
        }


def subscription_nodes(db_path, timestamp=None):
    timestamp = now_ts() if timestamp is None else timestamp
    with closing(db_connect(db_path)) as db:
        maintenance = maintenance_enabled(db)
        nodes = []
        labels = set()
        for row in db.execute(
            """SELECT id, display_name, line_description, server_host,
                      port_start, port_end, sni, active, enabled, selectable,
                      config_version, last_seen_at, health_json
                 FROM nodes WHERE enabled = 1
             ORDER BY active DESC, priority, display_name, id"""
        ):
            if not row["port_start"] <= THIRD_PARTY_PORT <= row["port_end"]:
                continue
            if not node_availability(row, timestamp, maintenance)["available"]:
                continue
            rate = node_usage_rate(db, row["id"], timestamp)
            multiplier_tenths = 10 if rate is None else rate["multiplier_tenths"]
            line_description = public_line_description(
                row["line_description"], multiplier_tenths
            )
            label = row["display_name"]
            if line_description:
                label = f"{label} · {line_description}"
            if label in labels:
                label = f"{label} · {row['id']}"
            labels.add(label)
            nodes.append({**dict(row), "label": label})
    return nodes


def hysteria_uri(node, credential):
    host = node["server_host"]
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    auth = urllib.parse.quote(credential, safe="")
    query = urllib.parse.urlencode({"sni": node["sni"]})
    label = urllib.parse.quote(node["label"], safe="")
    return f"hysteria2://{auth}@{host}:{THIRD_PARTY_PORT}/?{query}#{label}"


def subscription_document(db_path, credential, timestamp=None, auto=False):
    timestamp = now_ts() if timestamp is None else timestamp
    info = subscription_info(db_path, credential, timestamp)
    nodes = subscription_nodes(db_path, timestamp)
    if not nodes:
        raise NodeUnavailable
    if auto:
        nodes = nodes[:1]
    return info, "\n".join(hysteria_uri(node, credential) for node in nodes)


def activate(db_path, master_key, cfg, data, timestamp=None):
    account_name, code, device_id, platform, client_version = validate_activation(data)
    registration = validate_registration(data)
    timestamp = now_ts() if timestamp is None else timestamp
    code_hash = secret_hash(code)
    credential = derive_credential(master_key, account_name, code, device_id, platform)
    db = db_connect(db_path)
    try:
        db.execute("BEGIN IMMEDIATE")
        require_minimum_client_version(db, platform, client_version)
        row = db.execute(
            """SELECT c.expires_at, c.used_at, c.device_id, c.account_id,
                      c.quota_bytes, a.name, a.tag, a.enabled AS account_enabled,
                      a.password_salt, a.password_hash, a.password_set_at
                 FROM activation_codes c
            LEFT JOIN accounts a ON a.id = c.account_id
                WHERE c.code_hash = ?""",
            (code_hash,),
        ).fetchone()
        if not row:
            raise ActivationError
        if row["used_at"] is not None:
            device = db.execute(
                "SELECT account_id, platform, credential_hash, enabled FROM devices WHERE id = ?",
                (device_id,),
            ).fetchone()
            expected_credential = credential if registration is None else registration[2]
            if (row["device_id"] != device_id or row["name"] != account_name
                    or not row["account_enabled"] or not device or not device["enabled"]
                    or device["account_id"] != row["account_id"] or device["platform"] != platform):
                raise ActivationError
            if not hmac.compare_digest(
                device["credential_hash"], secret_hash(expected_credential)
            ):
                raise ActivationError
            if registration is not None:
                tag, password, _ = registration
                if row["tag"] != tag:
                    raise ActivationError
                try:
                    candidate = password_digest(password, bytes(row["password_salt"]))
                    valid_password = hmac.compare_digest(
                        candidate, bytes(row["password_hash"])
                    )
                except TypeError:
                    valid_password = False
                if not valid_password:
                    raise ActivationError
                claimed = True
            account_id = row["account_id"]
            if client_version is not None:
                db.execute(
                    "UPDATE devices SET client_version = ? WHERE id = ?",
                    (client_version, device_id),
                )
        else:
            if row["expires_at"] <= timestamp:
                raise ActivationError
            if db.execute("SELECT 1 FROM devices WHERE id = ?", (device_id,)).fetchone():
                raise ActivationError
            if registration is None:
                if row["account_id"] is not None:
                    raise ActivationError
                tag = allocate_tag(db)
                account_id = db.execute(
                    """INSERT INTO accounts
                           (name, tag, account_uid, quota_bytes, enabled,
                            created_at, expires_at)
                         VALUES (?, ?, ?, ?, 1, ?, ?)""",
                    (account_name, tag, new_account_uid(db), row["quota_bytes"], timestamp,
                     timestamp + ACCOUNT_TERM_SECONDS),
                ).lastrowid
                device_credential = credential
                claimed = False
            else:
                tag, password, device_credential = registration
                if row["account_id"] is None:
                    if db.execute("SELECT 1 FROM accounts WHERE tag = ?", (tag,)).fetchone():
                        raise ActivationError
                    account_id = db.execute(
                        """INSERT INTO accounts
                               (name, tag, account_uid, quota_bytes, enabled,
                                created_at, expires_at)
                             VALUES (?, ?, ?, ?, 1, ?, ?)""",
                        (account_name, tag, new_account_uid(db), row["quota_bytes"], timestamp,
                         timestamp + ACCOUNT_TERM_SECONDS),
                    ).lastrowid
                else:
                    if (
                        not row["account_enabled"]
                        or row["name"] != account_name
                        or row["tag"] != tag
                        or any(row[column] is not None for column in (
                            "password_salt", "password_hash", "password_set_at"
                        ))
                    ):
                        raise ActivationError
                    account_id = row["account_id"]
                salt, digest = password_record(password)
                store_account_password(db, account_id, salt, digest, timestamp, True)
                claimed = True
            db.execute(
                """INSERT INTO devices
                       (id, account_id, platform, credential_hash, activated_at,
                        client_version)
                     VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    device_id, account_id, platform, secret_hash(device_credential), timestamp,
                    client_version,
                ),
            )
            changed = db.execute(
                """UPDATE activation_codes
                      SET account_id = ?, used_at = ?, device_id = ?
                    WHERE code_hash = ? AND used_at IS NULL""",
                (account_id, timestamp, device_id, code_hash),
            ).rowcount
            if changed != 1:
                raise ActivationError
        if registration is None:
            result = account_payload(db, account_id, timestamp)
        else:
            result = v2_session_result(db, account_id, device_id, timestamp, claimed)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    if registration is None:
        result["connection"] = {
            "server": cfg["server"],
            "auth": credential,
            "tls": {"sni": cfg["sni"]},
            "config_version": 2,
        }
    else:
        result["connection"]["auth"] = registration[2]
    return result


def authenticate(db_path, credential, timestamp=None):
    if not isinstance(credential, str) or not 1 <= len(credential) <= 512:
        return None
    timestamp = now_ts() if timestamp is None else timestamp
    digest = secret_hash(credential)
    db = db_connect(db_path)
    try:
        row = db.execute(
            """SELECT id, account_id FROM devices
                WHERE credential_hash = ? AND enabled = 1""",
            (digest,),
        ).fetchone()
        if not row:
            return None
        try:
            account_limits(db, row["account_id"], timestamp)
        except ActivationError:
            return None
        db.execute("UPDATE devices SET last_seen_at = ? WHERE id = ?", (timestamp, row["id"]))
        return row["id"]
    finally:
        db.close()


def profile(db_path, credential, timestamp=None):
    if not isinstance(credential, str) or not 1 <= len(credential) <= 512:
        raise ActivationError
    timestamp = now_ts() if timestamp is None else timestamp
    with closing(db_connect(db_path)) as db:
        row = db.execute(
            """SELECT d.account_id
                 FROM devices d
                WHERE d.credential_hash = ? AND d.enabled = 1""",
            (secret_hash(credential),),
        ).fetchone()
        if not row:
            raise ActivationError
        return account_payload(db, row["account_id"], timestamp)


def issue_account_session(db, account_id, device_id, timestamp):
    token = secrets.token_urlsafe(32)
    expires_at = timestamp + ACCOUNT_SESSION_SECONDS
    db.execute("DELETE FROM account_sessions WHERE expires_at <= ?", (timestamp,))
    db.execute(
        "INSERT INTO account_sessions VALUES (?, ?, ?, ?, ?)",
        (secret_hash(token), account_id, device_id, timestamp, expires_at),
    )
    # ponytail: two sessions cover reordered retries; clients single-flight beyond that.
    db.execute(
        """DELETE FROM account_sessions WHERE rowid IN (
             SELECT rowid FROM account_sessions WHERE device_id = ?
              ORDER BY created_at DESC, rowid DESC LIMIT -1 OFFSET 2
           )""",
        (device_id,),
    )
    return {
        "token": token,
        "expires_at": datetime.datetime.fromtimestamp(
            expires_at, BEIJING_TZ
        ).isoformat(),
    }


def account_session(db, token, timestamp):
    if not isinstance(token, str) or not TOKEN_RE.fullmatch(token):
        raise ActivationError
    row = db.execute(
        """SELECT s.account_id, s.device_id, s.expires_at, d.platform,
                  d.client_version,
                  d.enabled AS device_enabled,
                  a.enabled AS account_enabled
             FROM account_sessions s
             JOIN devices d ON d.id = s.device_id AND d.account_id = s.account_id
             JOIN accounts a ON a.id = s.account_id
            WHERE s.token_hash = ?""",
        (secret_hash(token),),
    ).fetchone()
    if (
        not row
        or row["expires_at"] <= timestamp
        or not row["device_enabled"]
        or not row["account_enabled"]
    ):
        raise ActivationError
    return row


def client_session(db, token, timestamp, client_version=None):
    row = account_session(db, token, timestamp)
    if client_version is not None and numeric_version(client_version) is None:
        raise ValueError("invalid client version")
    effective_version = (
        client_version if client_version is not None else row["client_version"]
    )
    require_minimum_client_version(db, row["platform"], effective_version)
    if client_version is not None:
        db.execute(
            "UPDATE devices SET client_version = ? WHERE id = ?",
            (client_version, row["device_id"]),
        )
    return row


def node_server_endpoint(node):
    host = node["server_host"]
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    ports = (
        str(node["port_start"])
        if node["port_start"] == node["port_end"]
        else f"{node['port_start']}-{node['port_end']}"
    )
    return f"{host}:{ports}"


def active_connection(db):
    node = db.execute(
        """SELECT id, server_host, port_start, port_end, sni, config_version
             FROM nodes WHERE active = 1 AND enabled = 1"""
    ).fetchone()
    if not node:
        raise RuntimeError("no active node")
    return node, {
        "node_id": node["id"],
        "server": node_server_endpoint(node),
        "tls": {"sni": node["sni"]},
        "config_version": node["config_version"],
    }


def v2_payload(db, account_id, device_id, timestamp):
    device = db.execute(
        "SELECT platform FROM devices WHERE id = ? AND account_id = ?",
        (device_id, account_id),
    ).fetchone()
    if not device:
        raise ActivationError
    (
        account, period_start, period_end, _, _, charged, _, quota, reason
    ) = account_billing_state(db, account_id, timestamp)
    node, connection = active_connection(db)
    db.execute(
        """UPDATE devices SET last_profile_at = ?, last_node_id = ?
             WHERE id = ? AND account_id = ?""",
        (timestamp, node["id"], device_id, account_id),
    )
    return {
        "account": {
            "name": account["name"],
            "tag": account["tag"],
            "display_name": f"{account['name']} #{account['tag']}",
            "expires_at": (
                None
                if account["expires_at"] is None
                else datetime.datetime.fromtimestamp(
                    account["expires_at"], BEIJING_TZ
                ).isoformat()
            ),
        },
        "subscription": {
            "used_bytes": charged // 10,
            "quota_bytes": quota,
            "period_start": datetime.datetime.fromtimestamp(
                period_start, BEIJING_TZ
            ).isoformat(),
            "period_end": datetime.datetime.fromtimestamp(
                period_end, BEIJING_TZ
            ).isoformat(),
        },
        "access": {"allowed": reason is None, "reason": reason},
        "device": {"id": device_id, "platform": device["platform"]},
        "connection": connection,
    }


def v2_session_result(db, account_id, device_id, timestamp, claimed, can_auto_claim=False):
    result = v2_payload(db, account_id, device_id, timestamp)
    result["session"] = issue_account_session(db, account_id, device_id, timestamp)
    result["migration"] = {
        "claimed": claimed,
        "can_auto_claim": can_auto_claim,
    }
    return result


def register_or_match_device(
    db, account_id, device_id, platform, client_version, device_auth, timestamp
):
    digest = secret_hash(device_auth)
    existing = db.execute(
        """SELECT account_id, platform, credential_hash, enabled
             FROM devices WHERE id = ?""",
        (device_id,),
    ).fetchone()
    if existing:
        if (
            existing["account_id"] != account_id
            or existing["platform"] != platform
            or not existing["enabled"]
            or not hmac.compare_digest(bytes(existing["credential_hash"]), digest)
        ):
            raise ActivationError
        db.execute(
            "UPDATE devices SET client_version = ? WHERE id = ?",
            (client_version, device_id),
        )
        return
    db.execute(
        """INSERT INTO devices
               (id, account_id, platform, credential_hash, enabled,
                activated_at, client_version)
             VALUES (?, ?, ?, ?, 1, ?, ?)""",
        (device_id, account_id, platform, digest, timestamp, client_version),
    )


def session_upgrade(db_path, credential, data, timestamp=None):
    if not isinstance(credential, str) or not 1 <= len(credential) <= 512:
        raise ActivationError
    device_id, platform, client_version, _ = validate_v2_device(data, False)
    timestamp = now_ts() if timestamp is None else timestamp
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            require_minimum_client_version(db, platform, client_version)
            row = db.execute(
                """SELECT d.id, d.account_id, d.platform, d.enabled,
                          a.enabled AS account_enabled, a.password_salt,
                          a.password_hash, a.password_set_at
                     FROM devices d JOIN accounts a ON a.id = d.account_id
                    WHERE d.credential_hash = ?""",
                (secret_hash(credential),),
            ).fetchone()
            if (
                not row
                or not row["enabled"]
                or not row["account_enabled"]
                or row["id"] != device_id
                or row["platform"] != platform
                or any(
                    row[column] is not None
                    for column in ("password_salt", "password_hash", "password_set_at")
                )
            ):
                raise ActivationError
            enabled_devices = db.execute(
                "SELECT COUNT(*) FROM devices WHERE account_id = ? AND enabled = 1",
                (row["account_id"],),
            ).fetchone()[0]
            db.execute(
                "UPDATE devices SET client_version = ? WHERE id = ?",
                (client_version, device_id),
            )
            result = v2_session_result(
                db,
                row["account_id"],
                device_id,
                timestamp,
                False,
                enabled_devices == 1 and platform in OFFICIAL_CLAIM_PLATFORMS,
            )
            db.commit()
            return result
        except Exception:
            db.rollback()
            raise


def account_claim(db_path, token, password, timestamp=None):
    password = validate_new_password(password)
    salt, digest = password_record(password)
    timestamp = now_ts() if timestamp is None else timestamp
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            row = client_session(db, token, timestamp)
            enabled_devices = db.execute(
                "SELECT COUNT(*) FROM devices WHERE account_id = ? AND enabled = 1",
                (row["account_id"],),
            ).fetchone()[0]
            if (
                enabled_devices != 1
                or row["platform"] not in OFFICIAL_CLAIM_PLATFORMS
            ):
                raise ActivationError
            store_account_password(
                db, row["account_id"], salt, digest, timestamp, True
            )
            result = v2_session_result(
                db, row["account_id"], row["device_id"], timestamp, True
            )
            db.commit()
            return result
        except Exception:
            db.rollback()
            raise


def migration_code_create(db_path, account_id, timestamp=None):
    timestamp = now_ts() if timestamp is None else timestamp
    code = secrets.token_urlsafe(18)
    with closing(db_connect(db_path)) as db:
        changed = db.execute(
            """INSERT INTO migration_codes
                   (code_hash, account_id, expires_at, used_at)
                 SELECT ?, id, ?, NULL FROM accounts
                  WHERE id = ? AND enabled = 1""",
            (secret_hash(code), timestamp + MIGRATION_CODE_SECONDS, account_id),
        ).rowcount
        if changed != 1:
            raise ValueError("account not found")
    return code


def migration_claim(db_path, data, timestamp=None):
    if not isinstance(data, dict):
        raise ActivationError
    name, tag = parse_identity(data.get("identity"))
    code = data.get("migration_code")
    password = data.get("password")
    password_material = None
    if password is not None:
        password = validate_new_password(password)
        password_material = password_record(password)
    if not isinstance(code, str) or not TOKEN_RE.fullmatch(code):
        raise ActivationError
    device_id, platform, client_version, device_auth = validate_v2_device(data, True)
    timestamp = now_ts() if timestamp is None else timestamp
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            require_minimum_client_version(db, platform, client_version)
            row = db.execute(
                """SELECT c.account_id, c.expires_at, c.used_at,
                          a.enabled, a.password_salt, a.password_hash,
                          a.password_set_at
                     FROM migration_codes c
                     JOIN accounts a ON a.id = c.account_id
                    WHERE c.code_hash = ? AND a.name = ? AND a.tag = ?""",
                (secret_hash(code), name, tag),
            ).fetchone()
            password_fields = (
                row["password_salt"], row["password_hash"], row["password_set_at"]
            ) if row else ()
            unclaimed = bool(row) and all(value is None for value in password_fields)
            claimed = bool(row) and all(value is not None for value in password_fields)
            if (
                not row
                or not row["enabled"]
                or not (unclaimed or claimed)
                or row["used_at"] is not None
                or row["expires_at"] <= timestamp
                or (unclaimed and password_material is None)
                or (claimed and password is not None)
            ):
                raise ActivationError
            register_or_match_device(
                db,
                row["account_id"],
                device_id,
                platform,
                client_version,
                device_auth,
                timestamp,
            )
            if db.execute(
                """UPDATE migration_codes SET used_at = ?
                     WHERE code_hash = ? AND used_at IS NULL""",
                (timestamp, secret_hash(code)),
            ).rowcount != 1:
                raise ActivationError
            if unclaimed:
                store_account_password(
                    db,
                    row["account_id"],
                    password_material[0],
                    password_material[1],
                    timestamp,
                    True,
                )
            result = v2_session_result(
                db, row["account_id"], device_id, timestamp, True
            )
            db.commit()
            return result
        except Exception:
            db.rollback()
            raise


def session_login(db_path, data, timestamp=None):
    if not isinstance(data, dict):
        raise ActivationError
    name, tag = parse_identity(data.get("identity"))
    password = data.get("password")
    device_id, platform, client_version, device_auth = validate_v2_device(data, True)
    credentials = account_password_credentials(db_path, name, tag, password)
    if credentials is None:
        raise ActivationError
    account_id, verified_hash = credentials
    timestamp = now_ts() if timestamp is None else timestamp
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            require_minimum_client_version(db, platform, client_version)
            current = db.execute(
                "SELECT enabled, password_hash FROM accounts WHERE id = ?",
                (account_id,),
            ).fetchone()
            if (
                not current
                or not current["enabled"]
                or current["password_hash"] is None
                or not hmac.compare_digest(
                    bytes(current["password_hash"]), verified_hash
                )
            ):
                raise ActivationError
            register_or_match_device(
                db,
                account_id,
                device_id,
                platform,
                client_version,
                device_auth,
                timestamp,
            )
            result = v2_session_result(db, account_id, device_id, timestamp, True)
            db.commit()
            return result
        except Exception:
            db.rollback()
            raise


def v2_profile(db_path, token, timestamp=None, client_version=None):
    timestamp = now_ts() if timestamp is None else timestamp
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            row = client_session(db, token, timestamp, client_version)
            result = v2_payload(db, row["account_id"], row["device_id"], timestamp)
            db.commit()
            return result
        except Exception:
            db.rollback()
            raise


def account_add(db_path, name, timestamp=None, quota_bytes=DEFAULT_QUOTA_BYTES):
    if not ACCOUNT_RE.fullmatch(name):
        raise ValueError("invalid account name")
    timestamp = now_ts() if timestamp is None else timestamp
    db = db_connect(db_path)
    try:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT id, enabled FROM accounts WHERE name = ? ORDER BY id LIMIT 1",
            (name,),
        ).fetchone()
        if row:
            if not row["enabled"]:
                next_auth_revision(db)
                db.execute(
                    """UPDATE accounts
                          SET enabled = 1, disabled_at = NULL,
                              disabled_revision = NULL
                        WHERE id = ?""",
                    (row["id"],),
                )
        else:
            db.execute(
                """INSERT INTO accounts
                       (name, tag, account_uid, quota_bytes, enabled, created_at)
                     VALUES (?, ?, ?, ?, 1, ?)""",
                (name, allocate_tag(db), new_account_uid(db), quota_bytes, timestamp),
            )
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def account_disable(db_path, name, timestamp=None):
    timestamp = now_ts() if timestamp is None else timestamp
    if not bounded_int(timestamp, 0, MAX_SQLITE_INTEGER):
        raise ValueError("invalid timestamp")
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            rows = list(db.execute(
                "SELECT id FROM accounts WHERE name = ? AND enabled = 1", (name,)
            ))
            if len(rows) != 1:
                raise ValueError("account not found")
            revision = next_auth_revision(db)
            db.execute(
                """UPDATE accounts
                      SET enabled = 0, disabled_at = ?, disabled_revision = ?
                    WHERE id = ?""",
                (timestamp, revision, rows[0]["id"]),
            )
            portal.invalidate(db, rows[0]["id"])
            db.commit()
        except Exception:
            db.rollback()
            raise


def account_delete(db_path, account_id, account_uid, runtime=None, timestamp=None):
    if (
        not bounded_int(account_id, 1, MAX_SQLITE_INTEGER)
        or not isinstance(account_uid, str)
        or not 1 <= len(account_uid) <= 128
        or timestamp is not None
        and not bounded_int(timestamp, 0, MAX_SQLITE_INTEGER)
    ):
        raise ValueError("account cannot be deleted")
    try:
        submitted_uid = hashlib.sha256(account_uid.encode("utf-8")).digest()
    except UnicodeError:
        raise ValueError("account cannot be deleted") from None
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            timestamp = now_ts() if timestamp is None else timestamp
            account = db.execute(
                """SELECT id, enabled, disabled_revision, account_uid
                     FROM accounts WHERE id = ?""",
                (account_id,),
            ).fetchone()
            if (
                not account
                or not isinstance(account["account_uid"], str)
                or not hmac.compare_digest(
                    hashlib.sha256(
                        account["account_uid"].encode("utf-8")
                    ).digest(),
                    submitted_uid,
                )
                or not account_delete_readiness(db, account, timestamp)["ready"]
            ):
                raise ValueError("account cannot be deleted")
            device_ids = [
                row["id"]
                for row in db.execute(
                    "SELECT id FROM devices WHERE account_id = ?", (account_id,)
                )
            ]
            revision = next_auth_revision(db)
            db.execute("DELETE FROM account_sessions WHERE account_id = ?", (account_id,))
            db.execute("DELETE FROM migration_codes WHERE account_id = ?", (account_id,))
            db.execute(
                """DELETE FROM activation_codes
                     WHERE account_id = ? OR device_id IN (
                       SELECT id FROM devices WHERE account_id = ?
                     )""",
                (account_id, account_id),
            )
            db.execute(
                """DELETE FROM usage_hourly WHERE device_id IN (
                       SELECT id FROM devices WHERE account_id = ?
                     )""",
                (account_id,),
            )
            db.execute(
                """DELETE FROM usage_hourly_nodes WHERE device_id IN (
                       SELECT id FROM devices WHERE account_id = ?
                     )""",
                (account_id,),
            )
            db.execute(
                """DELETE FROM legacy_stats_baseline WHERE device_id IN (
                       SELECT id FROM devices WHERE account_id = ?
                     )""",
                (account_id,),
            )
            db.execute("DELETE FROM usage_monthly WHERE account_id = ?", (account_id,))
            db.execute(
                "DELETE FROM domain_observations WHERE account_id = ?", (account_id,)
            )
            db.execute("DELETE FROM devices WHERE account_id = ?", (account_id,))
            if db.execute(
                "DELETE FROM accounts WHERE id = ?", (account_id,)
            ).rowcount != 1:
                raise sqlite3.IntegrityError("account delete failed")
            db.execute(
                """UPDATE node_events
                      SET response_status = 409,
                          response_body = ?
                    WHERE path = '/internal/v1/auth/snapshot'""",
                (b'{"error":"snapshot_superseded"}',),
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
    if runtime is not None:
        runtime.forget_devices(device_ids, revision)
    return {"account_id": account_id, "auth_revision": revision}


def account_cleanup_for_registration(
    db_path, account_id, account_uid, runtime=None, timestamp=None
):
    if (
        not bounded_int(account_id, 1, MAX_SQLITE_INTEGER)
        or not isinstance(account_uid, str)
        or not 1 <= len(account_uid) <= 128
    ):
        raise ValueError("account cannot be cleaned")
    timestamp = now_ts() if timestamp is None else timestamp
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            account = db.execute(
                """SELECT id, account_uid, quota_bytes
                     FROM accounts WHERE id = ?""",
                (account_id,),
            ).fetchone()
            if (
                not account
                or not hmac.compare_digest(account["account_uid"], account_uid)
            ):
                raise ValueError("account cannot be cleaned")
            device_ids = [
                row["id"] for row in db.execute(
                    "SELECT id FROM devices WHERE account_id = ?", (account_id,)
                )
            ]
            revision = next_auth_revision(db)
            portal.invalidate(db, account_id)
            db.execute("DELETE FROM portal_emails WHERE account_id = ?", (account_id,))
            db.execute("DELETE FROM portal_subscriptions WHERE account_id = ?", (account_id,))
            db.execute(
                """UPDATE accounts
                      SET enabled = 1, disabled_at = NULL, disabled_revision = NULL,
                          password_salt = NULL, password_hash = NULL,
                          password_set_at = NULL
                    WHERE id = ?""",
                (account_id,),
            )
            db.execute("UPDATE devices SET enabled = 0 WHERE account_id = ?", (account_id,))
            db.execute("DELETE FROM account_sessions WHERE account_id = ?", (account_id,))
            db.execute("DELETE FROM migration_codes WHERE account_id = ?", (account_id,))
            db.execute(
                "DELETE FROM activation_codes WHERE account_id = ? AND used_at IS NULL",
                (account_id,),
            )
            for _ in range(10):
                code = "hy2_" + secrets.token_urlsafe(12)
                try:
                    db.execute(
                        """INSERT INTO activation_codes
                               (code_hash, account_id, quota_bytes, expires_at)
                             VALUES (?, ?, ?, ?)""",
                        (
                            secret_hash(code), account_id, account["quota_bytes"],
                            timestamp + 24 * 3600,
                        ),
                    )
                    break
                except sqlite3.IntegrityError:
                    continue
            else:
                raise sqlite3.IntegrityError("unable to allocate activation code")
            db.execute(
                """UPDATE node_events
                      SET response_status = 409, response_body = ?
                    WHERE path = '/internal/v1/auth/snapshot'""",
                (b'{"error":"snapshot_superseded"}',),
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
    if runtime is not None:
        runtime.forget_devices(device_ids, revision)
    return {"code": code, "auth_revision": revision}


def code_create(
    db_path, ttl_hours=24, quota_bytes=DEFAULT_QUOTA_BYTES, timestamp=None, code=None
):
    timestamp = now_ts() if timestamp is None else timestamp
    code = secrets.token_urlsafe(18) if code is None else code
    if not isinstance(code, str) or not TOKEN_RE.fullmatch(code):
        raise ValueError("invalid activation code")
    if (not isinstance(ttl_hours, int) or not isinstance(quota_bytes, int)
            or not 1 <= ttl_hours <= 168
            or not 1024 ** 3 <= quota_bytes <= 10240 * 1024 ** 3):
        raise ValueError("invalid activation code limits")
    with closing(db_connect(db_path)) as db:
        try:
            db.execute(
                """INSERT INTO activation_codes
                       (code_hash, account_id, quota_bytes, expires_at)
                     VALUES (?, NULL, ?, ?)""",
                (secret_hash(code), quota_bytes, timestamp + ttl_hours * 3600),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError("activation code already exists") from exc
    return code


def account_topup(db_path, account_id, amount_bytes, timestamp=None):
    timestamp = now_ts() if timestamp is None else timestamp
    if not isinstance(account_id, int) or account_id < 1:
        raise ValueError("invalid account")
    if not 1024 ** 3 <= amount_bytes <= 10240 * 1024 ** 3:
        raise ValueError("invalid top-up amount")
    period_start, _ = month_bounds(timestamp)
    with closing(db_connect(db_path)) as db:
        changed = db.execute(
            """UPDATE accounts
                  SET bonus_bytes = CASE
                        WHEN bonus_period_start = ? THEN bonus_bytes + ? ELSE ? END,
                      bonus_period_start = ?
                WHERE id = ?""",
            (period_start, amount_bytes, amount_bytes, period_start, account_id),
        ).rowcount
        if changed != 1:
            raise ValueError("account not found")


def account_set_quota(db_path, account_id, quota_bytes):
    if (not isinstance(account_id, int) or account_id < 1
            or not 1024 ** 3 <= quota_bytes <= 10240 * 1024 ** 3):
        raise ValueError("invalid account quota")
    with closing(db_connect(db_path)) as db:
        if db.execute(
            "UPDATE accounts SET quota_bytes = ? WHERE id = ?",
            (quota_bytes, account_id),
        ).rowcount != 1:
            raise ValueError("account not found")


def account_set_expiry(db_path, account_id, expires_at):
    if (not isinstance(account_id, int) or account_id < 1
            or not isinstance(expires_at, int) or expires_at < 1):
        raise ValueError("invalid account expiry")
    with closing(db_connect(db_path)) as db:
        if db.execute(
            "UPDATE accounts SET expires_at = ? WHERE id = ?",
            (expires_at, account_id),
        ).rowcount != 1:
            raise ValueError("account not found")


def credential_import(db_path, account, device_id, platform, credential, timestamp=None):
    if not TOKEN_RE.fullmatch(device_id) or not 1 <= len(credential) <= 512:
        raise ValueError("invalid device or credential")
    timestamp = now_ts() if timestamp is None else timestamp
    digest = secret_hash(credential)
    db = db_connect(db_path)
    try:
        db.execute("BEGIN IMMEDIATE")
        rows = list(db.execute(
            "SELECT id FROM accounts WHERE name = ? AND enabled = 1", (account,)
        ))
        if len(rows) != 1:
            raise ValueError("enabled account not found")
        row = rows[0]
        existing = db.execute(
            "SELECT credential_hash FROM devices WHERE id = ?", (device_id,)
        ).fetchone()
        if existing:
            if not hmac.compare_digest(existing["credential_hash"], digest):
                raise ValueError("device already has another credential")
        else:
            db.execute(
                """INSERT INTO devices
                       (id, account_id, platform, credential_hash, activated_at)
                     VALUES (?, ?, ?, ?, ?)""",
                (device_id, row["id"], platform, digest, timestamp),
            )
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def device_revoke(db_path, device_id):
    with closing(db_connect(db_path)) as db:
        row = db.execute("SELECT account_id FROM devices WHERE id = ?", (device_id,)).fetchone()
        if not row:
            raise ValueError("device not found")
        db.execute("UPDATE devices SET enabled = 0 WHERE id = ?", (device_id,))
        return row["account_id"]


def _record_stats(
    db, traffic, online, timestamp, interval, policy_timestamp=None,
    usage_multiplier_tenths=10, node_id=None,
):
    policy_timestamp = timestamp if policy_timestamp is None else policy_timestamp
    if not bounded_int(usage_multiplier_tenths, 1, 1000):
        raise ValueError("invalid usage multiplier")
    if node_id is not None and (
        not isinstance(node_id, str) or not NODE_ID_RE.fullmatch(node_id)
    ):
        raise ValueError("invalid node id")
    hour = timestamp - timestamp % 3600
    hourly_current = hour >= hourly_keep_from(policy_timestamp)
    period_start, _ = month_bounds(timestamp)
    policy_period_start, _ = month_bounds(policy_timestamp)
    keep_from, _ = month_bounds(period_start - 1)
    known = {
        row["id"]: row["account_id"]
        for row in db.execute("SELECT id, account_id FROM devices")
    }
    entries = []
    monthly_deltas = {}
    for device_id, values in traffic.items():
        if device_id not in known or not isinstance(values, dict):
            continue
        tx = values.get("tx", 0)
        rx = values.get("rx", 0)
        if not isinstance(tx, int) or not isinstance(rx, int) or tx < 0 or rx < 0:
            continue
        raw = tx + rx
        charged = raw * usage_multiplier_tenths
        if raw > MAX_SQLITE_INTEGER or charged > MAX_SQLITE_INTEGER:
            raise ValueError("traffic usage is too large")
        if hourly_current:
            current = db.execute(
                "SELECT tx, rx FROM usage_hourly WHERE device_id = ? AND hour = ?",
                (device_id, hour),
            ).fetchone()
            if current and (
                current["tx"] > MAX_SQLITE_INTEGER - tx
                or current["rx"] > MAX_SQLITE_INTEGER - rx
            ):
                raise ValueError("traffic usage is too large")
        account_id = known[device_id]
        accumulated = monthly_deltas.setdefault(account_id, [0, 0, 0])
        accumulated[0] += tx
        accumulated[1] += rx
        accumulated[2] += charged
        if any(value > MAX_SQLITE_INTEGER for value in accumulated):
            raise ValueError("traffic usage is too large")
        entries.append((device_id, account_id, tx, rx, charged))
    for account_id, delta in monthly_deltas.items():
        current = db.execute(
            """SELECT tx, rx, charged_decibytes FROM usage_monthly
                 WHERE account_id = ? AND period_start = ?""",
            (account_id, period_start),
        ).fetchone()
        if current and any(
            current[name] > MAX_SQLITE_INTEGER - value
            for name, value in zip(("tx", "rx", "charged_decibytes"), delta)
        ):
            raise ValueError("traffic usage is too large")
    for device_id, account_id, tx, rx, charged in entries:
        if hourly_current:
            db.execute(
                """INSERT INTO usage_hourly (device_id, hour, tx, rx)
                     VALUES (?, ?, ?, ?)
                     ON CONFLICT(device_id, hour) DO UPDATE SET
                       tx = tx + excluded.tx,
                       rx = rx + excluded.rx""",
                (device_id, hour, tx, rx),
            )
            if node_id is not None:
                db.execute(
                    """INSERT INTO usage_hourly_nodes
                               (device_id, node_id, hour, tx, rx)
                         VALUES (?, ?, ?, ?, ?)
                         ON CONFLICT(device_id, node_id, hour) DO UPDATE SET
                           tx = tx + excluded.tx,
                           rx = rx + excluded.rx""",
                    (device_id, node_id, hour, tx, rx),
                )
        db.execute(
            """INSERT INTO usage_monthly
                       (account_id, period_start, tx, rx, charged_decibytes)
                 VALUES (?, ?, ?, ?, ?)
                 ON CONFLICT(account_id, period_start) DO UPDATE SET
                   tx = tx + excluded.tx,
                   rx = rx + excluded.rx,
                   charged_decibytes =
                     charged_decibytes + excluded.charged_decibytes""",
            (account_id, period_start, tx, rx, charged),
        )
    for device_id, count in online.items():
        if device_id not in known or not isinstance(count, int) or count <= 0:
            continue
        if hourly_current:
            db.execute(
                """INSERT INTO usage_hourly (device_id, hour, online_seconds)
                     VALUES (?, ?, ?)
                     ON CONFLICT(device_id, hour) DO UPDATE SET
                       online_seconds = online_seconds + excluded.online_seconds""",
                (device_id, hour, interval),
            )
            if node_id is not None:
                db.execute(
                    """INSERT INTO usage_hourly_nodes
                               (device_id, node_id, hour, online_seconds)
                         VALUES (?, ?, ?, ?)
                         ON CONFLICT(device_id, node_id, hour) DO UPDATE SET
                           online_seconds = online_seconds + excluded.online_seconds""",
                    (device_id, node_id, hour, interval),
                )
        db.execute(
            """UPDATE devices SET last_seen_at = CASE
                   WHEN last_seen_at IS NULL OR last_seen_at < ? THEN ? ELSE last_seen_at END
                 WHERE id = ?""",
            (timestamp, timestamp, device_id),
        )
    db.execute(
        "DELETE FROM usage_hourly WHERE hour < ?",
        (hourly_keep_from(policy_timestamp),),
    )
    db.execute(
        "DELETE FROM usage_hourly_nodes WHERE hour < ?",
        (hourly_keep_from(policy_timestamp),),
    )
    db.execute("DELETE FROM usage_monthly WHERE period_start < ?", (keep_from,))
    previous = meta_value(db, "last_stats_at")
    try:
        timestamp_for_meta = max(timestamp, int(previous))
    except (TypeError, ValueError):
        timestamp_for_meta = timestamp
    set_meta(db, "last_stats_at", timestamp_for_meta)
    online_devices = {
        device_id
        for device_id, count in online.items()
        if isinstance(count, int) and count > 0
    }
    blocked = [
        row["id"]
        for row in db.execute(
            """SELECT d.id
                 FROM devices d
                 JOIN accounts a ON a.id = d.account_id
            LEFT JOIN usage_monthly u
                   ON u.account_id = a.id AND u.period_start = ?
                WHERE d.enabled = 0 OR a.enabled = 0
                   OR (a.expires_at IS NOT NULL AND a.expires_at <= ?)
                   OR COALESCE(u.charged_decibytes, 0) >=
                      (a.quota_bytes + CASE
                        WHEN a.bonus_period_start = ? THEN a.bonus_bytes ELSE 0 END)
                      * 10""",
            (policy_period_start, policy_timestamp, policy_period_start),
        )
        if row["id"] in online_devices
    ]
    return blocked


def record_stats(db_path, traffic, online, timestamp=None, interval=60):
    timestamp = now_ts() if timestamp is None else timestamp
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            blocked = _record_stats(db, traffic, online, timestamp, interval)
            db.commit()
            return blocked
        except Exception:
            db.rollback()
            raise


def validate_legacy_counter_map(value):
    if not isinstance(value, dict) or len(value) > 4096:
        raise ValueError("invalid legacy Stats handoff counters")
    cleaned = {}
    for device_id, counters in value.items():
        if (
            not isinstance(device_id, str)
            or not TOKEN_RE.fullmatch(device_id)
            or not isinstance(counters, dict)
            or set(counters) != {"tx", "rx"}
            or any(
                not bounded_int(counters[name], 0, (1 << 63) - 1)
                for name in ("tx", "rx")
            )
        ):
            raise ValueError("invalid legacy Stats handoff counters")
        cleaned[device_id] = {"tx": counters["tx"], "rx": counters["rx"]}
    return cleaned


def record_legacy_stats_sample(
    db_path, traffic, online, handoff_token=None, handoff_traffic=None,
    timestamp=None, interval=60, handoff_usage=None, handoff_sequence=None,
    handoff_identity=None, current_identity=None,
):
    if handoff_token is None:
        if any(value is not None for value in (
            handoff_traffic, handoff_usage, handoff_sequence, handoff_identity
        )):
            raise ValueError("handoff counters require a token")
    elif not re.fullmatch(r"[0-9a-f]{32}", handoff_token):
        raise ValueError("invalid legacy Stats handoff token")
    if handoff_usage is not None and handoff_traffic is None:
        raise ValueError("handoff usage requires handoff traffic")
    if (handoff_sequence is None) != (handoff_identity is None):
        raise ValueError("incomplete legacy Stats handoff generation")
    if handoff_sequence is not None and (
        handoff_traffic is None
        or handoff_usage is None
        or not bounded_int(handoff_sequence, 0, (1 << 63) - 1)
    ):
        raise ValueError("invalid legacy Stats handoff sequence")
    if handoff_traffic is not None:
        handoff_traffic = validate_legacy_counter_map(handoff_traffic)
    if handoff_usage is not None:
        handoff_usage = validate_legacy_counter_map(handoff_usage)
    if handoff_identity is not None:
        handoff_identity = validate_hysteria_identity(handoff_identity)
    if current_identity is not None:
        current_identity = validate_hysteria_identity(current_identity)
    if handoff_identity is not None and current_identity is None:
        raise ValueError("handoff generation requires current identity")
    timestamp = now_ts() if timestamp is None else timestamp
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            known = {
                row["id"] for row in db.execute("SELECT id FROM devices")
            }
            cleaned = {}
            for device_id, counters in traffic.items():
                if device_id not in known:
                    continue
                if not isinstance(counters, dict):
                    raise ValueError("invalid Stats traffic sample")
                tx, rx = counters.get("tx"), counters.get("rx")
                if not all(
                    bounded_int(value, 0, (1 << 63) - 1) for value in (tx, rx)
                ):
                    raise ValueError("invalid Stats traffic sample")
                cleaned[device_id] = {"tx": tx, "rx": rx}
            baseline = {
                row["device_id"]: {"tx": row["tx"], "rx": row["rx"]}
                for row in db.execute(
                    "SELECT device_id, tx, rx FROM legacy_stats_baseline"
                )
            }
            stored_identity = None
            raw_identity = meta_value(db, LEGACY_STATS_HYSTERIA_IDENTITY_META)
            if raw_identity is not None:
                try:
                    stored_identity = validate_hysteria_identity(
                        json.loads(raw_identity)
                    )
                except (TypeError, ValueError, json.JSONDecodeError):
                    raise ValueError(
                        "invalid persisted legacy Stats Hysteria identity"
                    ) from None
            billed = {}
            pending_handoff = (
                handoff_token is not None
                and meta_value(db, LEGACY_STATS_DISCARD_META) != handoff_token
            )
            if pending_handoff and any(
                device_id not in known
                for device_id in set(handoff_traffic or {}) | set(handoff_usage or {})
            ):
                raise ValueError("legacy Stats handoff contains an unknown device")
            previous_traffic = handoff_traffic if pending_handoff else baseline
            if pending_handoff and handoff_usage is not None:
                billed = {
                    device_id: {"tx": counters["tx"], "rx": counters["rx"]}
                    for device_id, counters in handoff_usage.items()
                    if counters["tx"] or counters["rx"]
                }
            generation_changed = False
            if current_identity is not None:
                previous_identity = (
                    handoff_identity
                    if pending_handoff and handoff_identity is not None
                    else stored_identity
                )
                generation_changed = (
                    previous_identity is not None
                    and previous_identity != current_identity
                )
            if previous_traffic is not None:
                for device_id, counters in cleaned.items():
                    previous = previous_traffic.get(device_id)
                    if generation_changed or previous is None or (
                        counters["tx"] < previous["tx"]
                        or counters["rx"] < previous["rx"]
                    ):
                        residual = counters
                    else:
                        residual = {
                            "tx": counters["tx"] - previous["tx"],
                            "rx": counters["rx"] - previous["rx"],
                        }
                    if residual["tx"] or residual["rx"]:
                        accumulated = billed.get(device_id, {"tx": 0, "rx": 0})
                        combined = {
                            "tx": accumulated["tx"] + residual["tx"],
                            "rx": accumulated["rx"] + residual["rx"],
                        }
                        if any(value > (1 << 63) - 1 for value in combined.values()):
                            raise ValueError("legacy Stats handoff usage is too large")
                        billed[device_id] = combined
            blocked = _record_stats(
                db, billed, {} if pending_handoff else online,
                timestamp, interval,
            )
            next_baseline = dict(cleaned)
            if (
                pending_handoff
                and handoff_traffic is not None
                and not generation_changed
            ):
                next_baseline.update(
                    {
                        device_id: counters
                        for device_id, counters in handoff_traffic.items()
                        if device_id in known and device_id not in cleaned
                    }
                )
            db.executemany(
                """INSERT INTO legacy_stats_baseline (device_id, tx, rx)
                     VALUES (?, ?, ?)
                     ON CONFLICT(device_id) DO UPDATE SET
                       tx = excluded.tx, rx = excluded.rx""",
                (
                    (device_id, counters["tx"], counters["rx"])
                    for device_id, counters in next_baseline.items()
                ),
            )
            db.executemany(
                "DELETE FROM legacy_stats_baseline WHERE device_id = ?",
                (
                    (device_id,) for device_id in baseline
                    if device_id not in next_baseline
                ),
            )
            if current_identity is not None:
                set_meta(
                    db,
                    LEGACY_STATS_HYSTERIA_IDENTITY_META,
                    json.dumps(
                        current_identity, separators=(",", ":"), sort_keys=True
                    ),
                )
            if pending_handoff:
                set_meta(db, LEGACY_STATS_DISCARD_META, handoff_token)
            db.commit()
            return blocked, cleaned
        except Exception:
            db.rollback()
            raise


def normalize_hostname(address):
    if not isinstance(address, str) or not address or len(address) > 512:
        return None
    value = address.strip()
    if not value or "://" in value or any(mark in value for mark in "/?#@"):
        return None
    if value.startswith("["):
        return None
    elif value.count(":") == 1:
        host, port = value.rsplit(":", 1)
        if not port.isdigit() or not 1 <= int(port) <= 65535:
            return None
    elif ":" in value:
        host = value
    else:
        host = value
    host = host.rstrip(".").lower()
    try:
        encoded = host.encode("ascii")
    except UnicodeEncodeError:
        return None
    if not encoded or len(encoded) > 253:
        return None
    try:
        ipaddress.ip_address(host)
        return None
    except ValueError:
        pass
    labels = host.split(".")
    if all(label.isdigit() for label in labels):
        return None
    if any(not HOST_LABEL_RE.fullmatch(label) for label in labels):
        return None
    return host


def stream_hostname(stream):
    if not isinstance(stream, dict):
        return None
    return normalize_hostname(stream.get("hooked_req_addr")) or normalize_hostname(
        stream.get("req_addr")
    )


def cleanup_domain_observations(db_path, timestamp=None):
    timestamp = now_ts() if timestamp is None else timestamp
    with closing(db_connect(db_path)) as db:
        db.execute(
            "DELETE FROM domain_observations WHERE bucket_start < ?",
            (timestamp - DOMAIN_RETENTION_SECONDS,),
        )


def cleanup_retained_data(db_path, timestamp=None):
    timestamp = now_ts() if timestamp is None else timestamp
    period_start, _ = month_bounds(timestamp)
    keep_month, _ = month_bounds(period_start - 1)
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "DELETE FROM domain_observations WHERE bucket_start < ?",
            (timestamp - DOMAIN_RETENTION_SECONDS,),
        )
        db.execute(
            "DELETE FROM usage_hourly WHERE hour < ?", (hourly_keep_from(timestamp),)
        )
        db.execute(
            "DELETE FROM usage_hourly_nodes WHERE hour < ?",
            (hourly_keep_from(timestamp),),
        )
        db.execute("DELETE FROM usage_monthly WHERE period_start < ?", (keep_month,))
        db.execute(
            """DELETE FROM node_events AS old
                 WHERE old.received_at < ? AND old.sequence < (
                   SELECT MAX(new.sequence) FROM node_events AS new
                    WHERE new.node_id = old.node_id
                      AND new.instance_id = old.instance_id
                 )""",
            (timestamp - NODE_EVENT_RETENTION_SECONDS,),
        )
        db.commit()


def record_domain_snapshot(db_path, payload, elapsed_seconds, timestamp=None):
    timestamp = now_ts() if timestamp is None else timestamp
    if not isinstance(payload, dict) or not isinstance(payload.get("streams"), list):
        raise ValueError("invalid stream snapshot")
    try:
        elapsed = min(10, max(0, int(float(elapsed_seconds) + 0.5)))
    except (TypeError, ValueError, OverflowError):
        raise ValueError("invalid sample interval") from None
    bucket_start = timestamp - timestamp % 300
    db = db_connect(db_path)
    try:
        db.execute("BEGIN IMMEDIATE")
        known = {
            row["id"]: row["account_id"]
            for row in db.execute("SELECT id, account_id FROM devices")
        }
        observations = {}
        for stream in payload["streams"]:
            if not isinstance(stream, dict):
                continue
            account_id = known.get(stream.get("auth"))
            hostname = stream_hostname(stream)
            if account_id is not None and hostname:
                observations.setdefault(account_id, set()).add(hostname)
        if elapsed:
            for account_id, hostnames in observations.items():
                existing = {
                    (row["node_id"], row["hostname"])
                    for row in db.execute(
                        """SELECT node_id, hostname FROM domain_observations
                            WHERE account_id = ? AND bucket_start = ?""",
                        (account_id, bucket_start),
                    )
                }
                capacity = max(0, DOMAIN_BUCKET_HOST_LIMIT - len(existing))
                candidates = {("", hostname) for hostname in hostnames}
                selected = (candidates & existing) | set(
                    sorted(candidates - existing)[:capacity]
                )
                for node_id, hostname in selected:
                    db.execute(
                        """INSERT INTO domain_observations
                               (account_id, bucket_start, node_id, hostname, observed_seconds)
                             VALUES (?, ?, ?, ?, ?)
                             ON CONFLICT(account_id, bucket_start, node_id, hostname) DO UPDATE SET
                               observed_seconds = observed_seconds + excluded.observed_seconds""",
                        (account_id, bucket_start, node_id, hostname, elapsed),
                    )
        set_meta(db, "last_domain_stats_at", timestamp)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def domain_observation_loop(cfg, stop_event):
    secret = None
    previous_success = None
    last_error_log = -300.0
    while not stop_event.is_set():
        try:
            cleanup_domain_observations(cfg["db"])
            if secret is None:
                with open(cfg["stats_secret"], "r", encoding="utf-8") as f:
                    secret = f.read().strip()
            payload = fetch_json(cfg["stats_url"], "/dump/streams", secret)
            current = time.monotonic()
            elapsed = 0 if previous_success is None else current - previous_success
            record_domain_snapshot(cfg["db"], payload, elapsed)
            previous_success = current
        except Exception as exc:
            previous_success = None
            secret = None
            current = time.monotonic()
            if current - last_error_log >= 300:
                print(
                    f"domain observation unavailable ({type(exc).__name__})",
                    file=sys.stderr,
                    flush=True,
                )
                last_error_log = current
        stop_event.wait(5)


def fetch_json(base_url, path, secret):
    request = urllib.request.Request(
        base_url.rstrip("/") + path,
        headers={"Authorization": secret, "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        if response.status != 200:
            raise OSError("stats API returned non-200")
        return json.load(response)


class NodeRuntimeState:
    def __init__(self):
        self.lock = threading.Lock()
        self.connections = {}
        self.minimum_connection_revision = 0

    def update_connections(
        self, node_id, observed_at, devices, received_at, revision
    ):
        with self.lock:
            if revision < self.minimum_connection_revision:
                return
            current = self.connections.get(node_id)
            if current is None or revision > current["revision"] or (
                revision == current["revision"]
                and observed_at >= current["observed_at"]
            ):
                self.connections[node_id] = {
                    "observed_at": observed_at,
                    "received_at": received_at,
                    "revision": revision,
                    "devices": dict(devices),
                }

    def clear_connections(self, node_id, observed_at, revision):
        with self.lock:
            if revision < self.minimum_connection_revision:
                return
            current = self.connections.get(node_id)
            if (
                current is None
                or revision > current["revision"]
                or revision == current["revision"]
                and observed_at >= current["observed_at"]
            ):
                self.connections.pop(node_id, None)

    def forget_devices(self, device_ids, revision):
        with self.lock:
            self.minimum_connection_revision = max(
                self.minimum_connection_revision, revision
            )
            for current in self.connections.values():
                if current["revision"] < revision:
                    for device_id in device_ids:
                        current["devices"].pop(device_id, None)

    def account_connections(self, expected_nodes, device_ids, timestamp):
        with self.lock:
            connections = set()
            for node_id, details in expected_nodes.items():
                heartbeat_times = details["heartbeat_times"]
                current = self.connections.get(node_id)
                if current is None or not all(
                    bounded_int(
                        value,
                        timestamp - NODE_HEARTBEAT_FRESH_SECONDS,
                        timestamp + 60,
                    )
                    for value in (
                        *heartbeat_times,
                        current["observed_at"],
                        current["received_at"],
                    )
                ):
                    raise ConnectionsIncomplete
                connections.update(
                    (node_id, details["node_name"], hostname)
                    for device_id in device_ids
                    for hostname in current["devices"].get(device_id, ())
                )
        ordered = sorted(connections)
        return [
            {"node_id": node_id, "node_name": node_name, "hostname": hostname}
            for node_id, node_name, hostname in ordered[:DOMAIN_BUCKET_HOST_LIMIT]
        ], len(ordered) > DOMAIN_BUCKET_HOST_LIMIT

    def account_hostnames(self, expected_nodes, device_ids, timestamp):
        detailed = {
            node_id: {"node_name": node_id, "heartbeat_times": heartbeat_times}
            for node_id, heartbeat_times in expected_nodes.items()
        }
        connections, _ = self.account_connections(detailed, device_ids, timestamp)
        ordered = sorted({item["hostname"] for item in connections})
        return ordered[:DOMAIN_BUCKET_HOST_LIMIT], len(ordered) > DOMAIN_BUCKET_HOST_LIMIT


def current_account_connections(
    db_path, cfg, account_id, runtime=None, include_nodes=False
):
    with closing(db_connect(db_path)) as db:
        if not db.execute(
            "SELECT 1 FROM accounts WHERE id = ?", (account_id,)
        ).fetchone():
            return None
        device_ids = {
            row["id"]
            for row in db.execute(
                "SELECT id FROM devices WHERE account_id = ?", (account_id,)
            )
        }
    if not device_ids:
        return [], False
    if runtime is not None:
        with closing(db_connect(db_path)) as db:
            rows = list(db.execute(
                """SELECT id, display_name, last_seen_at, health_json
                     FROM nodes WHERE enabled = 1"""
            ))
        timestamp = now_ts()
        expected_nodes = {}
        for row in rows:
            try:
                agent = json.loads(row["health_json"] or "{}").get("agent")
            except (AttributeError, TypeError, ValueError, json.JSONDecodeError):
                continue
            if isinstance(agent, dict) and agent.get("mode") == "active":
                expected_nodes[row["id"]] = {
                    "node_name": row["display_name"],
                    "heartbeat_times": (row["last_seen_at"], agent.get("checked_at")),
                }
        if include_nodes:
            return runtime.account_connections(expected_nodes, device_ids, timestamp)
        return runtime.account_hostnames(
            {
                node_id: details["heartbeat_times"]
                for node_id, details in expected_nodes.items()
            },
            device_ids,
            timestamp,
        )
    with open(cfg["stats_secret"], "r", encoding="utf-8") as source:
        secret = source.read().strip()
    payload = fetch_json(cfg["stats_url"], "/dump/streams", secret)
    if not isinstance(payload, dict) or not isinstance(payload.get("streams"), list):
        raise OSError("invalid stream snapshot")
    hostnames = {
        hostname
        for stream in payload["streams"]
        if isinstance(stream, dict) and stream.get("auth") in device_ids
        if (hostname := stream_hostname(stream))
    }
    ordered = sorted(hostnames)
    if include_nodes:
        return [
            {"node_id": "", "node_name": "未知 / 历史数据", "hostname": hostname}
            for hostname in ordered[:DOMAIN_BUCKET_HOST_LIMIT]
        ], len(ordered) > DOMAIN_BUCKET_HOST_LIMIT
    return ordered[:DOMAIN_BUCKET_HOST_LIMIT], len(ordered) > DOMAIN_BUCKET_HOST_LIMIT


def bounded_int(value, minimum, maximum):
    return type(value) is int and minimum <= value <= maximum


def validate_hysteria_identity(value):
    if (
        not isinstance(value, dict)
        or set(value) != {"boot_id", "pid", "start_ticks"}
        or not isinstance(value["boot_id"], str)
        or not BOOT_ID_RE.fullmatch(value["boot_id"])
        or not bounded_int(value["pid"], 1, (1 << 31) - 1)
        or not bounded_int(value["start_ticks"], 1, (1 << 63) - 1)
    ):
        raise ValueError("invalid Hysteria process identity")
    return {
        "boot_id": value["boot_id"],
        "pid": value["pid"],
        "start_ticks": value["start_ticks"],
    }


def read_proc_file(path, limit):
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(
        os, "O_NOFOLLOW", 0
    )
    descriptor = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError("invalid proc file")
        raw = os.read(descriptor, limit + 1)
    finally:
        os.close(descriptor)
    if not raw or len(raw) > limit:
        raise OSError("invalid proc file")
    return raw


def read_hysteria_identity(pid, proc_root="/proc"):
    if not bounded_int(pid, 1, (1 << 31) - 1):
        raise ValueError("invalid Hysteria pid")
    try:
        boot_id = read_proc_file(
            os.path.join(proc_root, "sys", "kernel", "random", "boot_id"), 64
        ).decode("ascii").strip()
    except UnicodeError:
        raise OSError("invalid boot identity") from None
    raw = read_proc_file(os.path.join(proc_root, str(pid), "stat"), 4096).strip()
    prefix = str(pid).encode("ascii") + b" ("
    closing_parenthesis = raw.rfind(b") ")
    if not BOOT_ID_RE.fullmatch(boot_id) or not raw.startswith(prefix) or (
        closing_parenthesis < len(prefix)
    ):
        raise OSError("invalid Hysteria process identity")
    fields = raw[closing_parenthesis + 2:].split()
    if (
        len(fields) < 20
        or len(fields[0]) != 1
        or fields[0] in {b"Z", b"X", b"x"}
        or not fields[19].isascii()
        or not fields[19].isdigit()
    ):
        raise OSError("invalid Hysteria process identity")
    identity = {
        "boot_id": boot_id,
        "pid": pid,
        "start_ticks": int(fields[19]),
    }
    try:
        return validate_hysteria_identity(identity)
    except ValueError:
        raise OSError("invalid Hysteria process identity") from None


def read_hysteria_main_pid():
    try:
        result = subprocess.run(
            [
                "/usr/bin/systemctl", "show", "--property=MainPID", "--value",
                HYSTERIA_SERVICE,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        raise OSError("cannot read Hysteria MainPID") from None
    value = result.stdout.strip()
    if (
        result.returncode != 0
        or not value.isascii()
        or not value.isdigit()
        or value.startswith(b"0")
    ):
        raise OSError("invalid Hysteria MainPID")
    pid = int(value)
    if not bounded_int(pid, 1, (1 << 31) - 1):
        raise OSError("invalid Hysteria MainPID")
    return pid


def current_hysteria_identity():
    pid = read_hysteria_main_pid()
    identity = read_hysteria_identity(pid)
    if read_hysteria_main_pid() != pid:
        raise OSError("Hysteria process changed while reading identity")
    return identity


def fetch_legacy_stats_sample(cfg, secret, identity_reader=None):
    identity_reader = current_hysteria_identity if identity_reader is None else (
        identity_reader
    )
    before = validate_hysteria_identity(identity_reader())
    traffic = fetch_json(cfg["stats_url"], "/traffic", secret)
    online = fetch_json(cfg["stats_url"], "/online", secret)
    after = validate_hysteria_identity(identity_reader())
    if before != after:
        raise OSError("Hysteria process changed during Stats sample")
    if not isinstance(traffic, dict) or not isinstance(online, dict):
        raise OSError("invalid Stats response")
    return traffic, online, before


def node_auth_snapshot(db, node_id, timestamp):
    period_start, _ = month_bounds(timestamp)
    node = db.execute(
        """SELECT config_version, probe_credential_hash, probe_device_id
             FROM nodes WHERE id = ? AND enabled = 1""",
        (node_id,),
    ).fetchone()
    if not node:
        raise NodeAuthError
    devices = []
    for row in db.execute(
        """SELECT d.id, d.platform, d.client_version, d.credential_hash,
                   d.enabled AS device_enabled,
                  a.enabled AS account_enabled, a.expires_at, a.quota_bytes,
                  a.bonus_period_start, a.bonus_bytes,
                  COALESCE(u.charged_decibytes, 0) AS charged_decibytes
             FROM devices d JOIN accounts a ON a.id = d.account_id
        LEFT JOIN usage_monthly u
               ON u.account_id = a.id AND u.period_start = ?
         ORDER BY d.id""",
        (period_start,),
    ):
        quota = row["quota_bytes"] + (
            row["bonus_bytes"] if row["bonus_period_start"] == period_start else 0
        )
        minimum = minimum_client_version(db, row["platform"])
        if not row["device_enabled"] or not row["account_enabled"]:
            status = "disabled"
        elif minimum is not None and (
            numeric_version(row["client_version"]) is None
            or numeric_version(row["client_version"]) < numeric_version(minimum)
        ):
            status = "disabled"
        elif row["expires_at"] is not None and row["expires_at"] <= timestamp:
            status = "expired"
        elif row["charged_decibytes"] >= quota * 10:
            status = "quota_exhausted"
        else:
            status = "allowed"
        devices.append(
            {
                "device_id": row["id"],
                "credential_sha256": bytes(row["credential_hash"]).hex(),
                "status": status,
                "expires_at": row["expires_at"],
                "probe": False,
            }
        )
    if node["probe_credential_hash"] is not None:
        devices.append(
            {
                "device_id": node["probe_device_id"],
                "credential_sha256": bytes(node["probe_credential_hash"]).hex(),
                "status": "allowed",
                "expires_at": None,
                "probe": True,
            }
        )
    snapshot = {
        "full": True,
        "generated_at": timestamp,
        "config_version": node["config_version"],
        "auth_revision": auth_revision(db),
        "devices": devices,
    }
    source_digest = migration_source_sha256(db)
    if source_digest is not None:
        snapshot["migration_source_sha256"] = source_digest
    return snapshot


def validate_traffic_event(data, timestamp, probe_device_id):
    if not isinstance(data, dict) or set(data) != {
        "sampled_at", "interval_seconds", "traffic", "online"
    }:
        raise ValueError
    sampled_at = data["sampled_at"]
    interval = data["interval_seconds"]
    traffic = data["traffic"]
    online = data["online"]
    if (
        not bounded_int(sampled_at, timestamp - 90 * 86400, timestamp + 60)
        or not bounded_int(interval, 1, 300)
        or not isinstance(traffic, dict)
        or not isinstance(online, dict)
        or len(traffic) > 4096
        or len(online) > 4096
    ):
        raise ValueError
    clean_traffic = {}
    for device_id, counters in traffic.items():
        if (
            not isinstance(device_id, str)
            or not TOKEN_RE.fullmatch(device_id)
            or not isinstance(counters, dict)
            or set(counters) != {"tx", "rx"}
            or not bounded_int(counters["tx"], 0, 1 << 40)
            or not bounded_int(counters["rx"], 0, 1 << 40)
        ):
            raise ValueError
        if device_id != probe_device_id:
            clean_traffic[device_id] = counters
    clean_online = {}
    for device_id, count in online.items():
        if (
            not isinstance(device_id, str)
            or not TOKEN_RE.fullmatch(device_id)
            or not bounded_int(count, 1, 100000)
        ):
            raise ValueError
        if device_id != probe_device_id:
            clean_online[device_id] = count
    return sampled_at, interval, clean_traffic, clean_online


def validate_domain_event(data, timestamp, probe_device_id):
    if not isinstance(data, dict) or set(data) != {"bucket_start", "observations"}:
        raise ValueError
    bucket_start = data["bucket_start"]
    observations = data["observations"]
    if (
        not bounded_int(bucket_start, 0, timestamp + 300)
        or bucket_start % 300
        or not isinstance(observations, dict)
        or len(observations) > 4096
    ):
        raise ValueError
    cleaned = {}
    count = 0
    for device_id, hostnames in observations.items():
        if (
            not isinstance(device_id, str)
            or not TOKEN_RE.fullmatch(device_id)
            or not isinstance(hostnames, dict)
        ):
            raise ValueError
        clean_hostnames = {}
        for hostname, seconds in hostnames.items():
            count += 1
            normalized = normalize_hostname(hostname)
            if count > 4096 or not normalized or not bounded_int(seconds, 1, 300):
                raise ValueError
            clean_hostnames[normalized] = min(
                300, clean_hostnames.get(normalized, 0) + seconds
            )
        if device_id != probe_device_id and clean_hostnames:
            cleaned[device_id] = clean_hostnames
    return bucket_start, cleaned


def _record_domain_event(db, node_id, bucket_start, observations, timestamp):
    if not isinstance(node_id, str) or not NODE_ID_RE.fullmatch(node_id):
        raise ValueError("invalid node id")
    db.execute(
        "DELETE FROM domain_observations WHERE bucket_start < ?",
        (timestamp - DOMAIN_RETENTION_SECONDS,),
    )
    if bucket_start < timestamp - DOMAIN_RETENTION_SECONDS:
        return 0
    known = {
        row["id"]: row["account_id"]
        for row in db.execute("SELECT id, account_id FROM devices")
    }
    grouped = {}
    for device_id, hostnames in observations.items():
        account_id = known.get(device_id)
        if account_id is None:
            continue
        account = grouped.setdefault(account_id, {})
        for hostname, seconds in hostnames.items():
            account[hostname] = min(300, account.get(hostname, 0) + seconds)
    stored = 0
    for account_id, hostnames in grouped.items():
        existing = {
            (row["node_id"], row["hostname"])
            for row in db.execute(
                """SELECT node_id, hostname FROM domain_observations
                    WHERE account_id = ? AND bucket_start = ?""",
                (account_id, bucket_start),
            )
        }
        capacity = max(0, DOMAIN_BUCKET_HOST_LIMIT - len(existing))
        candidates = {(node_id, hostname) for hostname in hostnames}
        selected = (candidates & existing) | set(
            sorted(candidates - existing)[:capacity]
        )
        for selected_node_id, hostname in selected:
            db.execute(
                """INSERT INTO domain_observations
                       (account_id, bucket_start, node_id, hostname, observed_seconds)
                     VALUES (?, ?, ?, ?, ?)
                     ON CONFLICT(account_id, bucket_start, node_id, hostname) DO UPDATE SET
                       observed_seconds = MIN(
                         300, observed_seconds + excluded.observed_seconds
                       )""",
                (
                    account_id, bucket_start, selected_node_id, hostname,
                    hostnames[hostname],
                ),
            )
        stored += len(selected)
    observed_at = min(timestamp, bucket_start + 300)
    previous = meta_value(db, "last_domain_stats_at")
    try:
        observed_at = max(observed_at, int(previous))
    except (TypeError, ValueError):
        pass
    set_meta(db, "last_domain_stats_at", observed_at)
    return stored


def validate_connections_event(data, timestamp, probe_device_id):
    if not isinstance(data, dict) or set(data) != {"observed_at", "devices"}:
        raise ValueError
    observed_at = data["observed_at"]
    devices = data["devices"]
    if (
        not bounded_int(observed_at, timestamp - 3600, timestamp + 60)
        or not isinstance(devices, dict)
        or len(devices) > 4096
    ):
        raise ValueError
    cleaned = {}
    count = 0
    for device_id, hostnames in devices.items():
        if (
            not isinstance(device_id, str)
            or not TOKEN_RE.fullmatch(device_id)
            or not isinstance(hostnames, list)
        ):
            raise ValueError
        selected = set()
        for hostname in hostnames:
            count += 1
            normalized = normalize_hostname(hostname)
            if count > 4096 or not normalized:
                raise ValueError
            selected.add(normalized)
        if device_id != probe_device_id:
            cleaned[device_id] = tuple(sorted(selected)[:DOMAIN_BUCKET_HOST_LIMIT])
    return observed_at, cleaned


def validate_drain(drain, timestamp, stats_ok, checked_at):
    if (
        not isinstance(drain, dict)
        or set(drain) != {
            "ordinary_online_devices", "ordinary_online_zero_since",
            "pending_events", "last_traffic_sample_acked_at",
        }
        or not bounded_int(drain["pending_events"], 0, MAX_SQLITE_INTEGER)
        or drain["last_traffic_sample_acked_at"] is not None
        and (
            not bounded_int(
                drain["last_traffic_sample_acked_at"], 0, timestamp + 60
            )
            or not bounded_int(checked_at, 0, timestamp + 60)
            or drain["last_traffic_sample_acked_at"] > checked_at
        )
    ):
        raise ValueError
    online = drain["ordinary_online_devices"]
    zero_since = drain["ordinary_online_zero_since"]
    if stats_ok is True:
        if (
            not bounded_int(online, 0, 4096)
            or online == 0 and not bounded_int(zero_since, 0, timestamp + 60)
            or online > 0 and zero_since is not None
        ):
            raise ValueError
    elif online is not None or zero_since is not None:
        raise ValueError
    return drain


def validate_heartbeat(data, timestamp):
    expected = {
        "checked_at", "agent_version", "mode", "auth", "cache", "stats",
        "last_sync_at", "last_report_at", "connections",
    }
    optional = {"applied_auth_revision", "drain"}
    if (
        not isinstance(data, dict)
        or not expected.issubset(data)
        or set(data) - expected - optional
    ):
        raise ValueError
    checked_at = data["checked_at"]
    if (
        not bounded_int(checked_at, timestamp - 300, timestamp + 60)
        or not isinstance(data["agent_version"], str)
        or not CLIENT_VERSION_RE.fullmatch(data["agent_version"])
        or data["mode"] not in {"shadow", "active"}
        or not isinstance(data["auth"], dict)
        or set(data["auth"]) != {"ok", "latency_ms"}
        or type(data["auth"]["ok"]) is not bool
        or not bounded_int(data["auth"]["latency_ms"], 0, 60000)
        or not isinstance(data["cache"], dict)
        or set(data["cache"]) != {"ok", "age_seconds", "config_version"}
        or type(data["cache"]["ok"]) is not bool
        or not bounded_int(data["cache"]["age_seconds"], 0, 7 * 86400)
        or not bounded_int(data["cache"]["config_version"], 0, (1 << 63) - 1)
        or not isinstance(data["stats"], dict)
        or set(data["stats"]) != {"ok"}
        or not (
            data["stats"]["ok"] is None or type(data["stats"]["ok"]) is bool
        )
        or any(
            value is not None and not bounded_int(value, 0, timestamp + 60)
            for value in (data["last_sync_at"], data["last_report_at"])
        )
        or (data["mode"] == "shadow" and data["stats"]["ok"] is not None)
        or data["connections"] is not None
        and (
            not isinstance(data["connections"], dict)
            or set(data["connections"]) != {"observed_at", "devices"}
        )
        or data["mode"] == "shadow" and data["connections"] is not None
        or "applied_auth_revision" in data
        and not bounded_int(
            data["applied_auth_revision"], 1, MAX_SQLITE_INTEGER
        )
        or "drain" in data and data["mode"] != "active"
    ):
        raise ValueError
    if "drain" in data:
        validate_drain(
            data["drain"], timestamp, data["stats"]["ok"], checked_at
        )
    return data


def agent_health_has_exact_fields(agent):
    required = {
        "checked_at", "mode", "auth_ok", "auth_latency_ms", "cache_ok",
        "cache_age_seconds", "cache_config_version", "stats_ok",
        "last_sync_at", "last_report_at", "agent_version",
    }
    optional = {"applied_auth_revision", "drain"}
    return (
        isinstance(agent, dict)
        and required.issubset(agent)
        and not set(agent) - required - optional
    )


def node_health_status(agent, probe, timestamp, config_version=None):
    if (
        not agent_health_has_exact_fields(agent)
    ):
        return "down"
    if "drain" in agent:
        try:
            validate_drain(
                agent["drain"], timestamp, agent.get("stats_ok"),
                agent.get("checked_at"),
            )
        except ValueError:
            return "down"
    if (
        type(agent["auth_ok"]) is not bool
        or type(agent["cache_ok"]) is not bool
        or not agent["auth_ok"]
        or not agent["cache_ok"]
        or not bounded_int(agent["checked_at"], 0, timestamp + 60)
        or not bounded_int(agent["cache_age_seconds"], 0, 7 * 86400)
        or not bounded_int(agent["cache_config_version"], 0, (1 << 63) - 1)
        or agent["mode"] not in {"shadow", "active"}
        or not (agent["stats_ok"] is None or type(agent["stats_ok"]) is bool)
        or "applied_auth_revision" in agent
        and agent["applied_auth_revision"] is not None
        and not bounded_int(
            agent["applied_auth_revision"], 1, MAX_SQLITE_INTEGER
        )
        or agent["cache_age_seconds"] >= 86400
    ):
        return "down"
    if (
        agent["checked_at"] < timestamp - NODE_HEARTBEAT_FRESH_SECONDS
    ):
        return "down"
    if isinstance(probe, dict) and probe.get("status") == "down" and bounded_int(
        probe.get("checked_at"), timestamp - 120, timestamp + 60
    ):
        return "down"
    if (
        agent["last_sync_at"] is None
        or not bounded_int(agent["last_sync_at"], timestamp - 120, timestamp + 60)
        or config_version is not None
        and agent["cache_config_version"] != config_version
        or agent["mode"] == "shadow"
        or agent["mode"] == "active" and (
            agent["stats_ok"] is not True
            or agent["last_report_at"] is None
            or not bounded_int(
                agent["last_report_at"], timestamp - 180, timestamp + 60
            )
        )
    ):
        return "degraded"
    if (
        not isinstance(probe, dict)
        or probe.get("status") != "ok"
        or not bounded_int(probe.get("checked_at"), timestamp - 120, timestamp + 60)
    ):
        return "degraded"
    return "ok"


def node_auth_confirmation(
    last_seen_at, agent, minimum_revision, maximum_revision, timestamp
):
    if (
        not bounded_int(minimum_revision, 1, MAX_SQLITE_INTEGER)
        or not bounded_int(
            maximum_revision, minimum_revision, MAX_SQLITE_INTEGER
        )
    ):
        return False, "账号停用状态无效", None
    if not bounded_int(
        last_seen_at,
        timestamp - NODE_HEARTBEAT_FRESH_SECONDS,
        timestamp + 60,
    ):
        return False, "等待新心跳", None
    if not isinstance(agent, dict) or not bounded_int(
        agent.get("checked_at"),
        timestamp - NODE_HEARTBEAT_FRESH_SECONDS,
        timestamp + 60,
    ):
        return False, "等待 Agent 确认", None
    if agent.get("auth_ok") is not True:
        return False, "Auth 尚未就绪", None
    if agent.get("cache_ok") is not True or not bounded_int(
        agent.get("last_sync_at"), timestamp - 120, timestamp + 60
    ):
        return False, "认证缓存尚未同步", None
    if not bounded_int(
        agent.get("applied_auth_revision"), minimum_revision,
        maximum_revision,
    ):
        return False, "等待停用快照", None
    return True, "已确认停用", agent["checked_at"]


def account_delete_readiness(db, account, timestamp):
    if account["enabled"] or not bounded_int(
        account["disabled_revision"], 1, MAX_SQLITE_INTEGER
    ):
        return {"ready": False, "nodes": [], "reason": "账号尚未安全停用"}
    nodes = []
    ready = True
    current_revision = auth_revision(db)
    for row in db.execute(
        """SELECT display_name, last_seen_at, health_json
             FROM nodes WHERE enabled = 1 ORDER BY priority, display_name"""
    ):
        try:
            health = json.loads(row["health_json"] or "{}")
            agent = health.get("agent") if isinstance(health, dict) else None
        except (TypeError, ValueError, json.JSONDecodeError):
            agent = None
        confirmed, status, confirmed_at = node_auth_confirmation(
            row["last_seen_at"], agent, account["disabled_revision"],
            current_revision, timestamp,
        )
        ready = ready and confirmed
        nodes.append({
            "name": row["display_name"],
            "confirmed": confirmed,
            "status": status,
            "confirmed_at": confirmed_at,
        })
    return {"ready": ready, "nodes": nodes, "reason": None}
def node_drain_ready(node, timestamp=None):
    timestamp = now_ts() if timestamp is None else timestamp
    try:
        health = json.loads(node["health_json"] or "{}")
        agent = health.get("agent")
        if not agent_health_has_exact_fields(agent):
            return False
        drain = agent.get("drain") if isinstance(agent, dict) else None
        validate_drain(
            drain, timestamp, agent.get("stats_ok"), agent.get("checked_at")
        )
    except (AttributeError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return False
    if (
        node["active"]
        or node["selectable"]
        or not bounded_int(node["drain_started_at"], 0, timestamp + 60)
        or not bounded_int(
            node["last_seen_at"],
            timestamp - NODE_HEARTBEAT_FRESH_SECONDS,
            timestamp + 60,
        )
        or agent.get("mode") != "active"
        or not supported_node_agent_version(agent.get("agent_version"))
        or not bounded_int(
            agent.get("checked_at"),
            timestamp - NODE_HEARTBEAT_FRESH_SECONDS,
            timestamp + 60,
        )
        or agent.get("stats_ok") is not True
        or not bounded_int(
            agent.get("last_report_at"), timestamp - 180, timestamp + 60
        )
        or drain["ordinary_online_devices"] != 0
        or drain["pending_events"] != 0
    ):
        return False
    zero_since = drain["ordinary_online_zero_since"]
    acked_at = drain["last_traffic_sample_acked_at"]
    return (
        bounded_int(zero_since, 0, timestamp + 60)
        and bounded_int(acked_at, 0, timestamp + 60)
        and acked_at >= max(node["drain_started_at"], zero_since)
    )


def node_availability(node, timestamp, maintenance):
    try:
        health = json.loads(node["health_json"] or "{}")
        agent = health.get("agent") if isinstance(health, dict) else None
        probe = health.get("probe") if isinstance(health, dict) else None
    except (TypeError, ValueError, json.JSONDecodeError):
        agent, probe = None, None
    status = node_health_status(agent, probe, timestamp, node["config_version"])
    reason = None
    if not node["enabled"] or not node["selectable"]:
        reason = "closed"
    elif maintenance:
        reason = "maintenance"
    elif not isinstance(agent, dict):
        reason = "down"
    elif agent.get("mode") != "active":
        reason = "shadow" if agent.get("mode") == "shadow" else "down"
    elif not supported_node_agent_version(agent.get("agent_version")):
        reason = "agent_unsupported"
    elif not bounded_int(
        node["last_seen_at"], timestamp - NODE_HEARTBEAT_FRESH_SECONDS,
        timestamp + 60,
    ) or not bounded_int(
        agent.get("checked_at"), timestamp - NODE_HEARTBEAT_FRESH_SECONDS,
        timestamp + 60,
    ):
        reason = "stale"
    elif agent.get("auth_ok") is not True:
        reason = "down"
    elif (
        agent.get("cache_ok") is not True
        or agent.get("cache_config_version") != node["config_version"]
        or not bounded_int(agent.get("cache_age_seconds"), 0, 86400 - 1)
        or not bounded_int(
            agent.get("last_sync_at"), timestamp - 120, timestamp + 60
        )
    ):
        reason = "cache_stale"
    elif (
        agent.get("stats_ok") is not True
        or not bounded_int(
            agent.get("last_report_at"), timestamp - 180, timestamp + 60
        )
    ):
        reason = "stats_unavailable"
    elif status in {"unknown", "down"}:
        reason = "down"
    return {
        "available": reason is None,
        "status": status,
        "unavailable_reason": reason,
    }


def node_usage_rate(db, node_id, sampled_at, first_applied_at=None):
    if (
        not isinstance(node_id, str)
        or not NODE_ID_RE.fullmatch(node_id)
        or not bounded_int(sampled_at, 0, MAX_SQLITE_INTEGER)
        or first_applied_at is not None
        and not bounded_int(first_applied_at, 0, MAX_SQLITE_INTEGER)
    ):
        raise ValueError("invalid node usage rate lookup")
    row = db.execute(
        """SELECT node_id, effective_at, multiplier_tenths, created_at,
                  first_applied_at, cancelled_at
             FROM node_usage_rates
            WHERE node_id = ? AND effective_at <= ? AND cancelled_at IS NULL
         ORDER BY effective_at DESC LIMIT 1""",
        (node_id, sampled_at),
    ).fetchone()
    if row is not None and first_applied_at is not None:
        db.execute(
            """UPDATE node_usage_rates
                  SET first_applied_at = COALESCE(first_applied_at, ?)
                WHERE node_id = ? AND effective_at = ?""",
            (first_applied_at, node_id, row["effective_at"]),
        )
    return row


def usage_multiplier_text(multiplier_tenths):
    if not bounded_int(multiplier_tenths, 1, 1000):
        raise ValueError("invalid usage multiplier")
    return f"{multiplier_tenths // 10}.{multiplier_tenths % 10}×"


def public_line_description(base_description, multiplier_tenths):
    if not isinstance(base_description, str):
        raise ValueError("invalid line description")
    base_description = re.sub(
        r"(?:\s*·\s*)?[0-9]{1,3}\.[0-9]× 用量\s*$", "", base_description
    ).rstrip()
    if multiplier_tenths == 10:
        return base_description
    suffix = f"{usage_multiplier_text(multiplier_tenths)} 用量"
    return f"{base_description} · {suffix}" if base_description else suffix


def v2_node_directory(db_path, token, timestamp=None, client_version=None):
    timestamp = now_ts() if timestamp is None else timestamp
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            client_session(db, token, timestamp, client_version)
            maintenance = maintenance_enabled(db)
            rows = []
            for row in db.execute(
                """SELECT id, display_name, line_description, accent_token,
                          active, enabled, selectable, config_version,
                          last_seen_at, health_json
                     FROM nodes WHERE enabled = 1
                 ORDER BY priority, display_name"""
            ):
                item = dict(row)
                rate = node_usage_rate(db, row["id"], timestamp)
                item["current_multiplier_tenths"] = (
                    10 if rate is None else rate["multiplier_tenths"]
                )
                rows.append(item)
            db.commit()
        except Exception:
            db.rollback()
            raise
    nodes = []
    for row in rows:
        availability = node_availability(row, timestamp, maintenance)
        nodes.append({
            "node_id": row["id"],
            "display_name": row["display_name"],
            "line_description": public_line_description(
                row["line_description"], row["current_multiplier_tenths"]
            ),
            "accent_token": row["accent_token"],
            "usage_multiplier_tenths": row["current_multiplier_tenths"],
            "default": bool(row["active"]),
            "selectable": bool(row["selectable"]),
            **availability,
        })
    return {"nodes": nodes}


def v2_node_config(
    db_path, token, node_id, timestamp=None, client_version=None
):
    if not isinstance(node_id, str) or not NODE_ID_RE.fullmatch(node_id):
        raise ValueError("invalid node id")
    timestamp = now_ts() if timestamp is None else timestamp
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            session = client_session(db, token, timestamp, client_version)
            if account_billing_state(db, session["account_id"], timestamp)[-1]:
                raise ActivationError
            node = db.execute(
                """SELECT id, server_host, port_start, port_end, sni,
                          config_version, active, enabled, selectable,
                          last_seen_at, health_json
                     FROM nodes WHERE id = ?""",
                (node_id,),
            ).fetchone()
            if not node or not node_availability(
                node, timestamp, maintenance_enabled(db)
            )["available"]:
                raise NodeUnavailable
            db.execute(
                """UPDATE devices SET last_profile_at = ?, last_node_id = ?
                     WHERE id = ? AND account_id = ?""",
                (
                    timestamp, node_id, session["device_id"],
                    session["account_id"],
                ),
            )
            result = {
                "connection": {
                    "node_id": node["id"],
                    "server": node_server_endpoint(node),
                    "tls": {"sni": node["sni"]},
                    "config_version": node["config_version"],
                }
            }
            db.commit()
            return result
        except Exception:
            db.rollback()
            raise


def public_auth_status(db_path, timestamp=None):
    timestamp = now_ts() if timestamp is None else timestamp
    nodes = []
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN")
        maintenance = maintenance_enabled(db)
        source_digest = migration_source_sha256(db)
        rows = db.execute(
            """SELECT id, display_name, active, selectable, drain_started_at,
                      config_version, last_seen_at, health_json
                 FROM nodes WHERE enabled = 1 ORDER BY priority, display_name"""
        )
        for row in rows:
            try:
                health = json.loads(row["health_json"] or "{}")
                agent = health["agent"]
            except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                health, agent = {}, None
            checked_at_value = agent.get("checked_at") if isinstance(agent, dict) else None
            if (
                not isinstance(agent, dict)
                or not bounded_int(
                    row["last_seen_at"],
                    timestamp - NODE_HEARTBEAT_FRESH_SECONDS,
                    timestamp + 60,
                )
                or not bounded_int(checked_at_value, 0, timestamp + 60)
            ):
                status, latency, cache_sync, checked_at = "down", None, "unknown", None
            else:
                status = node_health_status(
                    agent, health.get("probe"), timestamp, row["config_version"]
                )
                latency = agent.get("auth_latency_ms")
                latency = latency if bounded_int(latency, 0, 60000) else None
                age = agent.get("cache_age_seconds")
                cache_sync = (
                    "ok" if agent.get("cache_ok") is True
                    and agent.get("cache_config_version") == row["config_version"]
                    and bounded_int(age, 0, 90)
                    else "stale" if agent.get("cache_ok") is True
                    and (
                        agent.get("cache_config_version") != row["config_version"]
                        or bounded_int(age, 91, 7 * 86400)
                    )
                    else "unknown"
                )
                checked_at = datetime.datetime.fromtimestamp(
                    checked_at_value, BEIJING_TZ
                ).isoformat()
            nodes.append(
                {
                    "id": row["id"],
                    "name": row["display_name"],
                    "active": bool(row["active"]),
                    "selectable": bool(row["selectable"]),
                    "drain_ready": node_drain_ready(row, timestamp),
                    "status": status,
                    "auth_latency_ms": latency,
                    "cache_sync": cache_sync,
                    "checked_at": checked_at,
                }
            )
    return {
        "maintenance": maintenance,
        "migration_source_sha256": source_digest,
        "nodes": nodes,
    }


def record_probe_status(db_path, node_id, status, checked_at=None):
    timestamp = now_ts()
    checked_at = timestamp if checked_at is None else checked_at
    if status not in {"ok", "down"} or not bounded_int(
        checked_at, timestamp - 120, timestamp + 60
    ):
        raise ValueError("invalid probe status")
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT config_version, health_json FROM nodes WHERE id = ? AND enabled = 1",
            (node_id,),
        ).fetchone()
        if not row:
            raise ValueError("unknown node")
        try:
            health = json.loads(row["health_json"] or "{}")
        except (TypeError, ValueError, json.JSONDecodeError):
            health = {}
        if not isinstance(health, dict):
            health = {}
        health["probe"] = {"status": status, "checked_at": checked_at}
        health_status = node_health_status(
            health.get("agent"), health["probe"], timestamp, row["config_version"]
        )
        db.execute(
            "UPDATE nodes SET health_status = ?, health_json = ? WHERE id = ?",
            (
                health_status,
                json.dumps(health, separators=(",", ":"), sort_keys=True),
                node_id,
            ),
        )
        db.commit()
    return health_status


def node_payload(db, node_id, path, data, timestamp, runtime):
    node = db.execute(
        """SELECT config_version, probe_device_id, health_json,
                  required_auth_revision
             FROM nodes WHERE id = ? AND enabled = 1""",
        (node_id,),
    ).fetchone()
    if not node:
        raise NodeAuthError
    if path == "/internal/v1/auth/snapshot":
        if data != {}:
            raise ValueError
        return 200, node_auth_snapshot(db, node_id, timestamp), None
    if path == "/internal/v1/traffic":
        sampled_at, interval, traffic, online = validate_traffic_event(
            data, timestamp, node["probe_device_id"]
        )
        rate = node_usage_rate(db, node_id, sampled_at, timestamp)
        multiplier = 10 if rate is None else rate["multiplier_tenths"]
        blocked = _record_stats(
            db, traffic, online, sampled_at, interval, timestamp, multiplier, node_id
        )
        return 200, {"ok": True, "blocked_device_ids": sorted(blocked)}, None
    if path == "/internal/v1/domains":
        bucket_start, observations = validate_domain_event(
            data, timestamp, node["probe_device_id"]
        )
        stored = _record_domain_event(db, node_id, bucket_start, observations, timestamp)
        return 200, {"ok": True, "stored": stored}, None
    if path == "/internal/v1/heartbeat":
        heartbeat = validate_heartbeat(data, timestamp)
        current_revision = auth_revision(db)
        applied_revision = heartbeat.get("applied_auth_revision")
        if applied_revision is not None and not bounded_int(
            applied_revision, 1, current_revision
        ):
            raise ValueError
        observed_at, devices = heartbeat["checked_at"], None
        if heartbeat["connections"] is not None:
            observed_at, devices = validate_connections_event(
                heartbeat["connections"],
                timestamp,
                node["probe_device_id"],
            )
            known = {row["id"] for row in db.execute("SELECT id FROM devices")}
            devices = {
                device_id: hostnames
                for device_id, hostnames in devices.items()
                if device_id in known
            }
        try:
            existing = json.loads(node["health_json"] or "{}")
            probe = existing.get("probe") if isinstance(existing, dict) else None
        except (TypeError, ValueError, json.JSONDecodeError):
            probe = None
        agent = {
            "checked_at": heartbeat["checked_at"],
            "agent_version": heartbeat["agent_version"],
            "mode": heartbeat["mode"],
            "auth_ok": heartbeat["auth"]["ok"],
            "auth_latency_ms": heartbeat["auth"]["latency_ms"],
            "cache_ok": heartbeat["cache"]["ok"],
            "cache_age_seconds": heartbeat["cache"]["age_seconds"],
            "cache_config_version": heartbeat["cache"]["config_version"],
            "stats_ok": heartbeat["stats"]["ok"],
            "last_sync_at": heartbeat["last_sync_at"],
            "last_report_at": heartbeat["last_report_at"],
            "applied_auth_revision": heartbeat.get("applied_auth_revision"),
        }
        if "drain" in heartbeat:
            agent["drain"] = heartbeat["drain"]
        health = {"agent": agent}
        if isinstance(probe, dict):
            health["probe"] = probe
        status = node_health_status(
            agent, probe, timestamp, node["config_version"]
        )
        clear_required = (
            node["required_auth_revision"] is not None
            and node_auth_confirmation(
                timestamp, agent, node["required_auth_revision"],
                current_revision, timestamp,
            )[0]
        )
        db.execute(
            """UPDATE nodes SET last_seen_at = ?, health_status = ?, health_json = ?,
                                required_auth_revision = CASE
                                  WHEN ? THEN NULL ELSE required_auth_revision END
                 WHERE id = ?""",
            (
                timestamp, status, json.dumps(health, separators=(",", ":")),
                int(clear_required), node_id,
            ),
        )
        callback = None
        if applied_revision == current_revision:
            callback = (
                (
                    lambda: runtime.clear_connections(
                        node_id, observed_at, applied_revision
                    )
                )
                if devices is None
                else lambda: runtime.update_connections(
                    node_id, observed_at, devices, timestamp, applied_revision
                )
            )
        return 200, {
            "ok": True,
            "server_time": timestamp,
            "node_config_version": node["config_version"],
        }, callback
    raise ValueError


def process_node_event(
    db_path, node_id, instance_id, sequence, method, path, body,
    request_canonical, key_ref, timestamp, runtime,
):
    body_hash = hashlib.sha256(body).digest()
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            node = db.execute(
                "SELECT key_ref FROM nodes WHERE id = ? AND enabled = 1", (node_id,)
            ).fetchone()
            if not node or node["key_ref"] != key_ref:
                raise NodeAuthError
            existing = db.execute(
                """SELECT sequence, method, path, body_hash, response_status,
                          response_body
                     FROM node_events
                    WHERE node_id = ? AND instance_id = ? AND sequence = ?""",
                (node_id, instance_id, sequence),
            ).fetchone()
            if existing:
                if (
                    existing["method"] != method
                    or existing["path"] != path
                    or not hmac.compare_digest(bytes(existing["body_hash"]), body_hash)
                ):
                    raise NodeConflict
                db.commit()
                return (
                    existing["response_status"],
                    bytes(existing["response_body"]),
                    request_canonical,
                )
            highwater = db.execute(
                """SELECT MAX(sequence) FROM node_events
                    WHERE node_id = ? AND instance_id = ?""",
                (node_id, instance_id),
            ).fetchone()[0]
            if highwater is not None and sequence <= highwater:
                raise NodeConflict
            callback = None
            try:
                data = json.loads(body.decode("utf-8"))
                if not isinstance(data, dict):
                    raise ValueError
                status, payload, callback = node_payload(
                    db, node_id, path, data, timestamp, runtime
                )
            except (UnicodeError, ValueError, json.JSONDecodeError):
                status, payload = 400, {"error": "invalid request"}
            response_body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            db.execute(
                """INSERT INTO node_events
                       (node_id, instance_id, sequence, method, path, body_hash,
                        received_at, response_status, response_body)
                     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    node_id, instance_id, sequence, method, path, body_hash,
                    timestamp, status, response_body,
                ),
            )
            db.execute(
                """DELETE FROM node_events AS old
                     WHERE old.received_at < ? AND old.sequence < (
                       SELECT MAX(new.sequence) FROM node_events AS new
                        WHERE new.node_id = old.node_id
                          AND new.instance_id = old.instance_id
                     )""",
                (timestamp - NODE_EVENT_RETENTION_SECONDS,),
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
    if callback:
        try:
            callback()
        except Exception:
            pass
    return status, response_body, request_canonical


def kick_clients(base_url, secret, device_ids):
    request = urllib.request.Request(
        base_url.rstrip("/") + "/kick",
        data=json.dumps(device_ids).encode("utf-8"),
        headers={"Authorization": secret, "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        if response.status != 200:
            raise OSError("stats API returned non-200")


def read_legacy_handoff_marker(path):
    with open(path, "rb") as marker:
        raw = marker.read(NODE_MAX_BODY + 1)
    if not raw or len(raw) > NODE_MAX_BODY:
        raise ValueError("invalid legacy Stats handoff marker")
    try:
        text = raw.decode("ascii").strip()
    except UnicodeError:
        raise ValueError("invalid legacy Stats handoff marker") from None
    if re.fullmatch(r"[0-9a-f]{32}", text):
        return text, None, None, None, None
    try:
        document = json.loads(text)
    except json.JSONDecodeError:
        raise ValueError("invalid legacy Stats handoff marker") from None
    if (
        not isinstance(document, dict)
        or set(document) not in (
            {"token", "traffic"},
            {"token", "traffic", "usage"},
            {
                "token", "sequence", "traffic", "usage",
                "hysteria_identity",
            },
        )
        or not isinstance(document["token"], str)
        or not re.fullmatch(r"[0-9a-f]{32}", document["token"])
    ):
        raise ValueError("invalid legacy Stats handoff marker")
    try:
        traffic = validate_legacy_counter_map(document["traffic"])
        usage = (
            validate_legacy_counter_map(document["usage"])
            if "usage" in document else None
        )
        sequence = document.get("sequence")
        identity = document.get("hysteria_identity")
        if sequence is not None and not bounded_int(
            sequence, 0, (1 << 63) - 1
        ):
            raise ValueError
        if identity is not None:
            identity = validate_hysteria_identity(identity)
    except ValueError:
        raise ValueError("invalid legacy Stats handoff marker") from None
    return document["token"], traffic, usage, sequence, identity


def stats_loop(cfg, stop_event, identity_reader=None):
    with open(cfg["stats_secret"], "r", encoding="utf-8") as f:
        secret = f.read().strip()
    discard_path = cfg.get("legacy_stats_discard_path", LEGACY_STATS_DISCARD_PATH)
    while not stop_event.is_set():
        try:
            handoff_token = None
            handoff_traffic = None
            handoff_usage = None
            handoff_sequence = None
            handoff_identity = None
            try:
                (
                    candidate, candidate_traffic, candidate_usage,
                    candidate_sequence, candidate_identity,
                ) = (
                    read_legacy_handoff_marker(discard_path)
                )
                with closing(db_connect(cfg["db"])) as db:
                    if meta_value(db, LEGACY_STATS_DISCARD_META) != candidate:
                        handoff_token = candidate
                        handoff_traffic = candidate_traffic
                        handoff_usage = candidate_usage
                        handoff_sequence = candidate_sequence
                        handoff_identity = candidate_identity
            except FileNotFoundError:
                pass
            traffic, online, current_identity = fetch_legacy_stats_sample(
                cfg, secret, identity_reader
            )
            over_quota, _ = record_legacy_stats_sample(
                cfg["db"], traffic, online, handoff_token, handoff_traffic,
                handoff_usage=handoff_usage,
                handoff_sequence=handoff_sequence,
                handoff_identity=handoff_identity,
                current_identity=current_identity,
            )
            if over_quota:
                kick_clients(cfg["stats_url"], secret, over_quota)
        except Exception:
            pass
        stop_event.wait(60)


def stats_checkpoint(cfg, identity_reader=None):
    migrate_db(cfg["db"])
    with open(cfg["stats_secret"], "r", encoding="utf-8") as source:
        secret = source.read().strip()
    traffic, _, current_identity = fetch_legacy_stats_sample(
        cfg, secret, identity_reader
    )
    blocked, baseline = record_legacy_stats_sample(
        cfg["db"], traffic, {}, current_identity=current_identity
    )
    if blocked:
        kick_clients(cfg["stats_url"], secret, blocked)
    with closing(db_connect(cfg["db"])) as db:
        checkpoint = tuple(db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone())
    if checkpoint != (0, 0, 0):
        raise OSError("database WAL checkpoint did not truncate")
    return {"traffic": baseline}


class AdminState:
    def __init__(self):
        self.lock = threading.Lock()
        self.sessions = {}
        self.failures_by_ip = {}
        self.global_failures = []

    def _prune_sessions(self, timestamp):
        for token, session in list(self.sessions.items()):
            if session["expires"] <= timestamp:
                del self.sessions[token]

    def _create_session(self, version, timestamp):
        if len(self.sessions) >= 32:
            oldest = min(self.sessions, key=lambda token: self.sessions[token]["created"])
            del self.sessions[oldest]
        token = secrets.token_urlsafe(32)
        self.sessions[token] = {
            "created": timestamp,
            "expires": timestamp + ADMIN_SESSION_SECONDS,
            "version": version,
            "csrf": secrets.token_urlsafe(32),
            "flash": None,
        }
        return token, dict(self.sessions[token])

    def _prune_failures(self, timestamp):
        cutoff = timestamp - ADMIN_FAILURE_WINDOW
        self.global_failures = [item for item in self.global_failures if item > cutoff]
        for address in list(self.failures_by_ip):
            recent = [item for item in self.failures_by_ip[address] if item > cutoff]
            if recent:
                self.failures_by_ip[address] = recent
            else:
                del self.failures_by_ip[address]

    def rate_limited(self, address, timestamp):
        with self.lock:
            self._prune_failures(timestamp)
            return (
                len(self.failures_by_ip.get(address, ())) >= 5
                or len(self.global_failures) >= 30
            )

    def record_failure(self, address, timestamp):
        with self.lock:
            self._prune_failures(timestamp)
            self.failures_by_ip.setdefault(address, []).append(timestamp)
            self.global_failures.append(timestamp)

    def clear_failures(self, address):
        with self.lock:
            self.failures_by_ip.pop(address, None)

    def create_session(self, version, timestamp):
        with self.lock:
            self._prune_sessions(timestamp)
            return self._create_session(version, timestamp)

    def session(self, token, version, timestamp):
        if not token or version is None:
            return None
        with self.lock:
            self._prune_sessions(timestamp)
            session = self.sessions.get(token)
            if not session:
                return None
            if session["version"] != version:
                del self.sessions[token]
                return None
            return dict(session)

    def discard(self, token):
        with self.lock:
            self.sessions.pop(token, None)

    def set_flash(self, token, kind, message):
        with self.lock:
            if token in self.sessions:
                self.sessions[token]["flash"] = (kind, message)

    def pop_flash(self, token):
        with self.lock:
            session = self.sessions.get(token)
            if not session:
                return None
            flash = session["flash"]
            session["flash"] = None
            return flash


def format_bytes(value):
    value = max(0, int(value or 0))
    units = ((1024 ** 4, "TB"), (1024 ** 3, "GB"), (1024 ** 2, "MB"))
    for size, unit in units:
        if value >= size:
            number = value / size
            return f"{number:.0f} {unit}" if number >= 10 else f"{number:.1f} {unit}"
    return f"{value / 1024:.1f} KB" if value else "0 B"


def format_duration(seconds):
    seconds = max(0, int(seconds or 0))
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours} 小时 {minutes} 分"
    if minutes:
        return f"{minutes} 分 {seconds} 秒"
    return f"{seconds} 秒"


def format_audit_duration(seconds):
    seconds = max(0, int(seconds or 0))
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def format_hour_range(timestamp):
    start = datetime.datetime.fromtimestamp(timestamp, BEIJING_TZ)
    end = start + datetime.timedelta(seconds=3599)
    return f"{start:%Y-%m-%d %H:%M:%S}–{end:%H:%M:%S} UTC+8"


def format_cn_time(timestamp):
    if timestamp is None:
        return "长期有效"
    return datetime.datetime.fromtimestamp(timestamp, BEIJING_TZ).strftime("%Y-%m-%d %H:%M")


def parse_usage_multiplier(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"(?:0\.[1-9]|[1-9][0-9]?(?:\.[0-9])?|100(?:\.0)?)", value
    ):
        raise ValueError("invalid usage multiplier")
    whole, separator, decimal_part = value.partition(".")
    multiplier = int(whole) * 10 + (int(decimal_part) if separator else 0)
    if not bounded_int(multiplier, 1, 1000):
        raise ValueError("invalid usage multiplier")
    return multiplier


def parse_cn_datetime(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::[0-9]{2})?",
        value,
    ):
        raise ValueError("invalid UTC+8 time")
    parsed = datetime.datetime.fromisoformat(value)
    if parsed.tzinfo is not None:
        raise ValueError("invalid UTC+8 time")
    timestamp = int(parsed.replace(tzinfo=BEIJING_TZ).timestamp())
    if not bounded_int(timestamp, 0, MAX_SQLITE_INTEGER):
        raise ValueError("invalid UTC+8 time")
    return timestamp


def account_admin_view(row, period_start, timestamp):
    item = dict(row)
    item["charged_decibytes"] = item.get("charged_decibytes", 0)
    item["used"] = item["charged_decibytes"] // 10
    item["bonus"] = (
        item.get("bonus_bytes", 0)
        if item.get("bonus_period_start") == period_start
        else 0
    )
    item["total"] = item["quota_bytes"] + item["bonus"]
    item["remaining"] = max(
        0, (item["total"] * 10 - item["charged_decibytes"]) // 10
    )
    if not item["enabled"]:
        item["status"] = "已停用"
    elif item["expires_at"] is not None and item["expires_at"] <= timestamp:
        item["status"] = "已到期"
    elif item["charged_decibytes"] >= item["total"] * 10:
        item["status"] = "额度已用完"
    else:
        item["status"] = "正常"
    return item


def admin_overview(db_path, timestamp=None):
    timestamp = now_ts() if timestamp is None else timestamp
    period_start, _ = month_bounds(timestamp)
    hour_start = timestamp - timestamp % 3600 - 23 * 3600
    with closing(db_connect(db_path)) as db:
        maintenance = maintenance_enabled(db)
        try:
            last_stats = int(meta_value(db, "last_stats_at") or "0")
        except ValueError:
            last_stats = 0
        rows = list(
            db.execute(
                """SELECT a.*, COALESCE(u.tx, 0) AS tx, COALESCE(u.rx, 0) AS rx,
                          COALESCE(u.charged_decibytes, 0) AS charged_decibytes,
                          (SELECT COUNT(*) FROM devices d
                             WHERE d.account_id = a.id AND d.enabled = 1
                              AND d.last_seen_at >= ?) AS recent_devices,
                          (SELECT COUNT(*) FROM devices d
                             WHERE d.account_id = a.id AND d.enabled = 1) AS total_devices,
                          (SELECT COUNT(*) FROM devices d
                             WHERE d.account_id = a.id AND d.enabled = 1
                               AND d.last_profile_at IS NOT NULL) AS migrated_devices
                     FROM accounts a
                LEFT JOIN usage_monthly u
                       ON u.account_id = a.id AND u.period_start = ?
                 ORDER BY a.created_at DESC, a.id DESC""",
                (timestamp - 120, period_start),
            )
        )
        recent = db.execute(
            """SELECT COALESCE(SUM(tx), 0) AS tx, COALESCE(SUM(rx), 0) AS rx
                 FROM usage_hourly WHERE hour >= ?""",
            (hour_start,),
        ).fetchone()
        node_rows = []
        for row in db.execute(
            """SELECT id, display_name, line_description, accent_token,
                      active, enabled, selectable, config_version, last_seen_at,
                      health_status, health_json, drain_started_at,
                      required_auth_revision
                 FROM nodes WHERE enabled = 1 ORDER BY priority, display_name"""
        ):
            item = dict(row)
            current_rate = node_usage_rate(db, row["id"], timestamp)
            next_rate = db.execute(
                """SELECT effective_at, multiplier_tenths, created_at,
                          first_applied_at, cancelled_at
                     FROM node_usage_rates
                    WHERE node_id = ? AND effective_at > ?
                      AND cancelled_at IS NULL
                 ORDER BY effective_at LIMIT 1""",
                (row["id"], timestamp),
            ).fetchone()
            item["current_rate"] = (
                {
                    "effective_at": None, "multiplier_tenths": 10,
                    "created_at": None, "first_applied_at": None,
                }
                if current_rate is None else dict(current_rate)
            )
            item["next_rate"] = None if next_rate is None else dict(next_rate)
            node_rows.append(item)
    accounts = [account_admin_view(row, period_start, timestamp) for row in rows]
    for item in accounts:
        if item["password_set_at"] is None:
            item["migration"] = "待认领"
        elif item["migrated_devices"] < item["total_devices"]:
            item["migration"] = f"进行中 {item['migrated_devices']}/{item['total_devices']}"
        else:
            item["migration"] = "已迁移"
    nodes = []
    for row in node_rows:
        try:
            agent = json.loads(row["health_json"] or "{}").get("agent", {})
        except (TypeError, ValueError, json.JSONDecodeError):
            agent = {}
        availability = node_availability(row, timestamp, maintenance)
        nodes.append({
            **row,
            **availability,
            "agent_version": agent.get("agent_version") if isinstance(agent, dict) else None,
            "mode": agent.get("mode") if isinstance(agent, dict) else None,
            "drain_ready": node_drain_ready(row, timestamp),
        })
    stats_fresh = last_stats >= timestamp - 120
    return {
        "accounts": accounts,
        "valid_accounts": sum(
            bool(item["enabled"])
            and (item["expires_at"] is None or item["expires_at"] > timestamp)
            for item in accounts
        ),
        "online_devices": (
            sum(item["recent_devices"] for item in accounts) if stats_fresh else None
        ),
        "recent_traffic": recent["tx"] + recent["rx"],
        "last_stats": last_stats,
        "stats_fresh": stats_fresh,
        "nodes": nodes,
    }


def admin_account_detail(db_path, account_id, timestamp=None):
    timestamp = now_ts() if timestamp is None else timestamp
    period_start, _ = month_bounds(timestamp)
    current_hour = timestamp - timestamp % 3600
    first_hour = hourly_keep_from(timestamp)
    with closing(db_connect(db_path)) as db:
        row = db.execute(
            """SELECT a.*, COALESCE(u.tx, 0) AS tx, COALESCE(u.rx, 0) AS rx,
                      COALESCE(u.charged_decibytes, 0) AS charged_decibytes
                 FROM accounts a
            LEFT JOIN usage_monthly u
                   ON u.account_id = a.id AND u.period_start = ?
                WHERE a.id = ?""",
            (period_start, account_id),
        ).fetchone()
        if not row:
            raise ValueError("account not found")
        devices = list(
            db.execute(
                """SELECT id, platform, enabled, activated_at, last_seen_at,
                          client_version, last_profile_at
                     FROM devices WHERE account_id = ? ORDER BY activated_at DESC""",
                (account_id,),
            )
        )
        hourly_rows = {
            item["hour"]: item
            for item in db.execute(
                """SELECT h.hour, SUM(h.tx) AS tx, SUM(h.rx) AS rx,
                          SUM(h.online_seconds) AS online_seconds
                     FROM usage_hourly h
                     JOIN devices d ON d.id = h.device_id
                    WHERE d.account_id = ? AND h.hour >= ?
                 GROUP BY h.hour""",
                (account_id, first_hour),
            )
        }
        node_hourly_rows = {}
        for item in db.execute(
            """SELECT h.hour, h.node_id,
                      COALESCE(n.display_name, h.node_id) AS node_name,
                      SUM(h.tx) AS tx, SUM(h.rx) AS rx,
                      SUM(h.online_seconds) AS online_seconds
                 FROM usage_hourly_nodes h
                 JOIN devices d ON d.id = h.device_id
            LEFT JOIN nodes n ON n.id = h.node_id
                WHERE d.account_id = ? AND h.hour >= ?
             GROUP BY h.hour, h.node_id, node_name
             ORDER BY h.node_id""",
            (account_id, first_hour),
        ):
            node_hourly_rows.setdefault(item["hour"], []).append(item)
        domain_rows = list(
            db.execute(
                """SELECT d.bucket_start, d.node_id,
                          COALESCE(n.display_name, '') AS node_name,
                          d.hostname, d.observed_seconds
                     FROM domain_observations d
                LEFT JOIN nodes n ON n.id = d.node_id
                    WHERE d.account_id = ? AND d.bucket_start >= ?
                 ORDER BY d.bucket_start DESC, d.node_id, d.hostname
                    LIMIT ?""",
                (account_id, timestamp - DOMAIN_RETENTION_SECONDS, DOMAIN_ADMIN_ROW_LIMIT),
            )
        )
        try:
            last_stats = int(meta_value(db, "last_stats_at") or "0")
        except ValueError:
            last_stats = 0
        try:
            last_domain = int(meta_value(db, "last_domain_stats_at") or "0")
        except ValueError:
            last_domain = 0
        pending_migration_codes = db.execute(
            """SELECT COUNT(*) AS count, MAX(expires_at) AS expires_at
                 FROM migration_codes
                WHERE account_id = ? AND used_at IS NULL AND expires_at > ?""",
            (account_id, timestamp),
        ).fetchone()
        deletion = (
            None if row["enabled"] else account_delete_readiness(db, row, timestamp)
        )
    domains = {}
    for item in domain_rows:
        date = datetime.datetime.fromtimestamp(
            item["bucket_start"], BEIJING_TZ
        ).strftime("%Y-%m-%d")
        key = (date, item["node_id"], item["node_name"], item["hostname"])
        domains[key] = domains.get(key, 0) + item["observed_seconds"]
    hourly = []
    for hour in range(current_hour, first_hour - 1, -3600):
        item = hourly_rows.get(hour)
        if not item or item["tx"] + item["rx"] == 0:
            continue
        canonical = {
            "tx": item["tx"],
            "rx": item["rx"],
            "online_seconds": item["online_seconds"],
        }
        tagged = node_hourly_rows.get(hour, [])
        for node in tagged:
            hourly.append({
                "hour": hour,
                "node_id": node["node_id"],
                "node_name": node["node_name"],
                "tx": node["tx"],
                "rx": node["rx"],
                "online_seconds": node["online_seconds"],
            })
        tagged_totals = {
            key: sum(node[key] for node in tagged) for key in canonical
        }
        if any(tagged_totals[key] > canonical[key] for key in canonical):
            raise RuntimeError("per-node usage exceeds canonical usage")
        unknown = {
            key: canonical[key] - tagged_totals[key]
            for key in canonical
        }
        if not tagged or any(unknown.values()):
            hourly.append({
                "hour": hour,
                "node_id": "",
                "node_name": "未知 / 历史数据",
                **unknown,
            })
    return {
        "timestamp": timestamp,
        "account": account_admin_view(row, period_start, timestamp),
        "devices": [dict(item) for item in devices],
        "hourly": hourly,
        "domains": [
            {
                "date": key[0], "node_id": key[1],
                "node_name": key[2] or "未知 / 历史数据",
                "hostname": key[3], "seconds": seconds,
            }
            for key, seconds in sorted(domains.items(), reverse=True)
        ],
        "last_stats": last_stats,
        "stats_fresh": last_stats >= timestamp - 120,
        "last_domain": last_domain,
        "domain_fresh": last_domain >= timestamp - 15,
        "migration": {
            "claimed": row["password_set_at"] is not None,
            "pending_codes": pending_migration_codes["count"],
            "latest_code_expiry": pending_migration_codes["expires_at"],
        },
        "deletion": deletion,
    }


ADMIN_CSS = """
@font-face{font-family:Manrope;src:url('/admin/static/manrope-v20-latin.woff2') format('woff2');font-style:normal;font-weight:200 800;font-display:swap;unicode-range:U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,U+0304,U+0308,U+0329,U+2000-206F,U+20AC,U+2122,U+2191,U+2193,U+2212,U+2215,U+FEFF,U+FFFD}
:root{color-scheme:light dark;--bg:#faf9f5;--ink:#101713;--muted:#536057;--accent:#164f36;--accent2:#eef4ec;--line:#d7ddd7;--field:#fff;--danger:#9d2929;--good:#17683f}
@media(prefers-color-scheme:dark){:root{--bg:#121713;--ink:#edf3ee;--muted:#b5c0b8;--accent:#79c693;--accent2:#1b261e;--line:#36423a;--field:#182019;--danger:#ff9c9c;--good:#8bd4a5}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.65 Manrope,system-ui,"Noto Sans SC","Microsoft YaHei",sans-serif}main{width:min(1180px,100%);margin:auto;padding:38px 20px 64px}.brand{margin:0 0 8px;color:var(--accent);font-size:14px;font-weight:800;letter-spacing:.02em}h1{margin:0;font-size:clamp(32px,6vw,50px);line-height:1.15}.account-title{display:flex;flex-wrap:wrap;align-items:baseline;gap:.22em}.account-title>span:first-child{min-width:0;overflow-wrap:anywhere}.account-tag{white-space:nowrap;font-family:Manrope,system-ui,sans-serif;font-variant-numeric:tabular-nums;color:var(--muted);font-weight:650}.title-status{white-space:nowrap;font-size:.34em;color:var(--muted);font-weight:750}h2{margin:0 0 16px;font-size:24px}h3{margin:28px 0 8px;font-size:18px}p{margin:0 0 14px}.lead{margin-top:13px;color:var(--muted);font-size:18px}.top{display:flex;align-items:flex-start;justify-content:space-between;gap:20px}.nav{display:flex;flex-wrap:wrap;align-items:center;justify-content:flex-end;gap:10px}.nav form{display:inline}.button,button{display:inline-flex;min-height:42px;align-items:center;justify-content:center;padding:0 15px;border:1px solid var(--accent);border-radius:7px;background:transparent;color:var(--accent);font:inherit;font-weight:750;text-decoration:none;cursor:pointer}.primary{background:var(--accent);color:var(--bg)}button:disabled{opacity:.55;cursor:not-allowed}.button:focus-visible,button:focus-visible,input:focus-visible,select:focus-visible{outline:3px solid var(--accent);outline-offset:3px}section{margin-top:34px;padding-top:28px;border-top:1px solid var(--line)}.section-head{display:flex;align-items:end;justify-content:space-between;gap:18px;margin-bottom:16px}.section-head h2{margin:0}.search{width:min(280px,100%)}.metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}.metric{padding:18px;border:1px solid var(--line);border-radius:9px;background:color-mix(in srgb,var(--field) 80%,transparent)}.metric strong{display:block;font-size:24px;line-height:1.25}.metric span,.hint{color:var(--muted);font-size:14px}.flash{margin-top:24px;padding:13px 15px;border-left:3px solid var(--good);background:var(--accent2);overflow-wrap:anywhere}.flash.error{border-color:var(--danger);color:var(--danger)}form.grid{display:grid;grid-template-columns:2fr 1fr 1fr auto;align-items:end;gap:12px}label{display:grid;gap:6px;font-weight:700}input,select{width:100%;min-height:44px;padding:0 12px;border:1px solid var(--line);border-radius:7px;background:var(--field);color:var(--ink);font:inherit}.table-wrap{overflow-x:auto;border:1px solid var(--line);border-radius:9px;background:var(--field)}table{width:100%;border-collapse:collapse;white-space:nowrap}th,td{padding:12px 13px;border-bottom:1px solid var(--line);text-align:left;vertical-align:middle}tr:last-child td{border-bottom:0}th{color:var(--muted);font-size:13px}.admin-status{font-weight:750}.admin-status.good{color:var(--good)}.node-controls{display:grid;grid-template-columns:minmax(180px,1fr) minmax(240px,2fr) minmax(150px,1fr) auto;align-items:end;gap:8px}.node-actions{display:flex;flex-wrap:wrap;gap:8px}.node-rate{display:grid;grid-template-columns:150px minmax(210px,1fr) auto;align-items:end;gap:8px;margin-top:10px}a{color:var(--accent)}code{padding:2px 5px;border-radius:4px;background:var(--accent2);font:14px Manrope,system-ui,sans-serif}.split{display:grid;grid-template-columns:1fr 1fr;gap:18px}.panel{padding:18px;border:1px solid var(--line);border-radius:9px}.panel form{display:grid;gap:12px}.danger-panel{border-color:var(--danger)}.notice{padding:14px 16px;border-left:3px solid var(--accent);background:var(--accent2)}.login{width:min(620px,100%);margin:8vh auto 0}.login form{display:grid;gap:18px;margin-top:24px}.danger{border-color:var(--danger);color:var(--danger)}.empty{padding:24px;color:var(--muted)}footer{margin-top:38px;padding-top:22px;border-top:1px solid var(--line);color:var(--muted);font-size:13px}
@media(max-width:760px){main{padding-top:28px}.top{display:block}.nav{justify-content:flex-start;margin-top:20px}.metrics{grid-template-columns:1fr 1fr}form.grid,.split,.node-controls,.node-rate{grid-template-columns:1fr}.section-head{align-items:stretch;flex-direction:column}.primary{color:var(--bg)}}
@media(max-width:430px){.metrics{grid-template-columns:1fr}.button,button{min-height:46px}}
"""


def admin_page(
    title, lead, content, csrf=None, flash=None, login=False,
    title_tag=None, title_status=None,
):
    title_value = str(title)
    title_text = html.escape(title_value)
    document_title = html.escape(
        " ".join(value for value in (title_value, title_tag) if value)
    )
    title_class = ""
    title_html = title_text
    if title_tag is not None:
        title_class = ' class="account-title"'
        title_html = (
            f"<span>{title_text}</span>"
            f'<span class="account-tag">{html.escape(str(title_tag))}</span>'
        )
        if title_status is not None:
            title_html += (
                f'<span class="title-status">{html.escape(str(title_status))}</span>'
            )
    lead_text = html.escape(str(lead))
    if login:
        navigation = ""
        main_class = ' class="container-xl login"'
        footer = ""
    else:
        csrf_value = html.escape(csrf or "", quote=True)
        navigation = f"""<nav class="nav"><a class="button" href="/admin/">总览</a>
<a class="button" href="">刷新</a><form action="/admin/logout" method="post">
<input type="hidden" name="csrf" value="{csrf_value}"><button type="submit">退出</button></form></nav>"""
        main_class = ' class="container-xl"'
        footer = f"<footer>管理员：{ADMIN_USERNAME} · 时间与流量月份均按北京时间（UTC+8）计算。</footer>"
    flash_html = ""
    if flash:
        kind, message = flash
        class_name = "flash error" if kind == "error" else "flash"
        flash_html = f'<div class="{class_name}" role="status">{html.escape(str(message))}</div>'
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light dark">
<link rel="icon" href="data:,"><link rel="stylesheet" href="/admin/static/tabler-1.4.0.min.css">
<title>{document_title} · Sam’s Hysteria2</title><style>{ADMIN_CSS}</style></head>
<body><main{main_class}><header class="top"><div><p class="brand">Sam’s Hysteria2 管理</p><h1{title_class}>{title_html}</h1>
<p class="lead">{lead_text}</p></div>{navigation}</header>{flash_html}{content}
{footer}</main></body></html>""".encode("utf-8")


def admin_login_page(message=None):
    error = "" if not message else f'<div class="flash error" role="alert">{html.escape(message)}</div>'
    content = f"""{error}<form action="/admin/login" method="post">
<label>管理员账号<input name="username" autocomplete="username" required maxlength="128"></label>
<label>密码<input name="password" type="password" autocomplete="current-password" required maxlength="1024"></label>
<button class="primary" type="submit">进入后台</button></form>"""
    return admin_page("管理员登录", "使用管理员账号和密码登录。", content, login=True)


def admin_overview_page(data, csrf, flash=None):
    csrf_value = html.escape(csrf, quote=True)
    online = "暂不可确认" if data["online_devices"] is None else str(data["online_devices"])
    updated = "尚无数据" if not data["last_stats"] else format_cn_time(data["last_stats"])
    rows = []
    for item in data["accounts"]:
        identity = html.escape(f"{item['name']} #{item['tag']}", quote=True)
        name = html.escape(item["name"])
        tag = html.escape(f"#{item['tag']}")
        account_online = (
            f"暂不可确认 / {item['total_devices']}"
            if not data["stats_fresh"]
            else f"{item['recent_devices']} / {item['total_devices']}"
        )
        status_class = "admin-status good" if item["status"] == "正常" else "admin-status"
        rows.append(
            f"""<tr data-account-row data-search="{identity.lower()}"><td><a href="/admin/account/{item['id']}">{name}</a></td>
<td><span class="account-tag">{tag}</span></td><td>{account_online}</td><td>{format_bytes(item['used'])}</td><td>{format_bytes(item['remaining'])}</td>
<td>{format_bytes(item['bonus'])}</td><td>{format_cn_time(item['expires_at'])}</td>
<td class="{status_class}">{item['status']}</td><td>{html.escape(item['migration'])}</td></tr>"""
        )
    if not rows:
        rows.append('<tr><td colspan="9" class="empty">暂无账号</td></tr>')
    node_rows = []
    status_labels = {"ok": "正常", "degraded": "降级", "down": "离线", "unknown": "未知"}
    reason_labels = {
        "closed": "未开放", "maintenance": "维护中", "shadow": "影子模式",
        "stale": "心跳过期", "stats_unavailable": "统计不可用",
        "cache_stale": "缓存未同步", "down": "离线",
        "agent_unsupported": "Agent 版本过低",
    }
    for node in data["nodes"]:
        status = status_labels.get(node["status"], "未知")
        availability = (
            "客户端可用" if node["available"]
            else reason_labels.get(node["unavailable_reason"], "不可用")
        )
        status_class = "admin-status good" if node["available"] else "admin-status"
        current = node["current_rate"]
        rate = usage_multiplier_text(current["multiplier_tenths"])
        effective = (
            "默认 1.0×" if current["effective_at"] is None
            else f"{format_cn_time(current['effective_at'])} / "
                 f"{'未应用' if current['first_applied_at'] is None else '已应用 ' + format_cn_time(current['first_applied_at'])}"
        )
        pending = node["next_rate"]
        pending_text = (
            "无待生效计划" if pending is None
            else f"下一档 {usage_multiplier_text(pending['multiplier_tenths'])} / "
                 f"{format_cn_time(pending['effective_at'])}"
        )
        node_id = urllib.parse.quote(node["id"], safe="")
        target = 0 if node["selectable"] else 1
        button = "关闭" if node["selectable"] else "开放"
        selected = {
            token: " selected" if node["accent_token"] == token else ""
            for token in ("gold", "blue", "orange")
        }
        disabled = "" if node["drain_ready"] else " disabled"
        cancel = ""
        if pending is not None:
            cancel = (
                f"<form action=\"/admin/node/{node_id}/rate-cancel\" method=\"post\">"
                f"<input type=\"hidden\" name=\"csrf\" value=\"{csrf_value}\">"
                f"<input type=\"hidden\" name=\"effective_at\" value=\"{pending['effective_at']}\">"
                f"<button type=\"submit\"{disabled}>取消倍率计划</button></form>"
            )
        node_rows.append(
            f"<tr><td><strong>{html.escape(node['display_name'])}</strong><br>"
            f"<span class=\"hint\">{html.escape(node['line_description'] or '—')}</span></td>"
            f"<td>{'紫色（兼容）' if node['accent_token'] == 'gold' else html.escape(node['accent_token'])}</td>"
            f"<td>{rate}<br><span class=\"hint\">{effective}<br>{pending_text}</span></td>"
            f"<td class=\"{status_class}\">{availability}<br><span class=\"hint\">{status}</span></td>"
            f"<td>{'主节点' if node['active'] else '备用'} / {html.escape(node['mode'] or '—')}<br>"
            f"<span class=\"hint\">{'已排空' if node['drain_ready'] else '未排空'}</span></td>"
            f"<td>{html.escape(node['agent_version'] or '—')} / v{node['config_version']}<br>"
            f"<span class=\"hint\">{format_cn_time(node['last_seen_at']) if node['last_seen_at'] else '从未'}</span></td>"
            f"<td><div class=\"node-actions\"><form action=\"/admin/node/{node_id}/selectable\" method=\"post\">"
            f"<input type=\"hidden\" name=\"csrf\" value=\"{csrf_value}\">"
            f"<input type=\"hidden\" name=\"selectable\" value=\"{target}\">"
            f"<button type=\"submit\">{button}</button></form>"
            f"<form action=\"/admin/node/{node_id}/default\" method=\"post\">"
            f"<input type=\"hidden\" name=\"csrf\" value=\"{csrf_value}\">"
            f"<button type=\"submit\"{' disabled' if node['active'] or not node['available'] else ''}>设为默认</button></form>"
            f"<form action=\"/admin/node/{node_id}/disable\" method=\"post\">"
            f"<input type=\"hidden\" name=\"csrf\" value=\"{csrf_value}\">"
            f"<button class=\"danger\" type=\"submit\"{disabled}>停用节点</button></form>{cancel}</div></td></tr>"
            f"<tr><td colspan=\"7\"><form class=\"node-controls\" action=\"/admin/node/{node_id}/metadata\" method=\"post\">"
            f"<input type=\"hidden\" name=\"csrf\" value=\"{csrf_value}\">"
            f"<label>显示名称<input name=\"display_name\" required maxlength=\"64\" value=\"{html.escape(node['display_name'], quote=True)}\"></label>"
            f"<label>线路说明（不含倍率）<input name=\"line_description\" maxlength=\"128\" value=\"{html.escape(node['line_description'], quote=True)}\"></label>"
            f"<label>主题<select name=\"accent_token\"><option value=\"gold\"{selected['gold']}>紫色（兼容）</option>"
            f"<option value=\"blue\"{selected['blue']}>蓝色</option><option value=\"orange\"{selected['orange']}>橙色</option></select></label>"
            f"<button type=\"submit\">保存线路说明</button></form>"
            f"<form class=\"node-rate\" action=\"/admin/node/{node_id}/rate-add\" method=\"post\">"
            f"<input type=\"hidden\" name=\"csrf\" value=\"{csrf_value}\">"
            f"<label>新倍率<input name=\"multiplier\" type=\"number\" min=\"0.1\" max=\"100\" step=\"0.1\" value=\"{current['multiplier_tenths'] / 10:.1f}\" required></label>"
            f"<label>生效时间（UTC+8）<input name=\"effective_at\" type=\"datetime-local\" required></label>"
            f"<button type=\"submit\"{disabled}>安排倍率</button></form></td></tr>"
        )
    if not node_rows:
        node_rows.append('<tr><td colspan="7" class="empty">尚未登记节点</td></tr>')
    content = f"""
<section><h2>节点与 Auth</h2><div class="table-wrap"><table><thead><tr><th>线路</th><th>色彩</th><th>计费倍率</th><th>客户端可选</th><th>角色 / 模式</th><th>Agent / 配置</th><th>操作</th></tr></thead>
<tbody>{''.join(node_rows)}</tbody></table></div></section>
<section><h2>服务概况</h2><div class="metrics">
<div class="metric"><strong>{data['valid_accounts']}</strong><span>启用且未到期账号</span></div>
<div class="metric"><strong>{online}</strong><span>在线设备</span></div>
<div class="metric"><strong>{format_bytes(data['recent_traffic'])}</strong><span>最近 24 小时原始流量</span></div>
<div class="metric"><strong>{updated}</strong><span>流量统计更新时间</span></div></div>
{'<p class="notice">统计超过两分钟未更新，在线状态暂不可确认。</p>' if not data['stats_fresh'] else ''}</section>
<section><h2>创建自定义激活码</h2><p class="hint">激活后服务期固定 30 天；激活码明文只在创建成功后显示一次。</p>
<form class="grid" action="/admin/codes" method="post"><input type="hidden" name="csrf" value="{csrf_value}">
<label>激活码<input name="code" required minlength="16" maxlength="128" pattern="[A-Za-z0-9_-]{{16,128}}" placeholder="hy2_xxxxxxxxxxxx"></label>
<label>每月基础额度（GB）<input name="quota_gb" type="number" min="1" max="10240" value="200" required></label>
<label>兑换有效期（小时）<input name="ttl_hours" type="number" min="1" max="168" value="24" required></label>
<button class="primary" type="submit">创建激活码</button></form></section>
<section><div class="section-head"><h2>账号</h2><label class="search">搜索账号<input id="account-search" type="search" autocomplete="off" placeholder="名称或编号"></label></div>
<div class="table-wrap"><table><thead><tr><th>账号</th><th>Tag</th><th>在线 / 总设备</th><th>本月已用</th><th>剩余额度</th><th>本月追加</th><th>到期时间</th><th>状态</th><th>迁移</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></div></section>
<script>(()=>{{const input=document.getElementById("account-search"),rows=[...document.querySelectorAll("[data-account-row]")];input?.addEventListener("input",()=>{{const query=input.value.trim().toLowerCase();rows.forEach(row=>row.hidden=!row.dataset.search.includes(query))}})}})();</script>"""
    return admin_page("管理总览", "查看账号、流量和设备状态。", content, csrf, flash)


def admin_account_page(data, csrf, flash=None):
    account = data["account"]
    csrf_value = html.escape(csrf, quote=True)
    expiry_value = ""
    if account["expires_at"] is not None:
        expiry_value = datetime.datetime.fromtimestamp(
            account["expires_at"], BEIJING_TZ
        ).strftime("%Y-%m-%dT%H:%M")
    device_rows = []
    for device in data["devices"]:
        device_id = html.escape(device["id"])
        if not device["enabled"]:
            state = "已撤销"
        elif not data["stats_fresh"]:
            state = "暂不可确认"
        elif device["last_seen_at"] and device["last_seen_at"] >= data["timestamp"] - 120:
            state = "在线"
        else:
            state = "离线"
        action = "—"
        if device["enabled"]:
            quoted = urllib.parse.quote(device["id"], safe="")
            action = f"""<form action="/admin/device/{quoted}/revoke" method="post" onsubmit="return confirm('确认撤销这台设备？')">
<input type="hidden" name="csrf" value="{csrf_value}">
<button class="danger" type="submit">撤销</button></form>"""
        device_rows.append(
            f"<tr><td><code>{device_id}</code></td><td>{html.escape(device['platform'])}</td>"
            f"<td>{state}</td><td>{html.escape(device['client_version'] or '—')}</td>"
            f"<td>{'已升级' if device['last_profile_at'] else '旧客户端/未联系'}</td>"
            f"<td>{format_cn_time(device['last_seen_at']) if device['last_seen_at'] else '从未'}</td><td>{action}</td></tr>"
        )
    if not device_rows:
        device_rows.append('<tr><td colspan="7" class="empty">暂无设备</td></tr>')
    hourly_rows = []
    for item in data["hourly"]:
        hour = format_hour_range(item["hour"])
        hourly_rows.append(
            f"<tr><td>{hour}</td><td>{html.escape(item['node_name'])}</td>"
            f"<td>{format_bytes(item['tx'])}</td><td>{format_bytes(item['rx'])}</td>"
            f"<td>{format_audit_duration(item['online_seconds'])}</td></tr>"
        )
    if not hourly_rows:
        hourly_rows.append('<tr><td colspan="5" class="empty">最近 48 小时没有流量记录</td></tr>')
    domain_rows = [
        f"<tr><td>{item['date']}</td><td>{html.escape(item['node_name'])}</td>"
        f"<td>{html.escape(item['hostname'])}</td><td>{format_duration(item['seconds'])}</td></tr>"
        for item in data["domains"]
    ]
    if not domain_rows:
        domain_rows.append('<tr><td colspan="4" class="empty">最近 24 小时没有可识别的域名记录</td></tr>')
    domain_updated = "尚无成功记录" if not data["last_domain"] else format_cn_time(data["last_domain"])
    migration = data["migration"]
    migration_state = "已设置账号密码" if migration["claimed"] else "待迁移认领"
    code_state = (
        f"{migration['pending_codes']} 个未使用，最近到期 {format_cn_time(migration['latest_code_expiry'])}"
        if migration["pending_codes"] else "没有未使用迁移码"
    )
    deletion_html = ""
    deletion = data["deletion"]
    if deletion is not None:
        confirmation_rows = []
        for node in deletion["nodes"]:
            state_class = "status good" if node["confirmed"] else "status"
            confirmed_at = (
                format_cn_time(node["confirmed_at"])
                if node["confirmed_at"] is not None else "—"
            )
            confirmation_rows.append(
                f"<tr><td>{html.escape(node['name'])}</td>"
                f'<td class="{state_class}">{html.escape(node["status"])}</td>'
                f"<td>{confirmed_at}</td></tr>"
            )
        if not confirmation_rows:
            confirmation_rows.append(
                '<tr><td colspan="3" class="empty">当前没有启用节点，无需等待节点确认</td></tr>'
            )
        disabled = "" if deletion["ready"] else " disabled aria-disabled=\"true\""
        readiness = (
            "所有启用节点已确认停用快照，可以永久删除。"
            if deletion["ready"] else
            "尚未满足安全删除条件；请等待所有启用节点确认。"
        )
        account_uid = html.escape(account["account_uid"], quote=True)
        confirmation = html.escape(
            f"永久删除 {account['name']} #{account['tag']}？"
            "此操作会删除账号、设备、激活码、登录与迁移会话、流量和域名记录，且无法撤销。",
            quote=True,
        )
        deletion_html = f"""
<section><h2>永久删除账号</h2><div class="panel danger-panel">
<p><strong>不可撤销。</strong> {readiness}</p>
<div class="table-wrap"><table><thead><tr><th>启用节点</th><th>停用同步</th><th>确认时间</th></tr></thead>
<tbody>{''.join(confirmation_rows)}</tbody></table></div>
<form action="/admin/account/{account['id']}/delete" method="post" data-confirm="{confirmation}" onsubmit="return confirm(this.dataset.confirm)">
<input type="hidden" name="csrf" value="{csrf_value}"><input type="hidden" name="account_uid" value="{account_uid}">
<button class="danger" type="submit"{disabled}>永久删除账号</button></form></div></section>"""
    content = f"""
<section><p><a href="/admin/">← 返回总览</a></p><div class="metrics">
<div class="metric"><strong>{format_bytes(account['quota_bytes'])}</strong><span>基础月额度</span></div>
<div class="metric"><strong>{format_bytes(account['bonus'])}</strong><span>本月追加</span></div>
<div class="metric"><strong>{format_bytes(account['used'])}</strong><span>本月已用</span></div>
<div class="metric"><strong>{format_bytes(account['remaining'])}</strong><span>本月剩余</span></div></div>
<p class="hint">状态：{account['status']} · 到期：{format_cn_time(account['expires_at'])}</p></section>
<section><h2>迁移与登录</h2><div class="notice">状态：{migration_state} · {code_state}。迁移码、重置密码和重新激活码只在操作成功后显示一次。</div>
<div class="split"><div class="panel"><form action="/admin/account/{account['id']}/migration-code" method="post">
<input type="hidden" name="csrf" value="{csrf_value}"><button class="primary" type="submit">生成迁移码</button></form></div>
<div class="panel"><form action="/admin/account/{account['id']}/password-reset" method="post" onsubmit="return confirm('确认重置账号密码并注销现有登录会话？')">
<input type="hidden" name="csrf" value="{csrf_value}"><button class="danger" type="submit">重置账号密码</button></form></div>
<div class="panel"><form action="/admin/account/{account['id']}/cleanup" method="post" onsubmit="return confirm('确认清理旧登录？现有设备会全部退出，但额度和审计记录会保留。')">
<input type="hidden" name="csrf" value="{csrf_value}"><input type="hidden" name="account_uid" value="{html.escape(account['account_uid'], quote=True)}">
<button class="danger" type="submit">清理旧账号登录</button></form></div></div></section>
<section><h2>调整账号</h2><div class="split"><div class="panel"><form action="/admin/account/{account['id']}/quota" method="post">
<input type="hidden" name="csrf" value="{csrf_value}"><label>基础月额度（GB）<input name="quota_gb" type="number" min="1" max="10240" value="{account['quota_bytes'] // 1024 ** 3}" required></label>
<button class="primary" type="submit">保存基础额度</button></form></div><div class="panel"><form action="/admin/account/{account['id']}/topup" method="post">
<input type="hidden" name="csrf" value="{csrf_value}"><label>追加一次性流量（GB）<input name="amount_gb" type="number" min="1" max="10240" required></label>
<p class="hint">只在当前北京时间自然月有效，可多次累加。</p><button class="primary" type="submit">追加流量</button></form></div>
<div class="panel"><form action="/admin/account/{account['id']}/expiry" method="post"><input type="hidden" name="csrf" value="{csrf_value}">
<label>到期时间（北京时间）<input name="expires_at" type="datetime-local" value="{expiry_value}" required></label>
<p class="hint">可以设为过去时间，让账号立即到期。</p><button class="primary" type="submit">保存到期时间</button></form></div></div></section>
<section><h2>设备</h2>{'<p class="notice">流量统计已过期，设备在线状态暂不可确认。</p>' if not data['stats_fresh'] else ''}
<div class="table-wrap"><table><thead><tr><th>设备标识</th><th>平台</th><th>状态</th><th>版本</th><th>迁移</th><th>最后在线</th><th>操作</th></tr></thead><tbody>{''.join(device_rows)}</tbody></table></div></section>
<section><h2>最近 48 小时流量审计</h2><p class="hint">仅显示产生流量的北京时间（UTC+8）整点区间，并按线路拆分；零流量小时不显示。</p>
<div class="table-wrap"><table><thead><tr><th>固定时间段</th><th>线路</th><th>上传</th><th>下载</th><th>设备-线路在线时长</th></tr></thead><tbody>{''.join(hourly_rows)}</tbody></table></div></section>
<section><h2>域名观测</h2><div class="notice">观测时长是代理 TCP 连接被采样到的估算活跃时间，不是网页停留时间。短连接、ECH、UDP/HTTP3、纯 IP、无法识别的协议和 Rule 模式直连流量可能缺失；数量过多时页面只显示最近记录。</div>
<h3>当前连接</h3><p class="hint" id="current-connections-status">正在读取；之后每 5 秒更新。</p>
<div class="table-wrap"><table><thead><tr><th>线路</th><th>当前可识别的完整主机名</th></tr></thead>
<tbody id="current-connections" data-url="/admin/account/{account['id']}/connections"><tr><td colspan="2" class="empty">正在读取当前连接…</td></tr></tbody></table></div>
<h3>最近 24 小时记录</h3>
<p class="hint">最后成功观测：{domain_updated}。{'域名观测暂不可用。' if not data['domain_fresh'] else '观测运行正常。'}</p>
<div class="table-wrap"><table><thead><tr><th>北京时间日期</th><th>线路</th><th>完整主机名</th><th>估算观测时长</th></tr></thead><tbody>{''.join(domain_rows)}</tbody></table></div></section>
{deletion_html}
<script>(()=>{{const rows=document.getElementById("current-connections"),status=document.getElementById("current-connections-status");
const draw=items=>{{rows.replaceChildren();if(!items.length){{const row=rows.insertRow(),cell=row.insertCell();cell.colSpan=2;cell.className="empty";cell.textContent="当前没有可识别的代理 TCP 域名连接";return}}items.forEach(item=>{{const row=rows.insertRow();row.insertCell().textContent=item.node_name;row.insertCell().textContent=item.hostname}})}};
async function refreshConnections(){{try{{const response=await fetch(rows.dataset.url,{{headers:{{Accept:"application/json"}},cache:"no-store",referrerPolicy:"no-referrer"}});const data=await response.json();if(!response.ok)throw new Error(data.error);draw(data.connections);status.textContent=`最后刷新：${{data.updated_at}} · 每 5 秒更新${{data.truncated?" · 仅显示部分域名":""}}`}}catch(error){{status.textContent=error.message==="connections_incomplete"?"数据不完整，将在 5 秒后重试。":"当前连接暂不可读取，将在 5 秒后重试。"}}window.setTimeout(refreshConnections,5000)}}refreshConnections()}})();</script>"""
    return admin_page(
        account["name"],
        "账号详情、近 48 小时流量与近 24 小时域名审计。",
        content,
        csrf,
        flash,
        title_tag=f"#{account['tag']}",
        title_status=account["status"],
    )


def normalize_http_host(value):
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 253
        or any(character.isspace() for character in value)
        or "," in value
    ):
        raise ValueError
    try:
        parsed = urllib.parse.urlsplit("//" + value)
        hostname = parsed.hostname
        parsed.port
    except ValueError:
        raise ValueError from None
    if (
        not hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
        or not re.fullmatch(r"[A-Za-z0-9.-]+", hostname)
    ):
        raise ValueError
    return hostname.rstrip(".").lower()


def central_proxy_identity(peer, host, real_ip, scheme, allowed_hosts):
    try:
        if not ipaddress.ip_address(peer).is_loopback or scheme != "https":
            raise ValueError
        if not isinstance(real_ip, str) or "%" in real_ip or "," in real_ip:
            raise ValueError
        source = str(ipaddress.ip_address(real_ip))
        hostname = normalize_http_host(host)
    except ValueError:
        raise ValueError("invalid proxy request") from None
    if hostname not in allowed_hosts:
        raise LookupError("unknown host")
    return hostname, source


class LimitedHTTPServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32

    def __init__(self, address, handler, max_threads=32):
        self._slots = threading.BoundedSemaphore(max_threads)
        self.ssl_context = None
        super().__init__(address, handler)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            if self.ssl_context is not None:
                try:
                    request.settimeout(10)
                    request = self.ssl_context.wrap_socket(
                        request, server_side=True, do_handshake_on_connect=False
                    )
                    request.do_handshake()
                except (OSError, ValueError):
                    self.shutdown_request(request)
                    return
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


def make_handler(cfg, master_key, public, runtime=None):
    central = runtime is not None
    united = portal.Portal(sys.modules[__name__], cfg, master_key) if public and cfg.get("portal_origin") else None
    download_slots = threading.BoundedSemaphore(4)
    admin_state = AdminState() if public else None
    admin_login_slot = threading.BoundedSemaphore(1) if public else None
    account_ip_failures = AdminState() if public else None
    account_identity_failures = AdminState() if public else None
    account_login_slots = threading.BoundedSemaphore(2) if public else None
    admin_origin = cfg.get(
        "admin_origin",
        f"https://{cfg['sni']}:{int(cfg.get('public_port', 17748))}",
    )
    admin_assets = {}
    if public:
        asset_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "admin")
        for route, (filename, content_type, expected_hash) in ADMIN_STATIC_FILES.items():
            path = os.path.join(asset_dir, filename)
            with open(path, "rb") as source:
                body = source.read()
            if content_type.startswith("text/"):
                body = body.replace(b"\r\n", b"\n")
            if hashlib.sha256(body).hexdigest() != expected_hash:
                raise ValueError(f"administrator asset checksum mismatch: {filename}")
            admin_assets[route] = (body, content_type)
    artifacts = {} if central else {
        "/download/" + os.path.basename(cfg["download_apk"]): (
            cfg["download_apk"],
            "application/vnd.android.package-archive",
        ),
        "/download/" + os.path.basename(cfg["download_source"]): (
            cfg["download_source"],
            "application/zip",
        ),
    }
    internal_paths = {
        "/internal/v1/auth/snapshot",
        "/internal/v1/traffic",
        "/internal/v1/domains",
        "/internal/v1/heartbeat",
    }

    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = ""
        sys_version = ""
        header_deadline_seconds = PUBLIC_HEADER_DEADLINE_SECONDS if public else None
        body_deadline_seconds = PUBLIC_BODY_DEADLINE_SECONDS if public else None

        def setup(self):
            self._read_deadline_lock = threading.Lock()
            self._read_deadline_timer = None
            self._read_deadline_expired = False
            super().setup()
            self.connection.settimeout(10)

        def finish(self):
            self._cancel_read_deadline()
            super().finish()

        def _arm_read_deadline(self, seconds):
            if seconds is None:
                return

            timer = None

            def expire():
                with self._read_deadline_lock:
                    if self._read_deadline_timer is not timer:
                        return
                    self._read_deadline_timer = None
                    self._read_deadline_expired = True
                    self.close_connection = True
                    try:
                        self.connection.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass

            timer = threading.Timer(seconds, expire)
            timer.daemon = True
            with self._read_deadline_lock:
                self._read_deadline_expired = False
                self._read_deadline_timer = timer
            timer.start()

        def _cancel_read_deadline(self):
            with self._read_deadline_lock:
                timer = self._read_deadline_timer
                expired = self._read_deadline_expired
                self._read_deadline_timer = None
                if timer is not None:
                    timer.cancel()
                return expired

        def _read_deadline_has_expired(self):
            with self._read_deadline_lock:
                return self._read_deadline_expired

        def handle_one_request(self):
            self._arm_read_deadline(self.header_deadline_seconds)
            try:
                super().handle_one_request()
            except OSError:
                if not self._read_deadline_has_expired():
                    raise
                self.close_connection = True
            finally:
                self._cancel_read_deadline()

        def parse_request(self):
            try:
                parsed = super().parse_request()
            finally:
                expired = self._cancel_read_deadline()
            if expired:
                self.close_connection = True
                return False
            return parsed

        def read_small_body(self, length):
            if self.body_deadline_seconds is None:
                return self.rfile.read(length)
            self._arm_read_deadline(self.body_deadline_seconds)
            try:
                body = self.rfile.read(length)
            except OSError:
                expired = self._cancel_read_deadline()
                if expired:
                    raise RequestReadAborted from None
                raise
            expired = self._cancel_read_deadline()
            if expired or len(body) != length:
                self.close_connection = True
                raise RequestReadAborted
            return body

        def log_message(self, _format, *args):
            pass

        def single_header(self, name):
            values = self.headers.get_all(name, ())
            if len(values) != 1:
                raise ValueError
            return values[0]

        def central_guard(self):
            if not central:
                self._source_address = self.client_address[0]
                return True
            try:
                hostname, source = central_proxy_identity(
                    self.client_address[0],
                    self.single_header("Host"),
                    self.single_header("X-Real-IP"),
                    self.single_header("X-Forwarded-Proto"),
                    {cfg["api_host"], cfg["admin_host"], cfg["download_host"]} | ({united.host} if united else set()),
                )
            except LookupError:
                self.send_json(421, {"error": "misdirected request"})
                return False
            except ValueError:
                self.send_json(400, {"error": "invalid proxy request"})
                return False
            path = urllib.parse.urlsplit(self.path).path
            admin_path = path == "/admin" or path.startswith("/admin/")
            admin_path = admin_path or path == "/nfc" or path.startswith("/nfc/")
            expected_host = (
                united.host if united and hostname == united.host and (path in {"/", "/portal.js", "/Geist-Variable.woff2"} or path.startswith("/portal-api/"))
                else cfg["admin_host"] if admin_path
                else cfg["download_host"] if hostname == cfg["download_host"]
                else cfg["api_host"]
            )
            if hostname != expected_host:
                self.send_json(421, {"error": "misdirected request"})
                return False
            if hostname == cfg["download_host"] and self.command not in {"GET", "HEAD"}:
                self.send_json(404, {"error": "not found"})
                return False
            if path.startswith("/internal/") and (
                self.headers.get_all("Origin") or self.headers.get_all("Cookie")
            ):
                self.send_json(400, {"error": "invalid request"})
                return False
            self._source_address = source
            self._central_host = hostname
            return True

        def source_address(self):
            return getattr(self, "_source_address", self.client_address[0])

        def is_portal(self):
            return united is not None and self.headers.get("Host") == united.host

        def maintenance_blocks_public_write(self):
            if not central:
                return False
            try:
                with closing(db_connect(cfg["db"])) as db:
                    blocked = maintenance_enabled(db)
            except Exception:
                blocked = True
            if blocked:
                self.send_json(
                    503, {"error": "maintenance"}, retry_after=60
                )
            return blocked

        def send_json(self, status, data, head_only=False, retry_after=None):
            body = json.dumps(data, separators=(",", ":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            if retry_after is not None:
                self.send_header("Retry-After", str(retry_after))
            self.end_headers()
            if not head_only:
                self.wfile.write(body)

        def send_node_response(self, status, body, context):
            timestamp = now_ts()
            body_hash = hashlib.sha256(body).hexdigest()
            signature = node_response_signature(
                context["key"],
                context["node_id"],
                context["instance_id"],
                context["sequence"],
                context["canonical"],
                status,
                timestamp,
                body,
            )
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Sam-Node", context["node_id"])
            self.send_header("X-Sam-Instance", context["instance_id"])
            self.send_header("X-Sam-Sequence", str(context["sequence"]))
            self.send_header("X-Sam-Timestamp", str(timestamp))
            self.send_header("X-Sam-Body-SHA256", body_hash)
            self.send_header("X-Sam-Signature", signature)
            self.end_headers()
            self.wfile.write(body)

        def send_cookies(self, cookies):
            if isinstance(cookies, str):
                cookies = (cookies,)
            for cookie in cookies or ():
                self.send_header("Set-Cookie", cookie)

        def send_admin_html(self, status, body, head_only=False, cookie=None, retry_after=None):
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "same-origin")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; style-src 'self' 'unsafe-inline'; font-src 'self'; "
                "script-src 'unsafe-inline'; img-src data:; connect-src 'self'; "
                "form-action 'self'; base-uri 'none'; "
                "object-src 'none'; frame-ancestors 'none'",
            )
            self.send_cookies(cookie)
            if retry_after is not None:
                self.send_header("Retry-After", str(retry_after))
            self.end_headers()
            if not head_only:
                self.wfile.write(body)

        def admin_redirect(self, location, cookie=None, status=303):
            self.send_response(status)
            self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.send_cookies(cookie)
            self.end_headers()

        def send_admin_asset(self, body, content_type, head_only=False):
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.end_headers()
            if not head_only:
                self.wfile.write(body)

        def read_form(self, max_body=MAX_BODY):
            media_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if media_type != "application/x-www-form-urlencoded":
                raise ValueError("invalid form")
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                raise ValueError("invalid form") from None
            if length < 1 or length > max_body:
                raise ValueError("invalid form")
            values = urllib.parse.parse_qs(
                self.read_small_body(length).decode("utf-8"),
                keep_blank_values=True,
                strict_parsing=True,
                max_num_fields=10,
            )
            if any(len(value) != 1 for value in values.values()):
                raise ValueError("invalid form")
            return {key: value[0] for key, value in values.items()}

        def admin_cookie_token(self, name="sam_admin"):
            try:
                cookie = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
                token = cookie[name].value
            except (http.cookies.CookieError, KeyError):
                return None
            return token if re.fullmatch(r"[A-Za-z0-9_-]{40,128}", token) else None

        def admin_session(self):
            token = self.admin_cookie_token()
            version = admin_credential_version(cfg["db"])
            return token, admin_state.session(token, version, now_ts())

        def bearer(self):
            value = self.headers.get("Authorization", "")
            if not value.startswith("Bearer "):
                raise ActivationError
            token = value[7:]
            if not token or len(token) > 4096 or any(ord(char) < 33 for char in token):
                raise ActivationError
            return token

        def client_version_header(self):
            values = self.headers.get_all("X-Sam-Client-Version", ())
            if len(values) > 1:
                raise ValueError("duplicate client version")
            return values[0] if values else None

        def send_client_update_required(self, error):
            download_url = (
                f"https://{cfg['download_host']}/"
                if central else "/download/"
            )
            self.send_json(
                426,
                {
                    "error": "client_update_required",
                    "minimum_version": error.minimum_version,
                    "download_url": download_url,
                },
            )

        def account_rate_limited(self, key, timestamp):
            return account_ip_failures.rate_limited(
                self.source_address(), timestamp
            ) or account_identity_failures.rate_limited(key, timestamp)

        def record_account_failure(self, key, timestamp):
            account_ip_failures.record_failure(self.source_address(), timestamp)
            account_identity_failures.record_failure(key, timestamp)

        def send_admin_not_found(self, head_only=False):
            self.send_admin_html(
                404,
                admin_page("找不到页面", "请求的管理页面不存在。", "", login=True),
                head_only,
            )

        def route_admin_get(self, head_only=False):
            target = urllib.parse.urlsplit(self.path)
            if not target.path.startswith("/admin"):
                return False
            if target.query or target.fragment:
                self.send_admin_not_found(head_only)
                return True
            asset = admin_assets.get(target.path)
            if asset:
                self.send_admin_asset(*asset, head_only=head_only)
                return True
            if target.path == "/admin":
                self.admin_redirect("/admin/", status=302)
                return True
            token, session = self.admin_session()
            if target.path == "/admin/login":
                if session:
                    self.admin_redirect("/admin/", status=302)
                else:
                    self.send_admin_html(200, admin_login_page(), head_only)
                return True
            match = re.fullmatch(r"/admin/account/([1-9][0-9]*)", target.path)
            connections_match = re.fullmatch(
                r"/admin/account/([1-9][0-9]*)/connections", target.path
            )
            if target.path != "/admin/" and not (united and target.path == "/admin/portal") and not match and not connections_match:
                self.send_admin_not_found(head_only)
                return True
            if not session:
                expired = (
                    "sam_admin=; Path=/admin; Max-Age=0; Secure; HttpOnly; SameSite=Strict",
                    "sam_admin=; Path=/; Max-Age=0; Secure; HttpOnly; SameSite=Strict",
                )
                self.admin_redirect("/admin/login", cookie=expired, status=302)
                return True
            if connections_match:
                try:
                    connections = current_account_connections(
                        cfg["db"], cfg, int(connections_match.group(1)), runtime,
                        include_nodes=True,
                    )
                    if connections is None:
                        self.send_admin_not_found(head_only)
                        return True
                    connection_rows, truncated = connections
                    self.send_json(
                        200,
                        {
                            "connections": connection_rows,
                            "hostnames": sorted({
                                item["hostname"] for item in connection_rows
                            }),
                            "truncated": truncated,
                            "updated_at": format_cn_time(now_ts()),
                        },
                        head_only,
                    )
                except ConnectionsIncomplete:
                    self.send_json(
                        503, {"error": "connections_incomplete"}, head_only
                    )
                except Exception:
                    self.send_json(
                        503, {"error": "current connections unavailable"}, head_only
                    )
                return True
            flash = admin_state.pop_flash(token)
            try:
                if united and target.path == "/admin/portal":
                    body = admin_page("United Portal", "账号、邮件及节点介绍", united.admin_panel(session["csrf"]), session["csrf"], flash)
                elif match:
                    body = admin_account_page(
                        admin_account_detail(cfg["db"], int(match.group(1))),
                        session["csrf"],
                        flash,
                    )
                    if united:
                        text = body.decode("utf-8")
                        start = text.index('<section><h2>迁移与登录</h2>')
                        end = text.index('<section><h2>调整账号</h2>', start)
                        body = (text[:start] + united.admin_panel(session["csrf"], int(match.group(1))) + text[end:]).encode("utf-8")
                else:
                    body = admin_overview_page(
                        admin_overview(cfg["db"]), session["csrf"], flash
                    )
                if united:
                    body = body.replace(b'<nav class="nav">', b'<nav class="nav"><a class="button" href="/admin/portal">United Portal</a>', 1)
                self.send_admin_html(200, body, head_only)
            except ValueError:
                self.send_admin_not_found(head_only)
            except Exception:
                self.send_admin_html(
                    503,
                    admin_page(
                        "暂时无法读取后台",
                        "请稍后刷新重试。",
                        "",
                        session["csrf"],
                    ),
                    head_only,
                )
            return True

        def route_admin_post(self):
            target = urllib.parse.urlsplit(self.path)
            if not target.path.startswith("/admin"):
                return False
            if target.query or target.fragment:
                self.send_admin_not_found()
                return True
            address = self.source_address()
            timestamp = now_ts()
            if target.path == "/admin/login":
                if self.headers.get_all("Origin", ()) != [admin_origin]:
                    self.send_admin_html(403, admin_login_page("账号或密码错误"))
                    return True
                if admin_state.rate_limited(address, timestamp):
                    print(f"admin login rate-limited source={address}", file=sys.stderr, flush=True)
                    self.send_admin_html(
                        429, admin_login_page("账号或密码错误"), retry_after=ADMIN_FAILURE_WINDOW
                    )
                    return True
                try:
                    form = self.read_form()
                except RequestReadAborted:
                    return True
                except Exception:
                    form = None
                if not admin_login_slot.acquire(blocking=False):
                    print(f"admin login rate-limited source={address}", file=sys.stderr, flush=True)
                    self.send_admin_html(
                        429, admin_login_page("账号或密码错误"), retry_after=ADMIN_FAILURE_WINDOW
                    )
                    return True
                try:
                    if admin_state.rate_limited(address, timestamp):
                        print(f"admin login rate-limited source={address}", file=sys.stderr, flush=True)
                        self.send_admin_html(
                            429,
                            admin_login_page("账号或密码错误"),
                            retry_after=ADMIN_FAILURE_WINDOW,
                        )
                        return True
                    try:
                        if form is None:
                            raise ValueError
                        version = verify_admin_password(
                            cfg["db"], form.get("username"), form.get("password")
                        )
                    except Exception:
                        version = None
                    if version is None:
                        admin_state.record_failure(address, timestamp)
                        print(f"admin login failed source={address}", file=sys.stderr, flush=True)
                        self.send_admin_html(401, admin_login_page("账号或密码错误"))
                        return True
                    admin_state.clear_failures(address)
                    token, _ = admin_state.create_session(version, timestamp)
                    cookies = (
                        "sam_admin=; Path=/admin; Max-Age=0; Secure; HttpOnly; SameSite=Strict",
                        "sam_admin=; Path=/; Max-Age=0; Secure; HttpOnly; SameSite=Strict",
                        "sam_admin_step=; Path=/admin/step-up; Max-Age=0; Secure; HttpOnly; SameSite=Strict",
                        "sam_admin_nfc=; Path=/nfc/; Max-Age=0; Secure; HttpOnly; SameSite=Strict",
                        f"sam_admin={token}; Path=/admin; Max-Age={ADMIN_SESSION_SECONDS}; Secure; HttpOnly; SameSite=Strict",
                    )
                    print(f"admin login succeeded source={address}", file=sys.stderr, flush=True)
                    self.admin_redirect("/admin/", cookie=cookies)
                    return True
                finally:
                    admin_login_slot.release()

            valid_paths = {
                "/admin/logout",
                "/admin/codes",
            }
            portal_action = re.fullmatch(r"/admin/portal/(create|reset|resend|disable|revoke-subscriptions|node-guide)", target.path) if united else None
            account_action = re.fullmatch(
                r"/admin/account/([1-9][0-9]*)/(quota|topup|expiry|migration-code|password-reset|cleanup|delete)",
                target.path,
            )
            device_action = re.fullmatch(
                r"/admin/device/([A-Za-z0-9_-]{16,128})/revoke", target.path
            )
            node_action = re.fullmatch(
                r"/admin/node/([a-z0-9][a-z0-9_-]{0,63})/"
                r"(selectable|metadata|rate-add|rate-cancel|default|disable)",
                target.path,
            )
            if (
                target.path not in valid_paths
                and not account_action
                and not device_action
                and not node_action
                and not portal_action
            ):
                self.send_admin_not_found()
                return True
            token, session = self.admin_session()
            if not session:
                self.admin_redirect("/admin/login", status=303)
                return True
            if self.headers.get_all("Origin", ()) != [admin_origin]:
                self.send_admin_html(
                    403,
                    admin_page("请求被拒绝", "请从管理页面重新提交。", "", session["csrf"]),
                )
                return True
            try:
                form = self.read_form(40000 if portal_action and portal_action.group(1) == "node-guide" else MAX_BODY)
            except RequestReadAborted:
                return True
            except (ValueError, UnicodeError):
                self.send_admin_html(
                    400,
                    admin_page("表单无效", "请返回后重新填写。", "", session["csrf"]),
                )
                return True
            if not hmac.compare_digest(form.get("csrf", ""), session["csrf"]):
                self.send_admin_html(
                    403,
                    admin_page("请求被拒绝", "请刷新管理页面后重试。", "", session["csrf"]),
                )
                return True
            if target.path == "/admin/logout":
                admin_state.discard(token)
                print(
                    f"admin action=logout source={address} result=success",
                    file=sys.stderr,
                    flush=True,
                )
                expired = "sam_admin=; Path=/admin; Max-Age=0; Secure; HttpOnly; SameSite=Strict"
                self.admin_redirect(
                    "/admin/login",
                    cookie=(
                        expired,
                        "sam_admin=; Path=/; Max-Age=0; Secure; HttpOnly; SameSite=Strict",
                        "sam_admin_step=; Path=/admin/step-up; Max-Age=0; Secure; HttpOnly; SameSite=Strict",
                        "sam_admin_nfc=; Path=/nfc/; Max-Age=0; Secure; HttpOnly; SameSite=Strict",
                    ),
                )
                return True
            try:
                if portal_action:
                    message = united.admin_action(portal_action.group(1), form)
                    admin_state.set_flash(token, "success", message)
                    redirect = "/admin/portal"
                    action_name = "portal-" + portal_action.group(1)
                    action_target = form.get("account_id", "new")
                elif united and account_action and account_action.group(2) in {"migration-code", "password-reset"}:
                    raise portal.Error("请使用邮箱验证和密码重置邮件。")
                elif target.path == "/admin/codes":
                    code = form.get("code", "")
                    quota_gb = int(form.get("quota_gb", ""))
                    ttl_hours = int(form.get("ttl_hours", ""))
                    code_create(
                        cfg["db"], ttl_hours, quota_gb * 1024 ** 3, code=code
                    )
                    admin_state.set_flash(token, "success", f"激活码已创建：{code}")
                    redirect = "/admin/"
                    action_name = "code-created"
                    action_target = "new"
                elif account_action and account_action.group(2) == "quota":
                    account_id = int(account_action.group(1))
                    quota_gb = int(form.get("quota_gb", ""))
                    account_set_quota(cfg["db"], account_id, quota_gb * 1024 ** 3)
                    admin_state.set_flash(token, "success", f"基础月额度已改为 {quota_gb} GB")
                    redirect = f"/admin/account/{account_id}"
                    action_name = "account-quota"
                    action_target = account_id
                elif account_action and account_action.group(2) == "topup":
                    account_id = int(account_action.group(1))
                    amount_gb = int(form.get("amount_gb", ""))
                    account_topup(cfg["db"], account_id, amount_gb * 1024 ** 3)
                    admin_state.set_flash(token, "success", f"已追加 {amount_gb} GB 当月流量")
                    redirect = f"/admin/account/{account_id}"
                    action_name = "account-topup"
                    action_target = account_id
                elif account_action and account_action.group(2) == "expiry":
                    account_id = int(account_action.group(1))
                    value = form.get("expires_at", "")
                    if not re.fullmatch(
                        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::[0-9]{2})?",
                        value,
                    ):
                        raise ValueError("invalid expiry")
                    parsed = datetime.datetime.fromisoformat(value)
                    if parsed.tzinfo is not None:
                        raise ValueError("invalid expiry")
                    expires_at = int(parsed.replace(tzinfo=BEIJING_TZ).timestamp())
                    account_set_expiry(cfg["db"], account_id, expires_at)
                    admin_state.set_flash(token, "success", "到期时间已更新")
                    redirect = f"/admin/account/{account_id}"
                    action_name = "account-expiry"
                    action_target = account_id
                elif account_action and account_action.group(2) == "migration-code":
                    account_id = int(account_action.group(1))
                    migration_code = migration_code_create(cfg["db"], account_id)
                    admin_state.set_flash(token, "success", f"迁移码（24 小时内使用）：{migration_code}")
                    redirect = f"/admin/account/{account_id}"
                    action_name = "migration-code-created"
                    action_target = account_id
                elif account_action and account_action.group(2) == "password-reset":
                    account_id = int(account_action.group(1))
                    password = account_password_reset(cfg["db"], account_id)
                    admin_state.set_flash(token, "success", f"新账号密码（仅显示一次）：{password}")
                    redirect = f"/admin/account/{account_id}"
                    action_name = "account-password-reset"
                    action_target = account_id
                elif account_action and account_action.group(2) == "cleanup":
                    account_id = int(account_action.group(1))
                    result = account_cleanup_for_registration(
                        cfg["db"], account_id, form.get("account_uid", ""), runtime
                    )
                    admin_state.set_flash(
                        token, "success",
                        f"旧登录已清理；24 小时内使用重新激活码：{result['code']}",
                    )
                    redirect = f"/admin/account/{account_id}"
                    action_name = "account-cleanup"
                    action_target = account_id
                elif account_action and account_action.group(2) == "delete":
                    account_id = int(account_action.group(1))
                    account_delete(
                        cfg["db"], account_id, form.get("account_uid", ""),
                        runtime,
                    )
                    admin_state.set_flash(token, "success", "账号已永久删除")
                    redirect = "/admin/"
                    action_name = "account-delete"
                    action_target = account_id
                elif node_action:
                    node_id = node_action.group(1)
                    node_operation = node_action.group(2)
                    if node_operation == "selectable":
                        if form.get("selectable") not in {"0", "1"}:
                            raise ValueError("invalid node selection state")
                        selectable = form["selectable"] == "1"
                        node_selectable_set(
                            cfg["db"], node_id, selectable
                        )
                        message = (
                            "线路已开放给客户端"
                            if selectable else "线路已停止新选择"
                        )
                    elif node_operation == "metadata":
                        node_metadata_set(
                            cfg["db"], node_id, form.get("display_name", ""),
                            form.get("line_description", ""),
                            form.get("accent_token", ""),
                        )
                        message = "线路说明已更新"
                    elif node_operation == "rate-add":
                        multiplier = parse_usage_multiplier(
                            form.get("multiplier", "")
                        )
                        effective_at = parse_cn_datetime(
                            form.get("effective_at", "")
                        )
                        node_rate_add(
                            cfg["db"], node_id, multiplier, effective_at,
                        )
                        message = "新倍率计划已安排"
                    elif node_operation == "rate-cancel":
                        effective_at = int(form.get("effective_at", ""))
                        node_rate_cancel(
                            cfg["db"], node_id, effective_at
                        )
                        message = "倍率计划已取消"
                    elif node_operation == "default":
                        node_set_default(cfg["db"], node_id)
                        message = "默认线路已切换"
                    else:
                        node_disable(cfg["db"], node_id)
                        message = "节点已停用"
                    admin_state.set_flash(token, "success", message)
                    redirect = "/admin/"
                    action_name = f"node-{node_operation}"
                    action_target = node_id
                else:
                    device_id = urllib.parse.unquote(device_action.group(1))
                    account_id = device_revoke(cfg["db"], device_id)
                    try:
                        with open(cfg["stats_secret"], "r", encoding="utf-8") as source:
                            kick_clients(cfg["stats_url"], source.read().strip(), [device_id])
                    except Exception:
                        pass
                    admin_state.set_flash(token, "success", "设备已撤销")
                    redirect = f"/admin/account/{account_id}"
                    action_name = "device-revoke"
                    action_target = device_id
                print(
                    f"admin action={action_name} target={action_target} source={address} result=success",
                    file=sys.stderr,
                    flush=True,
                )
            except portal.Error as error:
                admin_state.set_flash(token, "error", str(error))
                redirect = "/admin/portal"
            except (ValueError, OverflowError):
                if portal_action:
                    message = "操作失败：请检查账号 ID、名称和额度。"
                    redirect = "/admin/portal"
                elif target.path == "/admin/codes":
                    message = "创建失败：激活码已存在，或格式、额度、有效期不正确"
                    redirect = "/admin/"
                elif account_action and account_action.group(2) in {"quota", "topup"}:
                    message = "追加失败：额度必须为 1–10240 GB"
                    redirect = f"/admin/account/{account_action.group(1)}"
                elif account_action and account_action.group(2) == "expiry":
                    message = "保存失败：请选择有效的北京时间"
                    redirect = f"/admin/account/{account_action.group(1)}"
                elif account_action and account_action.group(2) == "delete":
                    message = "删除失败：账号状态或节点同步确认已变化，请刷新后重试"
                    redirect = f"/admin/account/{account_action.group(1)}"
                elif account_action:
                    message = "操作失败：账号不存在或迁移状态已变化"
                    redirect = f"/admin/account/{account_action.group(1)}"
                elif node_action:
                    message = "操作失败：请先确认线路健康、退出维护，且默认节点已迁走"
                    redirect = "/admin/"
                else:
                    message = "撤销失败：设备不存在"
                    redirect = "/admin/"
                admin_state.set_flash(token, "error", message)
                print(
                    f"admin action failed source={address}", file=sys.stderr, flush=True
                )
            except Exception:
                admin_state.set_flash(token, "error", "操作失败，请稍后重试")
                print(
                    f"admin action failed source={address}", file=sys.stderr, flush=True
                )
                redirect = "/admin/"
            self.admin_redirect(redirect)
            return True

        def send_download_page(self, head_only=False):
            apk_name = os.path.basename(cfg["download_apk"])
            source_name = os.path.basename(cfg["download_source"])
            windows_name = os.path.basename(cfg.get("download_windows", ""))
            android_version = cfg.get(
                "download_android_version", cfg["download_version"]
            )
            try:
                apk_size = os.path.getsize(cfg["download_apk"]) / 1024 ** 2
                if not os.path.isfile(cfg["download_source"]):
                    raise OSError
                if central and not os.path.isfile(cfg["download_windows"]):
                    raise OSError
                if central and not os.path.isfile(cfg["download_macos"]):
                    raise OSError
            except OSError:
                self.send_json(503, {"error": "downloads unavailable"}, head_only)
                return
            file_prefix = "/files" if central else "/download"
            windows_url = (
                f"/files/{windows_name}" if central else
                f"https://github.com/Samwang-afk/Sam-Hysteria/releases/download/clients-v{CLIENT_RELEASE_VERSION}/Sam-Hysteria2-Windows-{CLIENT_RELEASE_VERSION}-x64-setup.exe"
            )
            macos_url = (
                f"/files/{MACOS_RELEASE_FILENAME}" if central else
                f"https://github.com/Samwang-afk/Sam-Hysteria/releases/download/macos-v{CLIENT_RELEASE_VERSION}/{MACOS_RELEASE_FILENAME}"
            )
            macos_help = (
                ' <a href="/macos/">查看安装与安全放行图文教程</a>。'
                if central else ""
            )
            body = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark"><link rel="icon" href="data:,"><title>下载 Sam’s Hysteria2 VPN Client</title><style>
:root{{color-scheme:light dark;--bg:#faf9f5;--ink:#101713;--muted:#4e5c53;--accent:#164f36;--accent-hover:#0f3e29;--button-text:#fff;--line:#d7ddd7;--soft:#eef4ec;--code:#edf0eb}}
@media(prefers-color-scheme:dark){{:root{{--bg:#121713;--ink:#edf3ee;--muted:#b5c0b8;--accent:#79c693;--accent-hover:#91d4a7;--button-text:#0b1910;--line:#36423a;--soft:#1b261e;--code:#202a23}}}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:17px/1.72 system-ui,"Noto Sans SC","Microsoft YaHei",sans-serif}}main{{width:min(760px,100%);margin:0 auto;padding:clamp(48px,9vw,88px) 20px 64px}}header{{margin-bottom:44px}}.brand{{margin:0 0 18px;color:var(--accent);font-size:14px;font-weight:750}}h1{{margin:0;font-size:clamp(36px,7vw,56px);line-height:1.12}}.lead{{margin:18px 0 28px;color:var(--muted);font-size:18px}}.download{{display:inline-flex;min-height:52px;align-items:center;justify-content:center;padding:0 22px;border-radius:8px;background:var(--accent);color:var(--button-text);font-weight:750;text-decoration:none}}.download:hover{{background:var(--accent-hover)}}a:focus-visible,summary:focus-visible{{outline:3px solid var(--accent);outline-offset:4px}}.meta{{margin:12px 0 0;color:var(--muted);font-size:14px}}section{{margin-top:38px;padding-top:30px;border-top:1px solid var(--line)}}h2{{margin:0 0 16px;font-size:25px;line-height:1.3}}h3{{margin:26px 0 8px;font-size:18px}}p{{margin:0 0 15px}}ol,ul{{margin:0;padding-left:1.35em}}li+li{{margin-top:9px}}.note{{margin-top:22px;padding:14px 16px;border-left:3px solid var(--accent);background:var(--soft);font-size:15px}}a{{color:var(--accent)}}details{{margin-top:38px;padding-top:30px;border-top:1px solid var(--line)}}summary{{cursor:pointer;color:var(--accent);font-weight:750}}.details-body{{padding-top:18px}}code{{display:block;margin-top:7px;padding:12px;border-radius:6px;background:var(--code);font:13px/1.55 ui-monospace,SFMono-Regular,Consolas,monospace;overflow-wrap:anywhere}}.references{{color:var(--muted);font-size:14px}}footer{{margin-top:38px;padding-top:22px;border-top:1px solid var(--line);color:var(--muted);font-size:13px}}
@media(max-width:520px){{main{{padding-top:42px}}.download{{width:100%}}h1{{font-size:34px}}}}
</style></head><body><main>
<header><p class="brand">Sam’s Hysteria2</p><h1>下载 Sam’s Hysteria2 VPN Client</h1>
<p class="lead">Android、Windows 和 macOS 版现已提供；iPhone 和 iPad 可使用 Hiddify 或 Shadowrocket。</p>
<a class="download" href="{file_prefix}/{apk_name}">下载 Android 安装包</a>
<p class="meta">版本 {android_version}，{apk_size:.1f} MB，Android 7.0 及以上，64 位设备</p></header>

<section><h2>Windows 10 / 11</h2><p>下载 Windows x64 NSIS 安装包，包含 Rule 和 Global 两种模式。更新前请先从系统托盘退出所有旧客户端；安装后可直接登录账号，旧激活用户也可按提示完成迁移。</p><p><a class="download" href="{windows_url}">下载 Windows 客户端</a></p><p class="meta">版本 {CLIENT_RELEASE_VERSION}，Windows 10/11 x64；安装器会在客户端仍驻留托盘时阻止覆盖，避免文件锁定和代理残留。未签名版本可能触发 SmartScreen “未知发布者”提示。<a href="{windows_url}.sha256">下载 SHA-256 校验文件</a>。</p></section>

<section><h2>macOS 11 及以上</h2><p>下载 Universal DMG，Apple Silicon 和 Intel Mac 使用同一个文件。打开 DMG，把应用拖入 Applications，再按客户端提示登录或注册。</p><p><a class="download" href="{macos_url}">下载 macOS 客户端</a></p><p class="meta">版本 {CLIENT_RELEASE_VERSION}，macOS 11+。当前版本使用 ad-hoc 签名且未经过 Apple 公证，Gatekeeper 可能显示“无法验证”或“映像已损坏”；请先核对 SHA-256，再只对本应用放行。<a href="{macos_url}.sha256">下载 SHA-256 校验文件</a>。{macos_help}</p></section>

<section><h2>Android 安装方法</h2><ol>
<li>点击上方按钮下载 APK 安装包。</li>
<li>下载完成后打开文件。如果系统询问，请允许当前浏览器“安装未知应用”。</li>
<li>安装后打开客户端，输入激活码和账号名。</li>
</ol><div class="note"><strong>已经安装旧版本？</strong><br>直接打开新安装包覆盖更新，不要先卸载。若下载失败，请等待 10 秒后重试。</div></section>

<section><h2>为什么提供者不能直接读到 HTTPS 内容？</h2>
<p>Sam’s Hysteria2 只建立 VPN，不会在设备上安装用于解密 HTTPS 的证书。节点会解开 Hysteria2 隧道这一层加密，再把数据转发出去。</p>
<p>访问 HTTPS 网站或使用带加密的应用时，网页正文、密码、聊天和文件仍由你与目标服务之间的加密保护。节点没有目标网站或应用的会话密钥，因此仅凭经过节点的数据不能直接解密这些内容。</p>
<h3>哪些信息仍然可见和记录？</h3>
<p>VPN 不是隐身模式。节点在技术上仍可能看到你的源 IP、连接时间、目标 IP、流量大小和时序。当前客户端通过节点向 1.1.1.1 发送未加密 DNS 查询，因此节点或 DNS 服务可能看到查询的域名；部分 TLS 连接也可能暴露域名。</p>
<p>为了完成激活、流量限额和短期运行审计，账户系统保存账号名、应用随机生成的设备标识、平台、激活及最近在线时间，以及按小时或按月汇总的上传、下载和在线时长。域名观测只采样活动中的代理 TCP 连接，并把账号、可识别的完整主机名、五分钟聚合时间和估算观测时长保存不超过 24 小时。</p>
<p>域名记录可能不完整：短连接、ECH、UDP/QUIC/HTTP3、纯 IP、无法识别的协议和 Rule 模式直连流量可能缺失。系统不保存 URL 路径、查询参数、网页正文、聊天、密码、DNS 正文、目标 IP 或 TLS 明文。观测时长只是代理 TCP 连接被采样到的估算活跃时间，不是网页停留时间。</p>
<p><strong>例外：</strong>如果网站或应用使用明文 HTTP 或其他未加密协议，节点理论上可以读取内容。不要在明文连接中提交敏感信息。网站仍可通过登录账号、Cookie 或设备指纹识别你。</p>
<p class="references">技术依据：<a href="https://www.rfc-editor.org/rfc/rfc8446.html">TLS 1.3</a> 与 <a href="https://www.rfc-editor.org/rfc/rfc9076.html">DNS 隐私说明</a>。</p></section>

<section><h2>iPhone 与 iPad</h2><p>iOS 用户可使用 Hiddify 或 Shadowrocket 连接同一服务。请先进入 <a href="/ios/">iOS 激活与导入页面</a>，每台设备使用自己的激活码。</p></section>

<details><summary>技术信息与源码</summary><div class="details-body">
<p>APK SHA-256</p><code>{cfg['download_apk_sha256']}</code>
<p><a href="{file_prefix}/{source_name}">下载对应源代码</a></p>
<p>客户端按 <a href="https://www.gnu.org/licenses/gpl-3.0.html">GPL-3.0-or-later</a> 提供对应源码。</p>
</div></details>
<footer>下载支持断点续传。安装前可核对 APK SHA-256。</footer>
</main></body></html>""".encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if not head_only:
                self.wfile.write(body)

        def send_macos_page(self, head_only=False):
            macos_path = cfg["download_macos"]
            try:
                macos_size = os.path.getsize(macos_path) / 1024 ** 2
            except OSError:
                self.send_json(503, {"error": "download unavailable"}, head_only)
                return
            macos_sha256 = cfg["download_macos_sha256"]
            body = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark"><link rel="icon" href="data:,"><title>macOS 安装与安全放行</title><style>
:root{{color-scheme:light dark;--bg:#faf9f5;--ink:#101713;--muted:#526057;--accent:#164f36;--line:#d7ddd7;--soft:#eef4ec;--panel:#fff;--warn:#8a4b08;--terminal:#17211b}}
@media(prefers-color-scheme:dark){{:root{{--bg:#121713;--ink:#edf3ee;--muted:#b5c0b8;--accent:#79c693;--line:#36423a;--soft:#1b261e;--panel:#182019;--warn:#f0ba79;--terminal:#0b100d}}}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:17px/1.7 system-ui,"PingFang SC","Noto Sans SC",sans-serif}}main{{width:min(820px,100%);margin:auto;padding:clamp(42px,8vw,76px) 20px 64px}}.brand{{margin:0 0 14px;color:var(--accent);font-size:14px;font-weight:750}}h1{{margin:0;font-size:clamp(34px,7vw,52px);line-height:1.14}}.lead{{margin:16px 0 24px;color:var(--muted);font-size:18px}}.download{{display:inline-flex;min-height:50px;align-items:center;padding:0 20px;border-radius:8px;background:var(--accent);color:var(--bg);font-weight:750;text-decoration:none}}.meta{{margin:12px 0 0;color:var(--muted);font-size:14px}}.warning{{margin-top:26px;padding:16px 18px;border-left:3px solid var(--warn);background:var(--soft)}}section{{margin-top:40px;padding-top:32px;border-top:1px solid var(--line)}}h2{{margin:0 0 12px;font-size:25px}}p{{margin:0 0 14px}}a{{color:var(--accent)}}figure{{margin:20px 0;padding:14px;border:1px solid var(--line);border-radius:10px;background:var(--panel)}}svg{{display:block;width:100%;height:auto}}pre{{margin:15px 0;overflow:auto;border-radius:8px;background:var(--terminal);color:#ecf5ef;padding:15px}}code{{font:14px/1.55 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}}.hash{{display:block;overflow-wrap:anywhere;padding:12px;border-radius:7px;background:var(--soft)}}.small{{color:var(--muted);font-size:14px}}footer{{margin-top:40px;padding-top:24px;border-top:1px solid var(--line);color:var(--muted);font-size:14px}}a:focus-visible{{outline:3px solid var(--accent);outline-offset:4px}}@media(max-width:540px){{main{{padding-top:38px}}.download{{width:100%;justify-content:center}}figure{{padding:8px}}}}
</style></head><body><main>
<header><p class="brand">Sam’s Hysteria2 · macOS</p><h1>安装与安全放行</h1>
<p class="lead">先确认文件完整，再只为这个应用创建 Gatekeeper 例外。</p>
<a class="download" href="/files/{MACOS_RELEASE_FILENAME}">下载 Universal DMG</a>
<p class="meta">版本 {CLIENT_RELEASE_VERSION} · {macos_size:.1f} MB · Apple Silicon 与 Intel · macOS 11+</p>
<div class="warning"><strong>为什么提示“映像已损坏”？</strong><br>当前构建使用 ad-hoc 签名且未经过 Apple 公证。macOS 对从浏览器下载的未公证应用会执行 Gatekeeper 隔离检查，并可能使用这条容易误解的提示。它不等同于下载文件真的损坏，所以必须先核对下方 SHA-256。</div></header>

<section><h2>1. 核对下载文件</h2><p>DMG 通常位于“下载”文件夹。打开“终端”，运行：</p>
<pre><code>shasum -a 256 ~/Downloads/{MACOS_RELEASE_FILENAME}</code></pre>
<p>结果必须与这一行完全一致：</p><code class="hash">{macos_sha256}</code>
<figure><svg viewBox="0 0 720 260" role="img" aria-labelledby="hash-title"><title id="hash-title">在终端核对 DMG 的 SHA-256 示意图</title><rect x="30" y="28" width="660" height="204" rx="14" fill="#17211b"/><circle cx="58" cy="54" r="7" fill="#ff6b6b"/><circle cx="82" cy="54" r="7" fill="#ffd166"/><circle cx="106" cy="54" r="7" fill="#79c693"/><text x="52" y="100" fill="#79c693" font-size="20" font-family="monospace">$ shasum -a 256 Sam-Hysteria2…dmg</text><rect x="52" y="126" width="510" height="18" rx="4" fill="#435249"/><rect x="52" y="160" width="420" height="18" rx="4" fill="#435249"/><circle cx="620" cy="155" r="36" fill="#79c693"/><path d="M603 155l12 12 23-28" fill="none" stroke="#102118" stroke-width="9" stroke-linecap="round" stroke-linejoin="round"/></svg><figcaption class="small">示意图：哈希匹配后再继续安装。</figcaption></figure>
<p class="small">如果结果不同，请删除该文件并重新下载，不要继续放行。哈希匹配只证明文件与本站发布版本一致，不代表它经过 Apple 审查。</p></section>

<section><h2>2. 拖入“应用程序”</h2><p>双击 DMG，将 Sam’s Hysteria2 拖到 Applications。不要直接在磁盘映像中长期运行。</p>
<figure><svg viewBox="0 0 720 300" role="img" aria-labelledby="drag-title"><title id="drag-title">把应用拖入 Applications 的示意图</title><rect x="24" y="24" width="672" height="252" rx="16" fill="#eef4ec" stroke="#b8c8bc" stroke-width="2"/><circle cx="160" cy="145" r="62" fill="#164f36"/><path d="M128 164c25-51 55-55 73-18-24-7-45 2-73 18z" fill="#faf9f5"/><text x="91" y="232" fill="#164f36" font-size="18" font-family="system-ui">Sam’s Hysteria2</text><path d="M286 145h120" stroke="#526057" stroke-width="12" stroke-linecap="round"/><path d="M386 118l30 27-30 27" fill="none" stroke="#526057" stroke-width="12" stroke-linecap="round" stroke-linejoin="round"/><path d="M486 112h54l17 19h87v81H466v-100z" fill="#79c693" stroke="#164f36" stroke-width="3"/><text x="486" y="177" fill="#102118" font-size="20" font-family="system-ui">Applications</text></svg><figcaption class="small">示意图：完成复制后弹出 DMG。</figcaption></figure></section>

<section><h2>3. 使用“仍要打开”</h2><p>从“应用程序”首次打开一次。若 macOS 阻止启动，进入“系统设置 → 隐私与安全性”，向下滚动，在安全性区域点击“仍要打开”，再确认一次。</p>
<figure><svg viewBox="0 0 720 330" role="img" aria-labelledby="settings-title"><title id="settings-title">系统设置隐私与安全性中仍要打开按钮示意图</title><rect x="30" y="24" width="660" height="282" rx="16" fill="#fff" stroke="#c9d2cb" stroke-width="2"/><rect x="30" y="24" width="190" height="282" rx="16" fill="#eef1ef"/><text x="55" y="68" fill="#101713" font-size="22" font-weight="700" font-family="system-ui">系统设置</text><rect x="48" y="98" width="154" height="48" rx="9" fill="#d8e9dc"/><text x="61" y="129" fill="#164f36" font-size="17" font-family="system-ui">隐私与安全性</text><text x="252" y="73" fill="#101713" font-size="25" font-weight="700" font-family="system-ui">安全性</text><text x="252" y="126" fill="#526057" font-size="17" font-family="system-ui">“Sam’s Hysteria2” 已被阻止使用</text><rect x="489" y="154" width="160" height="48" rx="24" fill="#164f36"/><text x="524" y="185" fill="#fff" font-size="18" font-weight="700" font-family="system-ui">仍要打开</text><rect x="252" y="230" width="350" height="14" rx="4" fill="#e1e7e2"/><rect x="252" y="258" width="260" height="14" rx="4" fill="#e1e7e2"/></svg><figcaption class="small">示意图：该按钮通常只在你尝试打开后显示一段时间。</figcaption></figure>
<p class="small">Apple 官方步骤：<a href="https://support.apple.com/102445" rel="noopener noreferrer">安全地打开 Mac 上的 App</a>。</p></section>

<section><h2>4. 仍显示“已损坏”时</h2><p>只有在 SHA-256 已匹配、应用已放入 Applications 的前提下，才在终端运行：</p>
<pre><code>xattr -dr com.apple.quarantine "/Applications/Sam’s Hysteria2.app"</code></pre>
<p>该命令只移除这个 App 包的下载隔离属性，不会关闭整台 Mac 的 Gatekeeper。完成后重新打开应用；不要使用任何全局关闭 Gatekeeper 的命令。</p></section>

<section><h2>连接方式说明</h2><p>客户端通过 macOS 的 HTTP、HTTPS 与 SOCKS 系统代理工作，连接和恢复代理时会请求管理员密码。不遵循系统代理的应用以及 UDP 流量不会经过节点。</p></section>
<footer><a href="/">返回下载页</a> · <a href="/files/{MACOS_RELEASE_FILENAME}.sha256">下载 SHA-256 校验文件</a></footer>
</main></body></html>""".encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; img-src data:; style-src 'unsafe-inline'; "
                "base-uri 'none'; form-action 'none'",
            )
            self.end_headers()
            if not head_only:
                self.wfile.write(body)

        def send_ios_page(self, head_only=False):
            body = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark"><link rel="icon" href="data:,"><title>iOS 激活与导入</title><style>
:root{color-scheme:light dark;--bg:#faf9f5;--ink:#101713;--muted:#4e5c53;--accent:#164f36;--accent-hover:#0f3e29;--button-text:#fff;--line:#d7ddd7;--soft:#eef4ec;--field:#fff;--danger:#a32323}
@media(prefers-color-scheme:dark){:root{--bg:#121713;--ink:#edf3ee;--muted:#b5c0b8;--accent:#79c693;--accent-hover:#91d4a7;--button-text:#0b1910;--line:#36423a;--soft:#1b261e;--field:#182019;--danger:#ff9c9c}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:17px/1.65 system-ui,"Noto Sans SC","Microsoft YaHei",sans-serif}main{width:min(720px,100%);margin:0 auto;padding:clamp(44px,8vw,78px) 20px 64px}.brand{margin:0 0 16px;color:var(--accent);font-size:14px;font-weight:750}h1{margin:0;font-size:clamp(34px,7vw,50px);line-height:1.15}.lead{margin:16px 0 0;color:var(--muted);font-size:18px}section{margin-top:34px;padding-top:28px;border-top:1px solid var(--line)}h2{margin:0 0 15px;font-size:24px}p{margin:0 0 14px}a{color:var(--accent)}.stores{display:flex;flex-wrap:wrap;gap:10px}.store,.button{display:inline-flex;min-height:48px;align-items:center;justify-content:center;padding:0 18px;border:1px solid var(--accent);border-radius:8px;color:var(--accent);font-weight:750;text-decoration:none;background:transparent;cursor:pointer}.primary{border-color:var(--accent);background:var(--accent);color:var(--button-text)}.primary:hover{background:var(--accent-hover)}form{display:grid;gap:18px}label{display:grid;gap:7px;font-weight:700}input{width:100%;min-height:50px;padding:0 13px;border:1px solid var(--line);border-radius:7px;background:var(--field);color:var(--ink);font:inherit}input:focus-visible,.button:focus-visible,.store:focus-visible{outline:3px solid var(--accent);outline-offset:3px}.hint{color:var(--muted);font-size:14px}.message{min-height:26px;color:var(--danger)}.result{padding:20px;border-radius:10px;background:var(--soft)}.result[hidden]{display:none}.result h2{margin-bottom:7px}.actions{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:18px}.actions .button:first-child{grid-column:1/-1}.steps{margin:12px 0 0;padding-left:1.25em}.steps li+li{margin-top:7px}.secret{margin-top:16px;color:var(--muted);font-size:14px}footer{margin-top:36px;padding-top:22px;border-top:1px solid var(--line);color:var(--muted);font-size:13px}@media(max-width:560px){.actions{grid-template-columns:1fr}.actions .button:first-child{grid-column:auto}.stores{display:grid}.button,.store{width:100%}}
</style></head><body><main>
<header><p class="brand">Sam’s Hysteria2</p><h1>iOS 激活与导入</h1><p class="lead">激活一次，然后选择 Hiddify 或 Shadowrocket。订阅包含当前可用线路，香港排在第一位。</p></header>
<section><h2>安装客户端</h2><div class="stores"><a class="store" href="https://apps.apple.com/us/app/hiddify-proxy-vpn/id6596777532">App Store · Hiddify</a><a class="store" href="https://apps.apple.com/us/app/shadowrocket/id932747118">App Store · Shadowrocket</a></div><p class="hint">Hiddify 需要 iOS 15 或以上；Shadowrocket 需要 iOS 13 或以上。能否下载取决于 Apple ID 所在商店，请只从官方 App Store 安装。</p></section>
<section><h2>创建账号并激活</h2><form id="activate"><label>激活码<input id="code" required minlength="16" maxlength="128" pattern="[A-Za-z0-9_\\-]{16,128}" autocomplete="off" spellcheck="false"></label><label>账号名<input id="account" required maxlength="32" pattern="[A-Za-z0-9][A-Za-z0-9_.\\-]{0,31}" autocomplete="username" spellcheck="false"><span class="hint">1–32 位英文字母、数字、点、下划线或连字符</span></label><label>自选 tag<input id="tag" required minlength="4" maxlength="4" pattern="[A-Za-z0-9]{4}" spellcheck="false"><span class="hint">4 位英文字母或数字；完整账号为 name#tag</span></label><label>密码<input id="password" type="password" required minlength="8" maxlength="128" autocomplete="new-password"></label><button class="button primary" type="submit">创建账号并生成订阅</button><p id="message" class="message" role="status" aria-live="polite"></p></form></section>
<section id="result" class="result" hidden><h2 id="identity"></h2><p id="quota"></p><div class="actions"><a id="hiddify" class="button primary" href="#">导入 Hiddify</a><button id="copy-hiddify" class="button" type="button">复制 Hiddify 订阅</button><button id="copy-shadowrocket" class="button" type="button">复制 Shadowrocket 订阅</button></div><ol class="steps"><li>Hiddify 可直接点击导入；失败时复制订阅，在首页选择“+”和“Add from clipboard”。</li><li>Shadowrocket 选择右上角“+”，类型选“Subscribe”，粘贴订阅 URL 后完成。</li><li>线路变更后刷新原订阅即可，无需重新激活；第三方客户端可能保留你上次选择的线路。</li></ol><p class="secret">订阅地址等同密码，请勿分享。两个客户端二选一即可。</p></section>
<footer><a href="/download/">返回下载页</a></footer>
<script>
const form=document.querySelector("#activate"),message=document.querySelector("#message"),result=document.querySelector("#result"),identity=document.querySelector("#identity"),quota=document.querySelector("#quota"),hiddify=document.querySelector("#hiddify"),copyHiddify=document.querySelector("#copy-hiddify"),copyShadowrocket=document.querySelector("#copy-shadowrocket");
let hiddifyUrl="",shadowrocketUrl="";
function deviceId(){let value=localStorage.getItem("sam-ios-device-id");if(value&&/^[a-f0-9]{32}$/.test(value))return value;const bytes=new Uint8Array(16);crypto.getRandomValues(bytes);value=Array.from(bytes,b=>b.toString(16).padStart(2,"0")).join("");localStorage.setItem("sam-ios-device-id",value);return value}
function deviceAuth(){let value=localStorage.getItem("sam-ios-device-auth");if(value&&/^[A-Za-z0-9_-]{43}$/.test(value))return value;const bytes=new Uint8Array(32);crypto.getRandomValues(bytes);value=btoa(String.fromCharCode(...bytes)).replaceAll("+","-").replaceAll("/","_").replaceAll("=","");localStorage.setItem("sam-ios-device-auth",value);return value}
function formatBytes(value){return(value/1073741824).toFixed(value>=1073741824?0:1)+" GB"}
async function copy(value){try{await navigator.clipboard.writeText(value);message.textContent="订阅已复制"}catch(_){window.prompt("请长按复制订阅地址",value)}}
copyHiddify.addEventListener("click",()=>copy(hiddifyUrl));copyShadowrocket.addEventListener("click",()=>copy(shadowrocketUrl));
form.addEventListener("submit",async event=>{event.preventDefault();message.textContent="正在创建账号…";result.hidden=true;const submit=form.querySelector("button");submit.disabled=true;try{const response=await fetch("/v1/activate",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({code:document.querySelector("#code").value.trim(),account_name:document.querySelector("#account").value.trim(),tag:document.querySelector("#tag").value.trim(),password:document.querySelector("#password").value,device_id:deviceId(),device_auth:deviceAuth(),platform:"ios"})});if(!response.ok)throw new Error("activation");const data=await response.json();const base=location.origin+"/v1/sub/"+encodeURIComponent(data.connection.auth);hiddifyUrl=base;shadowrocketUrl=base+"?format=base64";hiddify.href="hiddify://import/"+base+"#Sam-Hysteria2";identity.textContent=data.account.display_name;quota.textContent="本月 "+formatBytes(data.subscription.used_bytes)+" / "+formatBytes(data.subscription.quota_bytes);document.querySelector("#code").value="";result.hidden=false;message.textContent="账号已创建"}catch(_){message.textContent="创建失败，请检查激活码、账号、tag 和密码后重试"}finally{submit.disabled=false}});
</script></main></body></html>""".encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'self'")
            self.end_headers()
            if not head_only:
                self.wfile.write(body)

        def send_subscription(
            self, credential, output_format, auto=False, head_only=False
        ):
            info, document = subscription_document(
                cfg["db"], credential, auto=auto
            )
            body = document.encode("utf-8")
            if output_format == "base64":
                body = base64.b64encode(body)
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Profile-Title", "Sam's Hysteria2")
            self.send_header("Profile-Update-Interval", "6")
            self.send_header(
                "Subscription-Userinfo",
                f"upload={info['upload']}; download={info['download']}; "
                f"total={info['total']}; expire={info['expire']}",
            )
            self.end_headers()
            if not head_only:
                self.wfile.write(body)

        def send_artifact(self, path, content_type, head_only=False):
            if not download_slots.acquire(blocking=False):
                self.send_response(503)
                self.send_header("Content-Length", "0")
                self.send_header("Retry-After", "10")
                self.end_headers()
                return
            try:
                size = os.path.getsize(path)
                start, end, status = 0, size - 1, 200
                range_header = self.headers.get("Range")
                if range_header:
                    match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header)
                    if not match or not any(match.groups()):
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{size}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    first, last = match.groups()
                    if first:
                        start = int(first)
                        end = min(int(last), size - 1) if last else size - 1
                    else:
                        suffix = int(last)
                        start = max(0, size - suffix)
                    if start >= size or end < start:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{size}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    status = 206
                length = end - start + 1
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(length))
                self.send_header("Content-Disposition", f'attachment; filename="{os.path.basename(path)}"')
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Cache-Control", "public, max-age=86400")
                self.send_header("X-Content-Type-Options", "nosniff")
                if status == 206:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                if head_only:
                    return
                self.connection.settimeout(60)
                with open(path, "rb") as source:
                    source.seek(start)
                    remaining = length
                    while remaining:
                        chunk = source.read(min(64 * 1024, remaining))
                        if not chunk:
                            raise OSError("artifact ended early")
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
            finally:
                download_slots.release()

        def route_download(self, head_only=False):
            if central and self._central_host != cfg["download_host"]:
                return False
            if central:
                if self.path == "/portal" and united:
                    self.send_response(302)
                    self.send_header("Location", united.origin + "/")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return True
                if self.path in {"/", "/download/"}:
                    self.send_download_page(head_only)
                    return True
                if self.path == "/download":
                    self.send_response(302)
                    self.send_header("Location", "/")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return True
                if self.path == "/ios":
                    self.send_response(302)
                    self.send_header("Location", "/ios/")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return True
                if self.path == "/ios/":
                    self.send_ios_page(head_only)
                    return True
                if self.path == "/macos":
                    self.send_response(302)
                    self.send_header("Location", "/macos/")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return True
                if self.path == "/macos/":
                    self.send_macos_page(head_only)
                    return True
                self.send_json(404, {"error": "not found"}, head_only)
                return True
            if self.path in {"/", "/download"}:
                self.send_response(302)
                self.send_header("Location", "/download/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return True
            if self.path == "/download/":
                self.send_download_page(head_only)
                return True
            if self.path == "/ios":
                self.send_response(302)
                self.send_header("Location", "/ios/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return True
            if self.path == "/ios/":
                self.send_ios_page(head_only)
                return True
            artifact = artifacts.get(self.path)
            if artifact:
                self.send_artifact(*artifact, head_only=head_only)
                return True
            return False

        def route_subscription(self, head_only=False):
            target = urllib.parse.urlsplit(self.path)
            prefix = "/v1/sub/"
            if not target.path.startswith(prefix):
                return False
            try:
                credential = urllib.parse.unquote(target.path[len(prefix):])
                query = urllib.parse.parse_qs(target.query, keep_blank_values=True)
                if (
                    set(query) - {"format", "mode"}
                    or len(query.get("format", [""])) != 1
                    or len(query.get("mode", [""])) != 1
                ):
                    raise ValueError
                output_format = query.get("format", [""])[0]
                mode = query.get("mode", [""])[0]
                if output_format not in {"", "base64"}:
                    raise ValueError
                if mode not in {"", "auto"}:
                    raise ValueError
                self.send_subscription(
                    credential, output_format, mode == "auto", head_only
                )
            except ValueError:
                self.send_json(400, {"error": "invalid subscription format"}, head_only)
            except ActivationError:
                self.send_json(401, {"error": "unauthorized"}, head_only)
            except Exception:
                self.send_json(503, {"error": "service unavailable"}, head_only)
            return True

        def read_json(self):
            if not self.headers.get("Content-Type", "").lower().startswith("application/json"):
                raise ValueError
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                raise ValueError from None
            if length < 1 or length > MAX_BODY:
                raise ValueError
            data = json.loads(self.read_small_body(length).decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError
            return data

        def read_node_body(self):
            if (
                self.headers.get_all("Transfer-Encoding")
                or self.headers.get_all("Content-Encoding")
                or self.single_header("Content-Type") != "application/json"
            ):
                raise ValueError
            length_text = self.single_header("Content-Length")
            if not length_text.isascii() or not length_text.isdecimal():
                raise ValueError
            length = int(length_text)
            if str(length) != length_text or not 1 <= length <= NODE_MAX_BODY:
                raise ValueError
            return self.read_small_body(length)

        def route_internal_post(self):
            if not central or self.path not in internal_paths:
                return False
            try:
                body = self.read_node_body()
            except RequestReadAborted:
                return True
            except ValueError:
                self.send_json(400, {"error": "invalid request"})
                return True
            try:
                context = verify_node_request(
                    cfg["db"],
                    cfg["node_key_dir"],
                    self.single_header("X-Sam-Node"),
                    self.single_header("X-Sam-Instance"),
                    self.single_header("X-Sam-Sequence"),
                    self.single_header("X-Sam-Timestamp"),
                    self.single_header("X-Sam-Signature"),
                    "POST",
                    self.path,
                    body,
                )
            except (ValueError, NodeAuthError):
                self.send_json(401, {"error": "unauthorized"})
                return True
            try:
                status, response_body, _ = process_node_event(
                    cfg["db"],
                    context["node_id"],
                    context["instance_id"],
                    context["sequence"],
                    "POST",
                    self.path,
                    body,
                    context["canonical"],
                    context["key_ref"],
                    now_ts(),
                    runtime,
                )
            except NodeConflict:
                status = 409
                response_body = b'{"error":"sequence conflict"}'
            except NodeAuthError:
                status = 401
                response_body = b'{"error":"unauthorized"}'
            except Exception:
                status = 503
                response_body = b'{"error":"service unavailable"}'
            self.send_node_response(status, response_body, context)
            return True

        def route_v2_post(self):
            routes = {
                "/api/v2/nodes/config": {"node_id"},
                "/api/v2/session/upgrade": {
                    "device_id", "platform", "client_version"
                },
                "/api/v2/account/claim": {"password"},
                "/api/v2/account/claim/migration": {
                    "identity", "migration_code", "password", "device_id",
                    "device_auth", "platform", "client_version",
                },
                "/api/v2/session/login": {
                    "identity", "password", "device_id", "device_auth",
                    "platform", "client_version",
                },
            }
            expected = routes.get(self.path)
            if expected is None:
                return False
            try:
                data = self.read_json()
            except RequestReadAborted:
                return True
            except (ValueError, UnicodeError, json.JSONDecodeError):
                self.send_json(400, {"error": "invalid request"})
                return True
            if set(data) != expected and not (
                self.path == "/api/v2/account/claim/migration"
                and set(data) == expected - {"password"}
            ):
                self.send_json(400, {"error": "invalid request"})
                return True
            if self.path == "/api/v2/nodes/config":
                try:
                    self.send_json(
                        200,
                        v2_node_config(
                            cfg["db"], self.bearer(), data["node_id"],
                            client_version=self.client_version_header(),
                        ),
                    )
                except ClientUpdateRequired as error:
                    self.send_client_update_required(error)
                except NodeUnavailable:
                    self.send_json(409, {"error": "node_unavailable"})
                except ActivationError:
                    self.send_json(401, {"error": "unauthorized"})
                except ValueError:
                    self.send_json(400, {"error": "invalid request"})
                except Exception:
                    self.send_json(503, {"error": "service unavailable"})
                return True
            if self.path == "/api/v2/session/upgrade":
                try:
                    result = session_upgrade(cfg["db"], self.bearer(), data)
                    self.send_json(200, result)
                except ClientUpdateRequired as error:
                    self.send_client_update_required(error)
                except ActivationError:
                    self.send_json(401, {"error": "unauthorized"})
                except Exception:
                    self.send_json(503, {"error": "service unavailable"})
                return True

            timestamp = now_ts()
            if self.path == "/api/v2/account/claim":
                try:
                    token = self.bearer()
                except ActivationError:
                    token = ""
                key = secret_hash(token or "invalid-session").hex()
            else:
                token = None
                identity = data.get("identity")
                key = secret_hash(
                    identity if isinstance(identity, str) else "invalid-identity"
                ).hex()
            if self.account_rate_limited(key, timestamp):
                self.send_json(
                    429,
                    {"error": "authentication failed"},
                    retry_after=ADMIN_FAILURE_WINDOW,
                )
                return True
            if not account_login_slots.acquire(blocking=False):
                self.send_json(
                    429,
                    {"error": "authentication failed"},
                    retry_after=ADMIN_FAILURE_WINDOW,
                )
                return True
            try:
                if self.path == "/api/v2/account/claim":
                    if not token:
                        raise ActivationError
                    result = account_claim(cfg["db"], token, data["password"])
                elif self.path == "/api/v2/account/claim/migration":
                    result = migration_claim(cfg["db"], data)
                else:
                    result = session_login(cfg["db"], data)
                self.send_json(200, result)
            except ClientUpdateRequired as error:
                self.send_client_update_required(error)
            except ActivationError:
                self.record_account_failure(key, timestamp)
                self.send_json(401, {"error": "authentication failed"})
            except Exception:
                self.send_json(503, {"error": "service unavailable"})
            finally:
                account_login_slots.release()
            return True

        def route_v2_get(self):
            if central and self.path == "/api/v2/status/auth":
                try:
                    self.send_json(200, public_auth_status(cfg["db"]))
                except Exception:
                    self.send_json(
                        503,
                        {
                            "maintenance": True,
                            "migration_source_sha256": None,
                            "nodes": [],
                        },
                    )
                return True
            if self.path == "/api/v2/nodes":
                try:
                    self.send_json(
                        200,
                        v2_node_directory(
                            cfg["db"], self.bearer(),
                            client_version=self.client_version_header(),
                        ),
                    )
                except ClientUpdateRequired as error:
                    self.send_client_update_required(error)
                except ActivationError:
                    self.send_json(401, {"error": "unauthorized"})
                except ValueError:
                    self.send_json(400, {"error": "invalid request"})
                except Exception:
                    self.send_json(503, {"error": "service unavailable"})
                return True
            if self.path != "/api/v2/profile":
                return False
            try:
                self.send_json(
                    200,
                    v2_profile(
                        cfg["db"], self.bearer(),
                        client_version=self.client_version_header(),
                    ),
                )
            except ClientUpdateRequired as error:
                self.send_client_update_required(error)
            except ActivationError:
                self.send_json(401, {"error": "unauthorized"})
            except ValueError:
                self.send_json(400, {"error": "invalid request"})
            except Exception:
                self.send_json(503, {"error": "service unavailable"})
            return True

        def do_POST(self):
            if not self.central_guard():
                return
            if public:
                if self.route_internal_post():
                    return
                with maintenance_lock(cfg["db"], False):
                    if self.path == "/api/v2/nodes/config":
                        if self.route_v2_post():
                            return
                    if self.maintenance_blocks_public_write():
                        return
                    if self.is_portal():
                        united.handle(self)
                        return
                    if self.route_admin_post():
                        return
                    if self.route_v2_post():
                        return
                    if self.path != "/v1/activate":
                        self.send_json(404, {"error": "not found"})
                        return
                    try:
                        result = activate(cfg["db"], master_key, cfg, self.read_json())
                        self.send_json(200, result)
                    except RequestReadAborted:
                        return
                    except ClientUpdateRequired as error:
                        self.send_client_update_required(error)
                    except (ActivationError, ValueError, UnicodeError, json.JSONDecodeError):
                        self.send_json(401, {"error": "activation failed"})
                    except Exception:
                        self.send_json(503, {"error": "service unavailable"})
                    return
            if self.path != "/auth":
                self.send_json(200, {"ok": False})
                return
            try:
                credential = self.read_json().get("auth")
                device_id = authenticate(cfg["db"], credential)
                self.send_json(200, {"ok": bool(device_id), "id": device_id or ""})
            except Exception:
                self.send_json(200, {"ok": False})

        def do_GET(self):
            if not self.central_guard():
                return
            if self.is_portal():
                united.handle(self)
                return
            path = urllib.parse.urlsplit(self.path).path
            if public and path == "/api/v2/profile":
                with maintenance_lock(cfg["db"], False):
                    if self.maintenance_blocks_public_write():
                        return
                    if self.route_v2_get():
                        return
            if public and self.route_admin_get():
                return
            if public and self.route_download():
                return
            if public and self.route_subscription():
                return
            if public and self.route_v2_get():
                return
            if not public or self.path != "/v1/profile":
                self.send_json(404, {"error": "not found"})
                return
            authorization = self.headers.get("Authorization", "")
            if not authorization.startswith("Bearer "):
                self.send_json(401, {"error": "unauthorized"})
                return
            try:
                self.send_json(200, profile(cfg["db"], authorization[7:]))
            except ActivationError:
                self.send_json(401, {"error": "unauthorized"})
            except Exception:
                self.send_json(503, {"error": "service unavailable"})

        def do_HEAD(self):
            if not self.central_guard():
                return
            if self.is_portal():
                united.handle(self)
                return
            if public and self.route_admin_get(head_only=True):
                return
            if public and self.route_download(head_only=True):
                return
            if public and self.route_subscription(head_only=True):
                return
            self.send_json(404, {"error": "not found"}, head_only=True)

    return Handler


def serve(cfg):
    validate_download_artifacts(cfg)
    master_key = read_master_key(cfg["master_key"])
    migrate_billing_timezone_utc8(cfg["db"])
    auth_server = LimitedHTTPServer(
        (cfg["auth_listen"], int(cfg["auth_port"])),
        make_handler(cfg, master_key, False),
    )
    public_server = LimitedHTTPServer(
        (cfg["public_listen"], int(cfg["public_port"])),
        make_handler(cfg, master_key, True),
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cfg["cert"], cfg["key"])
    public_server.ssl_context = context
    stop_event = threading.Event()
    threading.Thread(target=auth_server.serve_forever, daemon=True).start()
    threading.Thread(target=stats_loop, args=(cfg, stop_event), daemon=True).start()
    threading.Thread(
        target=domain_observation_loop, args=(cfg, stop_event), daemon=True
    ).start()
    try:
        public_server.serve_forever()
    finally:
        stop_event.set()
        auth_server.shutdown()
        public_server.server_close()
        auth_server.server_close()


def central_server(cfg):
    macos_sha256 = validate_download_artifacts(cfg, require_windows=True)
    macos_path = os.path.join(
        os.path.dirname(cfg["download_apk"]), MACOS_RELEASE_FILENAME
    )
    try:
        listen_address = ipaddress.ip_address(cfg["central_listen"])
        listen = str(listen_address)
    except (KeyError, ValueError):
        raise ValueError("central_listen must be a numeric loopback address") from None
    if not listen_address.is_loopback or listen_address.version != 4:
        raise ValueError("central_listen must be an IPv4 loopback address")
    port = cfg.get("central_port")
    if not bounded_int(port, 0, 65535):
        raise ValueError("invalid central_port")
    api_host = normalize_http_host(cfg.get("api_host"))
    admin_host = normalize_http_host(cfg.get("admin_host"))
    download_host = normalize_http_host(cfg.get("download_host"))
    if len({api_host, admin_host, download_host}) != 3:
        raise ValueError("central hosts must be distinct")
    if cfg.get("admin_origin") != f"https://{admin_host}":
        raise ValueError("invalid admin_origin")
    key_dir = validate_node_key_dir(cfg.get("node_key_dir"))
    runtime = NodeRuntimeState()
    central_cfg = {
        **cfg,
        "central_listen": listen,
        "api_host": api_host,
        "admin_host": admin_host,
        "download_host": download_host,
        "node_key_dir": key_dir,
        "download_macos": macos_path,
        "download_macos_sha256": macos_sha256,
    }
    server = LimitedHTTPServer(
        (listen, port),
        make_handler(central_cfg, read_master_key(cfg["master_key"]), True, runtime),
    )
    server.runtime = runtime
    return server


def central_serve(cfg):
    migrate_billing_timezone_utc8(cfg["db"])
    server = central_server(cfg)
    try:
        server.serve_forever()
    finally:
        server.server_close()


def normalize_server_host(value):
    if not isinstance(value, str) or not value or len(value) > 253 or "://" in value:
        raise ValueError("invalid server host")
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        if ":" in value:
            raise ValueError("invalid server host") from None
    hostname = normalize_hostname(value)
    if not hostname:
        raise ValueError("invalid server host")
    return hostname


def validate_node_config(
    node_id, display_name, server_host, port_start, port_end, sni, priority
):
    if not isinstance(node_id, str) or not NODE_ID_RE.fullmatch(node_id):
        raise ValueError("invalid node id")
    if (
        not isinstance(display_name, str)
        or not 1 <= len(display_name) <= 64
        or not display_name.isprintable()
    ):
        raise ValueError("invalid display name")
    server_host = normalize_server_host(server_host)
    if not isinstance(sni, str) or ":" in sni:
        raise ValueError("invalid sni")
    sni = normalize_hostname(sni)
    if not sni:
        raise ValueError("invalid sni")
    if (
        not bounded_int(port_start, 1, 65535)
        or not bounded_int(port_end, port_start, 65535)
        or not bounded_int(priority, 0, 1000000)
    ):
        raise ValueError("invalid node ports or priority")
    return server_host, sni


def node_metadata_set(
    db_path, node_id, display_name, line_description, accent_token,
):
    if not isinstance(node_id, str) or not NODE_ID_RE.fullmatch(node_id):
        raise ValueError("invalid node id")
    if (
        not isinstance(display_name, str)
        or not 1 <= len(display_name) <= 64
        or not display_name.isprintable()
        or not isinstance(line_description, str)
        or len(line_description) > 128
        or line_description != "" and not line_description.isprintable()
        or "× 用量" in line_description
    ):
        raise ValueError("invalid node metadata")
    if (
        not isinstance(accent_token, str)
        or accent_token not in {"gold", "blue", "orange"}
    ):
        raise ValueError("invalid node accent")
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            row = db.execute(
                "SELECT 1 FROM nodes WHERE id = ?",
                (node_id,),
            ).fetchone()
            if not row:
                raise ValueError("node not found")
            db.execute(
                """UPDATE nodes
                      SET display_name = ?, line_description = ?, accent_token = ?
                    WHERE id = ?""",
                (display_name, line_description, accent_token, node_id),
            )
            db.commit()
        except Exception:
            db.rollback()
            raise


def node_rate_add(
    db_path, node_id, multiplier_tenths, effective_at, timestamp=None,
):
    timestamp = now_ts() if timestamp is None else timestamp
    if (
        not isinstance(node_id, str)
        or not NODE_ID_RE.fullmatch(node_id)
        or not bounded_int(multiplier_tenths, 1, 1000)
        or not bounded_int(effective_at, 0, MAX_SQLITE_INTEGER)
        or not bounded_int(timestamp, 0, MAX_SQLITE_INTEGER)
        or effective_at < timestamp + NODE_RATE_MIN_NOTICE_SECONDS
    ):
        raise ValueError("invalid node usage rate")
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            node = db.execute(
                """SELECT active, enabled, selectable, drain_started_at,
                          last_seen_at, health_json
                     FROM nodes WHERE id = ?""",
                (node_id,),
            ).fetchone()
            if not node or not node["enabled"]:
                raise ValueError("node not found or disabled")
            if not node_drain_ready(node, timestamp):
                raise ValueError("node must be inactive, closed, and drained")
            latest = db.execute(
                "SELECT MAX(effective_at) FROM node_usage_rates WHERE node_id = ?",
                (node_id,),
            ).fetchone()[0]
            if latest is not None and effective_at <= latest:
                raise ValueError("new rate must follow the existing schedule")
            if db.execute(
                """SELECT 1 FROM node_usage_rates
                    WHERE node_id = ? AND effective_at > ?
                      AND cancelled_at IS NULL LIMIT 1""",
                (node_id, timestamp),
            ).fetchone():
                raise ValueError("node already has a future rate")
            db.execute(
                """INSERT INTO node_usage_rates
                          (node_id, effective_at, multiplier_tenths, created_at)
                     VALUES (?, ?, ?, ?)""",
                (node_id, effective_at, multiplier_tenths, timestamp),
            )
            db.commit()
            return effective_at
        except Exception:
            db.rollback()
            raise


def node_rate_cancel(db_path, node_id, effective_at, timestamp=None):
    timestamp = now_ts() if timestamp is None else timestamp
    if (
        not isinstance(node_id, str)
        or not NODE_ID_RE.fullmatch(node_id)
        or not bounded_int(effective_at, 0, MAX_SQLITE_INTEGER)
        or not bounded_int(timestamp, 0, MAX_SQLITE_INTEGER)
        or effective_at < timestamp + NODE_RATE_MIN_NOTICE_SECONDS
    ):
        raise ValueError("invalid node usage rate cancellation")
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            node = db.execute(
                """SELECT active, enabled, selectable, drain_started_at,
                          last_seen_at, health_json
                     FROM nodes WHERE id = ?""",
                (node_id,),
            ).fetchone()
            if not node or not node["enabled"] or not node_drain_ready(
                node, timestamp
            ):
                raise ValueError("node must be inactive, closed, and drained")
            rate = db.execute(
                """SELECT first_applied_at, cancelled_at
                     FROM node_usage_rates
                    WHERE node_id = ? AND effective_at = ?""",
                (node_id, effective_at),
            ).fetchone()
            if (
                not rate
                or rate["first_applied_at"] is not None
                or rate["cancelled_at"] is not None
            ):
                raise ValueError("node usage rate cannot be cancelled")
            db.execute(
                """UPDATE node_usage_rates SET cancelled_at = ?
                    WHERE node_id = ? AND effective_at = ?
                      AND first_applied_at IS NULL AND cancelled_at IS NULL""",
                (timestamp, node_id, effective_at),
            )
            db.commit()
            return effective_at
        except Exception:
            db.rollback()
            raise


def node_selectable_set(db_path, node_id, selectable, timestamp=None):
    if (
        not isinstance(node_id, str)
        or not NODE_ID_RE.fullmatch(node_id)
        or type(selectable) is not bool
    ):
        raise ValueError("invalid node selection state")
    timestamp = now_ts() if timestamp is None else timestamp
    if not bounded_int(timestamp, 0, MAX_SQLITE_INTEGER):
        raise ValueError("invalid timestamp")
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            row = db.execute(
                """SELECT id, active, enabled, selectable, config_version,
                          last_seen_at, health_json, required_auth_revision
                     FROM nodes WHERE id = ?""",
                (node_id,),
            ).fetchone()
            if not row:
                raise ValueError("node not found")
            if selectable:
                if row["required_auth_revision"] is not None:
                    raise ValueError("node auth snapshot is not confirmed")
                pending_rate = db.execute(
                    """SELECT 1 FROM node_usage_rates
                        WHERE node_id = ? AND cancelled_at IS NULL
                          AND effective_at > ? LIMIT 1""",
                    (node_id, timestamp),
                ).fetchone()
                current_rate = node_usage_rate(db, node_id, timestamp)
                if pending_rate or (
                    current_rate is not None
                    and current_rate["first_applied_at"] is None
                ):
                    raise ValueError("node usage rate is not applied")
                candidate = dict(row)
                candidate["selectable"] = 1
                availability = node_availability(
                    candidate, timestamp, maintenance_enabled(db)
                )
                if not availability["available"]:
                    raise ValueError(availability["unavailable_reason"])
                db.execute(
                    """UPDATE nodes SET selectable = 1, drain_started_at = NULL
                         WHERE id = ?""",
                    (node_id,),
                )
            else:
                if row["active"]:
                    raise ValueError("default node cannot be closed")
                db.execute(
                    """UPDATE nodes
                          SET selectable = 0,
                              drain_started_at = CASE
                                WHEN selectable = 1 THEN ? ELSE drain_started_at END
                        WHERE id = ?""",
                    (timestamp, node_id),
                )
            db.commit()
            return selectable
        except Exception:
            db.rollback()
            raise


def node_set_default(db_path, node_id, timestamp=None):
    timestamp = now_ts() if timestamp is None else timestamp
    if (
        not isinstance(node_id, str)
        or not NODE_ID_RE.fullmatch(node_id)
        or not bounded_int(timestamp, 0, MAX_SQLITE_INTEGER)
    ):
        raise ValueError("invalid default node")
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            node = db.execute(
                """SELECT id, active, enabled, selectable, config_version,
                          last_seen_at, health_json, required_auth_revision
                     FROM nodes WHERE id = ?""",
                (node_id,),
            ).fetchone()
            if not node or node["required_auth_revision"] is not None:
                raise ValueError("node is not ready")
            if not node_availability(
                node, timestamp, maintenance_enabled(db)
            )["available"]:
                raise ValueError("node is unavailable")
            if node["active"]:
                db.commit()
                return node["config_version"]
            db.execute("UPDATE nodes SET active = 0 WHERE active = 1")
            if db.execute(
                "UPDATE nodes SET active = 1 WHERE id = ?", (node_id,),
            ).rowcount != 1:
                raise ValueError("node not found")
            db.commit()
            return node["config_version"]
        except Exception:
            db.rollback()
            raise


def next_node_config_version(db):
    maximum = db.execute("SELECT COALESCE(MAX(config_version), 0) FROM nodes").fetchone()[0]
    try:
        maximum = max(maximum, int(meta_value(db, "node_config_version") or 0))
    except ValueError:
        pass
    version = maximum + 1
    set_meta(db, "node_config_version", version)
    return version


def maintenance_set(db_path, enabled, source_path=None):
    if source_path is not None and not enabled:
        raise ValueError("migration source requires maintenance on")
    source_digest = None
    if source_path is not None:
        path = os.path.abspath(source_path)
        before = os.stat(path, follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("migration source must be a regular file")
        source_digest = file_sha256(path)
        after = os.stat(path, follow_symlinks=False)
        if any(
            getattr(before, name) != getattr(after, name)
            for name in (
                "st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns",
            )
        ):
            raise OSError("migration source changed while hashing")
    with maintenance_lock(db_path, True):
        with closing(db_connect(db_path)) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                was_enabled = maintenance_enabled(db)
                entering = enabled and not was_enabled
                source_changed = (
                    source_digest is not None
                    and migration_source_sha256(db) != source_digest
                )
                if entering or source_changed:
                    version = next_node_config_version(db)
                    if source_changed:
                        db.execute(
                            "UPDATE nodes SET config_version = ? WHERE enabled = 1",
                            (version,),
                        )
                    if entering:
                        db.execute(
                            """UPDATE nodes SET active = 0, config_version = ?
                                 WHERE active = 1""",
                            (version,),
                        )
                set_meta(db, MAINTENANCE_META, int(enabled))
                if source_digest is not None:
                    set_meta(db, MIGRATION_SOURCE_SHA256_META, source_digest)
                elif not enabled:
                    db.execute(
                        "DELETE FROM meta WHERE key = ?",
                        (MIGRATION_SOURCE_SHA256_META,),
                    )
                db.commit()
            except Exception:
                db.rollback()
                raise


def node_register(
    db_path, key_dir, node_id, display_name, server_host, port_start, port_end,
    sni, key_ref, priority=100, active=False,
):
    server_host, sni = validate_node_config(
        node_id, display_name, server_host, port_start, port_end, sni, priority
    )
    read_node_key(key_ref, key_dir)
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            version = next_node_config_version(db)
            if active:
                db.execute(
                    "UPDATE nodes SET active = 0, config_version = ? WHERE active = 1",
                    (version,),
                )
            db.execute(
                """INSERT INTO nodes
                       (id, display_name, server_host, port_start, port_end, sni,
                        priority, active, enabled, selectable, config_version, key_ref)
                     VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)""",
                (
                    node_id, display_name, server_host, port_start, port_end, sni,
                    priority, int(active), int(active), version,
                    os.path.realpath(key_ref),
                ),
            )
            db.commit()
            return version
        except Exception:
            db.rollback()
            raise


def node_config_set(
    db_path, node_id, server_host, port_start, port_end, sni,
    priority=100, active=None,
):
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            row = db.execute(
                """SELECT display_name, active, enabled, selectable,
                          required_auth_revision
                     FROM nodes WHERE id = ?""",
                (node_id,),
            ).fetchone()
            if not row:
                raise ValueError("node not found")
            if active is True and (
                not row["selectable"]
                or row["required_auth_revision"] is not None
            ):
                raise ValueError("default node must be selectable")
            server_host, sni = validate_node_config(
                node_id, row["display_name"], server_host, port_start,
                port_end, sni, priority,
            )
            version = next_node_config_version(db)
            if not row["enabled"]:
                if active is True:
                    raise ValueError("node must rejoin in staging")
                db.execute(
                    """UPDATE nodes
                          SET server_host = ?, port_start = ?, port_end = ?,
                              sni = ?, priority = ?, active = 0, enabled = 1,
                              selectable = 0, required_auth_revision = ?,
                              config_version = ?
                        WHERE id = ?""",
                    (
                        server_host, port_start, port_end, sni, priority,
                        auth_revision(db), version, node_id,
                    ),
                )
                db.commit()
                return version
            if active is True:
                db.execute(
                    "UPDATE nodes SET active = 0, config_version = ? WHERE active = 1",
                    (version,),
                )
            parameters = [server_host, port_start, port_end, sni, priority]
            if active is None:
                sql = """UPDATE nodes SET server_host = ?, port_start = ?, port_end = ?,
                                sni = ?, priority = ?, enabled = 1, config_version = ?
                           WHERE id = ?"""
            else:
                sql = """UPDATE nodes SET server_host = ?, port_start = ?, port_end = ?,
                                sni = ?, priority = ?, active = ?, enabled = 1,
                                config_version = ? WHERE id = ?"""
                parameters.append(int(active))
            parameters.extend((version, node_id))
            if db.execute(sql, parameters).rowcount != 1:
                raise ValueError("node not found")
            db.commit()
            return version
        except Exception:
            db.rollback()
            raise


def node_disable(db_path, node_id, timestamp=None):
    if not isinstance(node_id, str) or not NODE_ID_RE.fullmatch(node_id):
        raise ValueError("invalid node id")
    timestamp = now_ts() if timestamp is None else timestamp
    if not bounded_int(timestamp, 0, MAX_SQLITE_INTEGER):
        raise ValueError("invalid timestamp")
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            row = db.execute(
                """SELECT active, selectable, drain_started_at, last_seen_at,
                          health_json
                     FROM nodes
                     WHERE id = ? AND enabled = 1""",
                (node_id,),
            ).fetchone()
            if not row:
                raise ValueError("node not found")
            if not node_drain_ready(row, timestamp):
                raise ValueError("node must be inactive, closed, and drained")
            version = next_node_config_version(db)
            db.execute(
                """UPDATE nodes SET enabled = 0, required_auth_revision = NULL,
                                    config_version = ?
                     WHERE id = ?""",
                (version, node_id),
            )
            db.commit()
            return version
        except Exception:
            db.rollback()
            raise


def reset_node_probe_to_file(db_path, node_id, output_path, probe_device_id=None):
    if not isinstance(node_id, str) or not NODE_ID_RE.fullmatch(node_id):
        raise ValueError("invalid node id")
    probe_device_id = probe_device_id or f"probe_{node_id}_{secrets.token_hex(8)}"
    if not TOKEN_RE.fullmatch(probe_device_id):
        raise ValueError("invalid probe device id")
    credential = secrets.token_urlsafe(32)
    path = os.path.abspath(output_path)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
        with closing(db_connect(db_path)) as db:
            db.execute("BEGIN IMMEDIATE")
            node = db.execute(
                """SELECT server_host, port_start, port_end, sni
                     FROM nodes WHERE id = ? AND enabled = 1""",
                (node_id,),
            ).fetchone()
            if not node:
                raise ValueError("unknown node")
            version = next_node_config_version(db)
            payload = json.dumps(
                {
                    "db": os.path.abspath(db_path),
                    "timeout_seconds": 10,
                    "nodes": [
                        {
                            "id": node_id,
                            "server": node_server_endpoint(node),
                            "sni": node["sni"],
                            "credential": credential,
                        }
                    ],
                },
                separators=(",", ":"),
                sort_keys=True,
            ).encode("utf-8") + b"\n"
            if os.write(fd, payload) != len(payload):
                raise OSError("short node probe file write")
            os.fsync(fd)
            db.execute(
                """UPDATE nodes
                      SET probe_credential_hash = ?, probe_device_id = ?,
                          config_version = ?
                    WHERE id = ?""",
                (secret_hash(credential), probe_device_id, version, node_id),
            )
            db.commit()
    except BaseException:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise
    finally:
        os.close(fd)
    return path, version, probe_device_id


def list_devices(db_path, account=None):
    sql = """SELECT a.name, a.tag, d.id, d.platform, d.enabled, d.activated_at,
                    d.last_seen_at, COALESCE(SUM(u.tx), 0) AS tx,
                    COALESCE(SUM(u.rx), 0) AS rx,
                    COALESCE(SUM(u.online_seconds), 0) AS online_seconds
               FROM devices d
               JOIN accounts a ON a.id = d.account_id
          LEFT JOIN usage_hourly u ON u.device_id = d.id AND u.hour >= ?"""
    params = [now_ts() - 7 * 86400]
    if account:
        sql += " WHERE a.name = ?"
        params.append(account)
    sql += " GROUP BY d.id ORDER BY a.name, d.id"
    with closing(db_connect(db_path)) as db:
        return db.execute(sql, params).fetchall()


def print_devices(db_path, account=None):
    print("ACCOUNT\tDEVICE\tPLATFORM\tENABLED\tLAST_SEEN\tTX\tRX\tONLINE_SECONDS")
    for row in list_devices(db_path, account):
        print(
            f"{row['name']} #{row['tag']}\t{row['id']}\t{row['platform']}\t{row['enabled']}\t"
            f"{row['last_seen_at'] or '-'}\t{row['tx']}\t{row['rx']}\t{row['online_seconds']}"
        )


def self_test():
    with tempfile.TemporaryDirectory() as tmp:
        legacy_path = os.path.join(tmp, "legacy.db")
        legacy = sqlite3.connect(legacy_path)
        legacy.executescript(
            """CREATE TABLE accounts (
                 id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
                 enabled INTEGER NOT NULL, created_at INTEGER NOT NULL);
               CREATE TABLE devices (
                 id TEXT PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id),
                 platform TEXT NOT NULL, credential_hash BLOB NOT NULL UNIQUE,
                 enabled INTEGER NOT NULL, activated_at INTEGER NOT NULL, last_seen_at INTEGER);
               CREATE TABLE activation_codes (
                 code_hash BLOB PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id),
                 expires_at INTEGER NOT NULL, used_at INTEGER,
                 device_id TEXT REFERENCES devices(id));
               CREATE TABLE usage_hourly (
                 device_id TEXT NOT NULL REFERENCES devices(id), hour INTEGER NOT NULL,
                 tx INTEGER NOT NULL DEFAULT 0, rx INTEGER NOT NULL DEFAULT 0,
                 online_seconds INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (device_id, hour));
               CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"""
        )
        legacy_credential = "legacy:credential"
        legacy.execute("INSERT INTO accounts VALUES (1, 'shared', 1, 1)")
        legacy.execute(
            "INSERT INTO devices VALUES ('legacy_device_01', 1, 'shadowrocket', ?, 1, 1, NULL)",
            (secret_hash(legacy_credential),),
        )
        legacy.execute(
            "INSERT INTO usage_hourly VALUES ('legacy_device_01', 0, 3, 4, 5)"
        )
        legacy.commit()
        corrupt_legacy_path = os.path.join(tmp, "corrupt-legacy.db")
        corrupt_legacy = sqlite3.connect(corrupt_legacy_path)
        legacy.backup(corrupt_legacy)
        corrupt_legacy.execute(
            "INSERT INTO devices VALUES ('orphan_device_01', 99, 'ios', ?, 1, 1, NULL)",
            (secret_hash("orphan:legacy"),),
        )
        corrupt_legacy.commit()
        corrupt_legacy.close()
        legacy.close()
        init_db(legacy_path)
        assert authenticate(legacy_path, legacy_credential, 2) == "legacy_device_01"
        with closing(db_connect(legacy_path)) as db:
            account = db.execute(
                """SELECT id, tag, quota_bytes, expires_at, bonus_period_start,
                          bonus_bytes, password_salt, password_hash, password_set_at
                     FROM accounts"""
            ).fetchone()
            assert tuple(account) == (
                1, "0000", DEFAULT_QUOTA_BYTES, None, None, 0, None, None, None
            )
            legacy_uid = db.execute(
                "SELECT account_uid FROM accounts WHERE id = 1"
            ).fetchone()[0]
            assert re.fullmatch(r"[0-9a-f]{32}", legacy_uid)
            assert auth_revision(db) == 1
            assert "quota_bytes" in table_columns(db, "activation_codes")
            assert {
                "client_version", "last_node_id", "last_profile_at"
            }.issubset(table_columns(db, "devices"))
            assert bytes(db.execute(
                "SELECT credential_hash FROM devices WHERE id = 'legacy_device_01'"
            ).fetchone()[0]) == secret_hash(legacy_credential)
            assert tuple(db.execute(
                "SELECT tx, rx, online_seconds FROM usage_hourly"
            ).fetchone()) == (3, 4, 5)
            assert {
                "account_sessions", "migration_codes", "nodes", "node_events",
                "legacy_stats_baseline", "node_usage_rates",
            }.issubset({
                row["name"] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            })
        migrate_db(legacy_path)
        migrate_db(legacy_path)
        assert authenticate(legacy_path, legacy_credential, 2) == "legacy_device_01"
        with closing(db_connect(legacy_path)) as db:
            assert tuple(db.execute(
                "SELECT tx, rx, online_seconds FROM usage_hourly"
            ).fetchone()) == (3, 4, 5)
            assert db.execute(
                "SELECT account_uid FROM accounts WHERE id = 1"
            ).fetchone()[0] == legacy_uid
            assert auth_revision(db) == 1
        try:
            migrate_db(corrupt_legacy_path)
            raise AssertionError("corrupt legacy database was migrated")
        except sqlite3.IntegrityError:
            pass
        with closing(db_connect(corrupt_legacy_path)) as db:
            assert table_columns(db, "accounts") == {"id", "name", "enabled", "created_at"}
            assert db.execute(
                "SELECT 1 FROM devices WHERE id = 'orphan_device_01'"
            ).fetchone()

        partial_path = os.path.join(tmp, "partial.db")
        partial_credential = "partial:credential"
        with closing(db_connect(partial_path)) as db:
            db.executescript(
                """CREATE TABLE accounts (
                     id INTEGER PRIMARY KEY, name TEXT NOT NULL, tag TEXT NOT NULL UNIQUE,
                     quota_bytes INTEGER NOT NULL, enabled INTEGER NOT NULL, created_at INTEGER NOT NULL);
                   CREATE TABLE devices (
                     id TEXT PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id),
                     platform TEXT NOT NULL, credential_hash BLOB NOT NULL UNIQUE,
                     enabled INTEGER NOT NULL, activated_at INTEGER NOT NULL, last_seen_at INTEGER);
                   CREATE TABLE activation_codes (
                     code_hash BLOB PRIMARY KEY, account_id INTEGER REFERENCES accounts(id),
                     quota_bytes INTEGER NOT NULL, expires_at INTEGER NOT NULL,
                     used_at INTEGER, device_id TEXT REFERENCES devices(id));
                   CREATE TABLE nodes (
                     id TEXT PRIMARY KEY, display_name TEXT NOT NULL,
                     server_host TEXT NOT NULL, port_start INTEGER NOT NULL,
                     port_end INTEGER NOT NULL, sni TEXT NOT NULL,
                     priority INTEGER NOT NULL DEFAULT 100,
                     active INTEGER NOT NULL DEFAULT 0,
                     enabled INTEGER NOT NULL DEFAULT 1,
                     config_version INTEGER NOT NULL DEFAULT 1,
                     key_ref TEXT NOT NULL UNIQUE,
                     probe_credential_hash BLOB,
                     probe_device_id TEXT, last_seen_at INTEGER,
                     health_status TEXT NOT NULL DEFAULT 'unknown', health_json TEXT);
                   CREATE TABLE usage_monthly (
                     account_id INTEGER NOT NULL REFERENCES accounts(id),
                     period_start INTEGER NOT NULL, tx INTEGER NOT NULL DEFAULT 0,
                     rx INTEGER NOT NULL DEFAULT 0,
                     PRIMARY KEY (account_id, period_start));
                   CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"""
            )
            db.execute(
                "INSERT INTO accounts VALUES (7, 'sammod', '6738', ?, 1, 1)",
                (OWNER_QUOTA_BYTES,),
            )
            db.execute(
                "INSERT INTO devices VALUES ('partial_device_01', 7, 'ios', ?, 1, 1, NULL)",
                (secret_hash(partial_credential),),
            )
            db.executemany(
                """INSERT INTO nodes
                          (id, display_name, server_host, port_start, port_end,
                           sni, priority, active, enabled, config_version, key_ref)
                     VALUES (?, ?, ?, 17729, 17749, ?, ?, ?, 1, 1, ?)""",
                (
                    (
                        "partial-active", "Partial active", "192.0.2.71",
                        "active.example.test", 10, 1, "/tmp/partial-active.key",
                    ),
                    (
                        "partial-standby", "Partial standby", "192.0.2.72",
                        "standby.example.test", 20, 0, "/tmp/partial-standby.key",
                    ),
                ),
            )
            db.execute("INSERT INTO usage_monthly VALUES (7, 0, 10, 20)")
            atomic_failure_path = os.path.join(tmp, "atomic-failure.db")
            atomic_failure = sqlite3.connect(atomic_failure_path)
            db.backup(atomic_failure)
            atomic_failure.execute("CREATE TABLE node_events (invalid INTEGER)")
            atomic_failure.commit()
            atomic_failure.close()
            overflow_migration_path = os.path.join(tmp, "overflow-migration.db")
            overflow_migration = sqlite3.connect(overflow_migration_path)
            db.backup(overflow_migration)
            overflow_migration.execute(
                "UPDATE usage_monthly SET tx = ?, rx = 0 WHERE account_id = 7",
                (MAX_SQLITE_INTEGER // 10 + 1,),
            )
            overflow_migration.commit()
            overflow_migration.close()
            corrupt_modern_path = os.path.join(tmp, "corrupt-modern.db")
            corrupt_modern = sqlite3.connect(corrupt_modern_path)
            db.backup(corrupt_modern)
            corrupt_modern.execute(
                "INSERT INTO devices VALUES ('orphan_device_02', 99, 'ios', ?, 1, 1, NULL)",
                (secret_hash("orphan:modern"),),
            )
            corrupt_modern.commit()
            corrupt_modern.close()
        assert init_db(partial_path) is not None
        assert init_db(partial_path) is None
        assert authenticate(partial_path, partial_credential, 2) == "partial_device_01"
        with closing(db_connect(partial_path)) as db:
            account = db.execute(
                """SELECT id, quota_bytes, expires_at, bonus_period_start, bonus_bytes,
                          password_salt, password_hash, password_set_at FROM accounts"""
            ).fetchone()
            assert tuple(account) == (
                7, OWNER_QUOTA_BYTES, None, None, 0, None, None, None
            )
            assert bytes(db.execute(
                "SELECT credential_hash FROM devices WHERE id = 'partial_device_01'"
            ).fetchone()[0]) == secret_hash(partial_credential)
            assert {"account_sessions", "migration_codes", "nodes", "node_events"}.issubset({
                row["name"] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            })
            assert table_columns(db, "nodes") == {
                "id", "display_name", "server_host", "port_start", "port_end",
                "sni", "priority", "active", "enabled", "selectable",
                "line_description", "accent_token", "usage_multiplier_tenths",
                "usage_multiplier_effective_at", "usage_multiplier_locked_at",
                "drain_started_at", "config_version", "key_ref",
                "probe_credential_hash", "probe_device_id", "last_seen_at",
                "health_status", "health_json", "required_auth_revision",
            }
            assert db.execute(
                "SELECT charged_decibytes FROM usage_monthly WHERE account_id = 7"
            ).fetchone()[0] == 300
            assert [tuple(row) for row in db.execute(
                "SELECT id, selectable FROM nodes ORDER BY id"
            )] == [("partial-active", 1), ("partial-standby", 0)]
            assert {
                row["name"] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'trigger'"
                )
            }.issuperset({"nodes_valid_state_insert", "nodes_valid_state_update"})
            try:
                db.execute(
                    "UPDATE nodes SET selectable = 0 WHERE id = 'partial-active'"
                )
                raise AssertionError("active unselectable node state accepted")
            except sqlite3.IntegrityError:
                pass
            assert not db.execute("PRAGMA foreign_key_check").fetchone()

        legacy_rate_path = os.path.join(tmp, "legacy-rate.db")
        with closing(db_connect(partial_path)) as source, closing(
            db_connect(legacy_rate_path)
        ) as target:
            source.backup(target)
            target.execute("DROP TABLE node_usage_rates")
            target.execute(
                """UPDATE nodes
                      SET usage_multiplier_tenths = 22,
                          usage_multiplier_effective_at = 100,
                          usage_multiplier_locked_at = 150
                    WHERE id = 'partial-active'"""
            )
            target.execute(
                """UPDATE nodes
                      SET usage_multiplier_tenths = 43,
                          usage_multiplier_effective_at = 200,
                          usage_multiplier_locked_at = NULL
                    WHERE id = 'partial-standby'"""
            )
        conflicting_rate_path = os.path.join(tmp, "conflicting-rate.db")
        with closing(db_connect(legacy_rate_path)) as source, closing(
            db_connect(conflicting_rate_path)
        ) as target:
            source.backup(target)
            target.execute(
                """CREATE TABLE node_usage_rates (
                     node_id TEXT NOT NULL REFERENCES nodes(id),
                     effective_at INTEGER NOT NULL CHECK (effective_at >= 0),
                     multiplier_tenths INTEGER NOT NULL
                       CHECK (multiplier_tenths BETWEEN 1 AND 1000),
                     created_at INTEGER NOT NULL,
                     first_applied_at INTEGER,
                     cancelled_at INTEGER,
                     PRIMARY KEY (node_id, effective_at))"""
            )
            target.execute(
                "INSERT INTO node_usage_rates VALUES "
                "('partial-active', 100, 23, 100, 150, NULL)"
            )
        try:
            migrate_db(conflicting_rate_path)
            raise AssertionError("conflicting legacy node rate was migrated")
        except sqlite3.IntegrityError as error:
            assert str(error) == "conflicting legacy node usage rate"
        migrate_db(legacy_rate_path)
        with closing(db_connect(legacy_rate_path)) as db:
            assert [tuple(row) for row in db.execute(
                """SELECT node_id, effective_at, multiplier_tenths,
                          created_at, first_applied_at, cancelled_at
                     FROM node_usage_rates ORDER BY node_id"""
            )] == [
                ("partial-active", 100, 22, 100, 150, None),
                ("partial-standby", 200, 43, 200, None, None),
            ]
            db.execute(
                """UPDATE node_usage_rates SET first_applied_at = 250
                    WHERE node_id = 'partial-standby' AND effective_at = 200"""
            )
        migrate_db(legacy_rate_path)
        with closing(db_connect(legacy_rate_path)) as db:
            assert db.execute(
                """SELECT first_applied_at FROM node_usage_rates
                    WHERE node_id = 'partial-standby' AND effective_at = 200"""
            ).fetchone()[0] == 250
        try:
            migrate_db(corrupt_modern_path)
            raise AssertionError("corrupt modern database was accepted")
        except sqlite3.IntegrityError:
            pass
        with closing(db_connect(corrupt_modern_path)) as db:
            assert "expires_at" not in table_columns(db, "accounts")
            assert not db.execute(
                """SELECT 1 FROM sqlite_master
                     WHERE type = 'table' AND name = 'account_sessions'"""
            ).fetchone()
            assert not db.execute(
                "SELECT 1 FROM meta WHERE key = 'quota_policy_200gb_v1'"
            ).fetchone()
        try:
            migrate_db(atomic_failure_path)
            raise AssertionError("partial schema migration committed")
        except sqlite3.OperationalError:
            pass
        with closing(db_connect(atomic_failure_path)) as db:
            assert "expires_at" not in table_columns(db, "accounts")
            assert table_columns(db, "node_events") == {"invalid"}
            assert "selectable" not in table_columns(db, "nodes")
            assert "charged_decibytes" not in table_columns(db, "usage_monthly")
            assert db.execute(
                "SELECT tx + rx FROM usage_monthly WHERE account_id = 7"
            ).fetchone()[0] == 30
        try:
            migrate_db(overflow_migration_path)
            raise AssertionError("overflowing historical usage was migrated")
        except sqlite3.IntegrityError:
            pass
        with closing(db_connect(overflow_migration_path)) as db:
            assert "selectable" not in table_columns(db, "nodes")
            assert "charged_decibytes" not in table_columns(db, "usage_monthly")

        policy_path = os.path.join(tmp, "policy.db")
        with closing(db_connect(policy_path)) as db:
            db.executescript(SCHEMA)
            db.execute(
                """INSERT INTO accounts
                       (id, name, tag, account_uid, quota_bytes, enabled, created_at)
                     VALUES (1, 'sammod', '6738', '00000000000000000000000000000001', ?, 1, 1)""",
                (OWNER_QUOTA_BYTES,),
            )
            db.execute(
                """INSERT INTO accounts
                       (id, name, tag, account_uid, quota_bytes, enabled, created_at)
                     VALUES (2, 'other', '1000', '00000000000000000000000000000002', ?, 1, 1)""",
                (OWNER_QUOTA_BYTES,),
            )
            db.execute(
                "INSERT INTO activation_codes VALUES (?, NULL, ?, 9999999999, NULL, NULL)",
                (secret_hash("unused_policy_code"), OWNER_QUOTA_BYTES),
            )
        migrate_db(policy_path)
        with closing(db_connect(policy_path)) as db:
            quotas = {
                (row["name"], row["tag"]): row["quota_bytes"]
                for row in db.execute("SELECT name, tag, quota_bytes FROM accounts")
            }
            assert quotas[OWNER_ACCOUNT] == OWNER_QUOTA_BYTES
            assert quotas[("other", "1000")] == DEFAULT_QUOTA_BYTES
            assert db.execute(
                "SELECT quota_bytes FROM activation_codes"
            ).fetchone()["quota_bytes"] == DEFAULT_QUOTA_BYTES
            assert db.execute(
                "SELECT 1 FROM meta WHERE key = 'quota_policy_200gb_v1'"
            ).fetchone()

        old_utc_august = 1_785_542_400
        beijing_august = 1_785_513_600
        beijing_september = 1_788_192_000
        beijing_october = 1_790_784_000
        same_month_cutover = 1_787_457_600
        early_month_cutover = 1_788_206_400
        absolute_audit_bucket = 1_787_414_400
        timezone_base_path = os.path.join(tmp, "timezone-base.db")
        migrate_db(timezone_base_path)
        timezone_credential = "timezone:credential"
        with closing(db_connect(timezone_base_path)) as db:
            db.execute(
                """INSERT INTO accounts
                       (id, name, tag, account_uid, quota_bytes, enabled,
                        created_at, expires_at,
                        bonus_period_start, bonus_bytes)
                     VALUES (11, 'timezone', '0011',
                             '00000000000000000000000000000011',
                             ?, 1, 111, 9999999999, ?, ?)""",
                (4 * 1024 ** 3, old_utc_august, 3 * 1024 ** 3),
            )
            db.execute(
                """INSERT INTO devices
                       (id, account_id, platform, credential_hash, enabled,
                        activated_at, last_seen_at)
                     VALUES ('timezone_device_01', 11, 'android', ?, 1, 222, ?)""",
                (secret_hash(timezone_credential), absolute_audit_bucket),
            )
            db.execute(
                """INSERT INTO activation_codes
                       (code_hash, account_id, quota_bytes, expires_at, used_at, device_id)
                     VALUES (?, 11, ?, 333, 444, 'timezone_device_01')""",
                (secret_hash("timezone_used_code"), 4 * 1024 ** 3),
            )
            db.execute(
                """INSERT INTO usage_monthly
                          (account_id, period_start, tx, rx, charged_decibytes)
                     VALUES (11, ?, ?, ?, ?)""",
                (
                    old_utc_august, 1024 ** 3, 2 * 1024 ** 3,
                    3 * 1024 ** 3 * 10,
                ),
            )
            db.execute(
                "INSERT INTO usage_hourly VALUES ('timezone_device_01', ?, 7, 8, 9)",
                (absolute_audit_bucket,),
            )
            db.execute(
                "INSERT INTO domain_observations VALUES (11, ?, '', 'midnight.example', 10)",
                (absolute_audit_bucket,),
            )
        timezone_same_path = os.path.join(tmp, "timezone-same.db")
        timezone_early_path = os.path.join(tmp, "timezone-early.db")
        timezone_conflict_path = os.path.join(tmp, "timezone-conflict.db")
        with closing(sqlite3.connect(timezone_base_path)) as source:
            for destination_path in (
                timezone_same_path,
                timezone_early_path,
                timezone_conflict_path,
            ):
                with closing(sqlite3.connect(destination_path)) as destination:
                    source.backup(destination)

        assert migrate_billing_timezone_utc8(
            timezone_same_path, same_month_cutover
        ) is True
        with closing(db_connect(timezone_same_path)) as db:
            usage = db.execute(
                "SELECT period_start, tx, rx FROM usage_monthly WHERE account_id = 11"
            ).fetchall()
            assert [tuple(row) for row in usage] == [
                (beijing_august, 1024 ** 3, 2 * 1024 ** 3)
            ]
            account = db.execute(
                """SELECT created_at, expires_at, bonus_period_start, bonus_bytes
                     FROM accounts WHERE id = 11"""
            ).fetchone()
            assert tuple(account) == (111, 9_999_999_999, beijing_august, 3 * 1024 ** 3)
            assert tuple(db.execute(
                "SELECT hour, tx, rx, online_seconds FROM usage_hourly"
            ).fetchone()) == (absolute_audit_bucket, 7, 8, 9)
            assert tuple(db.execute(
                "SELECT activated_at, last_seen_at FROM devices WHERE id = 'timezone_device_01'"
            ).fetchone()) == (222, absolute_audit_bucket)
            assert tuple(db.execute(
                "SELECT expires_at, used_at FROM activation_codes"
            ).fetchone()) == (333, 444)
            assert tuple(db.execute(
                "SELECT bucket_start, hostname, observed_seconds FROM domain_observations"
            ).fetchone()) == (absolute_audit_bucket, "midnight.example", 10)
            assert meta_value(db, BILLING_TIMEZONE_MIGRATION_KEY) == str(
                same_month_cutover
            )
        assert migrate_billing_timezone_utc8(
            timezone_same_path, same_month_cutover + 1
        ) is False
        with closing(db_connect(timezone_same_path)) as db:
            assert tuple(db.execute(
                "SELECT period_start, tx, rx FROM usage_monthly WHERE account_id = 11"
            ).fetchone()) == (beijing_august, 1024 ** 3, 2 * 1024 ** 3)
            assert meta_value(db, BILLING_TIMEZONE_MIGRATION_KEY) == str(
                same_month_cutover
            )
        audit_detail = admin_account_detail(
            timezone_same_path, 11, same_month_cutover
        )
        assert audit_detail["domains"] == [
            {
                "date": "2026-08-23", "node_id": "",
                "node_name": "未知 / 历史数据",
                "hostname": "midnight.example", "seconds": 10,
            }
        ]
        audit_page = admin_account_page(audit_detail, "timezone-csrf").decode("utf-8")
        assert "2026-08-23 00:00:00–00:59:59 UTC+8" in audit_page
        assert all(text in audit_page for text in (
            "当前北京时间自然月",
            "仅显示产生流量的北京时间（UTC+8）整点区间",
            "流量月份均按北京时间（UTC+8）",
        ))

        assert migrate_billing_timezone_utc8(
            timezone_early_path, early_month_cutover
        ) is True
        with closing(db_connect(timezone_early_path)) as db:
            assert tuple(db.execute(
                "SELECT period_start, tx, rx FROM usage_monthly WHERE account_id = 11"
            ).fetchone()) == (old_utc_august, 1024 ** 3, 2 * 1024 ** 3)
            assert tuple(db.execute(
                "SELECT bonus_period_start, bonus_bytes FROM accounts WHERE id = 11"
            ).fetchone()) == (old_utc_august, 3 * 1024 ** 3)
            assert not db.execute(
                "SELECT 1 FROM usage_monthly WHERE period_start = ?",
                (beijing_september,),
            ).fetchone()
            assert meta_value(db, BILLING_TIMEZONE_MIGRATION_KEY) == str(
                early_month_cutover
            )
        early_profile = profile(
            timezone_early_path, timezone_credential, early_month_cutover
        )["subscription"]
        assert early_profile["used_bytes"] == 0
        assert early_profile["quota_bytes"] == 4 * 1024 ** 3
        assert early_profile["period_start"] == "2026-09-01T00:00:00+08:00"

        with closing(db_connect(timezone_conflict_path)) as db:
            db.execute(
                """INSERT INTO usage_monthly
                          (account_id, period_start, tx, rx, charged_decibytes)
                     VALUES (11, ?, 5, 6, 110)""",
                (beijing_august,),
            )
        try:
            migrate_billing_timezone_utc8(
                timezone_conflict_path, same_month_cutover
            )
            raise AssertionError("UTC+8 billing target collision was accepted")
        except sqlite3.IntegrityError:
            pass
        with closing(db_connect(timezone_conflict_path)) as db:
            assert [tuple(row) for row in db.execute(
                """SELECT period_start, tx, rx FROM usage_monthly
                     WHERE account_id = 11 ORDER BY period_start"""
            )] == [
                (beijing_august, 5, 6),
                (old_utc_august, 1024 ** 3, 2 * 1024 ** 3),
            ]
            assert tuple(db.execute(
                "SELECT bonus_period_start, bonus_bytes FROM accounts WHERE id = 11"
            ).fetchone()) == (old_utc_august, 3 * 1024 ** 3)
            assert meta_value(db, BILLING_TIMEZONE_MIGRATION_KEY) is None
            assert tuple(db.execute(
                "SELECT hour, tx, rx, online_seconds FROM usage_hourly"
            ).fetchone()) == (absolute_audit_bucket, 7, 8, 9)
            assert db.execute(
                "SELECT bucket_start FROM domain_observations"
            ).fetchone()["bucket_start"] == absolute_audit_bucket

        beijing_month_end = 1_788_191_999
        assert month_bounds(beijing_month_end) == (
            beijing_august,
            beijing_september,
        )
        assert month_bounds(beijing_september) == (
            beijing_september,
            beijing_october,
        )
        billing_path = os.path.join(tmp, "billing.db")
        migrate_db(billing_path)
        account_add(
            billing_path, "billing", timestamp=beijing_month_end, quota_bytes=2 * 1024 ** 3
        )
        billing_device = "billing_device_0001"
        billing_credential = "billing:credential"
        credential_import(
            billing_path,
            "billing",
            billing_device,
            "android",
            billing_credential,
            timestamp=beijing_month_end,
        )
        with closing(db_connect(billing_path)) as db:
            billing_id = db.execute(
                "SELECT id FROM accounts WHERE name = 'billing'"
            ).fetchone()["id"]
        account_topup(
            billing_path, billing_id, 1024 ** 3, timestamp=beijing_month_end
        )
        august_profile = profile(
            billing_path, billing_credential, beijing_month_end
        )["subscription"]
        assert august_profile["period_start"] == "2026-08-01T00:00:00+08:00"
        assert august_profile["period_end"] == "2026-09-01T00:00:00+08:00"
        assert august_profile["quota_bytes"] == 3 * 1024 ** 3
        assert record_stats(
            billing_path,
            {billing_device: {"tx": 2 * 1024 ** 3, "rx": 0}},
            {billing_device: 1},
            timestamp=beijing_month_end,
        ) == []
        assert record_stats(
            billing_path,
            {billing_device: {"tx": 1024 ** 3, "rx": 0}},
            {billing_device: 1},
            timestamp=beijing_month_end,
        ) == [billing_device]
        september_profile = profile(
            billing_path, billing_credential, beijing_september
        )["subscription"]
        assert september_profile == {
            "used_bytes": 0,
            "quota_bytes": 2 * 1024 ** 3,
            "period_start": "2026-09-01T00:00:00+08:00",
            "period_end": "2026-10-01T00:00:00+08:00",
        }
        september_subscription = subscription_info(
            billing_path, billing_credential, beijing_september
        )
        assert september_subscription["expire"] == beijing_october
        assert authenticate(
            billing_path, billing_credential, beijing_september
        ) == billing_device
        assert record_stats(
            billing_path,
            {billing_device: {"tx": 2 * 1024 ** 3, "rx": 0}},
            {billing_device: 1},
            timestamp=beijing_september,
        ) == [billing_device]
        with closing(db_connect(billing_path)) as db:
            assert [tuple(row) for row in db.execute(
                """SELECT period_start, tx, rx FROM usage_monthly
                     WHERE account_id = ? ORDER BY period_start""",
                (billing_id,),
            )] == [
                (beijing_august, 3 * 1024 ** 3, 0),
                (beijing_september, 2 * 1024 ** 3, 0),
            ]
            assert tuple(db.execute(
                "SELECT bonus_period_start, bonus_bytes FROM accounts WHERE id = ?",
                (billing_id,),
            ).fetchone()) == (beijing_august, 1024 ** 3)
            assert db.execute(
                "SELECT 1 FROM usage_hourly WHERE device_id = ? AND hour = ?",
                (billing_device, beijing_september),
            ).fetchone()

        remainder_path = os.path.join(tmp, "node-remainder.db")
        init_db(remainder_path)
        remainder_time = now_ts()
        with closing(db_connect(remainder_path)) as db:
            db.execute(
                """INSERT INTO accounts
                       (id, name, tag, account_uid, quota_bytes, enabled, created_at)
                     VALUES (1, 'remainder', '0001', ?, ?, 1, ?)""",
                ("0" * 32, DEFAULT_QUOTA_BYTES, remainder_time),
            )
            db.execute(
                """INSERT INTO devices
                       (id, account_id, platform, credential_hash, activated_at)
                     VALUES ('remainder_device', 1, 'android', ?, ?)""",
                (secret_hash("remainder-credential"), remainder_time),
            )
        record_stats(
            remainder_path,
            {"remainder_device": {"tx": 10, "rx": 20}},
            {"remainder_device": 1},
            remainder_time, 5,
        )
        with closing(db_connect(remainder_path)) as db:
            db.execute("BEGIN IMMEDIATE")
            _record_stats(
                db,
                {"remainder_device": {"tx": 5, "rx": 7}},
                {"remainder_device": 1},
                remainder_time, 5, node_id="node-a",
            )
            db.commit()
        remainder_rows = [
            item for item in admin_account_detail(
                remainder_path, 1, remainder_time
            )["hourly"] if item["tx"] or item["rx"] or item["online_seconds"]
        ]
        assert [
            (
                item["node_id"], item["tx"], item["rx"],
                item["online_seconds"],
            ) for item in remainder_rows
        ] == [
            ("node-a", 5, 7, 5),
            ("", 10, 20, 5),
        ]
        assert (
            sum(item["tx"] for item in remainder_rows),
            sum(item["rx"] for item in remainder_rows),
            sum(item["online_seconds"] for item in remainder_rows),
        ) == (15, 27, 10)

        db_path = os.path.join(tmp, "control.db")
        admin_password = init_db(db_path)
        assert isinstance(admin_password, str) and len(admin_password) == 24
        assert init_db(db_path) is None
        initial_admin_version = verify_admin_password(
            db_path, ADMIN_USERNAME, admin_password
        )
        assert isinstance(initial_admin_version, int)
        assert verify_admin_password(db_path, ADMIN_USERNAME, "wrong") is None
        legacy_stepup_salt, legacy_stepup_hash = password_record("legacy-stepup")
        with closing(db_connect(db_path)) as db:
            db.execute("BEGIN IMMEDIATE")
            set_meta(
                db,
                "admin_stepup_salt",
                base64.urlsafe_b64encode(legacy_stepup_salt).decode("ascii"),
            )
            set_meta(
                db,
                "admin_stepup_hash",
                base64.urlsafe_b64encode(legacy_stepup_hash).decode("ascii"),
            )
            set_meta(
                db,
                "admin_nfc_hash",
                base64.urlsafe_b64encode(secret_hash(secrets.token_urlsafe(32))).decode("ascii"),
            )
            db.commit()
        master = secrets.token_bytes(32)
        apk_path = os.path.join(
            tmp, f"Sam-Hysteria-{ANDROID_RELEASE_VERSION}-arm64.apk"
        )
        source_path = os.path.join(
            tmp, f"Sam-Hysteria-{ANDROID_RELEASE_VERSION}-source.zip"
        )
        windows_path = os.path.join(
            tmp, f"Sam-Hysteria2-Windows-{CLIENT_RELEASE_VERSION}-x64-setup.exe"
        )
        macos_path = os.path.join(tmp, MACOS_RELEASE_FILENAME)
        apk_data = b"signed-apk-test"
        source_data = b"corresponding-source-test"
        windows_data = b"signed-windows-test"
        macos_data = b"universal-macos-test"
        with open(apk_path, "wb") as artifact:
            artifact.write(apk_data)
        with open(source_path, "wb") as artifact:
            artifact.write(source_data)
        with open(windows_path, "wb") as artifact:
            artifact.write(windows_data)
        with open(macos_path, "wb") as artifact:
            artifact.write(macos_data)
        with open(f"{macos_path}.sha256", "w", encoding="ascii", newline="\n") as sidecar:
            sidecar.write(f"{file_sha256(macos_path)}  {os.path.basename(macos_path)}\n")
        cfg = {
            "db": db_path,
            "server": "example.com:10000-10010",
            "sni": "example.com",
            "download_apk": apk_path,
            "download_apk_sha256": file_sha256(apk_path),
            "download_source": source_path,
            "download_source_sha256": file_sha256(source_path),
            "download_windows": windows_path,
            "download_windows_sha256": file_sha256(windows_path),
            "download_version": CLIENT_RELEASE_VERSION,
            "download_android_version": ANDROID_RELEASE_VERSION,
        }
        validate_download_artifacts(cfg)
        validate_download_artifacts(cfg, require_windows=True)
        legacy_cfg = dict(cfg)
        legacy_cfg.pop("download_android_version")
        validate_download_artifacts(legacy_cfg, require_windows=True)
        for invalid_artifacts in (
            {**cfg, "download_version": "0.2.2"},
            {**cfg, "download_android_version": "0.2.8"},
            {**cfg, "download_apk_sha256": "0" * 64},
            {**cfg, "download_windows": source_path},
        ):
            try:
                validate_download_artifacts(invalid_artifacts, require_windows=True)
                raise AssertionError("inconsistent release artifacts were accepted")
            except ValueError:
                pass
        with open(f"{macos_path}.sha256", "w", encoding="ascii", newline="\n") as sidecar:
            sidecar.write(f"{'0' * 64}  {os.path.basename(macos_path)}\n")
        try:
            validate_download_artifacts(cfg, require_windows=True)
            raise AssertionError("changed macOS release artifact was accepted")
        except ValueError:
            pass
        with open(f"{macos_path}.sha256", "w", encoding="ascii", newline="\n") as sidecar:
            sidecar.write(f"{file_sha256(macos_path)}  {os.path.basename(macos_path)}\n")
        with closing(db_connect(db_path)) as db:
            db.execute(
                """INSERT INTO nodes
                       (id, display_name, server_host, port_start, port_end, sni,
                        priority, active, enabled, selectable, config_version, key_ref)
                     VALUES ('test-node', 'Test node', 'node.example.com',
                             17729, 17749, 'tls.example.com', 1, 1, 1, 1, 3,
                             '/run/self-test-node.key')"""
            )
        code = code_create(db_path, timestamp=1_000)
        request = {
            "account_name": "alice",
            "code": code,
            "device_id": "device_1234567890",
            "platform": "windows",
        }
        assert validate_activation({**request, "platform": "macos"})[-2] == "macos"
        first = activate(db_path, master, cfg, request, 1_001)
        assert first == activate(db_path, master, cfg, request, 1_002)
        credential = first["connection"]["auth"]
        with closing(db_connect(db_path)) as db:
            alice = db.execute(
                "SELECT id, tag, account_uid FROM accounts WHERE name = 'alice'"
            ).fetchone()
            assert re.fullmatch(r"[0-9a-f]{32}", alice["account_uid"])
            alice_id, alice_tag = alice["id"], alice["tag"]
            assert db.execute(
                "SELECT expires_at FROM accounts WHERE id = ?", (alice_id,)
            ).fetchone()["expires_at"] == 1_001 + ACCOUNT_TERM_SECONDS
            db.execute("UPDATE accounts SET expires_at = NULL WHERE id = ?", (alice_id,))
        assert first["account"]["display_name"].startswith("alice #")
        assert first["subscription"]["quota_bytes"] == DEFAULT_QUOTA_BYTES
        assert authenticate(db_path, credential, 1_003) == request["device_id"]
        assert profile(db_path, credential, 1_004)["account"] == first["account"]

        registration_code = code_create(db_path, timestamp=1_010)
        registration_auth = secrets.token_urlsafe(32)
        registration = activate(
            db_path,
            master,
            cfg,
            {
                "account_name": "registered",
                "tag": "A123",
                "password": "register-password",
                "code": registration_code,
                "device_id": "registered_device_01",
                "device_auth": registration_auth,
                "platform": "android",
                "client_version": "0.2.6",
            },
            1_011,
        )
        assert registration["account"]["display_name"] == "registered #A123"
        assert registration["migration"]["claimed"] is True
        assert registration["connection"]["auth"] == registration_auth
        assert activate(
            db_path,
            master,
            cfg,
            {
                "account_name": "registered",
                "tag": "A123",
                "password": "register-password",
                "code": registration_code,
                "device_id": "registered_device_01",
                "device_auth": registration_auth,
                "platform": "android",
                "client_version": "0.2.6",
            },
            1_012,
        )["account"]["display_name"] == "registered #A123"
        assert verify_account_password(
            db_path, "registered", "A123", "register-password"
        ) is not None
        collision_code = code_create(db_path, timestamp=1_012)
        try:
            activate(
                db_path,
                master,
                cfg,
                {
                    "account_name": "collision",
                    "tag": "A123",
                    "password": "collision-password",
                    "code": collision_code,
                    "device_id": "collision_device_01",
                    "device_auth": secrets.token_urlsafe(32),
                    "platform": "windows",
                    "client_version": "0.2.6",
                },
                1_013,
            )
            raise AssertionError("duplicate tag was accepted")
        except ActivationError:
            pass
        with closing(db_connect(db_path)) as db:
            assert db.execute(
                "SELECT used_at FROM activation_codes WHERE code_hash = ?",
                (secret_hash(collision_code),),
            ).fetchone()["used_at"] is None
            registered = db.execute(
                "SELECT id, account_uid FROM accounts WHERE tag = 'A123'"
            ).fetchone()
            registered_id = registered["id"]
            period_start, _ = month_bounds(1_014)
            db.execute(
                """INSERT INTO usage_monthly
                       (account_id, period_start, tx, rx, charged_decibytes)
                     VALUES (?, ?, 10, 20, 300)""",
                (registered_id, period_start),
            )
            db.execute(
                """INSERT INTO domain_observations
                       (account_id, bucket_start, hostname, observed_seconds)
                     VALUES (?, ?, 'example.test', 5)""",
                (registered_id, 1_000),
            )
        cleaned = account_cleanup_for_registration(
            db_path, registered_id, registered["account_uid"], timestamp=1_015
        )
        assert authenticate(db_path, registration_auth, 1_016) is None
        with closing(db_connect(db_path)) as db:
            retained = db.execute(
                """SELECT password_hash,
                          (SELECT COUNT(*) FROM usage_monthly WHERE account_id = a.id) AS usage,
                          (SELECT COUNT(*) FROM domain_observations WHERE account_id = a.id) AS domains
                     FROM accounts a WHERE id = ?""",
                (registered_id,),
            ).fetchone()
            assert tuple(retained) == (None, 1, 1)
        restored_auth = secrets.token_urlsafe(32)
        restored = activate(
            db_path,
            master,
            cfg,
            {
                "account_name": "registered",
                "tag": "A123",
                "password": "restored-password",
                "code": cleaned["code"],
                "device_id": "registered_device_02",
                "device_auth": restored_auth,
                "platform": "windows",
                "client_version": "0.2.6",
            },
            1_016,
        )
        assert restored["account"]["display_name"] == "registered #A123"
        assert verify_account_password(
            db_path, "registered", "A123", "restored-password"
        ) == registered_id
        with closing(db_connect(db_path)) as db:
            assert db.execute(
                "SELECT COUNT(*) FROM accounts WHERE tag = 'A123'"
            ).fetchone()[0] == 1
        session_hash = secret_hash("alice-api-session")
        unused_migration_hash = secret_hash("alice-unused-migration")
        used_migration_hash = secret_hash("alice-used-migration")
        with closing(db_connect(db_path)) as db:
            db.execute(
                "INSERT INTO account_sessions VALUES (?, ?, ?, ?, ?)",
                (session_hash, alice_id, request["device_id"], 1_000, 2_000),
            )
            db.execute(
                "INSERT INTO migration_codes VALUES (?, ?, ?, NULL)",
                (unused_migration_hash, alice_id, 2_000),
            )
            db.execute(
                "INSERT INTO migration_codes VALUES (?, ?, ?, ?)",
                (used_migration_hash, alice_id, 2_000, 1_001),
            )
        account_set_password(db_path, alice_id, "first-password", 1_010, True)
        assert verify_account_password(
            db_path, "alice", alice_tag, "first-password"
        ) == alice_id
        assert verify_account_password(db_path, "alice", alice_tag, "wrong") is None
        with closing(db_connect(db_path)) as db:
            assert not db.execute(
                "SELECT 1 FROM account_sessions WHERE account_id = ?", (alice_id,)
            ).fetchone()
            assert not db.execute(
                "SELECT 1 FROM migration_codes WHERE code_hash = ?",
                (unused_migration_hash,),
            ).fetchone()
            assert db.execute(
                "SELECT used_at FROM migration_codes WHERE code_hash = ?",
                (used_migration_hash,),
            ).fetchone()["used_at"] == 1_001
            assert db.execute(
                "SELECT 1 FROM activation_codes WHERE code_hash = ?", (secret_hash(code),)
            ).fetchone()
        assert authenticate(db_path, credential, 1_011) == request["device_id"]
        reset_password = account_password_reset(db_path, alice_id, 1_012)
        assert len(reset_password) == 24
        assert verify_account_password(
            db_path, "alice", alice_tag, "first-password"
        ) is None
        assert verify_account_password(
            db_path, "alice", alice_tag, reset_password
        ) == alice_id

        account_add(db_path, "password-race", timestamp=1_020)
        with closing(db_connect(db_path)) as db:
            password_race_account = db.execute(
                "SELECT id, tag FROM accounts WHERE name = 'password-race'"
            ).fetchone()
            try:
                db.execute(
                    "INSERT INTO account_sessions VALUES (?, ?, ?, ?, ?)",
                    (
                        secret_hash("cross-account-session"),
                        password_race_account["id"],
                        request["device_id"],
                        1_000,
                        2_000,
                    ),
                )
                raise AssertionError("cross-account session accepted")
            except sqlite3.IntegrityError:
                pass
        password_barrier = threading.Barrier(2)
        password_results = []

        def set_racing_password(value):
            password_barrier.wait()
            try:
                account_set_password(
                    db_path, password_race_account["id"], value, 1_021, True
                )
                password_results.append(value)
            except ActivationError:
                pass

        password_threads = [
            threading.Thread(target=set_racing_password, args=(value,))
            for value in ("race-password-a", "race-password-b")
        ]
        for thread in password_threads:
            thread.start()
        for thread in password_threads:
            thread.join()
        assert len(password_results) == 1
        assert sum(
            verify_account_password(
                db_path, "password-race", password_race_account["tag"], value
            ) is not None
            for value in ("race-password-a", "race-password-b")
        ) == 1

        original_scrypt = hashlib.scrypt
        scrypt_lock = threading.Lock()
        scrypt_barrier = threading.Barrier(4)
        scrypt_active = 0
        scrypt_peak = 0

        def measured_scrypt(_password, **kwargs):
            nonlocal scrypt_active, scrypt_peak
            with scrypt_lock:
                scrypt_active += 1
                scrypt_peak = max(scrypt_peak, scrypt_active)
            time.sleep(0.05)
            with scrypt_lock:
                scrypt_active -= 1
            return bytes(kwargs["dklen"])

        def measure_scrypt():
            scrypt_barrier.wait()
            password_digest("test", bytes(16))

        hashlib.scrypt = measured_scrypt
        try:
            scrypt_threads = [threading.Thread(target=measure_scrypt) for _ in range(4)]
            for thread in scrypt_threads:
                thread.start()
            for thread in scrypt_threads:
                thread.join()
        finally:
            hashlib.scrypt = original_scrypt
        assert scrypt_peak == 2

        claim_code = code_create(db_path, timestamp=1_100)
        claim_request = {
            "account_name": "claimuser",
            "code": claim_code,
            "device_id": "claim_device_0001",
            "platform": "android",
        }
        claim_activation = activate(
            db_path, master, cfg, claim_request, timestamp=1_101
        )
        claim_auth = claim_activation["connection"]["auth"]
        claim_upgrade = session_upgrade(
            db_path,
            claim_auth,
            {
                "device_id": claim_request["device_id"],
                "platform": "android",
                "client_version": "0.2.0",
            },
            timestamp=1_102,
        )
        assert claim_upgrade["migration"] == {
            "claimed": False,
            "can_auto_claim": True,
        }
        assert claim_upgrade["connection"] == {
            "node_id": "test-node",
            "server": "node.example.com:17729-17749",
            "tls": {"sni": "tls.example.com"},
            "config_version": 3,
        }
        assert TOKEN_RE.fullmatch(claim_upgrade["session"]["token"])
        assert claim_auth not in claim_upgrade["session"]["token"]
        claim_barrier = threading.Barrier(2)
        claim_results = []
        claim_errors = []

        def race_account_claim(password):
            claim_barrier.wait()
            try:
                claim_results.append((
                    password,
                    account_claim(
                        db_path,
                        claim_upgrade["session"]["token"],
                        password,
                        timestamp=1_103,
                    ),
                ))
            except Exception as exc:
                claim_errors.append(exc)

        claim_threads = [
            threading.Thread(target=race_account_claim, args=(password,))
            for password in ("claim-password-a", "claim-password-b")
        ]
        for thread in claim_threads:
            thread.start()
        for thread in claim_threads:
            thread.join()
        assert len(claim_results) == 1
        assert len(claim_errors) == 1 and isinstance(claim_errors[0], ActivationError)
        claim_password, claimed = claim_results[0]
        assert claimed["migration"]["claimed"] is True
        assert v2_profile(
            db_path, claimed["session"]["token"], timestamp=1_104
        )["connection"] == claim_upgrade["connection"]
        try:
            session_upgrade(
                db_path,
                claim_auth,
                {
                    "device_id": claim_request["device_id"],
                    "platform": "android",
                    "client_version": "0.2.0",
                },
                timestamp=1_104,
            )
            raise AssertionError("claimed account accepted credential-only upgrade")
        except ActivationError:
            pass

        login_auth = secrets.token_urlsafe(32)
        login_request = {
            "identity": f"claimuser#{claimed['account']['tag']}",
            "password": claim_password,
            "device_id": "claim_device_0002",
            "device_auth": login_auth,
            "platform": "windows",
            "client_version": "0.2.0",
        }
        logged_in = session_login(db_path, login_request, timestamp=1_105)
        assert authenticate(db_path, login_auth, 1_106) == "claim_device_0002"
        logged_in_again = session_login(db_path, login_request, timestamp=1_106)
        assert v2_profile(
            db_path, logged_in["session"]["token"], timestamp=1_107
        )["device"]["id"] == "claim_device_0002"
        logged_in_latest = session_login(db_path, login_request, timestamp=1_107)
        try:
            v2_profile(db_path, logged_in["session"]["token"], timestamp=1_108)
            raise AssertionError("third API session retained the oldest")
        except ActivationError:
            pass
        assert v2_profile(
            db_path, logged_in_again["session"]["token"], timestamp=1_108
        )["device"]["id"] == "claim_device_0002"
        assert v2_profile(
            db_path, logged_in_latest["session"]["token"], timestamp=1_108
        )["device"]["id"] == "claim_device_0002"
        device_revoke(db_path, "claim_device_0002")
        try:
            v2_profile(
                db_path, logged_in_latest["session"]["token"], timestamp=1_109
            )
            raise AssertionError("revoked device retained API access")
        except ActivationError:
            pass
        assert authenticate(db_path, claim_auth, 1_108) == claim_request["device_id"]

        with closing(db_connect(db_path)) as db:
            claim_account = db.execute(
                "SELECT id FROM accounts WHERE name = 'claimuser'"
            ).fetchone()
        reset_claim_password = account_password_reset(
            db_path, claim_account["id"], timestamp=1_109
        )
        try:
            v2_profile(db_path, claimed["session"]["token"], timestamp=1_110)
            raise AssertionError("password reset retained API session")
        except ActivationError:
            pass
        assert authenticate(db_path, claim_auth, 1_110) == claim_request["device_id"]
        relogged = session_login(
            db_path,
            {
                "identity": f"claimuser#{claimed['account']['tag']}",
                "password": reset_claim_password,
                "device_id": claim_request["device_id"],
                "device_auth": claim_auth,
                "platform": "android",
                "client_version": "0.2.1",
            },
            timestamp=1_111,
        )
        assert relogged["device"]["id"] == claim_request["device_id"]

        multi_code = code_create(db_path, timestamp=1_200)
        multi_request = {
            "account_name": "multiuser",
            "code": multi_code,
            "device_id": "multi_device_0001",
            "platform": "windows",
        }
        multi_activation = activate(
            db_path, master, cfg, multi_request, timestamp=1_201
        )
        multi_auth = multi_activation["connection"]["auth"]
        second_multi_auth = secrets.token_urlsafe(32)
        credential_import(
            db_path,
            "multiuser",
            "multi_device_0002",
            "android",
            second_multi_auth,
            timestamp=1_202,
        )
        multi_upgrade = session_upgrade(
            db_path,
            multi_auth,
            {
                "device_id": multi_request["device_id"],
                "platform": "windows",
                "client_version": "0.2.0",
            },
            timestamp=1_203,
        )
        assert multi_upgrade["migration"]["can_auto_claim"] is False
        try:
            account_claim(
                db_path,
                multi_upgrade["session"]["token"],
                "multi-password",
                timestamp=1_204,
            )
            raise AssertionError("multi-device account auto-claimed")
        except ActivationError:
            pass
        with closing(db_connect(db_path)) as db:
            multi_account = db.execute(
                "SELECT id, tag FROM accounts WHERE name = 'multiuser'"
            ).fetchone()
        migration_code = migration_code_create(
            db_path, multi_account["id"], timestamp=1_205
        )
        migrated_auth = secrets.token_urlsafe(32)
        migration_request = {
            "identity": f"multiuser#{multi_account['tag']}",
            "migration_code": migration_code,
            "password": "multi-password",
            "device_id": "multi_device_0003",
            "device_auth": migrated_auth,
            "platform": "android",
            "client_version": "0.2.0",
        }
        migrated = migration_claim(db_path, migration_request, timestamp=1_206)
        for expected_device, auth in (
            (multi_request["device_id"], multi_auth),
            ("multi_device_0002", second_multi_auth),
            ("multi_device_0003", migrated_auth),
        ):
            assert authenticate(db_path, auth, 1_207) == expected_device
        try:
            migration_claim(db_path, migration_request, timestamp=1_207)
            raise AssertionError("migration code was reused")
        except ActivationError:
            pass

        expired_code = code_create(db_path, timestamp=1_300)
        expired_request = {
            "account_name": "expireduser",
            "code": expired_code,
            "device_id": "expired_device_01",
            "platform": "android",
        }
        expired_activation = activate(
            db_path, master, cfg, expired_request, timestamp=1_301
        )
        with closing(db_connect(db_path)) as db:
            db.execute(
                "UPDATE accounts SET expires_at = 1302 WHERE name = 'expireduser'"
            )
        expired_upgrade = session_upgrade(
            db_path,
            expired_activation["connection"]["auth"],
            {
                "device_id": expired_request["device_id"],
                "platform": "android",
                "client_version": "0.2.0",
            },
            timestamp=1_303,
        )
        assert expired_upgrade["access"] == {"allowed": False, "reason": "expired"}
        assert authenticate(
            db_path, expired_activation["connection"]["auth"], 1_303
        ) is None
        assert v2_profile(
            db_path, expired_upgrade["session"]["token"], timestamp=1_304
        )["access"]["reason"] == "expired"
        try:
            v2_profile(
                db_path,
                expired_upgrade["session"]["token"],
                timestamp=1_303 + ACCOUNT_SESSION_SECONDS,
            )
            raise AssertionError("expired API session remained valid")
        except ActivationError:
            pass
        encoded_uri = hysteria_uri(
            {
                "server_host": "192.0.2.1",
                "sni": "tls.example",
                "label": "Sam Hysteria · 台湾",
            },
            "a:b /?",
        )
        assert encoded_uri == (
            "hysteria2://a%3Ab%20%2F%3F@192.0.2.1:17744/"
            "?sni=tls.example#Sam%20Hysteria%20%C2%B7%20%E5%8F%B0%E6%B9%BE"
        )
        try:
            activate(db_path, master, {**cfg}, {**request, "device_id": "other_device_1234"}, 1_004)
            raise AssertionError("used code accepted for another device")
        except ActivationError:
            pass
        expired = code_create(db_path, ttl_hours=1, timestamp=2_000)
        try:
            activate(db_path, master, cfg, {**request, "code": expired, "device_id": "expired_device_1"}, 5_600)
            raise AssertionError("expired code accepted")
        except ActivationError:
            pass
        custom_code = "hy2_123456789012"
        assert code_create(db_path, code=custom_code, timestamp=3_000) == custom_code
        for invalid_code in (123, "too-short", "hy2_invalid code"):
            try:
                code_create(db_path, code=invalid_code, timestamp=3_000)
                raise AssertionError("invalid custom code accepted")
            except ValueError:
                pass
        try:
            code_create(db_path, code=custom_code, timestamp=3_000)
            raise AssertionError("duplicate custom code accepted")
        except ValueError:
            pass
        race_code = code_create(db_path, timestamp=6_000)
        barrier = threading.Barrier(2)
        results = []

        def race(device_id):
            barrier.wait()
            try:
                activate(
                    db_path,
                    master,
                    cfg,
                    {"account_name": "race", "code": race_code,
                     "device_id": device_id, "platform": "android"},
                    6_001,
                )
                results.append(True)
            except ActivationError:
                results.append(False)
            except Exception as exc:
                results.append(exc)

        threads = [
            threading.Thread(target=race, args=("race_device_0001",)),
            threading.Thread(target=race, args=("race_device_0002",)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert len(results) == 2 and results.count(True) == 1 and results.count(False) == 1
        with closing(db_connect(db_path)) as db:
            db.execute(
                "INSERT INTO usage_hourly (device_id, hour, tx) VALUES (?, 0, 1)",
                (request["device_id"],),
            )
        record_stats(
            db_path,
            {request["device_id"]: {"tx": 10, "rx": 20}},
            {request["device_id"]: 1},
            timestamp=1_800_000_000,
        )
        with closing(db_connect(db_path)) as db:
            usage = db.execute(
                """SELECT tx, rx, online_seconds FROM usage_hourly
                    WHERE device_id = ? ORDER BY hour DESC LIMIT 1""",
                (request["device_id"],),
            ).fetchone()
            assert tuple(usage) == (10, 20, 60)
            assert db.execute("SELECT 1 FROM usage_hourly WHERE hour = 0").fetchone() is None
            before_overflow = tuple(db.execute(
                """SELECT tx, rx, charged_decibytes FROM usage_monthly
                     WHERE account_id = ? AND period_start = ?""",
                (alice_id, month_bounds(1_800_000_000)[0]),
            ).fetchone())
        try:
            record_stats(
                db_path,
                {
                    request["device_id"]: {
                        "tx": MAX_SQLITE_INTEGER // 10 + 1,
                        "rx": 0,
                    }
                },
                {},
                timestamp=1_800_000_000,
            )
            raise AssertionError("overflowing billed traffic was accepted")
        except ValueError:
            pass
        with closing(db_connect(db_path)) as db:
            assert tuple(db.execute(
                """SELECT tx, rx, charged_decibytes FROM usage_monthly
                     WHERE account_id = ? AND period_start = ?""",
                (alice_id, month_bounds(1_800_000_000)[0]),
            ).fetchone()) == before_overflow
        refreshed = profile(db_path, credential, 1_800_000_001)
        assert refreshed["subscription"]["used_bytes"] == 30
        account_topup(db_path, alice_id, 1024 ** 3, timestamp=1_800_000_001)
        account_topup(db_path, alice_id, 2 * 1024 ** 3, timestamp=1_800_000_002)
        assert profile(db_path, credential, 1_800_000_003)["subscription"][
            "quota_bytes"
        ] == DEFAULT_QUOTA_BYTES + 3 * 1024 ** 3
        next_month = month_bounds(1_800_000_003)[1]
        assert profile(db_path, credential, next_month)["subscription"][
            "quota_bytes"
        ] == DEFAULT_QUOTA_BYTES
        try:
            account_topup(db_path, alice_id, 1, timestamp=1_800_000_003)
            raise AssertionError("sub-gigabyte top-up accepted")
        except ValueError:
            pass
        with closing(db_connect(db_path)) as db:
            db.execute(
                "UPDATE accounts SET quota_bytes = 30 WHERE name = 'alice'"
            )
        assert authenticate(db_path, credential, 1_800_000_004) == request["device_id"]
        assert record_stats(
            db_path, {}, {request["device_id"]: 1}, timestamp=1_800_000_005
        ) == []
        with closing(db_connect(db_path)) as db:
            db.execute(
                "UPDATE accounts SET bonus_bytes = 0 WHERE id = ?", (alice_id,)
            )
        assert authenticate(db_path, credential, 1_800_000_006) is None
        assert record_stats(
            db_path, {}, {request["device_id"]: 1}, timestamp=1_800_000_007
        ) == [request["device_id"]]

        def assert_denied(timestamp):
            assert authenticate(db_path, credential, timestamp) is None
            for function in (profile, subscription_info):
                try:
                    function(db_path, credential, timestamp)
                    raise AssertionError("ineligible account was accepted")
                except ActivationError:
                    pass

        assert_denied(1_800_000_008)
        with closing(db_connect(db_path)) as db:
            db.execute(
                "UPDATE accounts SET quota_bytes = ?, expires_at = ? WHERE id = ?",
                (DEFAULT_QUOTA_BYTES, 1_800_000_010, alice_id),
            )
        assert_denied(1_800_000_010)
        try:
            activate(db_path, master, cfg, request, 1_800_000_010)
            raise AssertionError("expired activation retry accepted")
        except ActivationError:
            pass
        assert record_stats(
            db_path, {}, {request["device_id"]: 1}, timestamp=1_800_000_010
        ) == [request["device_id"]]
        with closing(db_connect(db_path)) as db:
            db.execute(
                "UPDATE accounts SET expires_at = NULL, enabled = 0 WHERE id = ?",
                (alice_id,),
            )
        assert_denied(1_800_000_011)
        assert record_stats(
            db_path, {}, {request["device_id"]: 1}, timestamp=1_800_000_011
        ) == [request["device_id"]]
        with closing(db_connect(db_path)) as db:
            db.execute("UPDATE accounts SET enabled = 1 WHERE id = ?", (alice_id,))

        assert normalize_hostname("Example.COM.:443") == "example.com"
        assert normalize_hostname("192.0.2.1:443") is None
        assert normalize_hostname("010.000.000.001:443") is None
        assert normalize_hostname("https://example.com/path") is None
        assert normalize_hostname("bad_label.example:443") is None
        assert normalize_hostname("例子.测试:443") is None
        assert normalize_hostname("a" * 64 + ".example:443") is None
        assert stream_hostname(
            {"hooked_req_addr": "192.0.2.1:443", "req_addr": "Fallback.EXAMPLE:443"}
        ) == "fallback.example"
        domain_time = 1_800_000_300
        domain_payload = {
            "streams": [
                {
                    "auth": request["device_id"],
                    "hooked_req_addr": "Example.COM.:443",
                    "req_addr": "192.0.2.1:443",
                },
                {
                    "auth": request["device_id"],
                    "hooked_req_addr": "example.com:443",
                    "req_addr": "192.0.2.2:443",
                },
                {
                    "auth": request["device_id"],
                    "hooked_req_addr": "",
                    "req_addr": "fallback.example:80",
                },
                {"auth": "unknown_device_01", "req_addr": "ignored.example:443"},
            ]
        }
        record_domain_snapshot(db_path, domain_payload, 0, domain_time)
        record_domain_snapshot(db_path, domain_payload, 5.4, domain_time + 5)
        record_domain_snapshot(db_path, domain_payload, 99, domain_time + 10)
        record_domain_snapshot(
            db_path,
            {
                "streams": [
                    {
                        "auth": request["device_id"],
                        "req_addr": f"h{index:03d}.example:443",
                    }
                    for index in range(DOMAIN_BUCKET_HOST_LIMIT + 20)
                ]
            },
            5,
            domain_time + 300,
        )
        with closing(db_connect(db_path)) as db:
            observed = {
                row["hostname"]: row["observed_seconds"]
                for row in db.execute(
                    "SELECT hostname, observed_seconds FROM domain_observations WHERE account_id = ?",
                    (alice_id,),
                )
            }
            assert observed["example.com"] == 15 and observed["fallback.example"] == 15
            assert db.execute(
                """SELECT COUNT(*) AS count FROM domain_observations
                    WHERE account_id = ? AND bucket_start = ?""",
                (alice_id, domain_time + 300),
            ).fetchone()["count"] == DOMAIN_BUCKET_HOST_LIMIT
            plan = " ".join(
                row["detail"]
                for row in db.execute(
                    "EXPLAIN QUERY PLAN SELECT 1 FROM domain_observations WHERE bucket_start < ?",
                    (domain_time,),
                )
            )
            assert "domain_observations_bucket_start" in plan
        account_add(db_path, "bob", timestamp=domain_time)
        credential_import(
            db_path,
            "bob",
            "domain_device_0002",
            "android",
            "bob:domain-credential",
            timestamp=domain_time,
        )
        record_stats(
            db_path,
            {"domain_device_0002": {"tx": 111, "rx": 222}},
            {"domain_device_0002": 1},
            timestamp=domain_time + 20,
        )
        record_domain_snapshot(
            db_path,
            {
                "streams": [
                    {"auth": "domain_device_0002", "req_addr": "example.com:443"},
                    {"auth": "domain_device_0002", "req_addr": "bob-only.example:443"},
                ]
            },
            5,
            domain_time + 15,
        )
        with closing(db_connect(db_path)) as db:
            bob_id = db.execute("SELECT id FROM accounts WHERE name = 'bob'").fetchone()["id"]
            assert db.execute(
                "SELECT COUNT(*) AS count FROM domain_observations WHERE account_id = ?",
                (bob_id,),
            ).fetchone()["count"] == 2
            db.execute(
                "INSERT INTO domain_observations VALUES (?, ?, '', 'stale.example', 1)",
                (alice_id, domain_time - DOMAIN_RETENTION_SECONDS - 300),
            )
            db.execute(
                "INSERT INTO domain_observations VALUES (?, ?, '', 'boundary.example', 1)",
                (alice_id, domain_time - DOMAIN_RETENTION_SECONDS),
            )
            db.execute(
                """INSERT INTO usage_hourly (device_id, hour, tx, rx)
                     VALUES (?, ?, 1, 1)""",
                (request["device_id"], hourly_keep_from(domain_time) - 3600),
            )
        cleanup_retained_data(db_path, domain_time)
        with closing(db_connect(db_path)) as db:
            assert not db.execute(
                "SELECT 1 FROM domain_observations WHERE hostname = 'stale.example'"
            ).fetchone()
            assert db.execute(
                "SELECT 1 FROM domain_observations WHERE hostname = 'boundary.example'"
            ).fetchone()
            assert not db.execute(
                "SELECT 1 FROM usage_hourly WHERE hour < ?",
                (hourly_keep_from(domain_time),),
            ).fetchone()
        detail = admin_account_detail(db_path, alice_id, domain_time)
        assert any(item["hostname"] == "boundary.example" for item in detail["domains"])
        assert not any(item["hostname"] == "bob-only.example" for item in detail["domains"])
        assert sum(item["tx"] for item in detail["hourly"]) == 10
        assert sum(item["rx"] for item in detail["hourly"]) == 20
        bob_detail = admin_account_detail(db_path, bob_id, domain_time + 20)
        assert sum(item["tx"] for item in bob_detail["hourly"]) == 111
        assert sum(item["rx"] for item in bob_detail["hourly"]) == 222
        with closing(db_connect(db_path)) as db:
            db.execute(
                "INSERT INTO domain_observations VALUES (?, ?, '', 'missing-secret-stale.example', 1)",
                (alice_id, now_ts() - DOMAIN_RETENTION_SECONDS - 300),
            )
        missing_secret_stop = threading.Event()
        missing_secret_thread = threading.Thread(
            target=domain_observation_loop,
            args=(
                {
                    **cfg,
                    "stats_secret": os.path.join(tmp, "missing-stats-secret"),
                    "stats_url": "http://127.0.0.1:1",
                },
                missing_secret_stop,
            ),
        )
        missing_secret_thread.start()
        for _ in range(50):
            with closing(db_connect(db_path)) as db:
                if not db.execute(
                    "SELECT 1 FROM domain_observations WHERE hostname = 'missing-secret-stale.example'"
                ).fetchone():
                    break
            time.sleep(0.02)
        missing_secret_stop.set()
        missing_secret_thread.join(2)
        with closing(db_connect(db_path)) as db:
            assert not db.execute(
                "SELECT 1 FROM domain_observations WHERE hostname = 'missing-secret-stale.example'"
            ).fetchone()

        api_code = code_create(db_path)
        stats_secret_path = os.path.join(tmp, "stats-secret")
        with open(stats_secret_path, "w", encoding="utf-8") as secret_file:
            secret_file.write("self-test-secret")
        kick_requests = []
        stats_traffic_requests = []
        stats_traffic_payload = {
            request["device_id"]: {"tx": 321, "rx": 654}
        }
        stats_online_payload = {request["device_id"]: 1}
        first_hysteria_identity = {
            "boot_id": "11111111-2222-3333-4444-555555555555",
            "pid": 1234,
            "start_ticks": 5678,
        }
        second_hysteria_identity = {
            **first_hysteria_identity,
            "pid": 1235,
            "start_ticks": 6789,
        }
        current_hysteria_identity = [first_hysteria_identity]

        def fake_hysteria_identity():
            return dict(current_hysteria_identity[0])

        proc_root = os.path.join(tmp, "legacy-proc")
        os.makedirs(os.path.join(proc_root, "sys", "kernel", "random"))
        os.makedirs(os.path.join(proc_root, "4321"))
        with open(
            os.path.join(proc_root, "sys", "kernel", "random", "boot_id"),
            "w",
            encoding="ascii",
        ) as output:
            output.write(first_hysteria_identity["boot_id"] + "\n")
        with open(os.path.join(proc_root, "4321", "stat"), "wb") as output:
            output.write(b"4321 (hy) steria) S " + b"0 " * 18 + b"9876 0\n")
        assert read_hysteria_identity(4321, proc_root) == {
            "boot_id": first_hysteria_identity["boot_id"],
            "pid": 4321,
            "start_ticks": 9876,
        }
        with open(os.path.join(proc_root, "4321", "stat"), "wb") as output:
            output.write(b"9999 (forged) S " + b"0 " * 18 + b"9876 0\n")
        try:
            read_hysteria_identity(4321, proc_root)
            raise AssertionError("forged proc identity was accepted")
        except OSError:
            pass
        live_stream_payload = {
            "streams": [
                {
                    "auth": request["device_id"],
                    "hooked_req_addr": "Alice-Live.EXAMPLE:443",
                    "req_addr": "192.0.2.10:443",
                },
                {
                    "auth": "domain_device_0002",
                    "req_addr": "bob-live.example:443",
                },
                {"auth": "domain_device_0002", "req_addr": "192.0.2.20:443"},
                {"auth": "unknown_device_01", "req_addr": "unknown.example:443"},
                "not-a-stream",
            ]
        }

        class KickHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, _format, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                if (
                    self.path != "/kick"
                    or self.headers.get("Authorization") != "self-test-secret"
                ):
                    self.send_response(403)
                else:
                    kick_requests.append(json.loads(self.rfile.read(length)))
                    self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):
                authorized = self.headers.get("Authorization") == "self-test-secret"
                payload = None
                if authorized and self.path == "/dump/streams":
                    payload = live_stream_payload
                elif authorized and self.path == "/online":
                    payload = stats_online_payload
                elif authorized and self.path == "/traffic":
                    stats_traffic_requests.append(self.path)
                    payload = stats_traffic_payload
                body = b"" if payload is None else json.dumps(payload).encode("utf-8")
                self.send_response(200 if payload is not None else 403)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        stats_server = LimitedHTTPServer(("127.0.0.1", 0), KickHandler)
        stats_thread = threading.Thread(target=stats_server.serve_forever)
        stats_thread.start()
        cfg["stats_url"] = f"http://127.0.0.1:{stats_server.server_port}"
        cfg["stats_secret"] = stats_secret_path
        discard_marker = os.path.join(tmp, "discard-next-stats")
        cfg["legacy_stats_discard_path"] = discard_marker

        def device_usage(device_id):
            with closing(db_connect(db_path)) as db:
                row = db.execute(
                    """SELECT COALESCE(SUM(tx + rx), 0) AS bytes,
                              COALESCE(SUM(online_seconds), 0) AS online
                         FROM usage_hourly WHERE device_id = ?""",
                    (device_id,),
                ).fetchone()
                return row["bytes"], row["online"]

        def stats_baseline(device_id):
            with closing(db_connect(db_path)) as db:
                row = db.execute(
                    "SELECT tx, rx FROM legacy_stats_baseline WHERE device_id = ?",
                    (device_id,),
                ).fetchone()
                return None if row is None else (row["tx"], row["rx"])

        def persisted_stats_identity(path=db_path):
            with closing(db_connect(path)) as db:
                raw = meta_value(db, LEGACY_STATS_HYSTERIA_IDENTITY_META)
                return None if raw is None else json.loads(raw)

        def write_handoff_marker(
            token, traffic=None, usage=None, sequence=None, identity=None
        ):
            with open(discard_marker, "w", encoding="ascii") as marker:
                if traffic is None:
                    assert usage is None and sequence is None and identity is None
                    marker.write(token + "\n")
                else:
                    document = {"token": token, "traffic": traffic}
                    if usage is not None:
                        document["usage"] = usage
                    if sequence is not None or identity is not None:
                        assert usage is not None
                        assert sequence is not None and identity is not None
                        document["sequence"] = sequence
                        document["hysteria_identity"] = identity
                    json.dump(
                        document, marker,
                        separators=(",", ":"), sort_keys=True,
                    )

        def run_stats_once(consumed_token=None, identity_reader=None):
            expected_requests = len(stats_traffic_requests) + 1
            stop = threading.Event()
            thread = threading.Thread(
                target=stats_loop,
                args=(cfg, stop, identity_reader or fake_hysteria_identity),
            )
            thread.start()
            for _ in range(100):
                consumed = consumed_token is None
                if not consumed:
                    with closing(db_connect(db_path)) as db:
                        consumed = (
                            meta_value(db, LEGACY_STATS_DISCARD_META)
                            == consumed_token
                        )
                if len(stats_traffic_requests) >= expected_requests and consumed:
                    break
                time.sleep(0.01)
            stop.set()
            thread.join(2)
            assert not thread.is_alive()
            assert len(stats_traffic_requests) == expected_requests
            if consumed_token is not None:
                with closing(db_connect(db_path)) as db:
                    assert (
                        meta_value(db, LEGACY_STATS_DISCARD_META)
                        == consumed_token
                    )

        alice_before = device_usage(request["device_id"])
        bob_before = device_usage("domain_device_0002")
        stats_traffic_payload.clear()
        stats_traffic_payload.update({
            request["device_id"]: {"tx": 321, "rx": 654},
            "domain_device_0002": {"tx": 10, "rx": 20},
        })
        stats_online_payload.clear()
        stats_online_payload.update({
            request["device_id"]: 1,
            "domain_device_0002": 1,
        })
        handoff_token = "a" * 32
        handoff_usage = {
            request["device_id"]: {"tx": 100, "rx": 200},
            "domain_device_0002": {"tx": 30, "rx": 40},
        }
        write_handoff_marker(
            handoff_token,
            {request["device_id"]: {"tx": 300, "rx": 600}},
            handoff_usage,
            17,
            first_hysteria_identity,
        )
        assert read_legacy_handoff_marker(discard_marker) == (
            handoff_token,
            {request["device_id"]: {"tx": 300, "rx": 600}},
            handoff_usage,
            17,
            first_hysteria_identity,
        )
        with closing(db_connect(db_path)) as db:
            db.execute(
                f"""CREATE TRIGGER fail_handoff_consume
                       BEFORE INSERT ON meta
                       WHEN NEW.key = '{LEGACY_STATS_DISCARD_META}'
                       BEGIN SELECT RAISE(ABORT, 'self-test rollback'); END"""
            )
            db.commit()
        run_stats_once()
        with closing(db_connect(db_path)) as db:
            assert meta_value(db, LEGACY_STATS_DISCARD_META) is None
            assert meta_value(db, LEGACY_STATS_HYSTERIA_IDENTITY_META) is None
            db.execute("DROP TRIGGER fail_handoff_consume")
            db.commit()
        assert device_usage(request["device_id"]) == alice_before
        assert device_usage("domain_device_0002") == bob_before
        assert stats_baseline(request["device_id"]) is None
        assert stats_baseline("domain_device_0002") is None

        identity_reads = iter(
            (first_hysteria_identity, second_hysteria_identity)
        )
        run_stats_once(identity_reader=lambda: dict(next(identity_reads)))
        with closing(db_connect(db_path)) as db:
            assert meta_value(db, LEGACY_STATS_DISCARD_META) is None
            assert meta_value(db, LEGACY_STATS_HYSTERIA_IDENTITY_META) is None
        assert device_usage(request["device_id"]) == alice_before
        assert stats_baseline(request["device_id"]) is None

        run_stats_once(handoff_token)
        assert os.path.isfile(discard_marker)
        assert persisted_stats_identity() == first_hysteria_identity
        alice_after_residual = device_usage(request["device_id"])
        bob_after_residual = device_usage("domain_device_0002")
        assert alice_after_residual == (alice_before[0] + 375, alice_before[1])
        assert bob_after_residual == (bob_before[0] + 100, bob_before[1])
        assert stats_baseline(request["device_id"]) == (321, 654)
        assert stats_baseline("domain_device_0002") == (10, 20)

        stale_blocked, stale_baseline = record_legacy_stats_sample(
            db_path,
            stats_traffic_payload,
            stats_online_payload,
            handoff_token,
            {request["device_id"]: {"tx": 300, "rx": 600}},
            handoff_usage=handoff_usage,
            handoff_sequence=17,
            handoff_identity=first_hysteria_identity,
            current_identity=first_hysteria_identity,
        )
        assert stale_blocked == []
        assert stale_baseline == stats_traffic_payload
        alice_after_stale_decision = device_usage(request["device_id"])
        bob_after_stale_decision = device_usage("domain_device_0002")
        assert alice_after_stale_decision == (
            alice_after_residual[0], alice_after_residual[1] + 60
        )
        assert bob_after_stale_decision == (
            bob_after_residual[0], bob_after_residual[1] + 60
        )

        run_stats_once()
        alice_after_consumed = device_usage(request["device_id"])
        bob_after_consumed = device_usage("domain_device_0002")
        assert alice_after_consumed == (
            alice_after_stale_decision[0], alice_after_stale_decision[1] + 60
        )
        assert bob_after_consumed == (
            bob_after_stale_decision[0], bob_after_stale_decision[1] + 60
        )

        reset_token = "b" * 32
        stats_traffic_payload.clear()
        stats_traffic_payload[request["device_id"]] = {"tx": 321, "rx": 654}
        stats_online_payload.clear()
        stats_online_payload[request["device_id"]] = 1
        write_handoff_marker(
            reset_token,
            {
                request["device_id"]: {"tx": 500, "rx": 700},
                "domain_device_0002": {"tx": 10, "rx": 20},
            },
            {
                request["device_id"]: {"tx": 40, "rx": 50},
                "domain_device_0002": {"tx": 7, "rx": 8},
            },
            18,
            first_hysteria_identity,
        )
        run_stats_once(reset_token)
        alice_after_reset = device_usage(request["device_id"])
        bob_after_reset = device_usage("domain_device_0002")
        assert alice_after_reset == (
            alice_after_consumed[0] + 1065, alice_after_consumed[1]
        )
        assert bob_after_reset == (
            bob_after_consumed[0] + 15, bob_after_consumed[1]
        )
        assert stats_baseline(request["device_id"]) == (321, 654)
        assert stats_baseline("domain_device_0002") == (10, 20)

        generation_token = "f" * 32
        generation_usage = {
            request["device_id"]: {"tx": 1, "rx": 2},
            "domain_device_0002": {"tx": 3, "rx": 4},
        }
        write_handoff_marker(
            generation_token,
            {
                request["device_id"]: {"tx": 321, "rx": 654},
                "domain_device_0002": {"tx": 10, "rx": 20},
            },
            generation_usage,
            19,
            first_hysteria_identity,
        )
        current_hysteria_identity[0] = second_hysteria_identity
        stats_traffic_payload[request["device_id"]] = {"tx": 500, "rx": 800}
        run_stats_once(generation_token)
        alice_after_generation_handoff = device_usage(request["device_id"])
        bob_after_generation_handoff = device_usage("domain_device_0002")
        assert alice_after_generation_handoff == (
            alice_after_reset[0] + 1303, alice_after_reset[1]
        )
        assert bob_after_generation_handoff == (
            bob_after_reset[0] + 7, bob_after_reset[1]
        )
        assert stats_baseline(request["device_id"]) == (500, 800)
        assert stats_baseline("domain_device_0002") is None
        assert persisted_stats_identity() == second_hysteria_identity

        unknown_token = "d" * 32
        try:
            record_legacy_stats_sample(
                db_path,
                stats_traffic_payload,
                stats_online_payload,
                unknown_token,
                {},
                handoff_usage={"unknown_handoff_01": {"tx": 1, "rx": 2}},
                handoff_sequence=20,
                handoff_identity=second_hysteria_identity,
                current_identity=second_hysteria_identity,
            )
            raise AssertionError("unknown handoff device was accepted")
        except ValueError:
            pass
        with closing(db_connect(db_path)) as db:
            assert meta_value(db, LEGACY_STATS_DISCARD_META) == generation_token
        assert device_usage(request["device_id"]) == alice_after_generation_handoff
        assert device_usage("domain_device_0002") == bob_after_generation_handoff

        legacy_token = "c" * 32
        stats_traffic_payload[request["device_id"]] = {"tx": 400, "rx": 700}
        write_handoff_marker(legacy_token)
        run_stats_once(legacy_token)
        alice_after_legacy = device_usage(request["device_id"])
        assert alice_after_legacy == alice_after_generation_handoff
        assert stats_baseline(request["device_id"]) == (400, 700)

        run_stats_once()
        alice_after_legacy_restart = device_usage(request["device_id"])
        assert alice_after_legacy_restart == (
            alice_after_legacy[0], alice_after_legacy[1] + 60
        )

        stats_traffic_payload[request["device_id"]] = {"tx": 410, "rx": 720}
        run_stats_once()
        alice_after_delta = device_usage(request["device_id"])
        assert alice_after_delta == (
            alice_after_legacy_restart[0] + 30,
            alice_after_legacy_restart[1] + 60,
        )
        assert stats_baseline(request["device_id"]) == (410, 720)

        current_hysteria_identity[0] = first_hysteria_identity
        stats_traffic_payload[request["device_id"]] = {"tx": 500, "rx": 800}
        run_stats_once()
        alice_after_generation_change = device_usage(request["device_id"])
        assert alice_after_generation_change == (
            alice_after_delta[0] + 1300, alice_after_delta[1] + 60
        )
        assert stats_baseline(request["device_id"]) == (500, 800)
        assert persisted_stats_identity() == first_hysteria_identity

        stats_traffic_payload[request["device_id"]] = {"tx": 5, "rx": 7}
        run_stats_once()
        alice_after_counter_reset = device_usage(request["device_id"])
        assert alice_after_counter_reset == (
            alice_after_generation_change[0] + 12,
            alice_after_generation_change[1] + 60,
        )
        assert stats_baseline(request["device_id"]) == (5, 7)

        with closing(db_connect(db_path)) as db:
            db.execute(
                "DELETE FROM meta WHERE key = ?",
                (LEGACY_STATS_HYSTERIA_IDENTITY_META,),
            )
        stats_traffic_payload[request["device_id"]] = {"tx": 8, "rx": 9}
        run_stats_once()
        alice_after_legacy_anchor = device_usage(request["device_id"])
        assert alice_after_legacy_anchor == (
            alice_after_counter_reset[0] + 5,
            alice_after_counter_reset[1] + 60,
        )
        assert persisted_stats_identity() == first_hysteria_identity
        assert stats_baseline(request["device_id"]) == (8, 9)

        write_handoff_marker(
            "e" * 32, {}, {}, -1, first_hysteria_identity
        )
        try:
            read_legacy_handoff_marker(discard_marker)
            raise AssertionError("invalid handoff sequence was accepted")
        except ValueError:
            pass
        with open(discard_marker, "w", encoding="ascii") as marker:
            json.dump(
                {
                    "token": "e" * 32,
                    "traffic": {},
                    "usage": {},
                    "unexpected": True,
                },
                marker,
            )
        invalid_request_count = len(stats_traffic_requests)
        invalid_stop = threading.Event()
        invalid_thread = threading.Thread(
            target=stats_loop,
            args=(cfg, invalid_stop, fake_hysteria_identity),
        )
        invalid_thread.start()
        time.sleep(0.05)
        invalid_stop.set()
        invalid_thread.join(2)
        assert len(stats_traffic_requests) == invalid_request_count
        os.unlink(discard_marker)

        with closing(db_connect(db_path)) as db:
            db.execute("DELETE FROM legacy_stats_baseline")
        stats_traffic_payload[request["device_id"]] = {"tx": 10, "rx": 11}
        before_no_baseline = device_usage(request["device_id"])
        run_stats_once()
        after_no_baseline = device_usage(request["device_id"])
        assert after_no_baseline == (
            before_no_baseline[0] + 21, before_no_baseline[1] + 60
        )
        assert stats_baseline(request["device_id"]) == (10, 11)
        checkpoint_result = stats_checkpoint(cfg, fake_hysteria_identity)
        assert checkpoint_result == {
            "traffic": {request["device_id"]: {"tx": 10, "rx": 11}}
        }
        assert device_usage(request["device_id"]) == after_no_baseline
        assert not os.path.exists(db_path + "-wal") or os.path.getsize(
            db_path + "-wal"
        ) == 0
        checkpoint_request_count = len(stats_traffic_requests)
        assert stats_checkpoint(cfg, fake_hysteria_identity) == checkpoint_result
        assert device_usage(request["device_id"]) == after_no_baseline
        assert len(stats_traffic_requests) == checkpoint_request_count + 1

        old_stats_path = os.path.join(tmp, "old-stats.sqlite3")
        with closing(db_connect(db_path)) as source, closing(
            db_connect(old_stats_path)
        ) as destination:
            source.backup(destination)
        with closing(db_connect(old_stats_path)) as db:
            db.execute("DROP TABLE legacy_stats_baseline")
            db.execute(
                "DELETE FROM meta WHERE key IN ('admin_salt','admin_hash','admin_version')"
            )
        old_checkpoint = stats_checkpoint(
            {**cfg, "db": old_stats_path}, fake_hysteria_identity
        )
        assert old_checkpoint == {
            "traffic": {request["device_id"]: {"tx": 10, "rx": 11}}
        }
        with closing(db_connect(old_stats_path)) as db:
            assert db.execute(
                "SELECT tx, rx FROM legacy_stats_baseline WHERE device_id = ?",
                (request["device_id"],),
            ).fetchone()
            assert not db.execute(
                "SELECT 1 FROM meta WHERE key IN "
                "('admin_salt','admin_hash','admin_version')"
            ).fetchone()
            assert json.loads(meta_value(
                db, LEGACY_STATS_HYSTERIA_IDENTITY_META
            )) == first_hysteria_identity
        assert build_parser().parse_args(["stats-checkpoint"]).command == (
            "stats-checkpoint"
        )

        deadline_handler = make_handler(cfg, master, True)
        deadline_handler.header_deadline_seconds = 0.25
        deadline_handler.body_deadline_seconds = 0.25
        deadline_server = LimitedHTTPServer(
            ("127.0.0.1", 0), deadline_handler, max_threads=1
        )
        deadline_thread = threading.Thread(target=deadline_server.serve_forever)
        deadline_thread.start()

        def assert_deadline_releases_slot(prefix):
            slow = socket.create_connection(
                ("127.0.0.1", deadline_server.server_port), timeout=1
            )
            try:
                slow.sendall(prefix)
                for _ in range(7):
                    time.sleep(0.05)
                    try:
                        slow.sendall(b"x")
                    except OSError:
                        break
            finally:
                slow.close()

            recovered = False
            retry_until = time.monotonic() + 2
            while time.monotonic() < retry_until:
                connection = http.client.HTTPConnection(
                    "127.0.0.1", deadline_server.server_port, timeout=0.5
                )
                try:
                    connection.request("GET", "/admin/login")
                    response = connection.getresponse()
                    response.read()
                    recovered = response.status == 200
                except (OSError, http.client.HTTPException):
                    pass
                finally:
                    connection.close()
                if recovered:
                    break
                time.sleep(0.05)
            assert recovered

        try:
            assert_deadline_releases_slot(
                b"GET /admin/login HTTP/1.1\r\nHost: example.com\r\nX-Slow: "
            )
            assert_deadline_releases_slot(
                b"POST /v1/activate HTTP/1.1\r\nHost: example.com\r\n"
                b"Content-Type: application/json\r\nContent-Length: 100\r\n\r\n{"
            )
        finally:
            deadline_server.shutdown()
            deadline_server.server_close()
            deadline_thread.join()

        admin_node_time = now_ts()
        with closing(db_connect(db_path)) as db:
            db.execute(
                """INSERT INTO nodes
                       (id, display_name, line_description, accent_token,
                        server_host, port_start, port_end, sni, priority,
                        active, enabled, selectable, config_version, key_ref)
                     VALUES ('admin-node', 'Admin test line', 'Ready for clients',
                             'blue', 'admin-node.example.test', 17729, 17749,
                             'admin-node.example.test', 50, 0, 1, 0, 4,
                             '/run/admin-node.key')"""
            )
        try:
            node_selectable_set(db_path, "admin-node", True, admin_node_time)
            raise AssertionError("unhealthy node was opened")
        except ValueError:
            pass
        admin_node_agent = {
            "checked_at": admin_node_time,
            "mode": "active",
            "auth_ok": True,
            "auth_latency_ms": 5,
            "cache_ok": True,
            "cache_age_seconds": 0,
            "cache_config_version": 4,
            "stats_ok": True,
            "last_sync_at": admin_node_time,
            "last_report_at": admin_node_time,
            "agent_version": "0.2.0",
        }
        with closing(db_connect(db_path)) as db:
            db.execute(
                """UPDATE nodes SET last_seen_at = ?, health_status = 'degraded',
                                    health_json = ? WHERE id = 'admin-node'""",
                (
                    admin_node_time,
                    json.dumps(
                        {"agent": admin_node_agent}, separators=(",", ":")
                    ),
                ),
            )

        public_server = LimitedHTTPServer(
            ("127.0.0.1", 0), make_handler(cfg, master, True)
        )
        public_thread = threading.Thread(target=public_server.serve_forever)
        public_thread.start()

        def public_request(method, path, body=None, headers=None):
            connection = http.client.HTTPConnection(
                "127.0.0.1", public_server.server_port, timeout=3
            )
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            header_pairs = response.getheaders()
            response_headers = dict(header_pairs)
            response_headers["Set-Cookie-All"] = [
                value for name, value in header_pairs if name.lower() == "set-cookie"
            ]
            result = (
                response.status,
                response_headers,
                response.read(),
            )
            connection.close()
            return result

        status, headers, login_page = public_request("GET", "/admin/login")
        login_text = login_page.decode("utf-8")
        assert status == 200 and "管理员登录" in login_text and "进入后台" in login_text
        assert "二级密码" not in login_text and "NFC" not in login_text
        assert headers["Cache-Control"] == "no-store"
        assert headers["Referrer-Policy"] == "same-origin"
        assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
        assert "style-src 'self' 'unsafe-inline'" in headers["Content-Security-Policy"]
        assert "font-src 'self'" in headers["Content-Security-Policy"]
        status, headers, css = public_request(
            "GET", "/admin/static/tabler-1.4.0.min.css"
        )
        assert status == 200 and hashlib.sha256(css).hexdigest() == ADMIN_STATIC_FILES[
            "/admin/static/tabler-1.4.0.min.css"
        ][2]
        assert headers["Content-Type"].startswith("text/css")
        assert "immutable" in headers["Cache-Control"]
        status, headers, font_head = public_request(
            "HEAD", "/admin/static/manrope-v20-latin.woff2"
        )
        assert status == 200 and headers["Content-Type"] == "font/woff2" and not font_head
        assert public_request("GET", "/admin/static/unknown.css")[0] == 404
        login_body = urllib.parse.urlencode(
            {"username": ADMIN_USERNAME, "password": admin_password}
        )
        status, _, _ = public_request(
            "POST",
            "/admin/login",
            login_body,
            {
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": "https://wrong.example",
            },
        )
        assert status == 403
        status, headers, _ = public_request(
            "POST",
            "/admin/login",
            login_body,
            {
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": "https://example.com:17748",
            },
        )
        assert status == 303 and headers["Location"] == "/admin/"
        cookies = headers["Set-Cookie-All"]
        assert len(cookies) == 5
        assert any("sam_admin=; Path=/admin; Max-Age=0" in item for item in cookies)
        assert any("sam_admin=; Path=/; Max-Age=0" in item for item in cookies)
        assert any("sam_admin_step=; Path=/admin/step-up; Max-Age=0" in item for item in cookies)
        assert any("sam_admin_nfc=; Path=/nfc/; Max-Age=0" in item for item in cookies)
        formal_cookie = next(
            item for item in cookies
            if item.startswith("sam_admin=") and f"Max-Age={ADMIN_SESSION_SECONDS}" in item
        )
        assert cookies[-1] == formal_cookie
        assert all(
            value in formal_cookie
            for value in ("Path=/admin;", "Secure", "HttpOnly", "SameSite=Strict")
        )
        cookie_pair = formal_cookie.split(";", 1)[0]
        legacy_requests = (
            ("GET", "/admin/step-up", None, {"Cookie": cookie_pair}),
            ("GET", "/admin/nfc-wait", None, {}),
            (
                "POST",
                "/admin/step-up/password",
                "csrf=legacy",
                {
                    "Cookie": cookie_pair,
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Origin": "https://example.com:17748",
                },
            ),
            (
                "POST",
                "/admin/step-up/nfc",
                "csrf=legacy",
                {
                    "Cookie": cookie_pair,
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Origin": "https://example.com:17748",
                },
            ),
            (
                "GET",
                f"/nfc/{secrets.token_urlsafe(32)}",
                None,
                {"Cookie": f"sam_admin_nfc={secrets.token_urlsafe(32)}"},
            ),
            ("GET", "/nfc", None, {}),
            ("HEAD", f"/nfc/{secrets.token_urlsafe(32)}", None, {}),
        )
        for method, path, body, request_headers in legacy_requests:
            status, legacy_headers, _ = public_request(
                method, path, body, request_headers
            )
            assert status == 404 and not legacy_headers["Set-Cookie-All"]
        status, _, overview_page = public_request(
            "GET", "/admin/", headers={"Cookie": cookie_pair}
        )
        overview_text = overview_page.decode("utf-8")
        assert status == 200 and "管理总览" in overview_text and "alice" in overview_text
        assert "account-search" in overview_text and "节点与 Auth" in overview_text
        assert "<th>Tag</th>" in overview_text and "account-tag" in overview_text
        assert 'class="status' not in overview_text and 'class="admin-status' in overview_text
        assert all(value in overview_text for value in (
            "Admin test line", "Ready for clients", "1.0×",
            "/admin/node/admin-node/selectable", "客户端可选",
            "/admin/node/admin-node/metadata", "datetime-local",
            "紫色（兼容）",
        ))
        csrf = re.search(r'name="csrf" value="([A-Za-z0-9_-]+)"', overview_text).group(1)
        action_headers = {
            "Cookie": cookie_pair,
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": "https://example.com:17748",
        }
        captured_node_action_args = []
        node_action_functions = {
            name: globals()[name]
            for name in (
                "node_selectable_set", "node_rate_add", "node_rate_cancel",
                "node_set_default", "node_disable",
            )
        }

        def capture_node_action(name):
            def captured(*arguments):
                captured_node_action_args.append((name, len(arguments)))
                raise ValueError("captured node action")
            return captured

        try:
            for name in node_action_functions:
                globals()[name] = capture_node_action(name)
            future_value = datetime.datetime.fromtimestamp(
                now_ts() + 600, BEIJING_TZ
            ).strftime("%Y-%m-%dT%H:%M:%S")
            for operation, fields in (
                ("selectable", {"selectable": "1"}),
                ("rate-add", {"multiplier": "4.3", "effective_at": future_value}),
                ("rate-cancel", {"effective_at": str(now_ts() + 600)}),
                ("default", {}),
                ("disable", {}),
            ):
                public_request(
                    "POST", f"/admin/node/admin-node/{operation}",
                    urllib.parse.urlencode({"csrf": csrf, **fields}),
                    action_headers,
                )
        finally:
            globals().update(node_action_functions)
        assert captured_node_action_args == [
            ("node_selectable_set", 3), ("node_rate_add", 4),
            ("node_rate_cancel", 3), ("node_set_default", 2),
            ("node_disable", 2),
        ]
        metadata_body = urllib.parse.urlencode({
            "csrf": csrf, "display_name": "Admin Purple",
            "line_description": "Base route", "accent_token": "gold",
        })
        status, headers, _ = public_request(
            "POST", "/admin/node/admin-node/metadata", metadata_body,
            {"Content-Type": "application/x-www-form-urlencoded"},
        )
        assert status == 303 and headers["Location"] == "/admin/login"
        assert public_request(
            "POST", "/admin/node/admin-node/metadata", metadata_body,
            {**action_headers, "Origin": "https://wrong.example"},
        )[0] == 403
        assert public_request(
            "POST", "/admin/node/admin-node/metadata",
            urllib.parse.urlencode({
                "csrf": "wrong", "display_name": "Changed",
                "line_description": "Changed", "accent_token": "blue",
            }),
            action_headers,
        )[0] == 403
        status, headers, _ = public_request(
            "POST", "/admin/node/admin-node/metadata", metadata_body,
            action_headers,
        )
        assert status == 303 and headers["Location"] == "/admin/"
        with closing(db_connect(db_path)) as db:
            assert tuple(db.execute(
                """SELECT display_name, line_description, accent_token
                     FROM nodes WHERE id = 'admin-node'"""
            ).fetchone()) == ("Admin Purple", "Base route", "gold")
        public_request(
            "POST", "/admin/node/admin-node/metadata",
            urllib.parse.urlencode({
                "csrf": csrf, "display_name": "Bad metadata",
                "line_description": "Base route · 4.3× 用量",
                "accent_token": "gold",
            }),
            action_headers,
        )
        with closing(db_connect(db_path)) as db:
            assert db.execute(
                "SELECT line_description FROM nodes WHERE id = 'admin-node'"
            ).fetchone()[0] == "Base route"
        status, headers, _ = public_request(
            "POST",
            "/admin/node/admin-node/selectable",
            urllib.parse.urlencode({"csrf": csrf, "selectable": "1"}),
            action_headers,
        )
        assert status == 303 and headers["Location"] == "/admin/"
        with closing(db_connect(db_path)) as db:
            assert tuple(db.execute(
                """SELECT selectable, drain_started_at FROM nodes
                     WHERE id = 'admin-node'"""
            ).fetchone()) == (1, None)
        status, headers, _ = public_request(
            "POST",
            "/admin/node/admin-node/selectable",
            urllib.parse.urlencode({"csrf": csrf, "selectable": "0"}),
            action_headers,
        )
        assert status == 303 and headers["Location"] == "/admin/"
        with closing(db_connect(db_path)) as db:
            drain_started_at = db.execute(
                "SELECT drain_started_at FROM nodes WHERE id = 'admin-node'"
            ).fetchone()[0]
            assert drain_started_at is not None
            drained_agent = {
                **admin_node_agent,
                "checked_at": drain_started_at,
                "last_sync_at": drain_started_at,
                "last_report_at": drain_started_at,
                "drain": {
                    "ordinary_online_devices": 0,
                    "ordinary_online_zero_since": drain_started_at,
                    "pending_events": 0,
                    "last_traffic_sample_acked_at": drain_started_at,
                },
            }
            db.execute(
                """UPDATE nodes SET last_seen_at = ?, health_json = ?
                     WHERE id = 'admin-node'""",
                (
                    drain_started_at,
                    json.dumps({"agent": drained_agent}, separators=(",", ":")),
                ),
            )
        invalid_rate_time = datetime.datetime.fromtimestamp(
            now_ts() + 120, BEIJING_TZ
        ).strftime("%Y-%m-%dT%H:%M:%S")
        public_request(
            "POST", "/admin/node/admin-node/rate-add",
            urllib.parse.urlencode({
                "csrf": csrf, "multiplier": "4.3",
                "effective_at": invalid_rate_time,
            }),
            action_headers,
        )
        with closing(db_connect(db_path)) as db:
            assert not db.execute(
                "SELECT 1 FROM node_usage_rates WHERE node_id = 'admin-node'"
            ).fetchone()
        planned_at = now_ts() + 600
        planned_value = datetime.datetime.fromtimestamp(
            planned_at, BEIJING_TZ
        ).strftime("%Y-%m-%dT%H:%M:%S")
        status, _, _ = public_request(
            "POST", "/admin/node/admin-node/rate-add",
            urllib.parse.urlencode({
                "csrf": csrf, "multiplier": "4.3",
                "effective_at": planned_value,
            }),
            action_headers,
        )
        assert status == 303
        with closing(db_connect(db_path)) as db:
            scheduled = db.execute(
                """SELECT effective_at, multiplier_tenths, first_applied_at,
                          cancelled_at FROM node_usage_rates
                     WHERE node_id = 'admin-node'"""
            ).fetchone()
            assert tuple(scheduled) == (planned_at, 43, None, None)
        public_request(
            "POST", "/admin/node/admin-node/rate-add",
            urllib.parse.urlencode({
                "csrf": csrf, "multiplier": "5.0",
                "effective_at": datetime.datetime.fromtimestamp(
                    planned_at + 60, BEIJING_TZ
                ).strftime("%Y-%m-%dT%H:%M:%S"),
            }),
            action_headers,
        )
        with closing(db_connect(db_path)) as db:
            assert db.execute(
                """SELECT COUNT(*) FROM node_usage_rates
                    WHERE node_id = 'admin-node' AND cancelled_at IS NULL"""
            ).fetchone()[0] == 1
        public_request(
            "POST", "/admin/node/admin-node/selectable",
            urllib.parse.urlencode({"csrf": csrf, "selectable": "1"}),
            action_headers,
        )
        with closing(db_connect(db_path)) as db:
            assert db.execute(
                "SELECT selectable FROM nodes WHERE id = 'admin-node'"
            ).fetchone()[0] == 0
        status, _, _ = public_request(
            "POST", "/admin/node/admin-node/rate-cancel",
            urllib.parse.urlencode({
                "csrf": csrf, "effective_at": str(planned_at),
            }),
            action_headers,
        )
        assert status == 303
        with closing(db_connect(db_path)) as db:
            assert db.execute(
                """SELECT cancelled_at FROM node_usage_rates
                    WHERE node_id = 'admin-node' AND effective_at = ?""",
                (planned_at,),
            ).fetchone()[0] is not None
        node_selectable_set(
            db_path, "admin-node", False, drain_started_at + 10
        )
        with closing(db_connect(db_path)) as db:
            assert db.execute(
                "SELECT drain_started_at FROM nodes WHERE id = 'admin-node'"
            ).fetchone()[0] == drain_started_at
        status, headers, _ = public_request(
            "POST",
            "/admin/node/test-node/selectable",
            urllib.parse.urlencode({"csrf": csrf, "selectable": "0"}),
            action_headers,
        )
        assert status == 303 and headers["Location"] == "/admin/"
        with closing(db_connect(db_path)) as db:
            assert db.execute(
                "SELECT selectable FROM nodes WHERE id = 'test-node'"
            ).fetchone()[0] == 1
            db.execute(
                "UPDATE nodes SET required_auth_revision = 1 "
                "WHERE id = 'admin-node'"
            )
        public_request(
            "POST", "/admin/node/admin-node/selectable",
            urllib.parse.urlencode({"csrf": csrf, "selectable": "1"}),
            action_headers,
        )
        with closing(db_connect(db_path)) as db:
            assert db.execute(
                "SELECT selectable FROM nodes WHERE id = 'admin-node'"
            ).fetchone()[0] == 0
            db.execute(
                "UPDATE nodes SET required_auth_revision = NULL, last_seen_at = 0 "
                "WHERE id = 'admin-node'"
            )
        public_request(
            "POST", "/admin/node/admin-node/selectable",
            urllib.parse.urlencode({"csrf": csrf, "selectable": "1"}),
            action_headers,
        )
        with closing(db_connect(db_path)) as db:
            assert db.execute(
                "SELECT selectable FROM nodes WHERE id = 'admin-node'"
            ).fetchone()[0] == 0
            refreshed_at = now_ts()
            refreshed_agent = {
                **admin_node_agent,
                "checked_at": refreshed_at,
                "last_sync_at": refreshed_at,
                "last_report_at": refreshed_at,
            }
            db.execute(
                """UPDATE nodes SET last_seen_at = ?, health_json = ?
                     WHERE id = 'admin-node'""",
                (
                    refreshed_at,
                    json.dumps({"agent": refreshed_agent}, separators=(",", ":")),
                ),
            )
        public_request(
            "POST", "/admin/node/admin-node/selectable",
            urllib.parse.urlencode({"csrf": csrf, "selectable": "1"}),
            action_headers,
        )
        with closing(db_connect(db_path)) as db:
            assert db.execute(
                "SELECT selectable FROM nodes WHERE id = 'admin-node'"
            ).fetchone()[0] == 1
            db.execute(
                "UPDATE nodes SET last_seen_at = 0 WHERE id = 'admin-node'"
            )
        public_request(
            "POST", "/admin/node/admin-node/default",
            urllib.parse.urlencode({"csrf": csrf}), action_headers,
        )
        with closing(db_connect(db_path)) as db:
            assert db.execute(
                "SELECT id FROM nodes WHERE active = 1"
            ).fetchone()[0] == "test-node"
            db.execute(
                "UPDATE nodes SET last_seen_at = ? WHERE id = 'admin-node'",
                (refreshed_at,),
            )
        public_request(
            "POST", "/admin/node/admin-node/disable",
            urllib.parse.urlencode({"csrf": csrf}), action_headers,
        )
        with closing(db_connect(db_path)) as db:
            assert db.execute(
                "SELECT enabled FROM nodes WHERE id = 'admin-node'"
            ).fetchone()[0] == 1
        status, _, _ = public_request(
            "POST", "/admin/node/admin-node/default",
            urllib.parse.urlencode({"csrf": csrf}), action_headers,
        )
        assert status == 303
        with closing(db_connect(db_path)) as db:
            assert db.execute(
                "SELECT id FROM nodes WHERE active = 1"
            ).fetchone()[0] == "admin-node"
            switch_time = now_ts()
            versions_before_switch = dict(db.execute(
                "SELECT id, config_version FROM nodes WHERE enabled = 1"
            ))
            test_agent = {
                **admin_node_agent,
                "checked_at": switch_time,
                "cache_config_version": versions_before_switch["test-node"],
                "last_sync_at": switch_time,
                "last_report_at": switch_time,
            }
            db.execute(
                """UPDATE nodes SET last_seen_at = ?, health_json = ?
                     WHERE id = 'test-node'""",
                (
                    switch_time,
                    json.dumps({"agent": test_agent}, separators=(",", ":")),
                ),
            )
        node_set_default(db_path, "test-node", switch_time)
        with closing(db_connect(db_path)) as db:
            assert dict(db.execute(
                "SELECT id, config_version FROM nodes WHERE enabled = 1"
            )) == versions_before_switch
            switched_node = db.execute(
                """SELECT id, active, enabled, selectable, config_version,
                          last_seen_at, health_json
                     FROM nodes WHERE id = 'test-node'"""
            ).fetchone()
            assert switched_node["active"] == 1
            assert node_availability(switched_node, switch_time, False)["available"]
        public_request(
            "POST", "/admin/node/admin-node/selectable",
            urllib.parse.urlencode({"csrf": csrf, "selectable": "0"}),
            action_headers,
        )
        with closing(db_connect(db_path)) as db:
            final_drain_start = db.execute(
                "SELECT drain_started_at FROM nodes WHERE id = 'admin-node'"
            ).fetchone()[0]
            final_agent = {
                **refreshed_agent,
                "checked_at": final_drain_start,
                "last_sync_at": final_drain_start,
                "last_report_at": final_drain_start,
                "drain": {
                    "ordinary_online_devices": 0,
                    "ordinary_online_zero_since": final_drain_start,
                    "pending_events": 0,
                    "last_traffic_sample_acked_at": final_drain_start,
                },
            }
            db.execute(
                """UPDATE nodes SET last_seen_at = ?, health_json = ?
                     WHERE id = 'admin-node'""",
                (
                    final_drain_start,
                    json.dumps({"agent": final_agent}, separators=(",", ":")),
                ),
            )
        public_request(
            "POST", "/admin/node/admin-node/disable",
            urllib.parse.urlencode({"csrf": csrf}), action_headers,
        )
        with closing(db_connect(db_path)) as db:
            assert db.execute(
                "SELECT enabled FROM nodes WHERE id = 'admin-node'"
            ).fetchone()[0] == 0
            db.execute(
                "UPDATE nodes SET config_version = 3 WHERE id = 'test-node'"
            )
        status, _, account_page = public_request(
            "GET", f"/admin/account/{bob_id}", headers={"Cookie": cookie_pair}
        )
        account_text = account_page.decode("utf-8")
        assert status == 200 and "域名观测" in account_text
        assert "current-connections" in account_text and "5000" in account_text
        assert "最近 48 小时流量审计" in account_text and "迁移与登录" in account_text
        assert "清理旧账号登录" in account_text
        assert "account-title" in account_text and "永久删除账号" not in account_text
        status, headers, _ = public_request(
            "GET", f"/admin/account/{bob_id}/connections"
        )
        assert status == 302 and headers["Location"] == "/admin/login"
        status, headers, live_body = public_request(
            "GET",
            f"/admin/account/{bob_id}/connections",
            headers={"Cookie": cookie_pair},
        )
        live_text = live_body.decode("utf-8")
        assert status == 200 and headers["Cache-Control"] == "no-store"
        assert headers["Referrer-Policy"] == "no-referrer"
        assert json.loads(live_text)["hostnames"] == ["bob-live.example"]
        assert all(
            hidden not in live_text
            for hidden in (
                request["device_id"],
                "domain_device_0002",
                "unknown_device_01",
                "alice-live.example",
                "unknown.example",
                "192.0.2.20",
            )
        )
        status, headers, live_head = public_request(
            "HEAD",
            f"/admin/account/{bob_id}/connections",
            headers={"Cookie": cookie_pair},
        )
        assert status == 200 and int(headers["Content-Length"]) > 0 and not live_head
        status, _, _ = public_request(
            "GET", "/admin/account/999999/connections", headers={"Cookie": cookie_pair}
        )
        assert status == 404
        streams = live_stream_payload.pop("streams")
        status, _, live_error = public_request(
            "GET",
            f"/admin/account/{bob_id}/connections",
            headers={"Cookie": cookie_pair},
        )
        live_stream_payload["streams"] = streams
        assert status == 503 and json.loads(live_error) == {
            "error": "current connections unavailable"
        }

        web_delete_time = now_ts()
        account_add(db_path, "delete-web", web_delete_time - 1)
        account_disable(db_path, "delete-web", web_delete_time)
        with closing(db_connect(db_path)) as db:
            web_delete_account = db.execute(
                """SELECT id, account_uid, disabled_revision
                     FROM accounts WHERE name = 'delete-web'"""
            ).fetchone()
            web_agent = {
                "checked_at": web_delete_time,
                "agent_version": "0.2.0",
                "mode": "shadow",
                "auth_ok": True,
                "auth_latency_ms": 1,
                "cache_ok": True,
                "cache_age_seconds": 0,
                "cache_config_version": 1,
                "stats_ok": None,
                "last_sync_at": web_delete_time,
                "last_report_at": None,
                "applied_auth_revision": web_delete_account[
                    "disabled_revision"
                ],
            }
            db.execute(
                """UPDATE nodes SET last_seen_at = ?, health_json = ?
                     WHERE enabled = 1""",
                (
                    web_delete_time,
                    json.dumps({"agent": web_agent}, separators=(",", ":")),
                ),
            )
        web_delete_id = web_delete_account["id"]
        web_delete_uid = web_delete_account["account_uid"]
        assert public_request(
            "GET", f"/admin/account/{web_delete_id}/delete",
            headers={"Cookie": cookie_pair},
        )[0] == 404
        status, _, web_delete_page = public_request(
            "GET", f"/admin/account/{web_delete_id}",
            headers={"Cookie": cookie_pair},
        )
        web_delete_text = web_delete_page.decode("utf-8")
        assert status == 200 and "永久删除账号" in web_delete_text
        assert "所有启用节点已确认停用快照" in web_delete_text
        assert "account-title" in web_delete_text and "#" in web_delete_text
        assert "192.0.2." not in web_delete_text
        status, headers, _ = public_request(
            "POST",
            f"/admin/account/{web_delete_id}/delete",
            urllib.parse.urlencode({"csrf": csrf, "account_uid": "0" * 32}),
            action_headers,
        )
        assert status == 303 and headers["Location"] == (
            f"/admin/account/{web_delete_id}"
        )
        with closing(db_connect(db_path)) as db:
            assert db.execute(
                "SELECT 1 FROM accounts WHERE id = ?", (web_delete_id,)
            ).fetchone()
        status, headers, _ = public_request(
            "POST",
            f"/admin/account/{web_delete_id}/delete",
            urllib.parse.urlencode({
                "csrf": csrf, "account_uid": web_delete_uid,
            }),
            action_headers,
        )
        assert status == 303 and headers["Location"] == "/admin/"
        with closing(db_connect(db_path)) as db:
            assert not db.execute(
                "SELECT 1 FROM accounts WHERE id = ?", (web_delete_id,)
            ).fetchone()
        status, headers, _ = public_request(
            "POST",
            f"/admin/account/{bob_id}/quota",
            urllib.parse.urlencode({"csrf": csrf, "quota_gb": "3"}),
            action_headers,
        )
        assert status == 303 and headers["Location"] == f"/admin/account/{bob_id}"
        status, headers, _ = public_request(
            "POST",
            f"/admin/account/{bob_id}/topup",
            urllib.parse.urlencode({"csrf": csrf, "amount_gb": "2"}),
            action_headers,
        )
        assert status == 303 and headers["Location"] == f"/admin/account/{bob_id}"
        status, _, _ = public_request(
            "POST",
            f"/admin/account/{bob_id}/expiry",
            urllib.parse.urlencode(
                {"csrf": csrf, "expires_at": "2030-01-02T03:04"}
            ),
            action_headers,
        )
        assert status == 303
        status, _, _ = public_request(
            "POST",
            f"/admin/account/{bob_id}/migration-code",
            urllib.parse.urlencode({"csrf": csrf}),
            action_headers,
        )
        assert status == 303
        status, _, migration_flash = public_request(
            "GET", f"/admin/account/{bob_id}", headers={"Cookie": cookie_pair}
        )
        migration_text = migration_flash.decode("utf-8")
        migration_token = re.search(
            r"迁移码（24 小时内使用）：([A-Za-z0-9_-]+)", migration_text
        ).group(1)
        assert migration_token not in public_request(
            "GET", f"/admin/account/{bob_id}", headers={"Cookie": cookie_pair}
        )[2].decode("utf-8")
        status, _, _ = public_request(
            "POST",
            f"/admin/account/{bob_id}/password-reset",
            urllib.parse.urlencode({"csrf": csrf}),
            action_headers,
        )
        assert status == 303
        status, _, password_flash = public_request(
            "GET", f"/admin/account/{bob_id}", headers={"Cookie": cookie_pair}
        )
        password_text = password_flash.decode("utf-8")
        reset_account_password = re.search(
            r"新账号密码（仅显示一次）：([A-Za-z0-9_-]+)", password_text
        ).group(1)
        assert reset_account_password not in public_request(
            "GET", f"/admin/account/{bob_id}", headers={"Cookie": cookie_pair}
        )[2].decode("utf-8")
        status, _, _ = public_request(
            "POST",
            "/admin/device/domain_device_0002/revoke",
            urllib.parse.urlencode({"csrf": csrf}),
            action_headers,
        )
        assert status == 303
        with closing(db_connect(db_path)) as db:
            bob_identity = db.execute(
                "SELECT name, tag FROM accounts WHERE id = ?", (bob_id,)
            ).fetchone()
            assert db.execute(
                "SELECT quota_bytes FROM accounts WHERE id = ?", (bob_id,)
            ).fetchone()["quota_bytes"] == 3 * 1024 ** 3
            assert db.execute(
                "SELECT bonus_bytes FROM accounts WHERE id = ?", (bob_id,)
            ).fetchone()["bonus_bytes"] == 2 * 1024 ** 3
            assert db.execute(
                "SELECT expires_at FROM accounts WHERE id = ?", (bob_id,)
            ).fetchone()["expires_at"] == int(
                datetime.datetime(2030, 1, 2, 3, 4, tzinfo=BEIJING_TZ).timestamp()
            )
            assert db.execute(
                "SELECT enabled FROM devices WHERE id = 'domain_device_0002'"
            ).fetchone()["enabled"] == 0
        assert verify_account_password(
            db_path, bob_identity["name"], bob_identity["tag"], reset_account_password
        ) is not None
        assert kick_requests == [["domain_device_0002"]]
        status, _, _ = public_request(
            "POST",
            "/admin/codes",
            urllib.parse.urlencode(
                {
                    "csrf": csrf,
                    "code": "hy2_wrong_origin_01",
                    "quota_gb": "200",
                    "ttl_hours": "24",
                }
            ),
            {
                "Cookie": cookie_pair,
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": "https://wrong.example",
            },
        )
        assert status == 403
        status, _, _ = public_request(
            "POST",
            "/admin/codes",
            urllib.parse.urlencode(
                {
                    "csrf": "wrong",
                    "code": "hy2_admincode_001",
                    "quota_gb": "200",
                    "ttl_hours": "24",
                }
            ),
            action_headers,
        )
        assert status == 403
        created_admin_code = "hy2_admincode_001"
        status, headers, _ = public_request(
            "POST",
            "/admin/codes",
            urllib.parse.urlencode(
                {
                    "csrf": csrf,
                    "code": created_admin_code,
                    "quota_gb": "200",
                    "ttl_hours": "24",
                }
            ),
            action_headers,
        )
        assert status == 303 and headers["Location"] == "/admin/"
        status, _, flash_page = public_request(
            "GET", "/admin/", headers={"Cookie": cookie_pair}
        )
        assert status == 200 and created_admin_code in flash_page.decode("utf-8")
        status, _, no_flash_page = public_request(
            "GET", "/admin/", headers={"Cookie": cookie_pair}
        )
        assert status == 200 and created_admin_code not in no_flash_page.decode("utf-8")
        status, headers, _ = public_request(
            "POST",
            "/admin/logout",
            urllib.parse.urlencode({"csrf": csrf}),
            {
                "Cookie": cookie_pair,
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": "https://example.com:17748",
            },
        )
        assert status == 303 and headers["Location"] == "/admin/login"
        logout_cookies = headers["Set-Cookie-All"]
        assert len(logout_cookies) == 4
        assert any("sam_admin=; Path=/admin; Max-Age=0" in item for item in logout_cookies)
        assert any("sam_admin=; Path=/; Max-Age=0" in item for item in logout_cookies)
        assert any("sam_admin_step=; Path=/admin/step-up; Max-Age=0" in item for item in logout_cookies)
        assert any("sam_admin_nfc=; Path=/nfc/; Max-Age=0" in item for item in logout_cookies)
        assert public_request(
            "GET", "/admin/", headers={"Cookie": cookie_pair}
        )[0] == 302
        status, headers, _ = public_request(
            "POST",
            "/admin/login",
            login_body,
            {
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": "https://example.com:17748",
            },
        )
        assert status == 303 and headers["Location"] == "/admin/"
        formal_cookie = next(
            item for item in headers["Set-Cookie-All"]
            if item.startswith("sam_admin=") and f"Max-Age={ADMIN_SESSION_SECONDS}" in item
        )
        assert "Path=/admin;" in formal_cookie
        cookie_pair = formal_cookie.split(";", 1)[0]
        bad_login = urllib.parse.urlencode(
            {"username": ADMIN_USERNAME, "password": "incorrect"}
        )
        for _ in range(5):
            status, _, _ = public_request(
                "POST",
                "/admin/login",
                bad_login,
                {
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Origin": "https://example.com:17748",
                },
            )
            assert status == 401
        status, headers, _ = public_request(
            "POST",
            "/admin/login",
            login_body,
            {
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": "https://example.com:17748",
            },
        )
        assert status == 429 and headers["Retry-After"] == str(ADMIN_FAILURE_WINDOW)
        assert public_request("GET", "/admin/", headers={"Cookie": cookie_pair})[0] == 200

        session_state = AdminState()
        expired_token, _ = session_state.create_session(1, 0)
        assert session_state.session(expired_token, 1, ADMIN_SESSION_SECONDS) is None
        tokens = [session_state.create_session(1, index)[0] for index in range(33)]
        assert session_state.session(tokens[0], 1, 34) is None
        reset_state = AdminState()
        for _ in range(5):
            reset_state.record_failure("192.0.2.1", 100)
        assert reset_state.rate_limited("192.0.2.1", 100)
        reset_state.clear_failures("192.0.2.1")
        assert not reset_state.rate_limited("192.0.2.1", 100)
        global_limit = AdminState()
        for index in range(30):
            global_limit.record_failure(f"192.0.2.{index}", 100)
        assert global_limit.rate_limited("198.51.100.1", 100)
        admin_version_before_reset = verify_admin_password(
            db_path, ADMIN_USERNAME, admin_password
        )
        with closing(db_connect(db_path)) as db:
            assert db.execute(
                """SELECT COUNT(*) FROM meta
                     WHERE key IN ('admin_stepup_salt','admin_stepup_hash','admin_nfc_hash')"""
            ).fetchone()[0] == 3
        new_admin_password = reset_admin_password(db_path)
        assert len(new_admin_password) == 24
        assert verify_admin_password(db_path, ADMIN_USERNAME, admin_password) is None
        assert verify_admin_password(
            db_path, ADMIN_USERNAME, new_admin_password
        ) == admin_version_before_reset + 1
        with closing(db_connect(db_path)) as db:
            assert db.execute(
                """SELECT COUNT(*) FROM meta
                     WHERE key IN ('admin_stepup_salt','admin_stepup_hash','admin_nfc_hash')"""
            ).fetchone()[0] == 0
        status, headers, _ = public_request(
            "GET", "/admin/", headers={"Cookie": cookie_pair}
        )
        assert status == 302 and headers["Location"] == "/admin/login"

        api_request = urllib.request.Request(
            f"http://127.0.0.1:{public_server.server_port}/v1/activate",
            data=json.dumps(
                {
                    "account_name": "apiuser",
                    "code": api_code,
                    "device_id": "http_device_0001",
                    "platform": "ios",
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(api_request, timeout=2) as response:
            api_result = json.load(response)
        profile_request = urllib.request.Request(
            f"http://127.0.0.1:{public_server.server_port}/v1/profile",
            headers={"Authorization": f"Bearer {api_result['connection']['auth']}"},
        )
        with urllib.request.urlopen(profile_request, timeout=2) as response:
            api_profile = json.load(response)

        def api_json(method, path, payload=None, bearer=None, extra_headers=()):
            headers = {"Accept": "application/json"}
            body = None
            if payload is not None:
                headers["Content-Type"] = "application/json"
                body = json.dumps(payload).encode("utf-8")
            if bearer is not None:
                headers["Authorization"] = f"Bearer {bearer}"
            for name, value in extra_headers:
                headers[name] = value
            status, response_headers, response_body = public_request(
                method, path, body, headers
            )
            return status, response_headers, json.loads(response_body)

        assert numeric_version("0.2.10") > numeric_version("0.2.9")
        assert numeric_version("0.02.3") is None
        with closing(db_connect(db_path)) as db:
            assert minimum_client_version(db, "android") is None
            assert minimum_client_version(db, "windows") is None
        parsed_minimum = build_parser().parse_args([
            "client-version-min", "android", "0.2.3",
        ])
        assert (
            parsed_minimum.platform, parsed_minimum.version
        ) == ("android", "0.2.3")
        for platform in ("android", "windows"):
            minimum_client_version_set(db_path, platform, "0.2.3")
        try:
            minimum_client_version_set(db_path, "android", "0.2.03")
            raise AssertionError("non-canonical minimum version was accepted")
        except ValueError:
            pass
        gate_sessions = {}
        for platform in ("android", "windows"):
            gate_code = code_create(db_path)
            gate_payload = {
                "account_name": f"gate-{platform}",
                "code": gate_code,
                "device_id": f"gate_{platform}_device",
                "platform": platform,
            }
            for client_version in (None, "0.2.2"):
                candidate = dict(gate_payload)
                if client_version is not None:
                    candidate["client_version"] = client_version
                status, headers, body = api_json(
                    "POST", "/v1/activate", candidate
                )
                assert status == 426 and headers["Cache-Control"] == "no-store"
                assert body == {
                    "error": "client_update_required",
                    "minimum_version": "0.2.3",
                    "download_url": "/download/",
                }
            gate_payload["client_version"] = "0.2.3"
            status, _, activated = api_json("POST", "/v1/activate", gate_payload)
            assert status == 200
            upgraded = session_upgrade(
                db_path,
                activated["connection"]["auth"],
                {
                    "device_id": gate_payload["device_id"],
                    "platform": platform,
                    "client_version": "0.2.3",
                },
            )
            gate_sessions[platform] = (
                gate_payload["device_id"], upgraded["session"]["token"]
            )
        gate_device, gate_token = gate_sessions["android"]
        windows_gate_device, windows_gate_token = gate_sessions["windows"]
        with closing(db_connect(db_path)) as db:
            db.executemany(
                "UPDATE devices SET client_version = '0.2.2' WHERE id = ?",
                ((gate_device,), (windows_gate_device,)),
            )
            gate_snapshot = {
                item["device_id"]: item["status"]
                for item in node_auth_snapshot(db, "test-node", now_ts())["devices"]
            }
            assert gate_snapshot[gate_device] == "disabled"
            assert gate_snapshot[windows_gate_device] == "disabled"
            assert gate_snapshot["http_device_0001"] == "allowed"
        try:
            account_claim(db_path, gate_token, "gate-password")
            raise AssertionError("under-minimum account claim was accepted")
        except ClientUpdateRequired:
            pass
        for method, path, payload in (
            ("GET", "/api/v2/profile", None),
            ("GET", "/api/v2/nodes", None),
            ("POST", "/api/v2/nodes/config", {"node_id": "test-node"}),
        ):
            status, _, body = api_json(method, path, payload, gate_token)
            assert status == 426 and body["error"] == "client_update_required"
        status, _, _ = api_json(
            "GET", "/api/v2/profile", bearer=gate_token,
            extra_headers=(("X-Sam-Client-Version", "0.2.3"),),
        )
        assert status == 200
        with closing(db_connect(db_path)) as db:
            assert db.execute(
                "SELECT client_version FROM devices WHERE id = ?", (gate_device,)
            ).fetchone()[0] == "0.2.3"
            assert next(
                item for item in node_auth_snapshot(db, "test-node", now_ts())["devices"]
                if item["device_id"] == gate_device
            )["status"] == "allowed"
        assert api_json(
            "GET", "/api/v2/nodes", bearer=windows_gate_token,
            extra_headers=(("X-Sam-Client-Version", "0.2.3"),),
        )[0] == 200
        with closing(db_connect(db_path)) as db:
            assert db.execute(
                "SELECT client_version FROM devices WHERE id = ?",
                (windows_gate_device,),
            ).fetchone()[0] == "0.2.3"
        assert account_claim(
            db_path, gate_token, "gate-password"
        )["migration"]["claimed"] is True
        minimum_client_version_set(db_path, "android", "off")
        minimum_client_version_set(db_path, "windows", "off")
        legacy_gate_payload = {
            "account_name": "gate-legacy",
            "code": code_create(db_path),
            "device_id": "gate_legacy_device",
            "platform": "android",
        }
        assert api_json("POST", "/v1/activate", legacy_gate_payload)[0] == 200
        with closing(db_connect(db_path)) as db:
            assert minimum_client_version(db, "android") is None

        upgrade_payload = {
            "device_id": "http_device_0001",
            "platform": "ios",
            "client_version": "0.2.0",
        }
        status, headers, api_upgrade = api_json(
            "POST",
            "/api/v2/session/upgrade",
            upgrade_payload,
            api_result["connection"]["auth"],
        )
        assert status == 200 and headers["Cache-Control"] == "no-store"
        assert api_upgrade["migration"]["can_auto_claim"] is False
        assert "auth" not in api_upgrade["connection"]
        status, _, api_v2_profile = api_json(
            "GET", "/api/v2/profile", bearer=api_upgrade["session"]["token"]
        )
        assert status == 200
        assert api_v2_profile["connection"]["config_version"] == 3
        assert api_v2_profile["account"] == api_upgrade["account"]

        http_claim_request = {
            "account_name": "httpclaim",
            "code": code_create(db_path),
            "device_id": "http_claim_dev01",
            "platform": "android",
        }
        http_claim_activation = activate(db_path, master, cfg, http_claim_request)
        status, _, http_claim_upgrade = api_json(
            "POST",
            "/api/v2/session/upgrade",
            {
                "device_id": http_claim_request["device_id"],
                "platform": "android",
                "client_version": "0.2.0",
            },
            http_claim_activation["connection"]["auth"],
        )
        assert status == 200 and http_claim_upgrade["migration"]["can_auto_claim"]
        status, _, http_claimed = api_json(
            "POST",
            "/api/v2/account/claim",
            {"password": "http-claim-password"},
            http_claim_upgrade["session"]["token"],
        )
        assert status == 200 and http_claimed["migration"]["claimed"]
        assert authenticate(
            db_path, http_claim_activation["connection"]["auth"]
        ) == http_claim_request["device_id"]
        with closing(db_connect(db_path)) as db:
            http_claim_account = db.execute(
                "SELECT id, tag FROM accounts WHERE name = 'httpclaim'"
            ).fetchone()
        claimed_migration_auth = secrets.token_urlsafe(32)
        status, _, claimed_migrated = api_json(
            "POST",
            "/api/v2/account/claim/migration",
            {
                "identity": f"httpclaim#{http_claim_account['tag']}",
                "migration_code": migration_code_create(
                    db_path, http_claim_account["id"]
                ),
                "device_id": "http_claim_dev02",
                "device_auth": claimed_migration_auth,
                "platform": "android",
                "client_version": "0.2.0",
            },
        )
        assert status == 200 and claimed_migrated["migration"]["claimed"]
        assert authenticate(db_path, claimed_migration_auth) == "http_claim_dev02"

        http_multi_request = {
            "account_name": "httpmulti",
            "code": code_create(db_path),
            "device_id": "http_multi_dev01",
            "platform": "windows",
        }
        http_multi_activation = activate(db_path, master, cfg, http_multi_request)
        credential_import(
            db_path,
            "httpmulti",
            "http_multi_dev02",
            "android",
            secrets.token_urlsafe(32),
        )
        with closing(db_connect(db_path)) as db:
            http_multi_account = db.execute(
                "SELECT id, tag FROM accounts WHERE name = 'httpmulti'"
            ).fetchone()
        http_migration_code = migration_code_create(
            db_path, http_multi_account["id"]
        )
        http_migrated_auth = secrets.token_urlsafe(32)
        http_migration_payload = {
            "identity": f"httpmulti#{http_multi_account['tag']}",
            "migration_code": http_migration_code,
            "password": "http-multi-password",
            "device_id": "http_multi_dev03",
            "device_auth": http_migrated_auth,
            "platform": "android",
            "client_version": "0.2.0",
        }
        status, _, http_migrated = api_json(
            "POST", "/api/v2/account/claim/migration", http_migration_payload
        )
        assert status == 200 and "auth" not in http_migrated["connection"]
        assert authenticate(db_path, http_migrated_auth) == "http_multi_dev03"
        http_login_auth = secrets.token_urlsafe(32)
        http_login_payload = {
            "identity": http_migration_payload["identity"],
            "password": http_migration_payload["password"],
            "device_id": "http_multi_dev04",
            "device_auth": http_login_auth,
            "platform": "windows",
            "client_version": "0.2.0",
        }
        status, _, http_logged_in = api_json(
            "POST", "/api/v2/session/login", http_login_payload
        )
        assert status == 200 and "auth" not in http_logged_in["connection"]
        assert authenticate(db_path, http_login_auth) == "http_multi_dev04"

        failed_responses = []
        bad_login = {**http_login_payload, "password": "incorrect-password"}
        status, _, body = api_json("POST", "/api/v2/session/login", bad_login)
        assert status == 401
        failed_responses.append(body)
        bad_migration = {
            **http_migration_payload,
            "migration_code": secrets.token_urlsafe(18),
            "device_id": "http_multi_dev05",
            "device_auth": secrets.token_urlsafe(32),
        }
        status, _, body = api_json(
            "POST", "/api/v2/account/claim/migration", bad_migration
        )
        assert status == 401
        failed_responses.append(body)
        status, _, body = api_json(
            "POST",
            "/api/v2/account/claim",
            {"password": "another-password"},
            "invalid-session-token",
        )
        assert status == 401
        failed_responses.append(body)
        for _ in range(2):
            status, _, body = api_json(
                "POST", "/api/v2/session/login", bad_login
            )
            assert status == 401
            failed_responses.append(body)
        assert all(
            body == {"error": "authentication failed"}
            for body in failed_responses
        )
        status, headers, body = api_json(
            "POST", "/api/v2/session/login", bad_login
        )
        assert status == 429
        assert headers["Retry-After"] == str(ADMIN_FAILURE_WINDOW)
        assert body == {"error": "authentication failed"}
        record_stats(
            db_path,
            {"http_device_0001": {"tx": 70, "rx": 30}},
            {"http_device_0001": 1},
            timestamp=now_ts(),
        )
        download_base = f"http://127.0.0.1:{public_server.server_port}/download"
        with urllib.request.urlopen(download_base + "/", timeout=2) as response:
            page = response.read().decode("utf-8")
            assert cfg["download_apk_sha256"] in page
            assert os.path.basename(apk_path) in page
            assert "下载 Sam’s Hysteria2 VPN Client" in page
            assert all(platform in page for platform in ("Windows", "macOS", "iOS"))
            assert f"Sam-Hysteria2-Windows-{CLIENT_RELEASE_VERSION}-x64-setup.exe" in page
            assert MACOS_RELEASE_FILENAME in page
            assert "github.com/Samwang-afk/Sam-Hysteria/releases" in page
            assert "未加密 DNS" in page and "明文 HTTP" in page
            assert "/ios/" in page and "保存不超过 24 小时" in page
            assert "URL 路径" in page and "不是网页停留时间" in page
        ios_url = f"http://127.0.0.1:{public_server.server_port}/ios/"
        with urllib.request.urlopen(ios_url, timeout=2) as response:
            ios_page = response.read().decode("utf-8")
            assert response.headers["Cache-Control"] == "no-store"
            assert "Hiddify" in ios_page and "Shadowrocket" in ios_page
            assert "香港排在第一位" in ios_page and "刷新原订阅" in ios_page
            assert "platform:\"ios\"" in ios_page
            assert api_result["connection"]["auth"] not in ios_page
        ios_head = urllib.request.Request(ios_url, method="HEAD")
        with urllib.request.urlopen(ios_head, timeout=2) as response:
            assert int(response.headers["Content-Length"]) > 0
            assert response.read() == b""

        subscription_time = now_ts()

        def subscription_health(config_version):
            return json.dumps(
                {
                    "agent": {
                        "checked_at": subscription_time,
                        "mode": "active",
                        "auth_ok": True,
                        "auth_latency_ms": 4,
                        "cache_ok": True,
                        "cache_age_seconds": 0,
                        "cache_config_version": config_version,
                        "stats_ok": True,
                        "last_sync_at": subscription_time,
                        "last_report_at": subscription_time,
                        "agent_version": "0.2.0",
                    },
                    "probe": {"status": "ok", "checked_at": subscription_time},
                },
                separators=(",", ":"),
            )

        with closing(db_connect(db_path)) as db:
            original_subscription_node = dict(db.execute(
                """SELECT display_name, line_description, accent_token,
                          server_host, port_start, port_end, sni, priority,
                          last_seen_at, health_status, health_json
                     FROM nodes WHERE id = 'test-node'"""
            ).fetchone())
            db.execute(
                """UPDATE nodes
                      SET display_name = 'Kowloon,HongKong',
                          line_description = 'HKB香港宽频', accent_token = 'blue',
                          server_host = 'hk.example.test', port_start = 17729,
                          port_end = 17749, sni = 'hk-sni.example.test',
                          priority = 90, last_seen_at = ?, health_status = 'ok',
                          health_json = ?
                    WHERE id = 'test-node'""",
                (subscription_time, subscription_health(3)),
            )
            subscription_node_rows = (
                (
                    "sub-my", "Kumpur,Malaysia", "CN2 GIA 高速跨国专线",
                    "gold", "my.example.test", 17729, 17749,
                    "my-sni.example.test", 10, 1, 5,
                    "/run/sub-my.key", subscription_health(5),
                ),
                (
                    "sub-jp", "Osaka,Japan", "SoftBank 普通线路", "orange",
                    "2001:db8::20", 17729, 17749, "jp-sni.example.test", 20,
                    1, 6, "/run/sub-jp.key", subscription_health(6),
                ),
                (
                    "sub-closed", "Closed", "Closed line", "blue",
                    "closed.example.test", 17729, 17749,
                    "closed-sni.example.test", 30, 0, 7,
                    "/run/sub-closed.key", subscription_health(7),
                ),
                (
                    "sub-wrong-port", "Wrong port", "Wrong port line", "blue",
                    "wrong-port.example.test", 17745, 17749,
                    "wrong-port-sni.example.test", 40, 1, 8,
                    "/run/sub-wrong-port.key", subscription_health(8),
                ),
            )
            db.executemany(
                """INSERT INTO nodes
                       (id, display_name, line_description, accent_token,
                        server_host, port_start, port_end, sni, priority,
                        active, enabled, selectable, config_version, key_ref,
                        last_seen_at, health_status, health_json)
                     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 1, ?, ?, ?, ?, 'ok', ?)""",
                (
                    row[:-1] + (subscription_time, row[-1])
                    for row in subscription_node_rows
                ),
            )
            db.execute(
                """INSERT INTO node_usage_rates
                       (node_id, effective_at, multiplier_tenths, created_at)
                     VALUES ('sub-my', ?, 43, ?)""",
                (subscription_time - 1, subscription_time - 1),
            )

        eligible_subscription_nodes = subscription_nodes(db_path, subscription_time)
        assert [node["id"] for node in eligible_subscription_nodes] == [
            "test-node", "sub-my", "sub-jp",
        ]
        expected_labels = [
            "Kowloon,HongKong · HKB香港宽频",
            "Kumpur,Malaysia · CN2 GIA 高速跨国专线 · 4.3× 用量",
            "Osaka,Japan · SoftBank 普通线路",
        ]
        assert [node["label"] for node in eligible_subscription_nodes] == expected_labels
        assert eligible_subscription_nodes[1]["label"].endswith("4.3× 用量")

        escaped_credential = urllib.parse.quote(api_result["connection"]["auth"], safe="")
        subscription_url = (
            f"http://127.0.0.1:{public_server.server_port}/v1/sub/{escaped_credential}"
        )
        expected_document = "\n".join(
            hysteria_uri(node, api_result["connection"]["auth"])
            for node in eligible_subscription_nodes
        )
        expected_bytes = expected_document.encode("utf-8")
        with urllib.request.urlopen(subscription_url, timeout=2) as response:
            plain_subscription = response.read().decode("utf-8")
            assert plain_subscription == expected_document
            assert response.headers["Profile-Title"] == "Sam's Hysteria2"
            assert response.headers["Profile-Update-Interval"] == "6"
            userinfo = response.headers["Subscription-Userinfo"]
            assert "upload=0" in userinfo and "download=100" in userinfo
            assert f"total={DEFAULT_QUOTA_BYTES}" in userinfo
        subscription_uris = plain_subscription.splitlines()
        parsed_uris = [urllib.parse.urlsplit(uri) for uri in subscription_uris]
        assert len(subscription_uris) == 3
        assert [uri.hostname for uri in parsed_uris] == [
            "hk.example.test", "my.example.test", "2001:db8::20",
        ]
        assert all(uri.port == THIRD_PARTY_PORT for uri in parsed_uris)
        assert [
            urllib.parse.parse_qs(uri.query)["sni"][0] for uri in parsed_uris
        ] == [
            "hk-sni.example.test", "my-sni.example.test", "jp-sni.example.test",
        ]
        assert all(
            urllib.parse.unquote(uri.username) == api_result["connection"]["auth"]
            for uri in parsed_uris
        )
        assert [urllib.parse.unquote(uri.fragment) for uri in parsed_uris] == expected_labels
        assert len({uri.fragment for uri in parsed_uris}) == 3
        with urllib.request.urlopen(subscription_url + "?format=base64", timeout=2) as response:
            encoded_subscription = response.read()
            assert encoded_subscription == base64.b64encode(expected_bytes)
            assert base64.b64decode(encoded_subscription, validate=True) == expected_bytes
        with urllib.request.urlopen(subscription_url + "?mode=auto", timeout=2) as response:
            auto_subscription = response.read().decode("utf-8")
            assert auto_subscription == hysteria_uri(
                eligible_subscription_nodes[0], api_result["connection"]["auth"]
            )
            assert len(auto_subscription.splitlines()) == 1
        subscription_head = urllib.request.Request(subscription_url, method="HEAD")
        with urllib.request.urlopen(subscription_head, timeout=2) as response:
            assert int(response.headers["Content-Length"]) == len(expected_bytes)
            assert response.headers["Subscription-Userinfo"]
            assert response.read() == b""
        try:
            urllib.request.urlopen(subscription_url + "?format=clash", timeout=2)
            raise AssertionError("invalid subscription format accepted")
        except urllib.error.HTTPError as error:
            assert error.code == 400
        try:
            urllib.request.urlopen(subscription_url + "?mode=unknown", timeout=2)
            raise AssertionError("invalid subscription mode accepted")
        except urllib.error.HTTPError as error:
            assert error.code == 400
        try:
            urllib.request.urlopen(
                f"http://127.0.0.1:{public_server.server_port}/v1/sub/not-a-credential",
                timeout=2,
            )
            raise AssertionError("invalid subscription credential accepted")
        except urllib.error.HTTPError as error:
            assert error.code == 401
        with closing(db_connect(db_path)) as db:
            db.execute(
                """UPDATE nodes SET last_seen_at = 0
                     WHERE id IN ('test-node', 'sub-my', 'sub-jp')"""
            )
        try:
            urllib.request.urlopen(subscription_url, timeout=2)
            raise AssertionError("empty subscription inventory was accepted")
        except urllib.error.HTTPError as error:
            assert error.code == 503
            assert json.load(error) == {"error": "service unavailable"}
        with closing(db_connect(db_path)) as db:
            db.execute("DELETE FROM node_usage_rates WHERE node_id = 'sub-my'")
            db.execute("DELETE FROM nodes WHERE id LIKE 'sub-%'")
            db.execute(
                """UPDATE nodes
                      SET display_name = ?, line_description = ?, accent_token = ?,
                          server_host = ?, port_start = ?, port_end = ?, sni = ?,
                          priority = ?, last_seen_at = ?, health_status = ?,
                          health_json = ?
                    WHERE id = 'test-node'""",
                tuple(original_subscription_node.values()),
            )
        with urllib.request.urlopen(
            download_base + "/" + os.path.basename(apk_path), timeout=2
        ) as response:
            assert response.status == 200
            assert response.headers["Accept-Ranges"] == "bytes"
            assert response.read() == apk_data
        range_request = urllib.request.Request(
            download_base + "/" + os.path.basename(apk_path),
            headers={"Range": "bytes=1-3"},
        )
        with urllib.request.urlopen(range_request, timeout=2) as response:
            assert response.status == 206
            assert response.headers["Content-Range"] == f"bytes 1-3/{len(apk_data)}"
            assert response.read() == apk_data[1:4]
        invalid_range = urllib.request.Request(
            download_base + "/" + os.path.basename(apk_path),
            headers={"Range": "bytes=999-"},
        )
        try:
            urllib.request.urlopen(invalid_range, timeout=2)
            raise AssertionError("invalid byte range accepted")
        except urllib.error.HTTPError as error:
            assert error.code == 416
        head_request = urllib.request.Request(download_base + "/", method="HEAD")
        with urllib.request.urlopen(head_request, timeout=2) as response:
            assert int(response.headers["Content-Length"]) > 0
            assert response.read() == b""
        public_server.shutdown()
        public_server.server_close()
        public_thread.join()
        stats_server.shutdown()
        stats_server.server_close()
        stats_thread.join()

        auth_server = LimitedHTTPServer(
            ("127.0.0.1", 0), make_handler(cfg, master, False)
        )
        auth_thread = threading.Thread(target=auth_server.serve_forever)
        auth_thread.start()
        auth_request = urllib.request.Request(
            f"http://127.0.0.1:{auth_server.server_port}/auth",
            data=json.dumps(
                {"addr": "ignored", "auth": api_result["connection"]["auth"], "tx": 0}
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(auth_request, timeout=2) as response:
            auth_result = json.load(response)
            assert response.status == 200
        auth_server.shutdown()
        auth_server.server_close()
        auth_thread.join()
        assert auth_result == {"ok": True, "id": "http_device_0001"}
        assert api_profile["account"] == api_result["account"]
        assert api_result["subscription"]["quota_bytes"] == DEFAULT_QUOTA_BYTES

        golden_key = bytes(range(32))
        golden_body = b'{"full":true}'
        assert node_request_signature(
            golden_key, "node-1", "instance_1234567", 42, "POST",
            "/internal/v1/auth/snapshot", 1_800_000_000, golden_body,
        ) == "5b0fb8284c079713109eb7407cb111c8a591e3d406b803b4b2f90fe6a7d2ec7e"
        golden_canonical, _ = node_request_canonical(
            "node-1", "instance_1234567", 42, "POST",
            "/internal/v1/auth/snapshot", 1_800_000_000, golden_body,
        )
        assert node_response_signature(
            golden_key, "node-1", "instance_1234567", 42,
            golden_canonical, 200, 1_800_000_001, b'{"ok":true}',
        ) == "c8106f078cc2aad28f193c76754fcf9be0b0ff26dc1ca09dcd0f99123b6870d4"

        central_path = os.path.join(tmp, "central.db")
        migrate_db(central_path)
        central_admin_password = ensure_admin_credentials(central_path)
        central_device_1 = "central_device_01"
        central_device_2 = "central_device_02"
        central_probe = "central_probe_000"
        central_credential_1 = "central-credential-one"
        central_credential_2 = "central-credential-two"
        central_directory_session = "central_directory_session_0001"
        central_expired_session = "central_expired_session_0001"
        central_setup_time = now_ts()
        with closing(db_connect(central_path)) as db:
            db.execute(
                "INSERT INTO accounts "
                "(id, name, tag, account_uid, quota_bytes, created_at) "
                "VALUES (1, 'central-a', '1001', "
                "'00000000000000000000000000000101', ?, ?)",
                (DEFAULT_QUOTA_BYTES, now_ts()),
            )
            db.execute(
                "INSERT INTO accounts "
                "(id, name, tag, account_uid, quota_bytes, created_at) "
                "VALUES (2, 'central-b', '1002', "
                "'00000000000000000000000000000102', ?, ?)",
                (DEFAULT_QUOTA_BYTES, now_ts()),
            )
            db.execute(
                """INSERT INTO devices
                       (id, account_id, platform, credential_hash, activated_at)
                     VALUES (?, 1, 'windows', ?, ?)""",
                (central_device_1, secret_hash(central_credential_1), now_ts()),
            )
            db.execute(
                """INSERT INTO devices
                       (id, account_id, platform, credential_hash, activated_at)
                     VALUES (?, 2, 'android', ?, ?)""",
                (central_device_2, secret_hash(central_credential_2), now_ts()),
            )
            db.executemany(
                "INSERT INTO account_sessions VALUES (?, 1, ?, ?, ?)",
                (
                    (
                        secret_hash(central_directory_session), central_device_1,
                        central_setup_time, central_setup_time + 86400,
                    ),
                    (
                        secret_hash(central_expired_session), central_device_1,
                        central_setup_time - 20, central_setup_time - 10,
                    ),
                ),
            )

        key_dir = os.path.join(tmp, "node-keys")
        os.mkdir(key_dir, 0o700)
        if os.name != "nt":
            os.chmod(key_dir, 0o755)
            try:
                validate_node_key_dir(key_dir)
                raise AssertionError("insecure node key directory accepted")
            except ValueError:
                pass
            os.chmod(key_dir, 0o700)
        node_key_a = base64.urlsafe_b64encode(bytes(reversed(range(32)))).rstrip(b"=").decode()
        node_key_b = base64.urlsafe_b64encode(golden_key).rstrip(b"=").decode()
        node_key_a_path = os.path.join(key_dir, "node-a.key")
        node_key_b_path = os.path.join(key_dir, "node-b.key")
        short_key_path = os.path.join(key_dir, "short.key")
        original_write = os.write
        try:
            os.write = lambda descriptor, payload: original_write(descriptor, payload[:3])
            try:
                write_node_key(short_key_path, key_dir, node_key_a)
                raise AssertionError("short node key write accepted")
            except OSError:
                pass
        finally:
            os.write = original_write
        assert not os.path.exists(short_key_path)
        write_node_key(node_key_a_path, key_dir, node_key_a)
        write_node_key(node_key_b_path, key_dir, node_key_b)
        assert read_node_key(node_key_b_path, key_dir) == golden_key
        if os.name != "nt":
            os.chmod(node_key_b_path, 0o644)
            try:
                read_node_key(node_key_b_path, key_dir)
                raise AssertionError("insecure node key file accepted")
            except ValueError:
                pass
            os.chmod(node_key_b_path, 0o600)

        node_versions = [
            node_register(
                central_path, key_dir, "node-a", "Node A", "192.0.2.10",
                17729, 17749, "a.example.test", node_key_a_path, 20, True,
            ),
            node_register(
                central_path, key_dir, "node-b", "Node B", "192.0.2.11",
                17729, 17749, "b.example.test", node_key_b_path, 10, True,
            ),
        ]
        node_versions.append(
            node_config_set(
                central_path, "node-b", "192.0.2.12", 17730, 17748,
                "b.example.test", 5, True,
            )
        )
        try:
            node_disable(central_path, "node-a")
            raise AssertionError("selectable node was disabled")
        except ValueError:
            pass
        drain_time = now_ts()
        node_selectable_set(central_path, "node-a", False, drain_time)
        try:
            node_selectable_set(central_path, "node-b", False)
            raise AssertionError("default node was closed")
        except ValueError:
            pass
        drain = {
            "ordinary_online_devices": 0,
            "ordinary_online_zero_since": drain_time,
            "pending_events": 0,
            "last_traffic_sample_acked_at": drain_time,
        }
        drain_agent = {
            "checked_at": drain_time,
            "agent_version": "0.2.0",
            "mode": "active",
            "auth_ok": True,
            "auth_latency_ms": 1,
            "cache_ok": True,
            "cache_age_seconds": 0,
            "cache_config_version": node_versions[-1],
            "stats_ok": True,
            "last_sync_at": drain_time,
            "last_report_at": drain_time,
            "drain": drain,
        }
        ready_node = {
            "active": 0,
            "selectable": 0,
            "drain_started_at": drain_time,
            "last_seen_at": drain_time,
            "health_json": json.dumps({"agent": drain_agent}),
        }
        assert node_drain_ready(ready_node, drain_time)
        blocked_drain_nodes = [
            {**ready_node, "active": 1},
            {**ready_node, "selectable": 1},
            {**ready_node, "drain_started_at": None},
            {**ready_node, "last_seen_at": drain_time - 46},
            {
                **ready_node,
                "health_json": json.dumps({
                    "agent": {
                        key: value for key, value in drain_agent.items()
                        if key != "auth_ok"
                    }
                }),
            },
        ]
        for agent_change, drain_change in (
            ({"agent_version": "0.1.9"}, {}),
            ({"mode": "shadow", "stats_ok": None}, {}),
            ({"checked_at": drain_time - 46}, {}),
            ({"stats_ok": False}, {
                "ordinary_online_devices": None,
                "ordinary_online_zero_since": None,
            }),
            ({"last_report_at": drain_time - 181}, {}),
            ({}, {"ordinary_online_devices": 1,
                  "ordinary_online_zero_since": None}),
            ({}, {"pending_events": 1}),
            ({}, {"ordinary_online_zero_since": drain_time + 1,
                  "last_traffic_sample_acked_at": drain_time}),
            ({}, {"last_traffic_sample_acked_at": drain_time - 1}),
        ):
            changed_agent = {**drain_agent, **agent_change}
            changed_agent["drain"] = {**drain, **drain_change}
            blocked_drain_nodes.append({
                **ready_node,
                "health_json": json.dumps({"agent": changed_agent}),
            })
        assert all(
            not node_drain_ready(candidate, drain_time)
            for candidate in blocked_drain_nodes
        )
        with closing(db_connect(central_path)) as db:
            db.execute(
                """UPDATE nodes SET last_seen_at = ?, health_json = ?
                     WHERE id = 'node-a'""",
                (drain_time, ready_node["health_json"]),
            )
        for invalid_effective in (drain_time + 299, drain_time + 300):
            try:
                node_rate_add(
                    central_path,
                    "node-b" if invalid_effective == drain_time + 300 else "node-a",
                    43, invalid_effective, drain_time,
                )
                raise AssertionError("unsafe node rate was scheduled")
            except ValueError:
                pass
        first_future_rate = drain_time + 300
        assert node_rate_add(
            central_path, "node-a", 43, first_future_rate, drain_time
        ) == first_future_rate
        try:
            node_rate_add(
                central_path, "node-a", 44, first_future_rate + 1, drain_time
            )
            raise AssertionError("second future node rate was scheduled")
        except ValueError:
            pass
        assert node_rate_cancel(
            central_path, "node-a", first_future_rate, drain_time
        ) == first_future_rate
        try:
            node_rate_cancel(
                central_path, "node-a", first_future_rate, drain_time
            )
            raise AssertionError("cancelled node rate was cancelled twice")
        except ValueError:
            pass
        applied_future_rate = first_future_rate + 300
        node_rate_add(
            central_path, "node-a", 50, applied_future_rate, drain_time
        )
        with closing(db_connect(central_path)) as db:
            db.execute("BEGIN IMMEDIATE")
            node_usage_rate(
                db, "node-a", applied_future_rate, applied_future_rate
            )
            db.commit()
        try:
            node_rate_cancel(
                central_path, "node-a", applied_future_rate, drain_time
            )
            raise AssertionError("applied node rate was cancelled")
        except ValueError:
            pass
        with closing(db_connect(central_path)) as db:
            db.execute(
                """DELETE FROM node_usage_rates
                    WHERE node_id = 'node-a' AND effective_at = ?""",
                (applied_future_rate,),
            )
        node_versions.append(node_disable(central_path, "node-a"))
        node_metadata_set(
            central_path, "node-a", "Osaka,Japan", "SoftBank 普通线路",
            "orange",
        )
        parsed_metadata = build_parser().parse_args([
            "node-metadata-set", "node-a", "Osaka,Japan",
            "SoftBank 普通线路", "orange",
        ])
        assert parsed_metadata.accent_token == "orange"
        assert public_line_description(
            "CN2 GIA 高速跨国专线 · 2.2× 用量", 43
        ) == "CN2 GIA 高速跨国专线 · 4.3× 用量"
        assert public_line_description(
            "CN2 GIA 高速跨国专线 · 2.2× 用量", 10
        ) == "CN2 GIA 高速跨国专线"
        assert parse_usage_multiplier("4.3") == 43
        for invalid_multiplier in ("0", "0.0", "4.31", "100.1", "101"):
            try:
                parse_usage_multiplier(invalid_multiplier)
                raise AssertionError("invalid human multiplier was accepted")
            except ValueError:
                pass
        for invalid_metadata in (
            ("Bad\nName", "line", "orange"),
            ("Node", "bad\nline", "orange"),
            ("Node", "line", "purple"),
            ("Node", "line · 4.3× 用量", "gold"),
        ):
            try:
                node_metadata_set(
                    central_path, "node-a", *invalid_metadata
                )
                raise AssertionError("invalid node metadata was accepted")
            except ValueError:
                pass
        assert node_versions == sorted(set(node_versions))
        with closing(db_connect(central_path)) as db:
            assert [row["id"] for row in db.execute(
                "SELECT id FROM nodes WHERE active = 1 AND enabled = 1"
            )] == ["node-b"]
        probe_output = os.path.join(tmp, "node-b-probe.json")
        _, active_node_version, probe_device_id = reset_node_probe_to_file(
            central_path, "node-b", probe_output, central_probe
        )
        node_versions.append(active_node_version)
        assert probe_device_id == central_probe
        with open(probe_output, encoding="utf-8") as source:
            probe_record = json.load(source)
        assert set(probe_record) == {"db", "timeout_seconds", "nodes"}
        assert probe_record["db"] == os.path.abspath(central_path)
        assert probe_record["timeout_seconds"] == 10
        assert len(probe_record["nodes"]) == 1
        probe_node_record = probe_record["nodes"][0]
        assert set(probe_node_record) == {"id", "server", "sni", "credential"}
        assert probe_node_record["id"] == "node-b"
        assert probe_node_record["server"] == "192.0.2.12:17730-17748"
        assert node_server_endpoint(
            {"server_host": "2001:db8::12", "port_start": 17744, "port_end": 17744}
        ) == "[2001:db8::12]:17744"
        if os.name != "nt":
            assert stat.S_IMODE(os.stat(probe_output).st_mode) == 0o600
        with closing(db_connect(central_path)) as db:
            stored_probe = db.execute(
                """SELECT probe_credential_hash, probe_device_id
                     FROM nodes WHERE id = 'node-b'"""
            ).fetchone()
        assert stored_probe["probe_device_id"] == central_probe
        assert hmac.compare_digest(
            stored_probe["probe_credential_hash"],
            secret_hash(probe_node_record["credential"]),
        )

        cli_config_path = os.path.join(tmp, "central-cli.json")
        with open(cli_config_path, "w", encoding="utf-8") as output:
            json.dump({"db": central_path, "node_key_dir": key_dir}, output)
        old_argv, old_stdin = sys.argv, sys.stdin
        failed_key_path = os.path.join(key_dir, "node-fail.key")
        try:
            sys.argv = [
                "control.py", "--config", cli_config_path, "node-register",
                "node-fail", "Node Fail", "192.0.2.20", "17749", "17729",
                "fail.example.test",
            ]
            sys.stdin = io.StringIO(node_key_a)
            try:
                main()
                raise AssertionError("invalid node registration accepted")
            except ValueError:
                pass
        finally:
            sys.argv, sys.stdin = old_argv, old_stdin
        assert not os.path.exists(failed_key_path)

        master_path = os.path.join(tmp, "central-master.key")
        with open(master_path, "wb") as output:
            output.write(master)
        api_host = "api.central.example"
        admin_host = "admin.central.example"
        download_host = "download.central.example"
        central_cfg = {
            "db": central_path,
            "master_key": master_path,
            "central_listen": "127.0.0.1",
            "central_port": 0,
            "api_host": api_host,
            "admin_host": admin_host,
            "download_host": download_host,
            "admin_origin": f"https://{admin_host}",
            "node_key_dir": key_dir,
            "server": "legacy.example.test:17729-17749",
            "sni": "legacy.example.test",
            "download_apk": cfg["download_apk"],
            "download_apk_sha256": cfg["download_apk_sha256"],
            "download_source": cfg["download_source"],
            "download_source_sha256": cfg["download_source_sha256"],
            "download_windows": cfg["download_windows"],
            "download_windows_sha256": cfg["download_windows_sha256"],
            "download_version": cfg["download_version"],
            "download_android_version": cfg["download_android_version"],
        }
        try:
            central_server({**central_cfg, "central_listen": "0.0.0.0"})
            raise AssertionError("non-loopback central bind accepted")
        except ValueError:
            pass
        try:
            central_proxy_identity(
                "192.0.2.1", api_host, "198.51.100.1", "https", {api_host}
            )
            raise AssertionError("non-loopback proxy accepted")
        except ValueError:
            pass

        central = central_server(central_cfg)
        central_thread = threading.Thread(target=central.serve_forever)
        central_thread.start()

        def central_http(
            method, path, body=None, extra_headers=(), host=api_host,
            real_ip="198.51.100.9", scheme="https", server=central,
            content_type="application/json",
        ):
            connection = http.client.HTTPConnection(
                "127.0.0.1", server.server_port, timeout=2
            )
            connection.putrequest(method, path, skip_host=True)
            connection.putheader("Host", host)
            connection.putheader("X-Real-IP", real_ip)
            connection.putheader("X-Forwarded-Proto", scheme)
            if body is not None:
                connection.putheader("Content-Type", content_type)
                connection.putheader("Content-Length", str(len(body)))
            for name, value in extra_headers:
                connection.putheader(name, str(value))
            connection.endheaders(body)
            response = connection.getresponse()
            raw = response.read()
            result = response.status, {
                name.lower(): value for name, value in response.getheaders()
            }, raw
            connection.close()
            return result

        node_instance = "instance_central_01"

        def node_http(
            path, payload, sequence, instance=node_instance, request_time=None,
            node_id="node-b", node_key=golden_key,
        ):
            body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
            request_time = now_ts() if request_time is None else request_time
            canonical, _ = node_request_canonical(
                node_id, instance, sequence, "POST", path, request_time, body
            )
            headers = (
                ("X-Sam-Node", node_id),
                ("X-Sam-Instance", instance),
                ("X-Sam-Sequence", sequence),
                ("X-Sam-Timestamp", request_time),
                (
                    "X-Sam-Signature",
                    node_request_signature(
                        node_key, node_id, instance, sequence, "POST", path,
                        request_time, body,
                    ),
                ),
            )
            return central_http("POST", path, body, headers), canonical, body

        def assert_signed(
            response, canonical, sequence, instance=node_instance,
            node_id="node-b", node_key=golden_key,
        ):
            status, headers, raw = response
            assert headers["x-sam-node"] == node_id
            assert headers["x-sam-instance"] == instance
            assert headers["x-sam-sequence"] == str(sequence)
            assert headers["x-sam-body-sha256"] == hashlib.sha256(raw).hexdigest()
            assert hmac.compare_digest(
                headers["x-sam-signature"],
                node_response_signature(
                    node_key, node_id, instance, sequence, canonical, status,
                    int(headers["x-sam-timestamp"]), raw,
                ),
            )

        try:
            status, _, _ = central_http(
                "GET", "/api/v2/status/auth", host="unknown.central.example"
            )
            assert status == 421
            status, _, _ = central_http("GET", "/admin/login")
            assert status == 421
            central_nfc_probe = secrets.token_urlsafe(32)
            status, _, _ = central_http("GET", f"/nfc/{central_nfc_probe}")
            assert status == 421
            status, nfc_headers, nfc_body = central_http(
                "GET", f"/nfc/{central_nfc_probe}", host=admin_host
            )
            assert status == 404 and nfc_headers["referrer-policy"] == "no-referrer"
            assert central_nfc_probe.encode() not in nfc_body
            status, _, _ = central_http("GET", "/api/v2/status/auth", scheme="http")
            assert status == 400
            status, _, _ = central_http(
                "GET", "/api/v2/status/auth", extra_headers=(("Host", api_host),)
            )
            assert status == 400
            status, _, _ = central_http("GET", "/download/")
            assert status == 404
            status, headers, download_page = central_http(
                "GET", "/", host=download_host
            )
            assert status == 200 and headers["cache-control"] == "no-store"
            assert f'/files/{os.path.basename(cfg["download_apk"])}'.encode() in download_page
            assert f'/files/{os.path.basename(cfg["download_source"])}'.encode() in download_page
            assert f'/files/{os.path.basename(cfg["download_windows"])}'.encode() in download_page
            assert f'/files/{MACOS_RELEASE_FILENAME}'.encode() in download_page
            assert b'/macos/' in download_page and b'ad-hoc' in download_page
            assert f"版本 {ANDROID_RELEASE_VERSION}".encode() in download_page
            assert f"版本 {CLIENT_RELEASE_VERSION}".encode() in download_page
            assert all(
                phrase.encode() in download_page
                for phrase in (
                    "短连接", "ECH", "UDP/QUIC/HTTP3", "纯 IP",
                    "Rule 模式直连", "保存不超过 24 小时", "TLS 明文",
                )
            )
            status, headers, download_head = central_http(
                "HEAD", "/", host=download_host
            )
            assert status == 200 and int(headers["content-length"]) > 0
            assert not download_head
            status, headers, macos_redirect = central_http(
                "GET", "/macos", host=download_host
            )
            assert status == 302 and headers["location"] == "/macos/"
            assert not macos_redirect
            status, headers, macos_page = central_http(
                "GET", "/macos/", host=download_host
            )
            assert status == 200 and headers["cache-control"] == "no-store"
            assert "img-src data:" in headers["content-security-policy"]
            assert file_sha256(macos_path).encode() in macos_page
            assert MACOS_RELEASE_FILENAME.encode() in macos_page
            assert macos_page.count(b"<svg") == 3
            assert b"xattr -dr com.apple.quarantine" in macos_page
            assert b"support.apple.com/102445" in macos_page
            assert b"master-disable" not in macos_page
            assert "跨境传输协议".encode() not in macos_page
            status, headers, macos_head = central_http(
                "HEAD", "/macos/", host=download_host
            )
            assert status == 200 and int(headers["content-length"]) > 0
            assert not macos_head
            assert central_http("GET", "/files/not-served", host=download_host)[0] == 404
            assert central_http(
                "GET", "/api/v2/status/auth", host=download_host
            )[0] == 404
            assert central_http("GET", "/")[0] == 404
            assert central_http("GET", "/", host=admin_host)[0] == 421
            assert central_http(
                "POST", "/v1/activate", b"{}", host=download_host
            )[0] == 404

            sealed_source = os.path.join(tmp, "sealed-source.db")
            with closing(db_connect(central_path)) as source, closing(
                sqlite3.connect(sealed_source)
            ) as target:
                source.backup(target)
            sealed_digest = file_sha256(sealed_source)
            shared_entered = threading.Event()
            shared_release = threading.Event()

            def hold_public_write():
                with maintenance_lock(central_path, False):
                    shared_entered.set()
                    assert shared_release.wait(2)

            holder = threading.Thread(target=hold_public_write)
            holder.start()
            assert shared_entered.wait(2)
            maintenance_errors = []

            def enable_maintenance():
                try:
                    maintenance_set(central_path, True, sealed_source)
                except Exception as error:
                    maintenance_errors.append(error)

            enabler = threading.Thread(target=enable_maintenance)
            enabler.start()
            time.sleep(0.05)
            assert enabler.is_alive()
            shared_release.set()
            holder.join(2)
            enabler.join(2)
            assert not holder.is_alive() and not enabler.is_alive()
            assert not maintenance_errors
            with closing(db_connect(central_path)) as db:
                assert maintenance_enabled(db)
                assert migration_source_sha256(db) == sealed_digest
                assert db.execute(
                    "SELECT COUNT(*) FROM nodes WHERE active = 1"
                ).fetchone()[0] == 0
            status, _, raw = central_http("GET", "/api/v2/status/auth")
            maintenance_status = json.loads(raw)
            assert status == 200 and maintenance_status["maintenance"] is True
            assert maintenance_status["migration_source_sha256"] == sealed_digest
            assert [
                (node["id"], node["active"])
                for node in maintenance_status["nodes"]
            ] == [("node-b", False)]
            assert central_http("GET", "/", host=download_host)[0] == 200
            maintenance_response, maintenance_canonical, _ = node_http(
                "/internal/v1/auth/snapshot", {}, 0,
                instance="maintenance_internal_01",
            )
            assert maintenance_response[0] == 200
            assert_signed(
                maintenance_response, maintenance_canonical, 0,
                "maintenance_internal_01",
            )
            assert json.loads(maintenance_response[2])[
                "migration_source_sha256"
            ] == sealed_digest
            active_node_version = node_config_set(
                central_path, "node-b", "192.0.2.12", 17730, 17748,
                "b.example.test", 5, True,
            )
            status, _, raw = central_http("GET", "/api/v2/status/auth")
            staged_status = json.loads(raw)
            assert status == 200 and staged_status["maintenance"] is True
            assert staged_status["nodes"][0]["active"] is True
            assert central_http("POST", "/v1/activate", b"{}")[0] == 503
            assert central_http(
                "POST", "/api/v2/session/login", b"{}"
            )[0] == 503
            assert central_http(
                "POST", "/admin/login", b"{}", host=admin_host
            )[0] == 503
            assert central_http(
                "GET", f"/nfc/{central_nfc_probe}", host=admin_host
            )[0] == 404
            assert central_http("GET", "/api/v2/profile")[0] == 503
            maintenance_set(central_path, False)
            with closing(db_connect(central_path)) as db:
                assert not maintenance_enabled(db)
                assert migration_source_sha256(db) is None
                assert db.execute(
                    "SELECT active FROM nodes WHERE id = 'node-b'"
                ).fetchone()[0] == 1
            status, _, raw = central_http("GET", "/api/v2/status/auth")
            assert status == 200
            assert json.loads(raw)["migration_source_sha256"] is None
            assert build_parser().parse_args(
                ["maintenance", "on", "--migration-source", sealed_source]
            ).migration_source == sealed_source

            first_time = now_ts() - 1
            snapshot_response, snapshot_canonical, _ = node_http(
                "/internal/v1/auth/snapshot", {}, 1, request_time=first_time
            )
            assert snapshot_response[0] == 200
            assert_signed(snapshot_response, snapshot_canonical, 1)
            snapshot = json.loads(snapshot_response[2])
            assert snapshot["full"] is True
            assert set(snapshot) == {
                "full", "generated_at", "config_version", "auth_revision",
                "devices",
            }
            assert snapshot["auth_revision"] == 1
            assert any(
                item["device_id"] == central_device_1
                and item["credential_sha256"] == secret_hash(
                    central_credential_1
                ).hex()
                for item in snapshot["devices"]
            )
            assert central_credential_1.encode() not in snapshot_response[2]

            retry_response, retry_canonical, _ = node_http(
                "/internal/v1/auth/snapshot", {}, 1, request_time=now_ts()
            )
            assert retry_response[0] == 200
            assert retry_response[2] == snapshot_response[2]
            assert retry_canonical != snapshot_canonical
            assert_signed(retry_response, retry_canonical, 1)
            conflict_response, conflict_canonical, _ = node_http(
                "/internal/v1/auth/snapshot", {"changed": True}, 1
            )
            assert conflict_response[0] == 409
            assert_signed(conflict_response, conflict_canonical, 1)
            lower_response, lower_canonical, _ = node_http(
                "/internal/v1/auth/snapshot", {}, 0
            )
            assert lower_response[0] == 409
            assert_signed(lower_response, lower_canonical, 0)
            new_instance = "instance_central_02"
            new_response, new_canonical, _ = node_http(
                "/internal/v1/auth/snapshot", {}, 0, instance=new_instance
            )
            assert new_response[0] == 200
            assert_signed(new_response, new_canonical, 0, new_instance)

            unauthorized_body = b"{}"
            unauthorized_time = now_ts()
            unauthorized_headers = (
                ("X-Sam-Node", "node-b"),
                ("X-Sam-Instance", node_instance),
                ("X-Sam-Sequence", 99),
                ("X-Sam-Timestamp", unauthorized_time),
                ("X-Sam-Signature", "0" * 64),
            )
            status, headers, _ = central_http(
                "POST", "/internal/v1/auth/snapshot", unauthorized_body,
                unauthorized_headers,
            )
            assert status == 401 and "x-sam-signature" not in headers
            stale_time = now_ts() - NODE_SIGNATURE_WINDOW_SECONDS - 10
            stale_signature = node_request_signature(
                golden_key, "node-b", node_instance, 99, "POST",
                "/internal/v1/auth/snapshot", stale_time, unauthorized_body,
            )
            status, _, _ = central_http(
                "POST", "/internal/v1/auth/snapshot", unauthorized_body,
                (
                    ("X-Sam-Node", "node-b"),
                    ("X-Sam-Instance", node_instance),
                    ("X-Sam-Sequence", 99),
                    ("X-Sam-Timestamp", stale_time),
                    ("X-Sam-Signature", stale_signature),
                ),
            )
            assert status == 401

            sampled_at = now_ts()
            traffic = {
                "sampled_at": sampled_at,
                "interval_seconds": 5,
                "traffic": {
                    central_device_1: {"tx": 101, "rx": 202},
                    central_probe: {"tx": 999, "rx": 999},
                },
                "online": {central_device_1: 1, central_probe: 1},
            }
            traffic_response, traffic_canonical, _ = node_http(
                "/internal/v1/traffic", traffic, 2
            )
            assert traffic_response[0] == 200
            assert_signed(traffic_response, traffic_canonical, 2)
            retry_traffic, retry_traffic_canonical, _ = node_http(
                "/internal/v1/traffic", traffic, 2
            )
            assert retry_traffic[0] == 200 and retry_traffic[2] == traffic_response[2]
            assert_signed(retry_traffic, retry_traffic_canonical, 2)
            with closing(db_connect(central_path)) as db:
                assert tuple(db.execute(
                    "SELECT COALESCE(SUM(tx), 0), COALESCE(SUM(rx), 0) "
                    "FROM usage_hourly WHERE device_id = ?",
                    (central_device_1,),
                ).fetchone()) == (101, 202)
                assert tuple(db.execute(
                    """SELECT COALESCE(SUM(tx), 0), COALESCE(SUM(rx), 0),
                              COALESCE(SUM(online_seconds), 0)
                         FROM usage_hourly_nodes
                        WHERE device_id = ? AND node_id = 'node-b'""",
                    (central_device_1,),
                ).fetchone()) == (101, 202, 5)
                assert not db.execute(
                    "SELECT 1 FROM usage_hourly WHERE device_id = ?", (central_probe,)
                ).fetchone()

                db.execute(
                    """CREATE TRIGGER fail_node_event BEFORE INSERT ON node_events
                       WHEN NEW.node_id = 'node-b'
                        AND NEW.instance_id = 'instance_central_01'
                        AND NEW.sequence = 3
                       BEGIN SELECT RAISE(ABORT, 'self-test'); END"""
                )
            failed_traffic = {
                **traffic,
                "traffic": {central_device_1: {"tx": 11, "rx": 0}},
                "online": {},
            }
            failed_response, failed_canonical, _ = node_http(
                "/internal/v1/traffic", failed_traffic, 3
            )
            assert failed_response[0] == 503
            assert_signed(failed_response, failed_canonical, 3)
            with closing(db_connect(central_path)) as db:
                assert db.execute(
                    "SELECT COALESCE(SUM(tx), 0) FROM usage_hourly WHERE device_id = ?",
                    (central_device_1,),
                ).fetchone()[0] == 101
                assert db.execute(
                    """SELECT COALESCE(SUM(tx), 0) FROM usage_hourly_nodes
                        WHERE device_id = ? AND node_id = 'node-b'""",
                    (central_device_1,),
                ).fetchone()[0] == 101
                db.execute("DROP TRIGGER fail_node_event")
            recovered_response, recovered_canonical, _ = node_http(
                "/internal/v1/traffic", failed_traffic, 3
            )
            assert recovered_response[0] == 200
            assert_signed(recovered_response, recovered_canonical, 3)

            current_traffic = {
                **traffic,
                "sampled_at": sampled_at,
                "traffic": {central_device_1: {"tx": 0, "rx": 0}},
                "online": {central_device_1: 1},
            }
            assert node_http("/internal/v1/traffic", current_traffic, 4)[0][0] == 200
            with closing(db_connect(central_path)) as db:
                fresh_seen = db.execute(
                    "SELECT last_seen_at FROM devices WHERE id = ?", (central_device_1,)
                ).fetchone()[0]
                fresh_stats = int(meta_value(db, "last_stats_at"))
            late_traffic = {**current_traffic, "sampled_at": sampled_at - 3600}
            assert node_http("/internal/v1/traffic", late_traffic, 5)[0][0] == 200
            with closing(db_connect(central_path)) as db:
                assert db.execute(
                    "SELECT last_seen_at FROM devices WHERE id = ?", (central_device_1,)
                ).fetchone()[0] == fresh_seen
                assert int(meta_value(db, "last_stats_at")) == fresh_stats

            bucket = sampled_at - sampled_at % 300
            forged_domains = json.dumps({
                "bucket_start": bucket,
                "observations": {
                    central_device_1: {"forged.example": 30},
                },
            }, separators=(",", ":")).encode()
            forged_time = now_ts()
            assert central_http(
                "POST", "/internal/v1/domains", forged_domains,
                (
                    ("X-Sam-Node", "node-b"),
                    ("X-Sam-Instance", "forged_domain_0001"),
                    ("X-Sam-Sequence", "0"),
                    ("X-Sam-Timestamp", str(forged_time)),
                    ("X-Sam-Signature", node_request_signature(
                        bytes(reversed(range(32))), "node-b",
                        "forged_domain_0001", 0,
                        "POST", "/internal/v1/domains", forged_time,
                        forged_domains,
                    )),
                ),
            )[0] == 401
            domains = {
                "bucket_start": bucket,
                "observations": {
                    central_device_1: {"API.Example.COM.": 15},
                    central_device_2: {
                        "api.example.com": 20, "cdn.example.com": 7,
                    },
                    central_probe: {"probe.example.com": 300},
                },
            }
            domain_response, domain_canonical, _ = node_http(
                "/internal/v1/domains", domains, 6
            )
            assert domain_response[0] == 200
            assert_signed(domain_response, domain_canonical, 6)
            assert node_http("/internal/v1/domains", domains, 6)[0][2] == domain_response[2]
            split_domains = {
                "bucket_start": bucket,
                "observations": {
                    central_device_1: {"api.example.com": 300},
                },
            }
            assert node_http(
                "/internal/v1/domains", split_domains, 0,
                instance="domain_split_0001",
            )[0][0] == 200
            assert node_http(
                "/internal/v1/auth/snapshot", {}, 2,
                instance="domain_split_0001",
            )[0][0] == 200
            with closing(db_connect(central_path)) as db:
                db.execute("BEGIN IMMEDIATE")
                assert _record_domain_event(
                    db, "node-a", bucket,
                    {central_device_1: {"api.example.com": 9}}, sampled_at,
                ) == 1
                db.commit()
            with closing(db_connect(central_path)) as db:
                assert [tuple(row) for row in db.execute(
                    """SELECT account_id, node_id, hostname, observed_seconds
                         FROM domain_observations
                     ORDER BY account_id, node_id, hostname"""
                )] == [
                    (1, "node-a", "api.example.com", 9),
                    (1, "node-b", "api.example.com", 300),
                    (2, "node-b", "api.example.com", 20),
                    (2, "node-b", "cdn.example.com", 7),
                ]
            audit_domains = [
                item for item in admin_account_detail(
                    central_path, 1, sampled_at
                )["domains"] if item["hostname"] == "api.example.com"
            ]
            assert {
                (item["node_id"], item["seconds"]) for item in audit_domains
            } == {("node-a", 9), ("node-b", 300)}
            cap_domains = {
                "bucket_start": bucket,
                "observations": {
                    central_device_1: {
                        f"cap-{index:03d}.example": 1 for index in range(300)
                    },
                },
            }
            cap_response = node_http(
                "/internal/v1/domains", cap_domains, 0,
                instance="domain_cap_node_b",
            )[0]
            assert cap_response[0] == 200
            assert json.loads(cap_response[2])["stored"] == 254
            with closing(db_connect(central_path)) as db:
                assert db.execute(
                    """SELECT COUNT(*) FROM domain_observations
                        WHERE account_id = 1 AND bucket_start = ?""",
                    (bucket,),
                ).fetchone()[0] == DOMAIN_BUCKET_HOST_LIMIT
            old_domains = {**domains, "bucket_start": bucket - 25 * 3600}
            old_response, _, _ = node_http(
                "/internal/v1/domains", old_domains, 7
            )[0]
            assert old_response == 200

            heartbeat_time = now_ts() - 5
            heartbeat = {
                "checked_at": heartbeat_time,
                "agent_version": "0.2.0",
                "mode": "active",
                "auth": {"ok": True, "latency_ms": 12},
                "cache": {
                    "ok": True, "age_seconds": 0,
                    "config_version": active_node_version,
                },
                "stats": {"ok": True},
                "last_sync_at": heartbeat_time,
                "last_report_at": heartbeat_time,
                "applied_auth_revision": 1,
                "connections": {
                    "observed_at": heartbeat_time,
                    "devices": {
                        central_device_1: ["API.Example.COM."],
                        central_probe: ["probe.example.com"],
                    },
                },
                "drain": {
                    "ordinary_online_devices": 1,
                    "ordinary_online_zero_since": None,
                    "pending_events": 0,
                    "last_traffic_sample_acked_at": heartbeat_time,
                },
            }
            assert validate_heartbeat(
                {**heartbeat, "applied_auth_revision": 1}, heartbeat_time + 5
            )["applied_auth_revision"] == 1
            old_heartbeat = {
                key: value for key, value in heartbeat.items() if key != "drain"
            }
            assert "drain" not in validate_heartbeat(
                old_heartbeat, heartbeat_time + 5
            )
            assert validate_heartbeat(
                heartbeat, heartbeat_time + 5
            )["drain"] == heartbeat["drain"]
            for invalid_revision in (None, 0, True, MAX_SQLITE_INTEGER + 1):
                try:
                    validate_heartbeat(
                        {**heartbeat, "applied_auth_revision": invalid_revision},
                        heartbeat_time + 5,
                    )
                    raise AssertionError("invalid applied auth revision accepted")
                except ValueError:
                    pass
            for invalid_drain in (
                {**heartbeat["drain"], "extra": 0},
                {**heartbeat["drain"], "pending_events": -1},
                {
                    **heartbeat["drain"],
                    "ordinary_online_devices": 0,
                    "ordinary_online_zero_since": None,
                },
                {
                    **heartbeat["drain"],
                    "last_traffic_sample_acked_at": heartbeat_time + 1,
                },
            ):
                try:
                    validate_heartbeat(
                        {**heartbeat, "drain": invalid_drain}, heartbeat_time + 5
                    )
                    raise AssertionError("invalid drain telemetry was accepted")
                except ValueError:
                    pass
            invalid_shadow = {
                **heartbeat,
                "mode": "shadow",
                "stats": {"ok": None},
            }
            assert node_http(
                "/internal/v1/heartbeat", invalid_shadow, 0,
                instance="shadow_invalid_01",
            )[0][0] == 400
            heartbeat_response, heartbeat_canonical, _ = node_http(
                "/internal/v1/heartbeat", heartbeat, 8
            )
            assert heartbeat_response[0] == 200
            assert_signed(heartbeat_response, heartbeat_canonical, 8)
            with closing(db_connect(central_path)) as db:
                stored_agent = json.loads(db.execute(
                    "SELECT health_json FROM nodes WHERE id = 'node-b'"
                ).fetchone()[0])["agent"]
            assert stored_agent["drain"] == heartbeat["drain"]
            assert current_account_connections(
                central_path, central_cfg, 1, central.runtime
            ) == (["api.example.com"], False)
            status, _, raw = central_http("GET", "/api/v2/status/auth")
            public_status = json.loads(raw)
            assert status == 200 and public_status["maintenance"] is False
            assert public_status["nodes"][0]["status"] == "degraded"
            assert set(public_status["nodes"][0]) == {
                "id", "name", "active", "selectable", "drain_ready",
                "status", "auth_latency_ms", "cache_sync", "checked_at",
            }
            assert public_status["nodes"][0]["id"] == "node-b"
            assert public_status["nodes"][0]["active"] is True
            assert public_status["nodes"][0]["selectable"] is True
            assert public_status["nodes"][0]["drain_ready"] is False
            assert central_device_1.encode() not in raw and b"server_host" not in raw
            assert record_probe_status(
                central_path, "node-b", "ok", heartbeat_time
            ) == "ok"
            try:
                record_probe_status(central_path, "node-b", "degraded")
                raise AssertionError("invalid probe status accepted")
            except ValueError:
                pass
            status, _, raw = central_http("GET", "/api/v2/status/auth")
            assert status == 200 and json.loads(raw)["nodes"][0]["status"] == "ok"
            assert json.loads(raw)["nodes"][0]["checked_at"] == (
                datetime.datetime.fromtimestamp(heartbeat_time, BEIJING_TZ).isoformat()
            )
            with closing(db_connect(central_path)) as db:
                health = json.loads(db.execute(
                    "SELECT health_json FROM nodes WHERE id = 'node-b'"
                ).fetchone()[0])
                health["agent"]["cache_config_version"] = active_node_version - 1
                db.execute(
                    "UPDATE nodes SET health_json = ? WHERE id = 'node-b'",
                    (json.dumps(health, separators=(",", ":")),),
                )
            status, _, raw = central_http("GET", "/api/v2/status/auth")
            stale_cache = json.loads(raw)["nodes"][0]
            assert status == 200
            assert stale_cache["status"] == "degraded"
            assert stale_cache["cache_sync"] == "stale"

            unavailable_time = now_ts()
            unavailable_heartbeat = {
                **heartbeat,
                "checked_at": unavailable_time,
                "stats": {"ok": False},
                "connections": None,
                "last_sync_at": unavailable_time,
                "last_report_at": unavailable_time,
                "drain": {
                    "ordinary_online_devices": None,
                    "ordinary_online_zero_since": None,
                    "pending_events": 0,
                    "last_traffic_sample_acked_at": heartbeat_time,
                },
            }
            assert node_http(
                "/internal/v1/heartbeat", unavailable_heartbeat, 9
            )[0][0] == 200
            try:
                current_account_connections(
                    central_path, central_cfg, 1, central.runtime
                )
                raise AssertionError("unavailable current connections shown as empty")
            except OSError:
                pass

            empty_time = now_ts()
            empty_heartbeat = {
                **heartbeat,
                "checked_at": empty_time,
                "connections": {"observed_at": empty_time, "devices": {}},
                "last_sync_at": empty_time,
                "last_report_at": empty_time,
            }
            assert node_http(
                "/internal/v1/heartbeat", empty_heartbeat, 10
            )[0][0] == 200
            assert current_account_connections(
                central_path, central_cfg, 1, central.runtime
            ) == ([], False)
            try:
                central.runtime.account_hostnames(
                    {"node-b": (empty_time, empty_time)},
                    {central_device_1},
                    now_ts() + 60,
                )
                raise AssertionError("stale current connections accepted")
            except OSError:
                pass

            with closing(db_connect(central_path)) as db:
                db.execute(
                    "UPDATE node_events SET received_at = ? "
                    "WHERE node_id = 'node-b' AND instance_id = ? AND sequence = 1",
                    (now_ts() - NODE_EVENT_RETENTION_SECONDS - 1, node_instance),
                )
            assert node_http(
                "/internal/v1/auth/snapshot", {}, 11
            )[0][0] == 200
            pruned_response, pruned_canonical, _ = node_http(
                "/internal/v1/auth/snapshot", {}, 1
            )
            assert pruned_response[0] == 409
            assert_signed(pruned_response, pruned_canonical, 1)
            with closing(db_connect(central_path)) as db:
                health = json.loads(db.execute(
                    "SELECT health_json FROM nodes WHERE id = 'node-b'"
                ).fetchone()[0])
                health["agent"]["checked_at"] = now_ts() - 60
                db.execute(
                    "UPDATE nodes SET last_seen_at = ?, health_json = ? WHERE id = 'node-b'",
                    (
                        now_ts() - 60,
                        json.dumps(health, separators=(",", ":")),
                    ),
                )
            status, _, raw = central_http("GET", "/api/v2/status/auth")
            assert status == 200 and json.loads(raw)["nodes"][0]["status"] == "down"

            policy_time = now_ts()
            with closing(db_connect(central_path)) as db:
                db.execute(
                    "UPDATE accounts SET expires_at = ? WHERE id = 2",
                    (policy_time - 1800,),
                )
            delayed_policy = {
                "sampled_at": policy_time - 3600,
                "interval_seconds": 5,
                "traffic": {},
                "online": {central_device_2: 1},
            }
            policy_response, policy_canonical, _ = node_http(
                "/internal/v1/traffic", delayed_policy, 12
            )
            assert policy_response[0] == 200
            assert_signed(policy_response, policy_canonical, 12)
            assert json.loads(policy_response[2])["blocked_device_ids"] == [
                central_device_2
            ]

            mixed_request_time = now_ts()
            multiplier_effective_at = mixed_request_time - 10
            with closing(db_connect(central_path)) as db:
                try:
                    db.execute(
                        "UPDATE nodes SET enabled = 1 WHERE id = 'node-a'"
                    )
                    raise AssertionError("node bypassed auth staging")
                except sqlite3.IntegrityError:
                    pass
            node_config_set(
                central_path, "node-a", "192.0.2.10", 17729, 17749,
                "a.example.test", 20, False,
            )
            with closing(db_connect(central_path)) as db:
                assert tuple(db.execute(
                    """SELECT enabled, active, selectable, required_auth_revision
                         FROM nodes WHERE id = 'node-a'"""
                ).fetchone()) == (1, 0, 0, 1)
            try:
                node_config_set(
                    central_path, "node-a", "192.0.2.10", 17729, 17749,
                    "a.example.test", 20, True,
                )
                raise AssertionError("closed node became the default")
            except ValueError:
                pass
            with closing(db_connect(central_path)) as db:
                db.execute("UPDATE accounts SET expires_at = NULL WHERE id = 2")
                db.execute(
                    """INSERT INTO node_usage_rates
                              (node_id, effective_at, multiplier_tenths, created_at)
                         VALUES ('node-b', ?, 22, ?), ('node-b', ?, 43, ?)""",
                    (
                        multiplier_effective_at,
                        multiplier_effective_at - 100,
                        multiplier_effective_at + 2,
                        multiplier_effective_at - 50,
                    ),
                )
            node_metadata_set(
                central_path, "node-b", "Kumpur,Malaysia",
                "CN2 GIA 高速跨国专线", "gold",
            )
            node_a_instance = "mixed_node_a_0001"
            node_a_traffic = {
                "sampled_at": mixed_request_time - 5,
                "interval_seconds": 5,
                "traffic": {central_device_2: {"tx": 120, "rx": 0}},
                "online": {},
            }
            node_a_response, node_a_canonical, _ = node_http(
                "/internal/v1/traffic", node_a_traffic, 0,
                instance=node_a_instance, request_time=mixed_request_time,
                node_id="node-a", node_key=bytes(reversed(range(32))),
            )
            assert node_a_response[0] == 200
            assert_signed(
                node_a_response, node_a_canonical, 0, node_a_instance,
                "node-a", bytes(reversed(range(32))),
            )

            before_effective = {
                "sampled_at": multiplier_effective_at - 1,
                "interval_seconds": 5,
                "traffic": {central_device_2: {"tx": 50, "rx": 0}},
                "online": {},
            }
            before_response, before_canonical, _ = node_http(
                "/internal/v1/traffic", before_effective, 13,
                request_time=mixed_request_time,
            )
            assert before_response[0] == 200
            assert_signed(before_response, before_canonical, 13)
            with closing(db_connect(central_path)) as db:
                assert db.execute(
                    """SELECT first_applied_at FROM node_usage_rates
                        WHERE node_id = 'node-b' AND effective_at = ?""",
                    (multiplier_effective_at,),
                ).fetchone()[0] is None

            at_effective = {
                "sampled_at": multiplier_effective_at,
                "interval_seconds": 5,
                "traffic": {},
                "online": {},
            }
            lock_request_before = now_ts()
            at_response, at_canonical, _ = node_http(
                "/internal/v1/traffic", at_effective, 14,
                request_time=mixed_request_time,
            )
            lock_request_after = now_ts()
            assert at_response[0] == 200
            assert_signed(at_response, at_canonical, 14)
            with closing(db_connect(central_path)) as db:
                locked_at = db.execute(
                    """SELECT first_applied_at FROM node_usage_rates
                        WHERE node_id = 'node-b' AND effective_at = ?""",
                    (multiplier_effective_at,),
                ).fetchone()[0]
                assert lock_request_before <= locked_at <= lock_request_after

            after_effective = {
                "sampled_at": multiplier_effective_at + 1,
                "interval_seconds": 5,
                "traffic": {central_device_2: {"tx": 50, "rx": 0}},
                "online": {},
            }
            after_response, after_canonical, _ = node_http(
                "/internal/v1/traffic", after_effective, 15,
                request_time=mixed_request_time,
            )
            assert after_response[0] == 200
            assert_signed(after_response, after_canonical, 15)
            retry_after, retry_after_canonical, _ = node_http(
                "/internal/v1/traffic", after_effective, 15,
                request_time=mixed_request_time,
            )
            assert retry_after == after_response
            assert_signed(retry_after, retry_after_canonical, 15)
            second_rate = {
                "sampled_at": multiplier_effective_at + 2,
                "interval_seconds": 5,
                "traffic": {central_device_2: {"tx": 50, "rx": 0}},
                "online": {},
            }
            rate_boundary_instance = "rate_boundary_0001"
            second_response, second_canonical, _ = node_http(
                "/internal/v1/traffic", second_rate, 0,
                instance=rate_boundary_instance,
                request_time=mixed_request_time,
            )
            assert second_response[0] == 200
            assert_signed(
                second_response, second_canonical, 0, rate_boundary_instance
            )
            assert node_http(
                "/internal/v1/traffic", second_rate, 0,
                instance=rate_boundary_instance,
                request_time=mixed_request_time,
            )[0] == second_response
            node_metadata_set(
                central_path, "node-a", "Osaka test", "Temporary label",
                "orange",
            )
            node_metadata_set(
                central_path, "node-a", "Osaka,Japan", "SoftBank 普通线路",
                "orange",
            )

            period_start, next_period_start = month_bounds(mixed_request_time)
            session_token = "central_session_two_0001"
            with closing(db_connect(central_path)) as db:
                assert tuple(db.execute(
                    """SELECT tx + rx, charged_decibytes FROM usage_monthly
                         WHERE account_id = 2 AND period_start = ?""",
                    (period_start,),
                ).fetchone()) == (270, 4950)
                assert db.execute(
                    """SELECT first_applied_at FROM node_usage_rates
                        WHERE node_id = 'node-b' AND effective_at = ?""",
                    (multiplier_effective_at,),
                ).fetchone()[0] == locked_at
                assert db.execute(
                    """SELECT first_applied_at FROM node_usage_rates
                        WHERE node_id = 'node-b' AND effective_at = ?""",
                    (multiplier_effective_at + 2,),
                ).fetchone()[0] is not None
                assert db.execute(
                    """SELECT COALESCE(SUM(tx + rx), 0) FROM usage_hourly h
                         JOIN devices d ON d.id = h.device_id
                        WHERE d.account_id = 2"""
                ).fetchone()[0] == 270
                assert [tuple(item) for item in db.execute(
                    """SELECT h.node_id, SUM(h.tx + h.rx)
                         FROM usage_hourly_nodes h
                         JOIN devices d ON d.id = h.device_id
                        WHERE d.account_id = 2
                     GROUP BY h.node_id ORDER BY h.node_id"""
                )] == [("node-a", 120), ("node-b", 150)]
                db.execute(
                    "INSERT INTO account_sessions VALUES (?, 2, ?, ?, ?)",
                    (
                        secret_hash(session_token), central_device_2,
                        mixed_request_time - 1, next_period_start + 86400,
                    ),
                )
                snapshot = node_auth_snapshot(db, "node-b", mixed_request_time)
                snapshot_device = next(
                    item for item in snapshot["devices"]
                    if item["device_id"] == central_device_2
                )
                assert snapshot_device["status"] == "allowed"

            assert profile(
                central_path, "central-credential-two", mixed_request_time
            )["subscription"]["used_bytes"] == 495
            billed_subscription = subscription_info(
                central_path, "central-credential-two", mixed_request_time
            )
            assert billed_subscription["upload"] == 0
            assert billed_subscription["download"] == 495
            billed_v2 = v2_profile(
                central_path, session_token, mixed_request_time
            )
            assert billed_v2["subscription"]["used_bytes"] == 495
            assert billed_v2["access"] == {"allowed": True, "reason": None}
            overview_account = next(
                item for item in admin_overview(
                    central_path, mixed_request_time
                )["accounts"] if item["id"] == 2
            )
            detail_account = admin_account_detail(
                central_path, 2, mixed_request_time
            )["account"]
            assert overview_account["used"] == detail_account["used"] == 495
            assert overview_account["status"] == detail_account["status"] == "正常"
            detail = admin_account_detail(central_path, 2, mixed_request_time)
            detail_by_hour = {}
            for item in detail["hourly"]:
                aggregate = detail_by_hour.setdefault(
                    item["hour"], {"tx": 0, "rx": 0, "online_seconds": 0}
                )
                for key in aggregate:
                    aggregate[key] += item[key]
            with closing(db_connect(central_path)) as db:
                canonical_by_hour = {
                    item["hour"]: {
                        "tx": item["tx"], "rx": item["rx"],
                        "online_seconds": item["online_seconds"],
                    }
                    for item in db.execute(
                        """SELECT h.hour, SUM(h.tx) AS tx, SUM(h.rx) AS rx,
                                  SUM(h.online_seconds) AS online_seconds
                             FROM usage_hourly h
                             JOIN devices d ON d.id = h.device_id
                            WHERE d.account_id = 2
                         GROUP BY h.hour"""
                    )
                }
            assert all(
                detail_by_hour[hour] == canonical
                for hour, canonical in canonical_by_hour.items()
                if hour in detail_by_hour
            )
            with closing(db_connect(central_path)) as db:
                inconsistent = db.execute(
                    """SELECT h.device_id, h.node_id, h.hour, h.tx,
                              (SELECT SUM(c.tx) FROM usage_hourly c
                                JOIN devices cd ON cd.id = c.device_id
                               WHERE cd.account_id = 2 AND c.hour = h.hour) AS canonical_tx
                         FROM usage_hourly_nodes h
                         JOIN devices d ON d.id = h.device_id
                        WHERE d.account_id = 2 LIMIT 1"""
                ).fetchone()
                db.execute(
                    """UPDATE usage_hourly_nodes SET tx = ?
                         WHERE device_id = ? AND node_id = ? AND hour = ?""",
                    (
                        inconsistent["canonical_tx"] + 1,
                        inconsistent["device_id"], inconsistent["node_id"],
                        inconsistent["hour"],
                    ),
                )
            try:
                admin_account_detail(central_path, 2, mixed_request_time)
                raise AssertionError("inconsistent per-node usage was displayed")
            except RuntimeError as error:
                assert str(error) == "per-node usage exceeds canonical usage"
            with closing(db_connect(central_path)) as db:
                db.execute(
                    """UPDATE usage_hourly_nodes SET tx = ?
                         WHERE device_id = ? AND node_id = ? AND hour = ?""",
                    (
                        inconsistent["tx"], inconsistent["device_id"],
                        inconsistent["node_id"], inconsistent["hour"],
                    ),
                )
            assert v2_profile(
                central_path, session_token, next_period_start
            )["subscription"]["used_bytes"] == 0

            with closing(db_connect(central_path)) as db:
                db.execute("UPDATE accounts SET quota_bytes = 280 WHERE id = 2")
            quota_check = {
                "sampled_at": multiplier_effective_at + 2,
                "interval_seconds": 5,
                "traffic": {},
                "online": {central_device_2: 1},
            }
            quota_response, quota_canonical, _ = node_http(
                "/internal/v1/traffic", quota_check, 16,
                request_time=mixed_request_time,
            )
            assert quota_response[0] == 200
            assert_signed(quota_response, quota_canonical, 16)
            assert json.loads(quota_response[2])["blocked_device_ids"] == [
                central_device_2
            ]
            exhausted_v2 = v2_profile(
                central_path, session_token, mixed_request_time
            )
            assert exhausted_v2["access"] == {
                "allowed": False, "reason": "quota_exhausted",
            }
            with closing(db_connect(central_path)) as db:
                exhausted_snapshot = node_auth_snapshot(
                    db, "node-b", mixed_request_time
                )
                assert next(
                    item for item in exhausted_snapshot["devices"]
                    if item["device_id"] == central_device_2
                )["status"] == "quota_exhausted"
            exhausted_overview = next(
                item for item in admin_overview(
                    central_path, mixed_request_time
                )["accounts"] if item["id"] == 2
            )
            exhausted_detail = admin_account_detail(
                central_path, 2, mixed_request_time
            )["account"]
            assert exhausted_overview["status"] == "额度已用完"
            assert exhausted_detail["status"] == "额度已用完"
            assert authenticate(
                central_path, "central-credential-two", mixed_request_time
            ) is None
            for billed_consumer in (profile, subscription_info):
                try:
                    billed_consumer(
                        central_path, "central-credential-two", mixed_request_time
                    )
                    raise AssertionError("exhausted billed account was accepted")
                except ActivationError:
                    pass

            directory_time = now_ts()
            with closing(db_connect(central_path)) as db:
                node_a_version = db.execute(
                    "SELECT config_version FROM nodes WHERE id = 'node-a'"
                ).fetchone()[0]
                db.execute(
                    """INSERT INTO node_usage_rates
                              (node_id, effective_at, multiplier_tenths, created_at)
                         VALUES ('node-b', ?, 50, ?)""",
                    (directory_time + 1000, directory_time),
                )
            node_a_heartbeat = {
                "checked_at": directory_time,
                "agent_version": "0.2.0",
                "mode": "active",
                "auth": {"ok": True, "latency_ms": 8},
                "cache": {
                    "ok": True, "age_seconds": 0,
                    "config_version": node_a_version,
                },
                "stats": {"ok": True},
                "last_sync_at": directory_time,
                "last_report_at": directory_time,
                "applied_auth_revision": 1,
                "connections": {
                    "observed_at": directory_time,
                    "devices": {
                        central_device_1: ["a.example", "shared.example"]
                    },
                },
            }
            closed_heartbeat, closed_heartbeat_canonical, _ = node_http(
                "/internal/v1/heartbeat", node_a_heartbeat, 1,
                instance=node_a_instance, request_time=directory_time,
                node_id="node-a", node_key=bytes(reversed(range(32))),
            )
            assert closed_heartbeat[0] == 200
            assert_signed(
                closed_heartbeat, closed_heartbeat_canonical, 1,
                node_a_instance, "node-a", bytes(reversed(range(32))),
            )
            node_b_merge_heartbeat = {
                **heartbeat,
                "checked_at": directory_time,
                "last_sync_at": directory_time,
                "last_report_at": directory_time,
                "connections": {
                    "observed_at": directory_time,
                    "devices": {
                        central_device_1: ["b.example", "shared.example"]
                    },
                },
                "drain": {
                    "ordinary_online_devices": 1,
                    "ordinary_online_zero_since": None,
                    "pending_events": 0,
                    "last_traffic_sample_acked_at": directory_time,
                },
            }
            assert node_http(
                "/internal/v1/heartbeat", node_b_merge_heartbeat, 17,
                request_time=directory_time,
            )[0][0] == 200
            assert current_account_connections(
                central_path, central_cfg, 1, central.runtime
            ) == (["a.example", "b.example", "shared.example"], False)
            detailed_connections, detailed_truncated = current_account_connections(
                central_path, central_cfg, 1, central.runtime, include_nodes=True
            )
            assert detailed_truncated is False
            assert [
                (item["node_id"], item["node_name"], item["hostname"])
                for item in detailed_connections
            ] == [
                ("node-a", "Osaka,Japan", "a.example"),
                ("node-a", "Osaka,Japan", "shared.example"),
                ("node-b", "Kumpur,Malaysia", "b.example"),
                ("node-b", "Kumpur,Malaysia", "shared.example"),
            ]
            with closing(db_connect(central_path)) as db:
                original_node_b_health = json.loads(db.execute(
                    "SELECT health_json FROM nodes WHERE id = 'node-b'"
                ).fetchone()[0])
                for checked_at in (directory_time - 60, "invalid"):
                    changed_health = json.loads(json.dumps(original_node_b_health))
                    changed_health["agent"]["checked_at"] = checked_at
                    db.execute(
                        "UPDATE nodes SET last_seen_at = ?, health_json = ? "
                        "WHERE id = 'node-b'",
                        (
                            directory_time,
                            json.dumps(changed_health, separators=(",", ":")),
                        ),
                    )
                    try:
                        current_account_connections(
                            central_path, central_cfg, 1, central.runtime
                        )
                        raise AssertionError(
                            "stale active node was excluded from completeness"
                        )
                    except ConnectionsIncomplete:
                        pass
                for inactive_health in (
                    {"agent": {**original_node_b_health["agent"], "mode": "shadow"}},
                    {},
                ):
                    db.execute(
                        "UPDATE nodes SET health_json = ? WHERE id = 'node-b'",
                        (json.dumps(inactive_health, separators=(",", ":")),),
                    )
                    assert current_account_connections(
                        central_path, central_cfg, 1, central.runtime
                    ) == (["a.example", "shared.example"], False)
                db.execute(
                    "UPDATE nodes SET last_seen_at = ?, health_json = ? "
                    "WHERE id = 'node-b'",
                    (
                        directory_time,
                        json.dumps(original_node_b_health, separators=(",", ":")),
                    ),
                )
            central_login = urllib.parse.urlencode({
                "username": ADMIN_USERNAME,
                "password": central_admin_password,
            }).encode()
            status, headers, _ = central_http(
                "POST", "/admin/login", central_login,
                extra_headers=(("Origin", f"https://{admin_host}"),),
                host=admin_host,
                content_type="application/x-www-form-urlencoded",
            )
            assert status == 303
            central_admin_cookie = headers["set-cookie"].split(";", 1)[0]
            admin_headers = (("Cookie", central_admin_cookie),)
            status, _, admin_account_body = central_http(
                "GET", "/admin/account/1", extra_headers=admin_headers,
                host=admin_host,
            )
            assert status == 200 and "数据不完整".encode() in admin_account_body
            status, _, merged_body = central_http(
                "GET", "/admin/account/1/connections",
                extra_headers=admin_headers, host=admin_host,
            )
            assert status == 200 and json.loads(merged_body)["hostnames"] == [
                "a.example", "b.example", "shared.example",
            ]
            assert len(json.loads(merged_body)["connections"]) == 4
            central.runtime.clear_connections("node-a", directory_time, 1)
            try:
                current_account_connections(
                    central_path, central_cfg, 1, central.runtime
                )
                raise AssertionError("missing node snapshot was shown as complete")
            except ConnectionsIncomplete:
                pass
            status, _, incomplete_body = central_http(
                "GET", "/admin/account/1/connections",
                extra_headers=admin_headers, host=admin_host,
            )
            assert status == 503 and json.loads(incomplete_body) == {
                "error": "connections_incomplete"
            }
            with closing(db_connect(central_path)) as db:
                node_b_health = json.loads(db.execute(
                    "SELECT health_json FROM nodes WHERE id = 'node-b'"
                ).fetchone()[0])
                node_b_health["agent"]["checked_at"] = directory_time - 60
                db.execute(
                    "UPDATE nodes SET last_seen_at = ?, health_json = ? "
                    "WHERE id = 'node-b'",
                    (
                        directory_time - 60,
                        json.dumps(node_b_health, separators=(",", ":")),
                    ),
                )
                closed_node = db.execute(
                    """SELECT id, active, enabled, selectable, config_version,
                              last_seen_at, health_json, required_auth_revision
                         FROM nodes WHERE id = 'node-a'"""
                ).fetchone()
                assert closed_node["required_auth_revision"] is None
                assert json.loads(closed_node["health_json"])["agent"][
                    "applied_auth_revision"
                ] == 1
            assert node_availability(
                closed_node, directory_time, False
            )["unavailable_reason"] == "closed"
            available_node = dict(closed_node)
            available_node["selectable"] = 1
            assert node_availability(available_node, directory_time, False) == {
                "available": True,
                "status": "degraded",
                "unavailable_reason": None,
            }
            assert node_availability(
                available_node, directory_time, True
            )["unavailable_reason"] == "maintenance"
            stale_node = {**available_node, "last_seen_at": directory_time - 46}
            assert node_availability(
                stale_node, directory_time, False
            )["unavailable_reason"] == "stale"
            base_health = json.loads(available_node["health_json"])
            for change, reason in (
                ({"agent_version": "0.1.9"}, "agent_unsupported"),
                ({"mode": "shadow", "stats_ok": None}, "shadow"),
                ({"cache_config_version": node_a_version + 1}, "cache_stale"),
                ({"stats_ok": False}, "stats_unavailable"),
            ):
                changed = dict(available_node)
                changed["health_json"] = json.dumps(
                    {"agent": {**base_health["agent"], **change}},
                    separators=(",", ":"),
                )
                assert node_availability(
                    changed, directory_time, False
                )["unavailable_reason"] == reason
            down_node = {**available_node, "health_json": "{}"}
            assert node_availability(
                down_node, directory_time, False
            )["unavailable_reason"] == "down"

            unsupported_health = json.dumps(
                {"agent": {**base_health["agent"], "agent_version": "0.1.9"}},
                separators=(",", ":"),
            )
            with closing(db_connect(central_path)) as db:
                db.execute(
                    "UPDATE nodes SET health_json = ? WHERE id = 'node-a'",
                    (unsupported_health,),
                )
            try:
                node_selectable_set(
                    central_path, "node-a", True, directory_time
                )
                raise AssertionError("unsupported Agent node became selectable")
            except ValueError:
                pass
            with closing(db_connect(central_path)) as db:
                db.execute(
                    "UPDATE nodes SET health_json = ? WHERE id = 'node-a'",
                    (available_node["health_json"],),
                )
            node_selectable_set(
                central_path, "node-a", True, directory_time
            )
            authorization = (
                ("Authorization", f"Bearer {central_directory_session}"),
            )
            assert central_http("GET", "/api/v2/nodes")[0] == 401
            assert central_http(
                "GET", "/api/v2/nodes",
                extra_headers=((
                    "Authorization", f"Bearer {central_expired_session}"
                ),),
            )[0] == 401
            directory_status, _, directory_raw = central_http(
                "GET", "/api/v2/nodes",
                extra_headers=authorization + (("X-Sam-Client-Version", "0.2.3"),),
            )
            directory = json.loads(directory_raw)
            assert directory_status == 200
            status_024, _, directory_raw_024 = central_http(
                "GET", "/api/v2/nodes",
                extra_headers=authorization + (("X-Sam-Client-Version", "0.2.4"),),
            )
            assert status_024 == 200
            assert json.loads(directory_raw_024)["nodes"] == directory["nodes"]
            assert all(set(item) == {
                "node_id", "display_name", "line_description", "accent_token",
                "usage_multiplier_tenths", "default", "selectable",
                "available", "status", "unavailable_reason",
            } for item in directory["nodes"])
            directory_nodes = {
                item["node_id"]: item for item in directory["nodes"]
            }
            assert directory_nodes["node-a"] == {
                "node_id": "node-a",
                "display_name": "Osaka,Japan",
                "line_description": "SoftBank 普通线路",
                "accent_token": "orange",
                "usage_multiplier_tenths": 10,
                "default": False,
                "selectable": True,
                "available": True,
                "status": "degraded",
                "unavailable_reason": None,
            }
            assert directory_nodes["node-b"]["default"] is True
            assert directory_nodes["node-b"]["line_description"] == (
                "CN2 GIA 高速跨国专线 · 4.3× 用量"
            )
            assert directory_nodes["node-b"]["usage_multiplier_tenths"] == 43
            assert directory_nodes["node-b"]["available"] is False
            assert directory_nodes["node-b"]["unavailable_reason"] == "stale"
            assert all(secret not in directory_raw for secret in (
                central_credential_1.encode(), b"server_host", b'"sni"',
                b'"auth"',
            ))

            status, _, profile_raw = central_http(
                "GET", "/api/v2/profile", extra_headers=authorization
            )
            assert status == 200
            assert json.loads(profile_raw)["connection"]["node_id"] == "node-b"
            node_config_body = json.dumps({"node_id": "node-a"}).encode()
            assert central_http(
                "POST", "/api/v2/nodes/config", node_config_body
            )[0] == 401
            invalid_config_body = json.dumps({
                "node_id": "node-a", "extra": True,
            }).encode()
            assert central_http(
                "POST", "/api/v2/nodes/config", invalid_config_body,
                authorization,
            )[0] == 400
            unknown_config_body = json.dumps(
                {"node_id": "unknown-node"}
            ).encode()
            status, _, raw = central_http(
                "POST", "/api/v2/nodes/config", unknown_config_body,
                authorization,
            )
            assert status == 409 and json.loads(raw) == {
                "error": "node_unavailable"
            }
            status, _, config_raw = central_http(
                "POST", "/api/v2/nodes/config", node_config_body,
                authorization,
            )
            config_result = json.loads(config_raw)
            assert status == 200 and set(config_result) == {"connection"}
            assert config_result["connection"] == {
                "node_id": "node-a",
                "server": "192.0.2.10:17729-17749",
                "tls": {"sni": "a.example.test"},
                "config_version": node_a_version,
            }
            assert all(secret not in config_raw for secret in (
                central_credential_1.encode(), central_credential_2.encode(),
                b'"auth"',
            ))
            with closing(db_connect(central_path)) as db:
                assert db.execute(
                    "SELECT last_node_id FROM devices WHERE id = ?",
                    (central_device_1,),
                ).fetchone()[0] == "node-a"
                assert db.execute(
                    "SELECT last_node_id FROM devices WHERE id = ?",
                    (central_device_2,),
                ).fetchone()[0] != "node-a"

            node_selectable_set(
                central_path, "node-a", False, directory_time + 1
            )
            status, _, closed_raw = central_http(
                "GET", "/api/v2/nodes", extra_headers=authorization
            )
            closed_directory = {
                item["node_id"]: item
                for item in json.loads(closed_raw)["nodes"]
            }
            assert status == 200
            assert closed_directory["node-a"]["unavailable_reason"] == "closed"
            status, _, raw = central_http(
                "POST", "/api/v2/nodes/config", node_config_body,
                authorization,
            )
            assert status == 409 and json.loads(raw) == {
                "error": "node_unavailable"
            }
            node_selectable_set(
                central_path, "node-a", True, directory_time + 2
            )

            with closing(db_connect(central_path)) as db:
                set_meta(db, MAINTENANCE_META, 1)
            try:
                status, _, maintenance_raw = central_http(
                    "GET", "/api/v2/nodes", extra_headers=authorization
                )
                maintenance_directory = {
                    item["node_id"]: item
                    for item in json.loads(maintenance_raw)["nodes"]
                }
                assert status == 200
                assert maintenance_directory["node-a"][
                    "unavailable_reason"
                ] == "maintenance"
                status, _, raw = central_http(
                    "POST", "/api/v2/nodes/config", node_config_body,
                    authorization,
                )
                assert status == 409 and json.loads(raw) == {
                    "error": "node_unavailable"
                }
            finally:
                with closing(db_connect(central_path)) as db:
                    set_meta(db, MAINTENANCE_META, 0)

            shadow_agent = {
                **base_health["agent"], "mode": "shadow", "stats_ok": None,
                "last_report_at": None,
            }
            with closing(db_connect(central_path)) as db:
                db.execute(
                    """UPDATE nodes SET health_status = 'degraded', health_json = ?
                         WHERE id = 'node-a'""",
                    (json.dumps(
                        {"agent": shadow_agent}, separators=(",", ":")
                    ),),
                )
            status, _, shadow_raw = central_http(
                "GET", "/api/v2/nodes", extra_headers=authorization
            )
            shadow_directory = {
                item["node_id"]: item
                for item in json.loads(shadow_raw)["nodes"]
            }
            assert status == 200
            assert shadow_directory["node-a"]["unavailable_reason"] == "shadow"
            assert central_http(
                "POST", "/api/v2/nodes/config", node_config_body,
                authorization,
            )[0] == 409
            with closing(db_connect(central_path)) as db:
                db.execute(
                    """UPDATE nodes SET health_status = 'degraded', health_json = ?
                         WHERE id = 'node-a'""",
                    (json.dumps(
                        {"agent": base_health["agent"]}, separators=(",", ":")
                    ),),
                )
        finally:
            central.shutdown()
            central.server_close()
            central_thread.join()

        try:
            central_server({
                **central_cfg,
                "download_apk": os.path.join(tmp, "missing.apk"),
                "download_source": os.path.join(tmp, "missing-source.zip"),
            })
            raise AssertionError("missing release artifacts were accepted")
        except ValueError:
            pass

        bad_index_path = os.path.join(tmp, "bad-account-uid-index.db")
        migrate_db(bad_index_path)
        with closing(db_connect(bad_index_path)) as db:
            db.execute("DROP INDEX accounts_account_uid")
            db.execute(
                "CREATE UNIQUE INDEX accounts_account_uid ON accounts(tag)"
            )
        try:
            migrate_db(bad_index_path)
            raise AssertionError("invalid account UID index was accepted")
        except sqlite3.IntegrityError:
            pass

        bad_node_path = os.path.join(tmp, "bad-node-auth-stage.db")
        migrate_db(bad_node_path)
        with closing(db_connect(bad_node_path)) as db:
            db.execute("DROP TRIGGER nodes_valid_state_insert")
            db.execute("DROP TRIGGER nodes_valid_state_update")
            db.execute(
                """INSERT INTO nodes
                       (id, display_name, server_host, port_start, port_end, sni,
                        priority, active, enabled, selectable, config_version,
                        key_ref, required_auth_revision)
                     VALUES ('bad-stage', 'Bad stage', '192.0.2.50', 17729,
                             17749, 'bad.example.test', 1, 0, 0, 0, 1,
                             '/tmp/bad-stage.key', 1)"""
            )
        try:
            migrate_db(bad_node_path)
            raise AssertionError("invalid node authentication stage was accepted")
        except sqlite3.IntegrityError:
            pass

        delete_path = os.path.join(tmp, "account-delete.db")
        migrate_db(delete_path)
        delete_time = 1_900_000_000
        account_add(delete_path, "delete-me", delete_time - 3)
        account_add(delete_path, "delete-me", delete_time - 3)
        with closing(db_connect(delete_path)) as db:
            delete_account = db.execute(
                "SELECT id, account_uid FROM accounts WHERE name = 'delete-me'"
            ).fetchone()
            delete_account_id = delete_account["id"]
            delete_account_uid = delete_account["account_uid"]
            assert re.fullmatch(r"[0-9a-f]{32}", delete_account_uid)
            assert auth_revision(db) == 1
        try:
            account_delete(
                delete_path, delete_account_id, delete_account_uid,
                timestamp=delete_time - 3,
            )
            raise AssertionError("enabled account was deleted")
        except ValueError:
            pass
        account_disable(delete_path, "delete-me", delete_time - 2)
        with closing(db_connect(delete_path)) as db:
            disabled = db.execute(
                """SELECT enabled, disabled_at, disabled_revision
                     FROM accounts WHERE id = ?""",
                (delete_account_id,),
            ).fetchone()
            assert tuple(disabled) == (0, delete_time - 2, 2)
            assert auth_revision(db) == 2
        account_add(delete_path, "delete-me", delete_time - 1)
        with closing(db_connect(delete_path)) as db:
            reenabled = db.execute(
                """SELECT enabled, disabled_at, disabled_revision, account_uid
                     FROM accounts WHERE id = ?""",
                (delete_account_id,),
            ).fetchone()
            assert tuple(reenabled) == (1, None, None, delete_account_uid)
            assert auth_revision(db) == 3
        account_disable(delete_path, "delete-me", delete_time)
        with closing(db_connect(delete_path)) as db:
            disabled_revision = db.execute(
                "SELECT disabled_revision FROM accounts WHERE id = ?",
                (delete_account_id,),
            ).fetchone()[0]
            assert disabled_revision == 4 and auth_revision(db) == 4

            agent = {
                "checked_at": delete_time,
                "agent_version": "0.2.0",
                "mode": "shadow",
                "auth_ok": True,
                "auth_latency_ms": 1,
                "cache_ok": True,
                "cache_age_seconds": 0,
                "cache_config_version": 1,
                "stats_ok": None,
                "last_sync_at": delete_time,
                "last_report_at": None,
            }
            db.execute(
                """INSERT INTO nodes
                       (id, display_name, server_host, port_start, port_end, sni,
                        priority, active, enabled, selectable, config_version,
                        key_ref, last_seen_at, health_json)
                     VALUES ('delete-node', 'Delete confirmation', '192.0.2.100',
                             17729, 17749, 'delete.example.test', 1, 0, 1, 0,
                             1, '/tmp/delete-node.key', ?, ?)""",
                (
                    delete_time,
                    json.dumps({"agent": agent}, separators=(",", ":")),
                ),
            )
            db.execute(
                """INSERT INTO nodes
                       (id, display_name, server_host, port_start, port_end, sni,
                        priority, active, enabled, selectable, config_version,
                        key_ref)
                     VALUES ('retired-node', 'Retired node', '192.0.2.101',
                             17729, 17749, 'retired.example.test', 2, 0, 0, 0,
                             1, '/tmp/retired-node.key')"""
            )
            account = db.execute(
                "SELECT enabled, disabled_revision FROM accounts WHERE id = ?",
                (delete_account_id,),
            ).fetchone()
            blocked_readiness = account_delete_readiness(
                db, account, delete_time
            )
            assert not blocked_readiness["ready"]
            confirmed_agent = {**agent, "applied_auth_revision": disabled_revision}
            assert node_auth_confirmation(
                delete_time, confirmed_agent, disabled_revision,
                disabled_revision, delete_time,
            )[0]
            assert not node_auth_confirmation(
                delete_time - 46, confirmed_agent, disabled_revision,
                disabled_revision, delete_time,
            )[0]
            assert not node_auth_confirmation(
                delete_time, {**confirmed_agent, "cache_ok": False},
                disabled_revision, disabled_revision, delete_time,
            )[0]
            assert not node_auth_confirmation(
                delete_time,
                {**confirmed_agent,
                 "applied_auth_revision": disabled_revision + 1},
                disabled_revision, disabled_revision, delete_time,
            )[0]
            db.execute(
                "UPDATE nodes SET health_json = ? WHERE id = 'delete-node'",
                (json.dumps(
                    {"agent": confirmed_agent}, separators=(",", ":")
                ),),
            )
            readiness = account_delete_readiness(db, account, delete_time)
            assert readiness["ready"] and len(readiness["nodes"]) == 1
            future_agent = {
                **confirmed_agent,
                "applied_auth_revision": disabled_revision + 1,
            }
            db.execute(
                "UPDATE nodes SET health_json = ? WHERE id = 'delete-node'",
                (json.dumps(
                    {"agent": future_agent}, separators=(",", ":")
                ),),
            )
            assert not account_delete_readiness(
                db, account, delete_time
            )["ready"]
            db.execute(
                "UPDATE nodes SET health_json = ? WHERE id = 'delete-node'",
                (json.dumps(
                    {"agent": confirmed_agent}, separators=(",", ":")
                ),),
            )
            future_heartbeat = {
                "checked_at": delete_time,
                "agent_version": "0.2.0",
                "mode": "shadow",
                "auth": {"ok": True, "latency_ms": 1},
                "cache": {
                    "ok": True, "age_seconds": 0, "config_version": 1,
                },
                "stats": {"ok": None},
                "last_sync_at": delete_time,
                "last_report_at": None,
                "connections": None,
                "applied_auth_revision": disabled_revision + 1,
            }
            future_response = process_node_event(
                delete_path, "delete-node", "future_revision_01", 1,
                "POST", "/internal/v1/heartbeat",
                json.dumps(
                    future_heartbeat, separators=(",", ":")
                ).encode(),
                b"future", "/tmp/delete-node.key", delete_time,
                NodeRuntimeState(),
            )
            assert future_response[:2] == (
                400, b'{"error":"invalid request"}'
            )

            delete_device = "delete_device_0001"
            delete_credential_hash = secret_hash("delete-credential")
            db.execute(
                """INSERT INTO devices
                       (id, account_id, platform, credential_hash, activated_at)
                     VALUES (?, ?, 'windows', ?, ?)""",
                (
                    delete_device, delete_account_id, delete_credential_hash,
                    delete_time,
                ),
            )
            db.execute(
                """INSERT INTO activation_codes
                       (code_hash, account_id, quota_bytes, expires_at,
                        used_at, device_id)
                     VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    secret_hash("delete-code"), delete_account_id,
                    DEFAULT_QUOTA_BYTES, delete_time + 3600, delete_time,
                    delete_device,
                ),
            )
            db.execute(
                """INSERT INTO account_sessions
                       (token_hash, account_id, device_id, created_at, expires_at)
                     VALUES (?, ?, ?, ?, ?)""",
                (
                    hashlib.sha256(b"delete-session").digest(),
                    delete_account_id, delete_device, delete_time,
                    delete_time + 3600,
                ),
            )
            db.execute(
                "INSERT INTO migration_codes VALUES (?, ?, ?, NULL)",
                (
                    hashlib.sha256(b"delete-migration").digest(),
                    delete_account_id, delete_time + 3600,
                ),
            )
            db.execute(
                "INSERT INTO legacy_stats_baseline VALUES (?, 1, 2)",
                (delete_device,),
            )
            db.execute(
                "INSERT INTO domain_observations VALUES (?, ?, '', 'delete.example', 5)",
                (delete_account_id, delete_time - delete_time % 300),
            )
            old_sample = hourly_keep_from(delete_time) - 3600
            _record_stats(
                db,
                {delete_device: {"tx": 5, "rx": 7}},
                {delete_device: 1},
                old_sample,
                60,
                delete_time,
            )
            assert not db.execute(
                "SELECT 1 FROM usage_hourly WHERE device_id = ? AND hour = ?",
                (delete_device, old_sample),
            ).fetchone()
            assert tuple(db.execute(
                "SELECT tx, rx FROM usage_monthly WHERE account_id = ?",
                (delete_account_id,),
            ).fetchone()) == (5, 7)
            keep_from = hourly_keep_from(delete_time)
            audit_hour = delete_time - delete_time % 3600
            db.executemany(
                """INSERT INTO usage_hourly
                       (device_id, hour, tx, rx, online_seconds)
                     VALUES (?, ?, ?, ?, ?)""",
                (
                    (delete_device, keep_from - 3600, 1, 2, 3),
                    (delete_device, keep_from, 1, 2, 3),
                    (delete_device, audit_hour, 0, 0, 60),
                ),
            )
            snapshot_request = b"{}"
            db.execute(
                """INSERT INTO node_events
                       (node_id, instance_id, sequence, method, path, body_hash,
                        received_at, response_status, response_body)
                     VALUES ('delete-node', 'delete_instance_01', 1, 'POST',
                             '/internal/v1/auth/snapshot', ?, ?, 200, ?)""",
                (
                    hashlib.sha256(snapshot_request).digest(), delete_time,
                    delete_credential_hash.hex().encode(),
                ),
            )

        cleanup_retained_data(delete_path, delete_time)
        with closing(db_connect(delete_path)) as db:
            assert [row[0] for row in db.execute(
                "SELECT hour FROM usage_hourly ORDER BY hour"
            )] == [hourly_keep_from(delete_time), audit_hour]
        detail = admin_account_detail(
            delete_path, delete_account_id, delete_time
        )
        assert detail["hourly"] == [{
            "hour": hourly_keep_from(delete_time),
            "node_id": "",
            "node_name": "未知 / 历史数据",
            "tx": 1,
            "rx": 2,
            "online_seconds": 3,
        }]
        for audit_time in (audit_hour, audit_hour + 1800):
            audit_rows = admin_account_detail(
                delete_path, delete_account_id, audit_time
            )["hourly"]
            assert audit_rows == detail["hourly"]
        assert detail["deletion"]["ready"]
        ready_page = admin_account_page(detail, "delete-csrf").decode("utf-8")
        empty_page = admin_account_page(
            {**detail, "hourly": []}, "delete-csrf"
        ).decode("utf-8")
        blocked_page = admin_account_page(
            {**detail, "deletion": blocked_readiness}, "delete-csrf"
        ).decode("utf-8")
        assert '<th>固定时间段</th>' in ready_page
        assert format_hour_range(hourly_keep_from(delete_time)) in ready_page
        assert format_hour_range(audit_hour) not in ready_page
        assert empty_page.count("最近 48 小时没有流量记录") == 1
        assert '<td colspan="5" class="empty">' in empty_page
        assert '<span class="account-tag">#' in ready_page
        assert (
            '<button class="danger" type="submit">永久删除账号</button>'
            in ready_page
        )
        assert (
            '<button class="danger" type="submit" disabled '
            'aria-disabled="true">永久删除账号</button>' in blocked_page
        )
        assert "192.0.2.100" not in ready_page
        assert format_audit_duration(360061) == "100:01:01"
        assert re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2} (?P<hour>[0-9]{2}):00:00–"
            r"(?P=hour):59:59 UTC\+8",
            format_hour_range(hourly_keep_from(delete_time)),
        )
        with closing(db_connect(delete_path)) as db:
            revision_before_rejected_delete = auth_revision(db)
        for invalid_uid in (
            "0" * 31, "0" * 33, "g" * 32, "é" * 32,
        ):
            try:
                account_delete(
                    delete_path, delete_account_id, invalid_uid,
                    timestamp=delete_time,
                )
                raise AssertionError("invalid account uid was accepted")
            except ValueError:
                pass
        try:
            account_delete(
                delete_path, delete_account_id, "0" * 32,
                timestamp=delete_time,
            )
            raise AssertionError("stale account uid was accepted")
        except ValueError:
            pass
        with closing(db_connect(delete_path)) as db:
            assert auth_revision(db) == revision_before_rejected_delete
            assert db.execute(
                "SELECT 1 FROM accounts WHERE id = ?", (delete_account_id,)
            ).fetchone()
            db.execute(
                """CREATE TRIGGER abort_delete_device
                     BEFORE DELETE ON devices BEGIN
                       SELECT RAISE(ABORT, 'test delete failure');
                     END"""
            )
        try:
            account_delete(
                delete_path, delete_account_id, delete_account_uid,
                timestamp=delete_time,
            )
            raise AssertionError("partial account delete committed")
        except sqlite3.IntegrityError:
            pass
        with closing(db_connect(delete_path)) as db:
            assert auth_revision(db) == revision_before_rejected_delete
            assert db.execute(
                "SELECT COUNT(*) FROM devices WHERE account_id = ?",
                (delete_account_id,),
            ).fetchone()[0] == 1
            assert db.execute(
                """SELECT response_status FROM node_events
                     WHERE node_id = 'delete-node' AND sequence = 1
                       AND path = '/internal/v1/auth/snapshot'"""
            ).fetchone()[0] == 200
            db.execute("DROP TRIGGER abort_delete_device")

        delete_runtime = NodeRuntimeState()
        old_connections = {delete_device: ("delete.example",)}
        delete_runtime.update_connections(
            "delete-node", delete_time, old_connections, delete_time,
            disabled_revision,
        )
        late_callback = lambda: delete_runtime.update_connections(
            "delete-node", delete_time + 100, old_connections,
            delete_time + 100, disabled_revision,
        )
        late_clear = lambda: delete_runtime.clear_connections(
            "delete-node", delete_time + 100, disabled_revision
        )
        assert account_delete(
            delete_path, delete_account_id, delete_account_uid,
            delete_runtime, delete_time,
        ) == {"account_id": delete_account_id, "auth_revision": 5}
        late_callback()
        with delete_runtime.lock:
            assert delete_device not in delete_runtime.connections[
                "delete-node"
            ]["devices"]
        replacement_connections = {delete_device: ("replacement.example",)}
        delete_runtime.update_connections(
            "delete-node", delete_time + 2, replacement_connections,
            delete_time + 2, 5,
        )
        late_callback()
        late_clear()
        with delete_runtime.lock:
            assert delete_runtime.connections["delete-node"]["devices"] == (
                replacement_connections
            )
        window_runtime = NodeRuntimeState()
        window_runtime.update_connections(
            "delete-node", delete_time, old_connections, delete_time,
            disabled_revision,
        )
        window_runtime.update_connections(
            "delete-node", delete_time + 1, replacement_connections,
            delete_time + 1, 5,
        )
        window_runtime.forget_devices([delete_device], 5)
        with window_runtime.lock:
            assert window_runtime.connections["delete-node"]["devices"] == (
                replacement_connections
            )
        with closing(db_connect(delete_path)) as db:
            for table in (
                "accounts", "devices", "activation_codes", "usage_hourly",
                "usage_hourly_nodes", "usage_monthly", "legacy_stats_baseline",
                "domain_observations", "account_sessions", "migration_codes",
            ):
                assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
            replay = db.execute(
                """SELECT node_id, instance_id, sequence, method, path,
                          body_hash, received_at, response_status, response_body
                     FROM node_events
                    WHERE node_id = 'delete-node'
                      AND path = '/internal/v1/auth/snapshot'"""
            ).fetchone()
            assert tuple(replay) == (
                "delete-node", "delete_instance_01", 1, "POST",
                "/internal/v1/auth/snapshot",
                hashlib.sha256(snapshot_request).digest(), delete_time,
                409, b'{"error":"snapshot_superseded"}',
            )
            assert auth_revision(db) == 5
        replay_response = process_node_event(
            delete_path, "delete-node", "delete_instance_01", 1, "POST",
            "/internal/v1/auth/snapshot", b"{}", b"retry",
            "/tmp/delete-node.key", delete_time + 1, delete_runtime,
        )
        assert replay_response[:2] == (
            409, b'{"error":"snapshot_superseded"}'
        )
        try:
            process_node_event(
                delete_path, "delete-node", "delete_instance_01", 1,
                "POST", "/internal/v1/auth/snapshot", b'{"changed":true}',
                b"conflict", "/tmp/delete-node.key", delete_time + 1,
                delete_runtime,
            )
            raise AssertionError("changed replay body was accepted")
        except NodeConflict:
            pass
        new_snapshot = process_node_event(
            delete_path, "delete-node", "delete_instance_01", 2, "POST",
            "/internal/v1/auth/snapshot", b"{}", b"new",
            "/tmp/delete-node.key", delete_time + 1, delete_runtime,
        )
        assert new_snapshot[0] == 200
        assert json.loads(new_snapshot[1])["auth_revision"] == 5
        assert delete_device.encode() not in new_snapshot[1]

        account_add(delete_path, "replacement", delete_time + 2)
        with closing(db_connect(delete_path)) as db:
            replacement = db.execute(
                "SELECT id, account_uid FROM accounts WHERE name = 'replacement'"
            ).fetchone()
            assert replacement["id"] == delete_account_id
            assert replacement["account_uid"] != delete_account_uid
            db.execute(
                """INSERT INTO devices
                       (id, account_id, platform, credential_hash, activated_at)
                     VALUES (?, ?, 'windows', ?, ?)""",
                (
                    delete_device, replacement["id"],
                    secret_hash("replacement-credential"), delete_time + 2,
                ),
            )
        old_cache_heartbeat = {
            "checked_at": delete_time + 2,
            "agent_version": "0.2.0",
            "mode": "active",
            "auth": {"ok": True, "latency_ms": 1},
            "cache": {"ok": True, "age_seconds": 0, "config_version": 1},
            "stats": {"ok": True},
            "last_sync_at": delete_time + 2,
            "last_report_at": delete_time + 2,
            "connections": {
                "observed_at": delete_time + 2,
                "devices": {delete_device: ["stale.example"]},
            },
            "applied_auth_revision": disabled_revision,
        }
        old_cache_body = json.dumps(
            old_cache_heartbeat, separators=(",", ":")
        ).encode()
        restarted_runtime = NodeRuntimeState()
        assert process_node_event(
            delete_path, "delete-node", "old_cache_reuse_01", 1,
            "POST", "/internal/v1/heartbeat", old_cache_body,
            b"old-cache", "/tmp/delete-node.key", delete_time + 2,
            restarted_runtime,
        )[0] == 200
        missing_revision = dict(old_cache_heartbeat)
        missing_revision.pop("applied_auth_revision")
        assert process_node_event(
            delete_path, "delete-node", "old_agent_reuse_01", 1,
            "POST", "/internal/v1/heartbeat",
            json.dumps(missing_revision, separators=(",", ":")).encode(),
            b"old-agent", "/tmp/delete-node.key", delete_time + 2,
            restarted_runtime,
        )[0] == 200
        with restarted_runtime.lock:
            assert restarted_runtime.connections == {}
        fresh_connections = {delete_device: ["fresh.example"]}
        fresh_heartbeat = {
            **old_cache_heartbeat,
            "checked_at": delete_time + 3,
            "last_sync_at": delete_time + 3,
            "last_report_at": delete_time + 3,
            "connections": {
                "observed_at": delete_time + 3,
                "devices": fresh_connections,
            },
            "applied_auth_revision": 5,
        }
        assert process_node_event(
            delete_path, "delete-node", "fresh_cache_reuse_01", 1,
            "POST", "/internal/v1/heartbeat",
            json.dumps(fresh_heartbeat, separators=(",", ":")).encode(),
            b"fresh-cache", "/tmp/delete-node.key", delete_time + 3,
            restarted_runtime,
        )[0] == 200
        with restarted_runtime.lock:
            assert restarted_runtime.connections["delete-node"]["devices"] == {
                delete_device: ("fresh.example",)
            }
        account_disable(delete_path, "replacement", delete_time + 3)
        try:
            account_delete(
                delete_path, delete_account_id, delete_account_uid,
                timestamp=delete_time + 3,
            )
            raise AssertionError("reused numeric id accepted an old uid")
        except ValueError:
            pass
        with closing(db_connect(delete_path)) as db:
            assert db.execute(
                "SELECT account_uid FROM accounts WHERE id = ?", (delete_account_id,)
            ).fetchone()[0] == replacement["account_uid"]

        device_revoke(db_path, request["device_id"])
        assert record_stats(
            db_path, {}, {request["device_id"]: 1}, timestamp=1_800_000_012
        ) == [request["device_id"]]
        assert authenticate(db_path, credential, 1_800_000_004) is None
        try:
            profile(db_path, credential, 1_800_000_005)
            raise AssertionError("revoked credential returned a profile")
        except ActivationError:
            pass
        try:
            subscription_info(db_path, credential, 1_800_000_005)
            raise AssertionError("revoked credential returned a subscription")
        except ActivationError:
            pass
    print("self-test: OK")


def build_parser():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="/etc/hysteria-control/config.json")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve")
    sub.add_parser("central-serve")
    sub.add_parser("init")
    sub.add_parser("admin-password-reset")
    add = sub.add_parser("account-add")
    add.add_argument("name")
    disable = sub.add_parser("account-disable")
    disable.add_argument("name")
    code = sub.add_parser("code-create")
    code.add_argument("--ttl-hours", type=int, default=24, choices=range(1, 169))
    code.add_argument("--quota-gb", type=int, default=200)
    imported = sub.add_parser("credential-import")
    imported.add_argument("account")
    imported.add_argument("device_id")
    imported.add_argument("platform")
    devices = sub.add_parser("devices")
    devices.add_argument("account", nargs="?")
    revoke = sub.add_parser("device-revoke")
    revoke.add_argument("device_id")
    client_minimum = sub.add_parser("client-version-min")
    client_minimum.add_argument("platform", choices=tuple(MINIMUM_CLIENT_VERSION_META))
    client_minimum.add_argument("version")
    register = sub.add_parser("node-register")
    register.add_argument("node_id")
    register.add_argument("display_name")
    register.add_argument("server_host")
    register.add_argument("port_start", type=int)
    register.add_argument("port_end", type=int)
    register.add_argument("sni")
    register.add_argument("--priority", type=int, default=100)
    register.add_argument("--active", action="store_true")
    register.add_argument("--key-file")
    node_config = sub.add_parser("node-config-set")
    node_config.add_argument("node_id")
    node_config.add_argument("server_host")
    node_config.add_argument("port_start", type=int)
    node_config.add_argument("port_end", type=int)
    node_config.add_argument("sni")
    node_config.add_argument("--priority", type=int, default=100)
    active = node_config.add_mutually_exclusive_group()
    active.add_argument("--active", dest="active", action="store_const", const=True)
    active.add_argument("--inactive", dest="active", action="store_const", const=False)
    node_metadata = sub.add_parser("node-metadata-set")
    node_metadata.add_argument("node_id")
    node_metadata.add_argument("display_name")
    node_metadata.add_argument("line_description")
    node_metadata.add_argument("accent_token")
    node_rate = sub.add_parser("node-rate-add")
    node_rate.add_argument("node_id")
    node_rate.add_argument("multiplier")
    node_rate.add_argument("effective_at")
    node_rate_cancel_parser = sub.add_parser("node-rate-cancel")
    node_rate_cancel_parser.add_argument("node_id")
    node_rate_cancel_parser.add_argument("effective_at")
    node_disable_parser = sub.add_parser("node-disable")
    node_disable_parser.add_argument("node_id")
    probe_reset = sub.add_parser("node-probe-reset")
    probe_reset.add_argument("node_id")
    probe_reset.add_argument("output")
    maintenance = sub.add_parser("maintenance")
    maintenance.add_argument("action", choices=("on", "off", "status"))
    maintenance.add_argument("--migration-source")
    sub.add_parser("stats-checkpoint")
    sub.add_parser("status")
    sub.add_parser("retention")
    sub.add_parser("self-test")
    return parser


def main():
    args = build_parser().parse_args()
    if args.command == "self-test":
        self_test()
        return
    if args.command == "serve":
        cfg = load_config(args.config)
    elif args.command == "central-serve":
        cfg = load_config(
            args.config,
            {
                "db", "master_key", "central_listen", "central_port",
                "api_host", "admin_host", "download_host", "admin_origin",
                "node_key_dir", "server", "sni", "download_apk",
                "download_apk_sha256", "download_source",
                "download_source_sha256", "download_windows",
                "download_windows_sha256", "download_version",
            },
        )
    elif args.command == "stats-checkpoint":
        cfg = load_config(args.config, {"db", "stats_url", "stats_secret"})
    else:
        cfg = load_config(args.config, {"db"})
    if args.command == "serve":
        serve(cfg)
    elif args.command == "central-serve":
        central_serve(cfg)
    elif args.command == "init":
        password = init_db(cfg["db"])
        if password:
            print(f"initial admin password: {password}")
    elif args.command == "admin-password-reset":
        print(f"new admin password: {reset_admin_password(cfg['db'])}")
    elif args.command == "account-add":
        account_add(cfg["db"], args.name)
    elif args.command == "account-disable":
        account_disable(cfg["db"], args.name)
    elif args.command == "code-create":
        if not 1 <= args.quota_gb <= 10240:
            raise SystemExit("--quota-gb must be between 1 and 10240")
        print(code_create(cfg["db"], args.ttl_hours, args.quota_gb * 1024 ** 3))
    elif args.command == "credential-import":
        credential = sys.stdin.read().strip()
        credential_import(cfg["db"], args.account, args.device_id, args.platform, credential)
    elif args.command == "devices":
        print_devices(cfg["db"], args.account)
    elif args.command == "status":
        print_devices(cfg["db"])
    elif args.command == "retention":
        cleanup_retained_data(cfg["db"])
    elif args.command == "device-revoke":
        device_revoke(cfg["db"], args.device_id)
    elif args.command == "client-version-min":
        try:
            version = minimum_client_version_set(
                cfg["db"], args.platform, args.version
            )
        except ValueError as error:
            raise SystemExit(str(error)) from None
        print(f"{args.platform} minimum client version: {version}")
    elif args.command == "node-register":
        try:
            key_dir = validate_node_key_dir(cfg.get("node_key_dir"))
        except (OSError, ValueError):
            raise SystemExit("node_key_dir is required")
        key_ref = args.key_file or os.path.join(key_dir, f"{args.node_id}.key")
        created_key = args.key_file is None
        if created_key:
            write_node_key(key_ref, key_dir, sys.stdin.read().strip())
        try:
            node_register(
                cfg["db"], key_dir, args.node_id, args.display_name,
                args.server_host, args.port_start, args.port_end, args.sni,
                key_ref, args.priority, args.active,
            )
        except Exception:
            if created_key:
                try:
                    os.unlink(key_ref)
                except OSError:
                    pass
            raise
    elif args.command == "node-config-set":
        node_config_set(
            cfg["db"], args.node_id, args.server_host, args.port_start,
            args.port_end, args.sni, args.priority, args.active,
        )
    elif args.command == "node-metadata-set":
        node_metadata_set(
            cfg["db"], args.node_id, args.display_name,
            args.line_description, args.accent_token,
        )
    elif args.command == "node-rate-add":
        node_rate_add(
            cfg["db"], args.node_id, parse_usage_multiplier(args.multiplier),
            parse_cn_datetime(args.effective_at),
        )
    elif args.command == "node-rate-cancel":
        node_rate_cancel(
            cfg["db"], args.node_id, parse_cn_datetime(args.effective_at)
        )
    elif args.command == "node-disable":
        node_disable(cfg["db"], args.node_id)
    elif args.command == "node-probe-reset":
        path, _, _ = reset_node_probe_to_file(cfg["db"], args.node_id, args.output)
        print(f"new node probe configuration written to: {path}")
    elif args.command == "maintenance":
        if args.migration_source and args.action != "on":
            raise SystemExit("--migration-source requires maintenance on")
        if args.action != "status":
            maintenance_set(
                cfg["db"], args.action == "on", args.migration_source
            )
        with closing(db_connect(cfg["db"])) as db:
            print(json.dumps(
                {
                    "maintenance": maintenance_enabled(db),
                    "migration_source_sha256": migration_source_sha256(db),
                },
                separators=(",", ":"),
            ))
    elif args.command == "stats-checkpoint":
        print(json.dumps(stats_checkpoint(cfg), separators=(",", ":"), sort_keys=True))


if __name__ == "__main__":
    main()
