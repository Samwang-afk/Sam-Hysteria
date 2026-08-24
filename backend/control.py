#!/usr/bin/env python3
import argparse
import base64
import datetime
import hashlib
import hmac
import http.server
import json
import os
import re
import secrets
import sqlite3
import ssl
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing


ACCOUNT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
PLATFORMS = {"windows", "android", "ios", "macos"}
MAX_BODY = 4096
DEFAULT_QUOTA_BYTES = 200 * 1024 ** 3
OWNER_QUOTA_BYTES = 2 * 1024 ** 4
OWNER_ACCOUNT = ("sammod", "6738")
THIRD_PARTY_PORT = 17744
SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS accounts (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  tag TEXT NOT NULL UNIQUE CHECK (length(tag) = 4),
  quota_bytes INTEGER NOT NULL CHECK (quota_bytes > 0),
  enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS devices (
  id TEXT PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  platform TEXT NOT NULL,
  credential_hash BLOB NOT NULL UNIQUE,
  enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
  activated_at INTEGER NOT NULL,
  last_seen_at INTEGER
);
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
CREATE TABLE IF NOT EXISTS usage_monthly (
  account_id INTEGER NOT NULL REFERENCES accounts(id),
  period_start INTEGER NOT NULL,
  tx INTEGER NOT NULL DEFAULT 0,
  rx INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (account_id, period_start)
);
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
"""


class ActivationError(Exception):
    pass


def now_ts():
    return int(time.time())


def secret_hash(value):
    return hashlib.sha256(value.encode("utf-8")).digest()


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def db_connect(path):
    db = sqlite3.connect(path, timeout=5, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA busy_timeout=5000")
    return db


def table_columns(db, table):
    return {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}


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


def migrate_db(path):
    db = db_connect(path)
    try:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='accounts'").fetchone():
            db.executescript(SCHEMA)
            apply_quota_policy(db)
            return
        account_columns = table_columns(db, "accounts")
        code_columns = table_columns(db, "activation_codes")
        if {"tag", "quota_bytes"}.issubset(account_columns) and "quota_bytes" in code_columns:
            db.executescript(SCHEMA)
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
                 created_at INTEGER NOT NULL
               )"""
        )
        for index, row in enumerate(accounts):
            db.execute(
                "INSERT INTO accounts_new VALUES (?, ?, ?, ?, ?, ?)",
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
        db.commit()
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(SCHEMA)
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise sqlite3.IntegrityError("migration produced invalid foreign keys")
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


def load_config(path):
    with open(path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    required = {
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
    if not isinstance(account_name, str) or not ACCOUNT_RE.fullmatch(account_name):
        raise ActivationError
    if not isinstance(code, str) or not TOKEN_RE.fullmatch(code):
        raise ActivationError
    if not isinstance(device_id, str) or not TOKEN_RE.fullmatch(device_id):
        raise ActivationError
    if platform not in PLATFORMS:
        raise ActivationError
    return account_name, code, device_id, platform


def allocate_tag(db):
    for _ in range(100):
        tag = f"{secrets.randbelow(10_000):04d}"
        if not db.execute("SELECT 1 FROM accounts WHERE tag = ?", (tag,)).fetchone():
            return tag
    raise sqlite3.IntegrityError("unable to allocate account tag")


def month_bounds(timestamp):
    current = datetime.datetime.fromtimestamp(timestamp, datetime.timezone.utc)
    start = current.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if start.month == 12:
        end = start.replace(year=start.year + 1, month=1)
    else:
        end = start.replace(month=start.month + 1)
    return int(start.timestamp()), int(end.timestamp())


def account_payload(db, account_id, timestamp):
    row = db.execute(
        "SELECT name, tag, quota_bytes FROM accounts WHERE id = ? AND enabled = 1",
        (account_id,),
    ).fetchone()
    if not row:
        raise ActivationError
    period_start, period_end = month_bounds(timestamp)
    usage = db.execute(
        "SELECT tx, rx FROM usage_monthly WHERE account_id = ? AND period_start = ?",
        (account_id, period_start),
    ).fetchone()
    used = 0 if not usage else usage["tx"] + usage["rx"]
    return {
        "account": {
            "name": row["name"],
            "tag": row["tag"],
            "display_name": f"{row['name']} #{row['tag']}",
        },
        "subscription": {
            "used_bytes": used,
            "quota_bytes": row["quota_bytes"],
            "period_start": datetime.datetime.fromtimestamp(
                period_start, datetime.timezone.utc
            ).isoformat().replace("+00:00", "Z"),
            "period_end": datetime.datetime.fromtimestamp(
                period_end, datetime.timezone.utc
            ).isoformat().replace("+00:00", "Z"),
        },
    }


def subscription_info(db_path, credential, timestamp=None):
    if not isinstance(credential, str) or not 1 <= len(credential) <= 512:
        raise ActivationError
    timestamp = now_ts() if timestamp is None else timestamp
    period_start, period_end = month_bounds(timestamp)
    with closing(db_connect(db_path)) as db:
        row = db.execute(
            """SELECT a.quota_bytes, COALESCE(u.tx, 0) AS tx, COALESCE(u.rx, 0) AS rx
                 FROM devices d
                 JOIN accounts a ON a.id = d.account_id
            LEFT JOIN usage_monthly u
                   ON u.account_id = a.id AND u.period_start = ?
                WHERE d.credential_hash = ? AND d.enabled = 1 AND a.enabled = 1""",
            (period_start, secret_hash(credential)),
        ).fetchone()
    if not row:
        raise ActivationError
    return {
        "upload": row["rx"],
        "download": row["tx"],
        "total": row["quota_bytes"],
        "expire": period_end,
    }


def hysteria_uri(cfg, credential):
    host = cfg["server"].rsplit(":", 1)[0]
    auth = urllib.parse.quote(credential, safe="")
    query = urllib.parse.urlencode({"sni": cfg["sni"]})
    return f"hysteria2://{auth}@{host}:{THIRD_PARTY_PORT}/?{query}#Sam-Hysteria2"


def activate(db_path, master_key, cfg, data, timestamp=None):
    account_name, code, device_id, platform = validate_activation(data)
    timestamp = now_ts() if timestamp is None else timestamp
    code_hash = secret_hash(code)
    credential = derive_credential(master_key, account_name, code, device_id, platform)
    credential_hash = secret_hash(credential)
    db = db_connect(db_path)
    try:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            """SELECT c.expires_at, c.used_at, c.device_id, c.account_id,
                      c.quota_bytes, a.name, a.enabled AS account_enabled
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
            if (row["device_id"] != device_id or row["name"] != account_name
                    or not row["account_enabled"] or not device or not device["enabled"]
                    or device["account_id"] != row["account_id"] or device["platform"] != platform):
                raise ActivationError
            if not hmac.compare_digest(device["credential_hash"], credential_hash):
                raise ActivationError
            account_id = row["account_id"]
        else:
            if row["expires_at"] <= timestamp:
                raise ActivationError
            if db.execute("SELECT 1 FROM devices WHERE id = ?", (device_id,)).fetchone():
                raise ActivationError
            tag = allocate_tag(db)
            account_id = db.execute(
                """INSERT INTO accounts
                       (name, tag, quota_bytes, enabled, created_at)
                     VALUES (?, ?, ?, 1, ?)""",
                (account_name, tag, row["quota_bytes"], timestamp),
            ).lastrowid
            db.execute(
                """INSERT INTO devices
                       (id, account_id, platform, credential_hash, activated_at)
                     VALUES (?, ?, ?, ?, ?)""",
                (device_id, account_id, platform, credential_hash, timestamp),
            )
            changed = db.execute(
                """UPDATE activation_codes
                      SET account_id = ?, used_at = ?, device_id = ?
                    WHERE code_hash = ? AND used_at IS NULL""",
                (account_id, timestamp, device_id, code_hash),
            ).rowcount
            if changed != 1:
                raise ActivationError
        result = account_payload(db, account_id, timestamp)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    result["connection"] = {
        "server": cfg["server"],
        "auth": credential,
        "tls": {"sni": cfg["sni"]},
        "config_version": 2,
    }
    return result


def authenticate(db_path, credential, timestamp=None):
    if not isinstance(credential, str) or not 1 <= len(credential) <= 512:
        return None
    timestamp = now_ts() if timestamp is None else timestamp
    digest = secret_hash(credential)
    period_start, _ = month_bounds(timestamp)
    db = db_connect(db_path)
    try:
        row = db.execute(
            """SELECT d.id
                 FROM devices d
                 JOIN accounts a ON a.id = d.account_id
            LEFT JOIN usage_monthly u
                   ON u.account_id = a.id AND u.period_start = ?
                WHERE d.credential_hash = ? AND d.enabled = 1 AND a.enabled = 1
                  AND COALESCE(u.tx, 0) + COALESCE(u.rx, 0) < a.quota_bytes""",
            (period_start, digest),
        ).fetchone()
        if not row:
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
                 JOIN accounts a ON a.id = d.account_id
                WHERE d.credential_hash = ? AND d.enabled = 1 AND a.enabled = 1""",
            (secret_hash(credential),),
        ).fetchone()
        if not row:
            raise ActivationError
        return account_payload(db, row["account_id"], timestamp)


def account_add(db_path, name, timestamp=None, quota_bytes=DEFAULT_QUOTA_BYTES):
    if not ACCOUNT_RE.fullmatch(name):
        raise ValueError("invalid account name")
    timestamp = now_ts() if timestamp is None else timestamp
    db = db_connect(db_path)
    try:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT id FROM accounts WHERE name = ? ORDER BY id LIMIT 1", (name,)
        ).fetchone()
        if row:
            db.execute("UPDATE accounts SET enabled = 1 WHERE id = ?", (row["id"],))
        else:
            db.execute(
                """INSERT INTO accounts
                       (name, tag, quota_bytes, enabled, created_at)
                     VALUES (?, ?, ?, 1, ?)""",
                (name, allocate_tag(db), quota_bytes, timestamp),
            )
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def account_disable(db_path, name):
    with closing(db_connect(db_path)) as db:
        rows = list(db.execute("SELECT id FROM accounts WHERE name = ? AND enabled = 1", (name,)))
        if len(rows) != 1:
            raise ValueError("account not found")
        db.execute("UPDATE accounts SET enabled = 0 WHERE id = ?", (rows[0]["id"],))


def code_create(db_path, ttl_hours=24, quota_bytes=DEFAULT_QUOTA_BYTES, timestamp=None):
    timestamp = now_ts() if timestamp is None else timestamp
    code = secrets.token_urlsafe(18)
    with closing(db_connect(db_path)) as db:
        db.execute(
            """INSERT INTO activation_codes
                   (code_hash, account_id, quota_bytes, expires_at)
                 VALUES (?, NULL, ?, ?)""",
            (secret_hash(code), quota_bytes, timestamp + ttl_hours * 3600),
        )
    return code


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
        if db.execute("UPDATE devices SET enabled = 0 WHERE id = ?", (device_id,)).rowcount != 1:
            raise ValueError("device not found")


def record_stats(db_path, traffic, online, timestamp=None, interval=60):
    timestamp = now_ts() if timestamp is None else timestamp
    hour = timestamp - timestamp % 3600
    cutoff = hour - 7 * 86400
    period_start, _ = month_bounds(timestamp)
    previous_month = datetime.datetime.fromtimestamp(
        period_start, datetime.timezone.utc
    ) - datetime.timedelta(days=1)
    keep_from, _ = month_bounds(int(previous_month.timestamp()))
    db = db_connect(db_path)
    try:
        db.execute("BEGIN IMMEDIATE")
        known = {
            row["id"]: row["account_id"]
            for row in db.execute("SELECT id, account_id FROM devices")
        }
        for device_id, values in traffic.items():
            if device_id not in known or not isinstance(values, dict):
                continue
            tx = values.get("tx", 0)
            rx = values.get("rx", 0)
            if not isinstance(tx, int) or not isinstance(rx, int) or tx < 0 or rx < 0:
                continue
            db.execute(
                """INSERT INTO usage_hourly (device_id, hour, tx, rx)
                     VALUES (?, ?, ?, ?)
                     ON CONFLICT(device_id, hour) DO UPDATE SET
                       tx = tx + excluded.tx,
                       rx = rx + excluded.rx""",
                (device_id, hour, tx, rx),
            )
            db.execute(
                """INSERT INTO usage_monthly (account_id, period_start, tx, rx)
                     VALUES (?, ?, ?, ?)
                     ON CONFLICT(account_id, period_start) DO UPDATE SET
                       tx = tx + excluded.tx,
                       rx = rx + excluded.rx""",
                (known[device_id], period_start, tx, rx),
            )
        for device_id, count in online.items():
            if device_id not in known or not isinstance(count, int) or count <= 0:
                continue
            db.execute(
                """INSERT INTO usage_hourly (device_id, hour, online_seconds)
                     VALUES (?, ?, ?)
                     ON CONFLICT(device_id, hour) DO UPDATE SET
                       online_seconds = online_seconds + excluded.online_seconds""",
                (device_id, hour, interval),
            )
            db.execute("UPDATE devices SET last_seen_at = ? WHERE id = ?", (timestamp, device_id))
        db.execute("DELETE FROM usage_hourly WHERE hour < ?", (cutoff,))
        db.execute("DELETE FROM usage_monthly WHERE period_start < ?", (keep_from,))
        db.execute(
            """INSERT INTO meta (key, value) VALUES ('last_stats_at', ?)
               ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
            (str(timestamp),),
        )
        over_quota = [
            row["id"]
            for row in db.execute(
                """SELECT d.id
                     FROM devices d
                     JOIN accounts a ON a.id = d.account_id
                     JOIN usage_monthly u
                       ON u.account_id = a.id AND u.period_start = ?
                    WHERE u.tx + u.rx >= a.quota_bytes""",
                (period_start,),
            )
            if row["id"] in online
        ]
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    return over_quota


def fetch_json(base_url, path, secret):
    request = urllib.request.Request(
        base_url.rstrip("/") + path,
        headers={"Authorization": secret, "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        if response.status != 200:
            raise OSError("stats API returned non-200")
        return json.load(response)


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


def stats_loop(cfg, stop_event):
    with open(cfg["stats_secret"], "r", encoding="utf-8") as f:
        secret = f.read().strip()
    while not stop_event.is_set():
        try:
            traffic = fetch_json(cfg["stats_url"], "/traffic?clear=1", secret)
            online = fetch_json(cfg["stats_url"], "/online", secret)
            if isinstance(traffic, dict) and isinstance(online, dict):
                over_quota = record_stats(cfg["db"], traffic, online)
                if over_quota:
                    kick_clients(cfg["stats_url"], secret, over_quota)
        except Exception:
            pass
        stop_event.wait(60)


class LimitedHTTPServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32

    def __init__(self, address, handler, max_threads=32):
        self._slots = threading.BoundedSemaphore(max_threads)
        super().__init__(address, handler)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


def make_handler(cfg, master_key, public):
    download_slots = threading.BoundedSemaphore(4)
    artifacts = {
        "/download/" + os.path.basename(cfg["download_apk"]): (
            cfg["download_apk"],
            "application/vnd.android.package-archive",
        ),
        "/download/" + os.path.basename(cfg["download_source"]): (
            cfg["download_source"],
            "application/zip",
        ),
    }

    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = ""
        sys_version = ""

        def setup(self):
            super().setup()
            self.connection.settimeout(10)

        def log_message(self, _format, *args):
            pass

        def send_json(self, status, data, head_only=False):
            body = json.dumps(data, separators=(",", ":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if not head_only:
                self.wfile.write(body)

        def send_download_page(self, head_only=False):
            apk_name = os.path.basename(cfg["download_apk"])
            source_name = os.path.basename(cfg["download_source"])
            apk_size = os.path.getsize(cfg["download_apk"]) / 1024 ** 2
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
<a class="download" href="/download/{apk_name}">下载 Android 安装包</a>
<p class="meta">版本 {cfg['download_version']}，{apk_size:.1f} MB，Android 7.0 及以上，64 位设备</p></header>

<section><h2>Windows 10 / 11</h2><p>下载 Windows x64 NSIS 安装包，包含 Rule 和 Global 两种模式。更新前请先从系统托盘退出所有旧客户端；安装后接受管理员权限请求，再输入激活码和账号名。</p><p><a class="download" href="https://github.com/Samwang-afk/Sam-Hysteria/releases/download/windows-v0.1.5/Sam-Hysteria2-Windows-0.1.5-x64-setup.exe">下载 Windows 客户端</a></p><p class="meta">版本 0.1.5，Windows 10/11 x64；修复 Tailscale、UPnP 等探测流量可能导致 VPN Core 退出的问题。未签名版本可能触发 SmartScreen “未知发布者”提示。<a href="https://github.com/Samwang-afk/Sam-Hysteria/releases/download/windows-v0.1.5/Sam-Hysteria2-Windows-0.1.5-x64-setup.exe.sha256">下载 SHA-256 校验文件</a>。</p></section>

<section><h2>macOS 11 及以上</h2><p>下载 Universal DMG，Apple Silicon 和 Intel Mac 使用同一个文件。打开 DMG，把应用拖入 Applications，再输入激活码和账号名。</p><p><a class="download" href="https://github.com/Samwang-afk/Sam-Hysteria/releases/download/macos-v0.1.2/Sam-Hysteria2-macOS-0.1.2-universal.dmg">下载 macOS 客户端</a></p><p class="meta">版本 0.1.2，macOS 11+。连接和恢复系统代理时会请求管理员密码。当前是未公证测试版；首次打开若被阻止，先尝试打开一次，再到“系统设置/系统偏好设置 → 隐私与安全性”点击“仍要打开”。它使用 macOS 系统 HTTP/HTTPS/SOCKS 代理，不遵循系统代理的应用和 UDP 流量不会经过节点。<a href="https://github.com/Samwang-afk/Sam-Hysteria/releases/download/macos-v0.1.2/Sam-Hysteria2-macOS-0.1.2-universal.dmg.sha256">下载 SHA-256 校验文件</a>。</p></section>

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
<p>为了完成激活和执行按账号配置的月流量限额（普通账号默认 200 GB），账户系统保存账号名、应用随机生成的设备标识、平台、激活及最近在线时间，以及按小时或按月汇总的上传、下载和在线时长。账户数据库不保存网页正文、聊天内容、密码或逐条浏览记录。</p>
<p><strong>例外：</strong>如果网站或应用使用明文 HTTP 或其他未加密协议，节点理论上可以读取内容。不要在明文连接中提交敏感信息。网站仍可通过登录账号、Cookie 或设备指纹识别你。</p>
<p class="references">技术依据：<a href="https://www.rfc-editor.org/rfc/rfc8446.html">TLS 1.3</a> 与 <a href="https://www.rfc-editor.org/rfc/rfc9076.html">DNS 隐私说明</a>。</p></section>

<section><h2>iPhone 与 iPad</h2><p>iOS 用户可使用 Hiddify 或 Shadowrocket 连接同一服务。请先进入 <a href="/ios/">iOS 激活与导入页面</a>，每台设备使用自己的激活码。</p></section>

<details><summary>技术信息与源码</summary><div class="details-body">
<p>APK SHA-256</p><code>{cfg['download_apk_sha256']}</code>
<p><a href="/download/{source_name}">下载对应源代码</a></p>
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

        def send_ios_page(self, head_only=False):
            body = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark"><link rel="icon" href="data:,"><title>iOS 激活与导入</title><style>
:root{color-scheme:light dark;--bg:#faf9f5;--ink:#101713;--muted:#4e5c53;--accent:#164f36;--accent-hover:#0f3e29;--button-text:#fff;--line:#d7ddd7;--soft:#eef4ec;--field:#fff;--danger:#a32323}
@media(prefers-color-scheme:dark){:root{--bg:#121713;--ink:#edf3ee;--muted:#b5c0b8;--accent:#79c693;--accent-hover:#91d4a7;--button-text:#0b1910;--line:#36423a;--soft:#1b261e;--field:#182019;--danger:#ff9c9c}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:17px/1.65 system-ui,"Noto Sans SC","Microsoft YaHei",sans-serif}main{width:min(720px,100%);margin:0 auto;padding:clamp(44px,8vw,78px) 20px 64px}.brand{margin:0 0 16px;color:var(--accent);font-size:14px;font-weight:750}h1{margin:0;font-size:clamp(34px,7vw,50px);line-height:1.15}.lead{margin:16px 0 0;color:var(--muted);font-size:18px}section{margin-top:34px;padding-top:28px;border-top:1px solid var(--line)}h2{margin:0 0 15px;font-size:24px}p{margin:0 0 14px}a{color:var(--accent)}.stores{display:flex;flex-wrap:wrap;gap:10px}.store,.button{display:inline-flex;min-height:48px;align-items:center;justify-content:center;padding:0 18px;border:1px solid var(--accent);border-radius:8px;color:var(--accent);font-weight:750;text-decoration:none;background:transparent;cursor:pointer}.primary{border-color:var(--accent);background:var(--accent);color:var(--button-text)}.primary:hover{background:var(--accent-hover)}form{display:grid;gap:18px}label{display:grid;gap:7px;font-weight:700}input{width:100%;min-height:50px;padding:0 13px;border:1px solid var(--line);border-radius:7px;background:var(--field);color:var(--ink);font:inherit}input:focus-visible,.button:focus-visible,.store:focus-visible{outline:3px solid var(--accent);outline-offset:3px}.hint{color:var(--muted);font-size:14px}.message{min-height:26px;color:var(--danger)}.result{padding:20px;border-radius:10px;background:var(--soft)}.result[hidden]{display:none}.result h2{margin-bottom:7px}.actions{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:18px}.actions .button:first-child{grid-column:1/-1}.steps{margin:12px 0 0;padding-left:1.25em}.steps li+li{margin-top:7px}.secret{margin-top:16px;color:var(--muted);font-size:14px}footer{margin-top:36px;padding-top:22px;border-top:1px solid var(--line);color:var(--muted);font-size:13px}@media(max-width:560px){.actions{grid-template-columns:1fr}.actions .button:first-child{grid-column:auto}.stores{display:grid}.button,.store{width:100%}}
</style></head><body><main>
<header><p class="brand">Sam’s Hysteria2</p><h1>iOS 激活与导入</h1><p class="lead">激活一次，然后选择 Hiddify 或 Shadowrocket。两个客户端共用同一账号和月流量。</p></header>
<section><h2>安装客户端</h2><div class="stores"><a class="store" href="https://apps.apple.com/us/app/hiddify-proxy-vpn/id6596777532">App Store · Hiddify</a><a class="store" href="https://apps.apple.com/us/app/shadowrocket/id932747118">App Store · Shadowrocket</a></div><p class="hint">能否下载取决于 Apple ID 所在商店。只从官方 App Store 安装。</p></section>
<section><h2>激活这台设备</h2><form id="activate"><label>激活码<input id="code" required minlength="16" maxlength="128" pattern="[A-Za-z0-9_\\-]{16,128}" autocomplete="off" spellcheck="false"></label><label>账号名<input id="account" required maxlength="32" pattern="[A-Za-z0-9][A-Za-z0-9_.\\-]{0,31}" autocomplete="username" spellcheck="false"><span class="hint">1–32 位英文字母、数字、点、下划线或连字符</span></label><button class="button primary" type="submit">激活并生成订阅</button><p id="message" class="message" role="status" aria-live="polite"></p></form></section>
<section id="result" class="result" hidden><h2 id="identity"></h2><p id="quota"></p><div class="actions"><a id="hiddify" class="button primary" href="#">导入 Hiddify</a><button id="copy-hiddify" class="button" type="button">复制 Hiddify 订阅</button><button id="copy-shadowrocket" class="button" type="button">复制 Shadowrocket 订阅</button></div><ol class="steps"><li>Hiddify 可直接点击导入；失败时复制订阅，在首页选择“+”和“Add from clipboard”。</li><li>Shadowrocket 选择右上角“+”，类型选“Subscribe”，粘贴订阅 URL 后完成。</li></ol><p class="secret">订阅地址等同密码，请勿分享。两个客户端二选一即可。</p></section>
<footer><a href="/download/">返回下载页</a></footer>
<script>
const form=document.querySelector("#activate"),message=document.querySelector("#message"),result=document.querySelector("#result"),identity=document.querySelector("#identity"),quota=document.querySelector("#quota"),hiddify=document.querySelector("#hiddify"),copyHiddify=document.querySelector("#copy-hiddify"),copyShadowrocket=document.querySelector("#copy-shadowrocket");
let hiddifyUrl="",shadowrocketUrl="";
function deviceId(){let value=localStorage.getItem("sam-ios-device-id");if(value&&/^[a-f0-9]{32}$/.test(value))return value;const bytes=new Uint8Array(16);crypto.getRandomValues(bytes);value=Array.from(bytes,b=>b.toString(16).padStart(2,"0")).join("");localStorage.setItem("sam-ios-device-id",value);return value}
function formatBytes(value){return(value/1073741824).toFixed(value>=1073741824?0:1)+" GB"}
async function copy(value){try{await navigator.clipboard.writeText(value);message.textContent="订阅已复制"}catch(_){window.prompt("请长按复制订阅地址",value)}}
copyHiddify.addEventListener("click",()=>copy(hiddifyUrl));copyShadowrocket.addEventListener("click",()=>copy(shadowrocketUrl));
form.addEventListener("submit",async event=>{event.preventDefault();message.textContent="正在激活…";result.hidden=true;const submit=form.querySelector("button");submit.disabled=true;try{const response=await fetch("/v1/activate",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({code:document.querySelector("#code").value.trim(),account_name:document.querySelector("#account").value.trim(),device_id:deviceId(),platform:"ios"})});if(!response.ok)throw new Error("activation");const data=await response.json();const base=location.origin+"/v1/sub/"+encodeURIComponent(data.connection.auth);hiddifyUrl=base;shadowrocketUrl=base+"?format=base64";hiddify.href="hiddify://import/"+base+"#Sam-Hysteria2";identity.textContent=data.account.display_name;quota.textContent="本月 "+formatBytes(data.subscription.used_bytes)+" / "+formatBytes(data.subscription.quota_bytes);document.querySelector("#code").value="";result.hidden=false;message.textContent="激活成功"}catch(_){message.textContent="激活失败，请检查网络、激活码和账号名后重试"}finally{submit.disabled=false}});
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

        def send_subscription(self, credential, output_format, head_only=False):
            info = subscription_info(cfg["db"], credential)
            body = hysteria_uri(cfg, credential).encode("utf-8")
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
                if set(query) - {"format"} or len(query.get("format", [""])) != 1:
                    raise ValueError
                output_format = query.get("format", [""])[0]
                if output_format not in {"", "base64"}:
                    raise ValueError
                self.send_subscription(credential, output_format, head_only)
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
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError
            return data

        def do_POST(self):
            if public:
                if self.path != "/v1/activate":
                    self.send_json(404, {"error": "not found"})
                    return
                try:
                    result = activate(cfg["db"], master_key, cfg, self.read_json())
                    self.send_json(200, result)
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
            if public and self.route_download():
                return
            if public and self.route_subscription():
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
            if public and self.route_download(head_only=True):
                return
            if public and self.route_subscription(head_only=True):
                return
            self.send_json(404, {"error": "not found"}, head_only=True)

    return Handler


def serve(cfg):
    for path_key, hash_key in (
        ("download_apk", "download_apk_sha256"),
        ("download_source", "download_source_sha256"),
    ):
        if file_sha256(cfg[path_key]) != cfg[hash_key]:
            raise ValueError(f"{path_key} checksum mismatch")
    master_key = read_master_key(cfg["master_key"])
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
    public_server.socket = context.wrap_socket(public_server.socket, server_side=True)
    stop_event = threading.Event()
    threading.Thread(target=auth_server.serve_forever, daemon=True).start()
    threading.Thread(target=stats_loop, args=(cfg, stop_event), daemon=True).start()
    try:
        public_server.serve_forever()
    finally:
        stop_event.set()
        auth_server.shutdown()
        public_server.server_close()
        auth_server.server_close()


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
        legacy.commit()
        legacy.close()
        init_db(legacy_path)
        assert authenticate(legacy_path, legacy_credential, 2) == "legacy_device_01"
        with closing(db_connect(legacy_path)) as db:
            account = db.execute("SELECT tag, quota_bytes FROM accounts").fetchone()
            assert tuple(account) == ("0000", DEFAULT_QUOTA_BYTES)
            assert "quota_bytes" in table_columns(db, "activation_codes")

        policy_path = os.path.join(tmp, "policy.db")
        with closing(db_connect(policy_path)) as db:
            db.executescript(SCHEMA)
            db.execute(
                "INSERT INTO accounts VALUES (1, 'sammod', '6738', ?, 1, 1)",
                (OWNER_QUOTA_BYTES,),
            )
            db.execute(
                "INSERT INTO accounts VALUES (2, 'other', '1000', ?, 1, 1)",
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

        db_path = os.path.join(tmp, "control.db")
        init_db(db_path)
        master = secrets.token_bytes(32)
        apk_path = os.path.join(tmp, "Sam-Hysteria-test-arm64.apk")
        source_path = os.path.join(tmp, "Sam-Hysteria-test-source.zip")
        apk_data = b"signed-apk-test"
        source_data = b"corresponding-source-test"
        with open(apk_path, "wb") as artifact:
            artifact.write(apk_data)
        with open(source_path, "wb") as artifact:
            artifact.write(source_data)
        cfg = {
            "db": db_path,
            "server": "example.com:10000-10010",
            "sni": "example.com",
            "download_apk": apk_path,
            "download_apk_sha256": file_sha256(apk_path),
            "download_source": source_path,
            "download_source_sha256": file_sha256(source_path),
            "download_version": "test",
        }
        code = code_create(db_path, timestamp=1_000)
        request = {
            "account_name": "alice",
            "code": code,
            "device_id": "device_1234567890",
            "platform": "windows",
        }
        assert validate_activation({**request, "platform": "macos"})[-1] == "macos"
        first = activate(db_path, master, cfg, request, 1_001)
        assert first == activate(db_path, master, cfg, request, 1_002)
        credential = first["connection"]["auth"]
        assert first["account"]["display_name"].startswith("alice #")
        assert first["subscription"]["quota_bytes"] == DEFAULT_QUOTA_BYTES
        assert authenticate(db_path, credential, 1_003) == request["device_id"]
        assert profile(db_path, credential, 1_004)["account"] == first["account"]
        encoded_uri = hysteria_uri(
            {**cfg, "server": "192.0.2.1:10000-10010", "sni": "tls.example"},
            "a:b /?",
        )
        assert encoded_uri == (
            "hysteria2://a%3Ab%20%2F%3F@192.0.2.1:17744/"
            "?sni=tls.example#Sam-Hysteria2"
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

        threads = [
            threading.Thread(target=race, args=("race_device_0001",)),
            threading.Thread(target=race, args=("race_device_0002",)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert results.count(True) == 1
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
        refreshed = profile(db_path, credential, 1_800_000_001)
        assert refreshed["subscription"]["used_bytes"] == 30
        with closing(db_connect(db_path)) as db:
            db.execute(
                "UPDATE accounts SET quota_bytes = 30 WHERE name = 'alice'"
            )
        assert authenticate(db_path, credential, 1_800_000_002) is None
        assert record_stats(
            db_path, {}, {request["device_id"]: 1}, timestamp=1_800_000_003
        ) == [request["device_id"]]

        api_code = code_create(db_path)
        public_server = LimitedHTTPServer(
            ("127.0.0.1", 0), make_handler(cfg, master, True)
        )
        public_thread = threading.Thread(target=public_server.serve_forever)
        public_thread.start()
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
            assert "Sam-Hysteria2-Windows-0.1.5-x64-setup.exe" in page
            assert "Sam-Hysteria2-macOS-0.1.2-universal.dmg" in page
            assert "未加密 DNS" in page and "明文 HTTP" in page
            assert "/ios/" in page and "普通账号默认 200 GB" in page
        ios_url = f"http://127.0.0.1:{public_server.server_port}/ios/"
        with urllib.request.urlopen(ios_url, timeout=2) as response:
            ios_page = response.read().decode("utf-8")
            assert response.headers["Cache-Control"] == "no-store"
            assert "Hiddify" in ios_page and "Shadowrocket" in ios_page
            assert "platform:\"ios\"" in ios_page
            assert api_result["connection"]["auth"] not in ios_page
        ios_head = urllib.request.Request(ios_url, method="HEAD")
        with urllib.request.urlopen(ios_head, timeout=2) as response:
            assert int(response.headers["Content-Length"]) > 0
            assert response.read() == b""

        escaped_credential = urllib.parse.quote(api_result["connection"]["auth"], safe="")
        subscription_url = (
            f"http://127.0.0.1:{public_server.server_port}/v1/sub/{escaped_credential}"
        )
        expected_uri = hysteria_uri(cfg, api_result["connection"]["auth"])
        with urllib.request.urlopen(subscription_url, timeout=2) as response:
            plain_subscription = response.read().decode("utf-8")
            assert plain_subscription == expected_uri
            assert response.headers["Profile-Title"] == "Sam's Hysteria2"
            assert response.headers["Profile-Update-Interval"] == "6"
            userinfo = response.headers["Subscription-Userinfo"]
            assert "upload=30" in userinfo and "download=70" in userinfo
            assert f"total={DEFAULT_QUOTA_BYTES}" in userinfo
        with urllib.request.urlopen(subscription_url + "?format=base64", timeout=2) as response:
            assert base64.b64decode(response.read()).decode("utf-8") == expected_uri
        subscription_head = urllib.request.Request(subscription_url, method="HEAD")
        with urllib.request.urlopen(subscription_head, timeout=2) as response:
            assert int(response.headers["Content-Length"]) == len(expected_uri.encode("utf-8"))
            assert response.headers["Subscription-Userinfo"]
            assert response.read() == b""
        try:
            urllib.request.urlopen(subscription_url + "?format=clash", timeout=2)
            raise AssertionError("invalid subscription format accepted")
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

        device_revoke(db_path, request["device_id"])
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
    sub.add_parser("init")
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
    sub.add_parser("status")
    sub.add_parser("self-test")
    return parser


def main():
    args = build_parser().parse_args()
    if args.command == "self-test":
        self_test()
        return
    cfg = load_config(args.config)
    if args.command == "serve":
        serve(cfg)
    elif args.command == "init":
        init_db(cfg["db"])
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
    elif args.command == "device-revoke":
        device_revoke(cfg["db"], args.device_id)


if __name__ == "__main__":
    main()
