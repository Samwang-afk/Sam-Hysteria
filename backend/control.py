#!/usr/bin/env python3
import argparse
import base64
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
import urllib.request
from contextlib import closing


ACCOUNT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
PLATFORMS = {"windows", "android"}
MAX_BODY = 4096
SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS accounts (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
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
  account_id INTEGER NOT NULL REFERENCES accounts(id),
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


def db_connect(path):
    db = sqlite3.connect(path, timeout=5, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA busy_timeout=5000")
    return db


def init_db(path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with closing(db_connect(path)) as db:
        db.executescript(SCHEMA)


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


def derive_credential(master_key, account, code, device_id):
    message = "\0".join((account, code, device_id)).encode("utf-8")
    digest = hmac.new(master_key, message, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def validate_activation(data):
    if not isinstance(data, dict):
        raise ActivationError
    account = data.get("account")
    code = data.get("code")
    device_id = data.get("device_id")
    platform = data.get("platform")
    if not isinstance(account, str) or not ACCOUNT_RE.fullmatch(account):
        raise ActivationError
    if not isinstance(code, str) or not TOKEN_RE.fullmatch(code):
        raise ActivationError
    if not isinstance(device_id, str) or not TOKEN_RE.fullmatch(device_id):
        raise ActivationError
    if platform not in PLATFORMS:
        raise ActivationError
    return account, code, device_id, platform


def activate(db_path, master_key, cfg, data, timestamp=None):
    account, code, device_id, platform = validate_activation(data)
    timestamp = now_ts() if timestamp is None else timestamp
    code_hash = secret_hash(code)
    credential = derive_credential(master_key, account, code, device_id)
    credential_hash = secret_hash(credential)
    db = db_connect(db_path)
    try:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            """SELECT c.expires_at, c.used_at, c.device_id, a.id AS account_id,
                      a.enabled AS account_enabled
                 FROM activation_codes c
                 JOIN accounts a ON a.id = c.account_id
                WHERE c.code_hash = ? AND a.name = ?""",
            (code_hash, account),
        ).fetchone()
        if not row or not row["account_enabled"]:
            raise ActivationError
        if row["used_at"] is not None:
            device = db.execute(
                "SELECT credential_hash, enabled FROM devices WHERE id = ?",
                (device_id,),
            ).fetchone()
            if row["device_id"] != device_id or not device or not device["enabled"]:
                raise ActivationError
            if not hmac.compare_digest(device["credential_hash"], credential_hash):
                raise ActivationError
        else:
            if row["expires_at"] <= timestamp:
                raise ActivationError
            if db.execute("SELECT 1 FROM devices WHERE id = ?", (device_id,)).fetchone():
                raise ActivationError
            db.execute(
                """INSERT INTO devices
                       (id, account_id, platform, credential_hash, activated_at)
                     VALUES (?, ?, ?, ?, ?)""",
                (device_id, row["account_id"], platform, credential_hash, timestamp),
            )
            changed = db.execute(
                """UPDATE activation_codes
                      SET used_at = ?, device_id = ?
                    WHERE code_hash = ? AND used_at IS NULL""",
                (timestamp, device_id, code_hash),
            ).rowcount
            if changed != 1:
                raise ActivationError
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    return {
        "server": cfg["server"],
        "auth": credential,
        "tls": {"sni": cfg["sni"]},
        "config_version": 1,
    }


def authenticate(db_path, credential, timestamp=None):
    if not isinstance(credential, str) or not 1 <= len(credential) <= 512:
        return None
    timestamp = now_ts() if timestamp is None else timestamp
    digest = secret_hash(credential)
    db = db_connect(db_path)
    try:
        row = db.execute(
            """SELECT d.id
                 FROM devices d
                 JOIN accounts a ON a.id = d.account_id
                WHERE d.credential_hash = ? AND d.enabled = 1 AND a.enabled = 1""",
            (digest,),
        ).fetchone()
        if not row:
            return None
        db.execute("UPDATE devices SET last_seen_at = ? WHERE id = ?", (timestamp, row["id"]))
        return row["id"]
    finally:
        db.close()


def account_add(db_path, name, timestamp=None):
    if not ACCOUNT_RE.fullmatch(name):
        raise ValueError("invalid account name")
    timestamp = now_ts() if timestamp is None else timestamp
    with closing(db_connect(db_path)) as db:
        db.execute(
            """INSERT INTO accounts (name, enabled, created_at) VALUES (?, 1, ?)
               ON CONFLICT(name) DO UPDATE SET enabled = 1""",
            (name, timestamp),
        )


def account_disable(db_path, name):
    with closing(db_connect(db_path)) as db:
        if db.execute("UPDATE accounts SET enabled = 0 WHERE name = ?", (name,)).rowcount != 1:
            raise ValueError("account not found")


def code_create(db_path, name, ttl_hours=24, timestamp=None):
    timestamp = now_ts() if timestamp is None else timestamp
    code = secrets.token_urlsafe(18)
    with closing(db_connect(db_path)) as db:
        row = db.execute(
            "SELECT id FROM accounts WHERE name = ? AND enabled = 1", (name,)
        ).fetchone()
        if not row:
            raise ValueError("enabled account not found")
        db.execute(
            "INSERT INTO activation_codes (code_hash, account_id, expires_at) VALUES (?, ?, ?)",
            (secret_hash(code), row["id"], timestamp + ttl_hours * 3600),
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
        row = db.execute(
            "SELECT id FROM accounts WHERE name = ? AND enabled = 1", (account,)
        ).fetchone()
        if not row:
            raise ValueError("enabled account not found")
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
    db = db_connect(db_path)
    try:
        db.execute("BEGIN IMMEDIATE")
        known = {row["id"] for row in db.execute("SELECT id FROM devices")}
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
        db.execute(
            """INSERT INTO meta (key, value) VALUES ('last_stats_at', ?)
               ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
            (str(timestamp),),
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def fetch_json(base_url, path, secret):
    request = urllib.request.Request(
        base_url.rstrip("/") + path,
        headers={"Authorization": secret, "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        if response.status != 200:
            raise OSError("stats API returned non-200")
        return json.load(response)


def stats_loop(cfg, stop_event):
    with open(cfg["stats_secret"], "r", encoding="utf-8") as f:
        secret = f.read().strip()
    while not stop_event.is_set():
        try:
            traffic = fetch_json(cfg["stats_url"], "/traffic?clear=1", secret)
            online = fetch_json(cfg["stats_url"], "/online", secret)
            if isinstance(traffic, dict) and isinstance(online, dict):
                record_stats(cfg["db"], traffic, online)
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
    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = ""
        sys_version = ""

        def setup(self):
            super().setup()
            self.connection.settimeout(10)

        def log_message(self, _format, *args):
            pass

        def send_json(self, status, data):
            body = json.dumps(data, separators=(",", ":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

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
            self.send_json(404, {"error": "not found"})

    return Handler


def serve(cfg):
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
    sql = """SELECT a.name, d.id, d.platform, d.enabled, d.activated_at,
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
            f"{row['name']}\t{row['id']}\t{row['platform']}\t{row['enabled']}\t"
            f"{row['last_seen_at'] or '-'}\t{row['tx']}\t{row['rx']}\t{row['online_seconds']}"
        )


def self_test():
    with tempfile.TemporaryDirectory() as tmp:
        db_path = os.path.join(tmp, "control.db")
        init_db(db_path)
        master = secrets.token_bytes(32)
        cfg = {"db": db_path, "server": "example.com:10000-10010", "sni": "example.com"}
        account_add(db_path, "alice", 1_000)
        code = code_create(db_path, "alice", timestamp=1_000)
        request = {
            "account": "alice",
            "code": code,
            "device_id": "device_1234567890",
            "platform": "windows",
        }
        first = activate(db_path, master, cfg, request, 1_001)
        assert first == activate(db_path, master, cfg, request, 1_002)
        assert authenticate(db_path, first["auth"], 1_003) == request["device_id"]
        try:
            activate(db_path, master, {**cfg}, {**request, "device_id": "other_device_1234"}, 1_004)
            raise AssertionError("used code accepted for another device")
        except ActivationError:
            pass
        expired = code_create(db_path, "alice", ttl_hours=1, timestamp=2_000)
        try:
            activate(db_path, master, cfg, {**request, "code": expired, "device_id": "expired_device_1"}, 5_600)
            raise AssertionError("expired code accepted")
        except ActivationError:
            pass
        race_code = code_create(db_path, "alice", timestamp=6_000)
        barrier = threading.Barrier(2)
        results = []

        def race(device_id):
            barrier.wait()
            try:
                activate(
                    db_path,
                    master,
                    cfg,
                    {"account": "alice", "code": race_code, "device_id": device_id, "platform": "android"},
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
            timestamp=700_000,
        )
        with closing(db_connect(db_path)) as db:
            usage = db.execute(
                "SELECT tx, rx, online_seconds FROM usage_hourly WHERE device_id = ?",
                (request["device_id"],),
            ).fetchone()
            assert tuple(usage) == (10, 20, 60)
            assert db.execute("SELECT 1 FROM usage_hourly WHERE hour = 0").fetchone() is None

        api_code = code_create(db_path, "alice")
        public_server = LimitedHTTPServer(
            ("127.0.0.1", 0), make_handler(cfg, master, True)
        )
        public_thread = threading.Thread(target=public_server.serve_forever)
        public_thread.start()
        api_request = urllib.request.Request(
            f"http://127.0.0.1:{public_server.server_port}/v1/activate",
            data=json.dumps(
                {
                    "account": "alice",
                    "code": api_code,
                    "device_id": "http_device_0001",
                    "platform": "android",
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(api_request, timeout=2) as response:
            api_result = json.load(response)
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
            data=json.dumps({"addr": "ignored", "auth": api_result["auth"], "tx": 0}).encode("utf-8"),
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

        device_revoke(db_path, request["device_id"])
        assert authenticate(db_path, first["auth"], 700_001) is None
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
    code.add_argument("name")
    code.add_argument("--ttl-hours", type=int, default=24, choices=range(1, 169))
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
        print(code_create(cfg["db"], args.name, args.ttl_hours))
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
