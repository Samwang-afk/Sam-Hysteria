#!/usr/bin/env python3
import argparse
import base64
import binascii
import functools
import hashlib
import hmac
import http.client
import http.server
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
from contextlib import closing, contextmanager


VERSION = "0.2.0"
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
NODE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
KEY_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
HOST_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
BOOT_ID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
INTERNAL_PATHS = {
    "/internal/v1/auth/snapshot",
    "/internal/v1/traffic",
    "/internal/v1/domains",
    "/internal/v1/heartbeat",
}
MAX_AUTH_BODY = 4096
MAX_STATS_BODY = 4 * 1024 * 1024
MAX_CENTRAL_BODY = 8 * 1024 * 1024
MAX_EVENT_BODY = 1024 * 1024
MAX_TRAFFIC_EVENT_BYTES = 1 << 40
CACHE_MAX_AGE = 24 * 3600
SIGNATURE_WINDOW = 60
DOMAIN_RETENTION = 24 * 3600
DOMAIN_DEVICE_LIMIT = 256
DOMAIN_TOTAL_LIMIT = 4096
DOMAIN_EVENT_PAIR_LIMIT = 1024
KICK_BATCH_LIMIT = 256
FLUSH_EVENT_LIMIT = 10000
MIGRATION_SOURCE_SHA256_META = "migration_source_sha256_v1"
APPLIED_AUTH_REVISION_META = "applied_auth_revision"
HANDOFF_TRAFFIC_META = "handoff_traffic_v1"
ACTIVATION_BASELINE_SOURCE_META = "activation_baseline_source_sha256_v1"
ACTIVATION_HYSTERIA_IDENTITY_META = "activation_hysteria_identity_v1"
TRAFFIC_HYSTERIA_IDENTITY_META = "traffic_hysteria_identity_v1"
LAST_TRAFFIC_ACK_META = "last_traffic_sample_acked_at"
ONLINE_ZERO_SINCE_META = "ordinary_online_zero_since"
ONLINE_OBSERVATION_MAX_GAP = 30
HYSTERIA_SERVICE = "hysteria-server.service"
SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_cache (
  device_id TEXT PRIMARY KEY,
  credential_hash BLOB NOT NULL UNIQUE CHECK (length(credential_hash) = 32),
  status TEXT NOT NULL CHECK (
    status IN ('allowed', 'disabled', 'expired', 'quota_exhausted')
  ),
  expires_at INTEGER,
  probe INTEGER NOT NULL CHECK (probe IN (0, 1))
);
CREATE TABLE IF NOT EXISTS events (
  sequence INTEGER PRIMARY KEY CHECK (sequence >= 0),
  path TEXT NOT NULL,
  body BLOB NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS traffic_baseline (
  device_id TEXT PRIMARY KEY,
  tx INTEGER NOT NULL CHECK (tx >= 0),
  rx INTEGER NOT NULL CHECK (rx >= 0)
);
CREATE TABLE IF NOT EXISTS activation_usage (
  device_id TEXT PRIMARY KEY,
  tx INTEGER NOT NULL CHECK (tx >= 0),
  rx INTEGER NOT NULL CHECK (rx >= 0)
);
CREATE TABLE IF NOT EXISTS domain_buckets (
  bucket_start INTEGER NOT NULL,
  device_id TEXT NOT NULL,
  hostname TEXT NOT NULL,
  observed_seconds INTEGER NOT NULL CHECK (observed_seconds BETWEEN 1 AND 300),
  PRIMARY KEY (bucket_start, device_id, hostname)
);
CREATE TABLE IF NOT EXISTS kick_pending (
  device_id TEXT PRIMARY KEY
);
"""


class AgentError(Exception):
    pass


class CentralRejected(AgentError):
    pass


def now_ts():
    return int(time.time())


def db_connect(path):
    db = sqlite3.connect(path, timeout=5, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA busy_timeout=5000")
    db.execute("PRAGMA synchronous=FULL")
    return db


def meta_value(db, key):
    row = db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return None if row is None else row["value"]


def set_meta(db, key, value):
    db.execute(
        """INSERT INTO meta (key, value) VALUES (?, ?)
           ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
        (key, str(value)),
    )


def delete_meta(db, key):
    db.execute("DELETE FROM meta WHERE key = ?", (key,))


@contextmanager
def process_mode_lock(path):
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
            raise ValueError("insecure mode lock")
        if os.name == "nt":
            import msvcrt
            if details.st_size == 0:
                os.write(descriptor, b"\0")
            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(descriptor, fcntl.LOCK_EX)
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


def mode_locked(method):
    @functools.wraps(method)
    def wrapped(self, *args, **kwargs):
        with self.mode_guard():
            return method(self, *args, **kwargs)
    return wrapped


def init_db(path):
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, mode=0o700, exist_ok=True)
    details = os.stat(parent)
    if os.name != "nt" and (
        details.st_uid != os.geteuid() or stat.S_IMODE(details.st_mode) != 0o700
    ):
        raise ValueError("insecure state directory")
    with closing(db_connect(path)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        try:
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    db.execute(statement)
            if meta_value(db, "instance_id") is None:
                set_meta(db, "instance_id", secrets.token_urlsafe(18))
                set_meta(db, "next_sequence", 0)
                set_meta(db, "mode", "shadow")
                set_meta(db, "config_version", 0)
            db.commit()
        except Exception:
            db.rollback()
            raise
    if os.name != "nt":
        os.chmod(path, 0o600)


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


def validate_base_url(value, scheme, loopback=False):
    if not isinstance(value, str):
        raise ValueError("invalid URL")
    try:
        parsed = urllib.parse.urlsplit(value)
        port = parsed.port
    except ValueError:
        raise ValueError("invalid URL") from None
    if (
        parsed.scheme != scheme
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or loopback and port is None
    ):
        raise ValueError("invalid URL")
    if loopback:
        try:
            if not ipaddress.ip_address(parsed.hostname).is_loopback:
                raise ValueError
        except ValueError:
            raise ValueError("Stats URL must use a numeric loopback address") from None
    return value.rstrip("/")


def validate_config(config):
    required = {
        "db", "node_id", "central_url", "node_key", "auth_listen",
        "auth_port", "stats_url", "stats_secret",
    }
    if not isinstance(config, dict) or not required.issubset(config):
        raise ValueError("invalid node agent configuration")
    result = dict(config)
    if not NODE_ID_RE.fullmatch(result["node_id"]):
        raise ValueError("invalid node id")
    result["central_url"] = validate_base_url(result["central_url"], "https")
    result["stats_url"] = validate_base_url(result["stats_url"], "http", True)
    try:
        listen = ipaddress.ip_address(result["auth_listen"])
    except ValueError:
        raise ValueError("auth_listen must be a numeric loopback address") from None
    if listen.version != 4 or not listen.is_loopback:
        raise ValueError("auth_listen must be an IPv4 loopback address")
    result["auth_listen"] = str(listen)
    if not bounded_int(result["auth_port"], 1, 65535):
        raise ValueError("invalid auth port")
    for name in ("db", "node_key", "stats_secret"):
        if not isinstance(result[name], str) or not os.path.isabs(result[name]):
            raise ValueError(f"{name} must be an absolute path")
    return result


def load_config(path):
    with open(path, "r", encoding="utf-8") as source:
        return validate_config(json.load(source))


def read_private_file(path, limit=512):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    try:
        details = os.fstat(descriptor)
        if not stat.S_ISREG(details.st_mode):
            raise ValueError("invalid private file")
        if os.name != "nt" and (
            details.st_uid != os.geteuid() or stat.S_IMODE(details.st_mode) & 0o077
        ):
            raise ValueError("insecure private file")
        raw = os.read(descriptor, limit + 1)
    finally:
        os.close(descriptor)
    if not raw or len(raw) > limit:
        raise ValueError("invalid private file")
    return raw.rstrip(b"\r\n")


def read_activation_seed_file(path):
    if not isinstance(path, str) or not os.path.isabs(path):
        raise ValueError("activation baseline seed path must be absolute")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    try:
        details = os.fstat(descriptor)
        if not stat.S_ISREG(details.st_mode):
            raise ValueError("invalid activation baseline seed")
        if os.name != "nt" and (
            details.st_uid not in {0, os.geteuid()}
            or stat.S_IMODE(details.st_mode) & 0o027
        ):
            raise ValueError("insecure activation baseline seed")
        raw = os.read(descriptor, MAX_STATS_BODY + 1)
    finally:
        os.close(descriptor)
    if not raw or len(raw) > MAX_STATS_BODY:
        raise ValueError("invalid activation baseline seed")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        raise ValueError("invalid activation baseline seed") from None


def decode_node_key(value):
    try:
        text = value.decode("ascii") if isinstance(value, bytes) else value
    except UnicodeError:
        raise ValueError("invalid node key") from None
    if not isinstance(text, str) or not KEY_RE.fullmatch(text):
        raise ValueError("invalid node key")
    try:
        key = base64.b64decode(text + "=", altchars=b"-_", validate=True)
    except (ValueError, binascii.Error):
        raise ValueError("invalid node key") from None
    if len(key) != 32 or base64.urlsafe_b64encode(key).rstrip(b"=").decode() != text:
        raise ValueError("invalid node key")
    return key


def request_canonical(node_id, instance_id, sequence, path, timestamp, body):
    return "\n".join(
        (
            "SAM-NODE-REQUEST-V1",
            node_id,
            instance_id,
            str(sequence),
            "POST",
            path,
            str(timestamp),
            hashlib.sha256(body).hexdigest(),
        )
    ).encode("ascii")


def request_signature(key, node_id, instance_id, sequence, path, timestamp, body):
    return hmac.new(
        key,
        request_canonical(node_id, instance_id, sequence, path, timestamp, body),
        hashlib.sha256,
    ).hexdigest()


def response_signature(
    key, node_id, instance_id, sequence, canonical, status, timestamp, body
):
    response = "\n".join(
        (
            "SAM-NODE-RESPONSE-V1",
            node_id,
            instance_id,
            str(sequence),
            hashlib.sha256(canonical).hexdigest(),
            str(status),
            str(timestamp),
            hashlib.sha256(body).hexdigest(),
        )
    ).encode("ascii")
    return hmac.new(key, response, hashlib.sha256).hexdigest()


def one_header(headers, name):
    values = headers.get_all(name, ())
    if len(values) != 1:
        raise AgentError("invalid central response")
    return values[0]


def verify_response(
    key, node_id, instance_id, sequence, canonical, status, headers, body,
    timestamp=None,
):
    timestamp = now_ts() if timestamp is None else timestamp
    try:
        response_time_text = one_header(headers, "X-Sam-Timestamp")
        response_time = int(response_time_text)
        if (
            one_header(headers, "Content-Length") != str(len(body))
            or headers.get_all("Content-Encoding")
            or one_header(headers, "X-Sam-Node") != node_id
            or one_header(headers, "X-Sam-Instance") != instance_id
            or one_header(headers, "X-Sam-Sequence") != str(sequence)
            or not response_time_text.isascii()
            or not response_time_text.isdecimal()
            or str(response_time) != response_time_text
            or abs(timestamp - response_time) > SIGNATURE_WINDOW
            or one_header(headers, "X-Sam-Body-SHA256")
            != hashlib.sha256(body).hexdigest()
        ):
            raise AgentError("invalid central response")
        signature = one_header(headers, "X-Sam-Signature")
        expected = response_signature(
            key, node_id, instance_id, sequence, canonical, status,
            response_time, body,
        )
        if not re.fullmatch(r"[0-9a-f]{64}", signature) or not hmac.compare_digest(
            signature, expected
        ):
            raise AgentError("invalid central response")
    except (TypeError, ValueError):
        raise AgentError("invalid central response") from None


def json_body(data):
    body = json.dumps(data, separators=(",", ":"), sort_keys=True).encode("utf-8")
    if len(body) > MAX_EVENT_BODY:
        raise ValueError("event is too large")
    return body


def ensure_reportable_traffic(traffic):
    if any(
        values["tx"] > MAX_TRAFFIC_EVENT_BYTES
        or values["rx"] > MAX_TRAFFIC_EVENT_BYTES
        for values in traffic.values()
    ):
        raise OSError("traffic delta is too large")


def enqueue(db, path, payload, timestamp, unique=False):
    if path not in INTERNAL_PATHS:
        raise ValueError("invalid event path")
    if unique and db.execute(
        "SELECT 1 FROM events WHERE path = ?", (path,)
    ).fetchone():
        return None
    try:
        sequence = int(meta_value(db, "next_sequence"))
    except (TypeError, ValueError):
        raise AgentError("invalid event sequence") from None
    if not 0 <= sequence < (1 << 63) - 1:
        raise AgentError("event sequence exhausted")
    db.execute(
        "INSERT INTO events (sequence, path, body, created_at) VALUES (?, ?, ?, ?)",
        (sequence, path, json_body(payload), timestamp),
    )
    set_meta(db, "next_sequence", sequence + 1)
    return sequence


def queue_event(
    db_path, path, payload, timestamp=None, unique=False, expected_mode=None
):
    timestamp = now_ts() if timestamp is None else timestamp
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            if expected_mode is not None and meta_value(db, "mode") != expected_mode:
                db.commit()
                return None
            sequence = enqueue(db, path, payload, timestamp, unique)
            db.commit()
            return sequence
        except Exception:
            db.rollback()
            raise


def enqueue_domain_rows(db, bucket_start, rows, timestamp):
    observations = {}
    count = 0
    for row in rows:
        observations.setdefault(row["device_id"], {})[row["hostname"]] = row[
            "observed_seconds"
        ]
        count += 1
        if count == DOMAIN_EVENT_PAIR_LIMIT:
            enqueue(
                db, "/internal/v1/domains",
                {"bucket_start": bucket_start, "observations": observations},
                timestamp,
            )
            observations = {}
            count = 0
    if observations:
        enqueue(
            db, "/internal/v1/domains",
            {"bucket_start": bucket_start, "observations": observations},
            timestamp,
        )


def purge_domain_retention(db_path, timestamp=None):
    timestamp = now_ts() if timestamp is None else timestamp
    cutoff = timestamp - DOMAIN_RETENTION
    removed = 0
    with closing(db_connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            db.execute(
                "DELETE FROM domain_buckets WHERE bucket_start < ?", (cutoff,)
            )
            stale = []
            for row in db.execute(
                "SELECT sequence, path, body FROM events WHERE path = ?",
                ("/internal/v1/domains",),
            ):
                try:
                    bucket = json.loads(bytes(row["body"]).decode("utf-8"))[
                        "bucket_start"
                    ]
                except (KeyError, TypeError, UnicodeError, json.JSONDecodeError):
                    continue
                if bounded_int(bucket, 0, cutoff - 1):
                    stale.append((row["sequence"],))
            db.executemany("DELETE FROM events WHERE sequence = ?", stale)
            removed = len(stale)
            db.commit()
        except Exception:
            db.rollback()
            raise
    return removed


def cache_state(db_path, timestamp=None):
    timestamp = now_ts() if timestamp is None else timestamp
    with closing(db_connect(db_path)) as db:
        try:
            last_sync = int(meta_value(db, "last_sync_at"))
        except (TypeError, ValueError):
            last_sync = None
        try:
            version = int(meta_value(db, "config_version") or 0)
        except ValueError:
            version = 0
    fresh = last_sync is not None and timestamp - CACHE_MAX_AGE <= last_sync <= timestamp + 60
    age = 7 * 86400 if last_sync is None else max(0, min(7 * 86400, timestamp - last_sync))
    return fresh, age, version, last_sync


def authenticate(db_path, credential, timestamp=None):
    timestamp = now_ts() if timestamp is None else timestamp
    valid = isinstance(credential, str) and 1 <= len(credential) <= 512
    candidate = hashlib.sha256(
        credential.encode("utf-8") if valid else b""
    ).digest()
    with closing(db_connect(db_path)) as db:
        try:
            last_sync = int(meta_value(db, "last_sync_at"))
        except (TypeError, ValueError):
            last_sync = -1
        rejected = meta_value(db, "central_rejected") == "1"
        row = db.execute(
            """SELECT device_id, status, expires_at FROM auth_cache
                 WHERE credential_hash = ?""",
            (candidate,),
        ).fetchone()
    if (
        not valid
        or row is None
        or rejected
        or not timestamp - CACHE_MAX_AGE <= last_sync <= timestamp + 60
        or row["status"] != "allowed"
        or row["expires_at"] is not None and row["expires_at"] <= timestamp
    ):
        return None
    return row["device_id"]


def normalize_hostname(address):
    if not isinstance(address, str) or not address or len(address) > 512:
        return None
    value = address.strip()
    if not value or "://" in value or any(mark in value for mark in "/?#@"):
        return None
    if value.startswith("["):
        return None
    if value.count(":") == 1:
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


def validate_snapshot(payload, timestamp):
    required = {"full", "generated_at", "config_version", "devices"}
    optional = {"auth_revision", "migration_source_sha256"}
    if (
        not isinstance(payload, dict)
        or not required.issubset(payload)
        or not set(payload).issubset(required | optional)
    ):
        raise AgentError("invalid auth snapshot")
    source_digest = payload.get("migration_source_sha256")
    if (
        payload["full"] is not True
        or not bounded_int(payload["generated_at"], 0, timestamp + 60)
        or not bounded_int(payload["config_version"], 1, (1 << 63) - 1)
        or "auth_revision" in payload
        and not bounded_int(payload["auth_revision"], 1, (1 << 63) - 1)
        or source_digest is not None
        and not isinstance(source_digest, str)
        or isinstance(source_digest, str)
        and not re.fullmatch(r"[0-9a-f]{64}", source_digest)
        or not isinstance(payload["devices"], list)
        or len(payload["devices"]) > 100000
    ):
        raise AgentError("invalid auth snapshot")
    records = []
    device_ids = set()
    digests = set()
    probe_count = 0
    for item in payload["devices"]:
        if not isinstance(item, dict) or set(item) != {
            "device_id", "credential_sha256", "status", "expires_at", "probe"
        }:
            raise AgentError("invalid auth snapshot")
        try:
            digest = bytes.fromhex(item["credential_sha256"])
        except (TypeError, ValueError):
            raise AgentError("invalid auth snapshot") from None
        if (
            not isinstance(item["device_id"], str)
            or not TOKEN_RE.fullmatch(item["device_id"])
            or len(digest) != 32
            or item["credential_sha256"] != digest.hex()
            or item["status"]
            not in {"allowed", "disabled", "expired", "quota_exhausted"}
            or item["expires_at"] is not None
            and not bounded_int(item["expires_at"], 0, (1 << 63) - 1)
            or type(item["probe"]) is not bool
            or item["device_id"] in device_ids
            or digest in digests
        ):
            raise AgentError("invalid auth snapshot")
        device_ids.add(item["device_id"])
        digests.add(digest)
        probe_count += int(item["probe"])
        if probe_count > 1:
            raise AgentError("invalid auth snapshot")
        records.append(
            (
                item["device_id"], digest, item["status"], item["expires_at"],
                int(item["probe"]),
            )
        )
    return records


def apply_snapshot(db, payload, timestamp, records=None):
    records = validate_snapshot(payload, timestamp) if records is None else records
    previous = {row["device_id"] for row in db.execute("SELECT device_id FROM auth_cache")}
    db.execute("DELETE FROM auth_cache")
    db.executemany(
        """INSERT INTO auth_cache
               (device_id, credential_hash, status, expires_at, probe)
             VALUES (?, ?, ?, ?, ?)""",
        records,
    )
    set_meta(db, "last_sync_at", timestamp)
    set_meta(db, "config_version", payload["config_version"])
    if "auth_revision" in payload:
        set_meta(db, APPLIED_AUTH_REVISION_META, payload["auth_revision"])
    else:
        delete_meta(db, APPLIED_AUTH_REVISION_META)
    source_digest = payload.get("migration_source_sha256")
    if source_digest is None:
        delete_meta(db, MIGRATION_SOURCE_SHA256_META)
    else:
        set_meta(db, MIGRATION_SOURCE_SHA256_META, source_digest)
    probes = [record[0] for record in records if record[4]]
    if probes:
        set_meta(db, "probe_device_id", probes[0])
    else:
        delete_meta(db, "probe_device_id")
    allowed = {
        device_id
        for device_id, _, status, expires_at, _ in records
        if status == "allowed" and (expires_at is None or expires_at > timestamp)
    }
    return sorted((previous | {record[0] for record in records}) - allowed)


def make_auth_handler(db_path):
    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = ""
        sys_version = ""

        def log_message(self, _format, *args):
            pass

        def do_POST(self):
            device_id = None
            try:
                if self.path != "/auth":
                    raise ValueError
                self.connection.settimeout(3)
                if not self.headers.get("Content-Type", "").lower().startswith(
                    "application/json"
                ):
                    raise ValueError
                length = int(self.headers.get("Content-Length", ""))
                if not 1 <= length <= MAX_AUTH_BODY:
                    raise ValueError
                body = self.rfile.read(length)
                if len(body) != length:
                    raise ValueError
                payload = json.loads(body.decode("utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError
                device_id = authenticate(db_path, payload.get("auth"))
            except Exception:
                device_id = None
            raw = json.dumps(
                {"ok": bool(device_id), "id": device_id or ""},
                separators=(",", ":"),
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

    return Handler


class AuthServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64


def cpu_counters(text):
    fields = text.splitlines()[0].split()
    if fields[0] != "cpu" or len(fields) < 9:
        raise ValueError("invalid CPU counters")
    # guest and guest_nice are already included in user and nice.
    values = tuple(int(value) for value in fields[1:9])
    if any(value < 0 for value in values):
        raise ValueError("negative CPU counter")
    return values


def cpu_percent(previous, current):
    if previous is None or any(b < a for a, b in zip(previous, current)):
        return None
    delta = [b - a for a, b in zip(previous, current)]
    total = sum(delta)
    return None if not total else round(100 * (total - delta[3] - delta[4]) / total)


class NodeAgent:
    def __init__(self, config):
        self.cfg = validate_config(config)
        init_db(self.cfg["db"])
        self.key = decode_node_key(read_private_file(self.cfg["node_key"], 128))
        with closing(db_connect(self.cfg["db"])) as db:
            self.instance_id = meta_value(db, "instance_id")
        if not isinstance(self.instance_id, str) or not TOKEN_RE.fullmatch(
            self.instance_id
        ):
            raise AgentError("invalid instance id")
        self._stats_secret = None
        self._send_lock = threading.RLock()
        self._mode_thread_lock = threading.RLock()
        self._mode_local = threading.local()
        self._connections_lock = threading.Lock()
        self._connections = None
        self._connections_at = None
        self._online_observed_at = None
        self._last_log = {}
        self._cpu_counters = None
        context = ssl.create_default_context()
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPHandler(),
            urllib.request.HTTPSHandler(context=context),
        )

    @contextmanager
    def mode_guard(self):
        with self._mode_thread_lock:
            depth = getattr(self._mode_local, "depth", 0)
            if depth:
                self._mode_local.depth = depth + 1
                try:
                    yield
                finally:
                    self._mode_local.depth = depth
                return
            with process_mode_lock(self.cfg["db"] + ".mode.lock"):
                self._mode_local.depth = 1
                try:
                    yield
                finally:
                    self._mode_local.depth = 0

    def mode(self):
        with closing(db_connect(self.cfg["db"])) as db:
            mode = meta_value(db, "mode")
        if mode not in {"shadow", "active"}:
            raise AgentError("invalid mode")
        return mode

    def stats_secret(self):
        if self._stats_secret is None:
            raw = read_private_file(self.cfg["stats_secret"])
            try:
                self._stats_secret = raw.decode("utf-8")
            except UnicodeError:
                raise AgentError("invalid Stats secret") from None
            if not 1 <= len(self._stats_secret) <= 512:
                raise AgentError("invalid Stats secret")
        return self._stats_secret

    def _stats_request(self, path, method="GET", payload=None):
        if not getattr(self._mode_local, "depth", 0):
            raise AgentError("Stats request outside mode guard")
        data = None if payload is None else json_body(payload)
        headers = {
            "Authorization": self.stats_secret(),
            "Accept": "application/json",
            "Accept-Encoding": "identity",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            self.cfg["stats_url"] + path, data=data, headers=headers, method=method
        )
        try:
            with self.opener.open(request, timeout=3) as response:
                if response.status != 200:
                    raise OSError("Stats API rejected request")
                raw = response.read(MAX_STATS_BODY + 1)
        except urllib.error.HTTPError as error:
            error.close()
            raise OSError("Stats API rejected request") from None
        if len(raw) > MAX_STATS_BODY:
            raise OSError("Stats API response is too large")
        return raw

    def _stats_json(self, path):
        try:
            payload = json.loads(self._stats_request(path).decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            raise OSError("invalid Stats API response") from None
        return payload

    def queue_snapshot(self, timestamp=None):
        return queue_event(
            self.cfg["db"], "/internal/v1/auth/snapshot", {}, timestamp, True
        )

    def current_event(self):
        with closing(db_connect(self.cfg["db"])) as db:
            row = db.execute(
                "SELECT sequence, path, body, created_at FROM events "
                "ORDER BY sequence LIMIT 1"
            ).fetchone()
        return None if row is None else {
            "sequence": row["sequence"],
            "path": row["path"],
            "body": bytes(row["body"]),
            "created_at": row["created_at"],
        }

    def purge_domains(self, timestamp=None):
        with self._send_lock:
            return purge_domain_retention(self.cfg["db"], timestamp)

    def post_event(self, event):
        timestamp = now_ts()
        canonical = request_canonical(
            self.cfg["node_id"], self.instance_id, event["sequence"],
            event["path"], timestamp, event["body"],
        )
        request = urllib.request.Request(
            self.cfg["central_url"] + event["path"],
            data=event["body"],
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Accept-Encoding": "identity",
                "X-Sam-Node": self.cfg["node_id"],
                "X-Sam-Instance": self.instance_id,
                "X-Sam-Sequence": str(event["sequence"]),
                "X-Sam-Timestamp": str(timestamp),
                "X-Sam-Signature": hmac.new(
                    self.key, canonical, hashlib.sha256
                ).hexdigest(),
            },
            method="POST",
        )
        response = None
        try:
            try:
                response = self.opener.open(request, timeout=5)
            except urllib.error.HTTPError as error:
                response = error
            status = response.status
            raw = response.read(MAX_CENTRAL_BODY + 1)
            headers = response.headers
        finally:
            if response is not None:
                response.close()
        if len(raw) > MAX_CENTRAL_BODY:
            raise AgentError("central response is too large")
        try:
            verify_response(
                self.key, self.cfg["node_id"], self.instance_id,
                event["sequence"], canonical, status, headers, raw,
            )
        except AgentError:
            if status == 401:
                self.set_central_rejected(True)
            raise
        self.set_central_rejected(status == 401)
        return status, raw

    def set_central_rejected(self, rejected):
        with closing(db_connect(self.cfg["db"])) as db:
            set_meta(db, "central_rejected", int(rejected))

    def send_once(self):
        with self._send_lock, process_mode_lock(self.cfg["db"] + ".send.lock"):
            event = self.current_event()
            if event is None:
                return False
            status, raw = self.post_event(event)
            if status == 400 and event["path"] == "/internal/v1/heartbeat":
                try:
                    checked_at = json.loads(event["body"].decode("utf-8"))[
                        "checked_at"
                    ]
                except (KeyError, TypeError, UnicodeError, json.JSONDecodeError):
                    checked_at = now_ts()
                if bounded_int(checked_at, 0, now_ts() - 301):
                    with closing(db_connect(self.cfg["db"])) as db:
                        db.execute(
                            "DELETE FROM events WHERE sequence = ?",
                            (event["sequence"],),
                        )
                    return True
            if (
                status == 409
                and event["path"] == "/internal/v1/auth/snapshot"
                and raw == b'{"error":"snapshot_superseded"}'
            ):
                timestamp = now_ts()
                with closing(db_connect(self.cfg["db"])) as db:
                    db.execute("BEGIN IMMEDIATE")
                    try:
                        current = db.execute(
                            "SELECT path, body FROM events WHERE sequence = ?",
                            (event["sequence"],),
                        ).fetchone()
                        if (
                            current is None
                            or current["path"] != event["path"]
                            or not hmac.compare_digest(
                                bytes(current["body"]), event["body"]
                            )
                        ):
                            raise AgentError("event changed during delivery")
                        db.execute(
                            "DELETE FROM events WHERE sequence = ?",
                            (event["sequence"],),
                        )
                        replacement = enqueue(
                            db, "/internal/v1/auth/snapshot", {}, timestamp
                        )
                        if replacement <= event["sequence"]:
                            raise AgentError("invalid replacement event sequence")
                        db.commit()
                    except Exception:
                        db.rollback()
                        raise
                return True
            if status != 200:
                raise CentralRejected(f"central status {status}")
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (UnicodeError, json.JSONDecodeError):
                raise AgentError("invalid central response") from None
            blocked = []
            timestamp = now_ts()
            snapshot_records = (
                validate_snapshot(payload, timestamp)
                if event["path"] == "/internal/v1/auth/snapshot"
                else None
            )
            with closing(db_connect(self.cfg["db"])) as db:
                db.execute("BEGIN IMMEDIATE")
                try:
                    current = db.execute(
                        "SELECT path, body FROM events WHERE sequence = ?",
                        (event["sequence"],),
                    ).fetchone()
                    if (
                        current is None
                        or current["path"] != event["path"]
                        or not hmac.compare_digest(bytes(current["body"]), event["body"])
                    ):
                        raise AgentError("event changed during delivery")
                    if event["path"] == "/internal/v1/auth/snapshot":
                        if payload["generated_at"] >= timestamp - 300:
                            blocked = apply_snapshot(
                                db, payload, timestamp, snapshot_records
                            )
                    elif event["path"] == "/internal/v1/traffic":
                        if not isinstance(payload, dict) or set(payload) != {
                            "ok", "blocked_device_ids"
                        } or payload["ok"] is not True or not isinstance(
                            payload["blocked_device_ids"], list
                        ) or len(payload["blocked_device_ids"]) > 4096 or any(
                            not isinstance(value, str) or not TOKEN_RE.fullmatch(value)
                            for value in payload["blocked_device_ids"]
                        ):
                            raise AgentError("invalid central response")
                        if event["created_at"] >= timestamp - 300:
                            blocked = payload["blocked_device_ids"]
                        try:
                            sampled_at = json.loads(event["body"].decode("utf-8"))[
                                "sampled_at"
                            ]
                        except (KeyError, TypeError, UnicodeError, json.JSONDecodeError):
                            raise AgentError("invalid queued traffic event") from None
                        if not bounded_int(sampled_at, 0, (1 << 63) - 1):
                            raise AgentError("invalid queued traffic event")
                        set_meta(db, LAST_TRAFFIC_ACK_META, sampled_at)
                        set_meta(db, "last_report_at", timestamp)
                    elif event["path"] == "/internal/v1/domains":
                        if not isinstance(payload, dict) or set(payload) != {
                            "ok", "stored"
                        } or payload["ok"] is not True or not bounded_int(
                            payload["stored"], 0, DOMAIN_TOTAL_LIMIT
                        ):
                            raise AgentError("invalid central response")
                        set_meta(db, "last_report_at", timestamp)
                    elif event["path"] == "/internal/v1/heartbeat":
                        if not isinstance(payload, dict) or set(payload) != {
                            "ok", "server_time", "node_config_version"
                        } or payload["ok"] is not True or not bounded_int(
                            payload["server_time"], 0, timestamp + 120
                        ) or not bounded_int(
                            payload["node_config_version"], 1, (1 << 63) - 1
                        ):
                            raise AgentError("invalid central response")
                        try:
                            local_version = int(meta_value(db, "config_version") or 0)
                        except ValueError:
                            local_version = 0
                        if payload["node_config_version"] != local_version:
                            enqueue(
                                db,
                                "/internal/v1/auth/snapshot",
                                {},
                                timestamp,
                                True,
                            )
                    else:
                        raise AgentError("invalid event path")
                    db.executemany(
                        """UPDATE auth_cache SET status = 'disabled'
                             WHERE device_id = ? AND probe = 0""",
                        ((device_id,) for device_id in blocked),
                    )
                    db.executemany(
                        "INSERT OR IGNORE INTO kick_pending (device_id) VALUES (?)",
                        ((device_id,) for device_id in blocked),
                    )
                    db.execute(
                        "DELETE FROM events WHERE sequence = ?", (event["sequence"],)
                    )
                    db.commit()
                except Exception:
                    db.rollback()
                    raise
            try:
                self.flush_kicks()
            except OSError:
                pass
            return True

    def flush_events(self, limit=FLUSH_EVENT_LIMIT):
        if not bounded_int(limit, 1, FLUSH_EVENT_LIMIT):
            raise AgentError("invalid event flush limit")
        sent = 0
        while sent < limit and self.send_once():
            sent += 1
        if self.current_event() is not None:
            raise AgentError("too many pending events to flush")
        return sent

    @mode_locked
    def flush_kicks(self):
        if self.mode() != "active":
            return False
        with closing(db_connect(self.cfg["db"])) as db:
            device_ids = [
                row["device_id"]
                for row in db.execute(
                    "SELECT device_id FROM kick_pending ORDER BY device_id LIMIT ?",
                    (KICK_BATCH_LIMIT,),
                )
            ]
        if not device_ids:
            return False
        # Hysteria retains offline kicks and consumes them on the next connection.
        online = self.validate_online(self._stats_json("/online"))
        connected = [device_id for device_id in device_ids if device_id in online]
        if connected:
            self._stats_request("/kick", "POST", connected)
        with closing(db_connect(self.cfg["db"])) as db:
            db.executemany(
                "DELETE FROM kick_pending WHERE device_id = ?",
                ((device_id,) for device_id in device_ids),
            )
        return True

    def validate_traffic(self, payload):
        if not isinstance(payload, dict) or len(payload) > 4096:
            raise OSError("invalid traffic response")
        cleaned = {}
        for device_id, values in payload.items():
            if not isinstance(device_id, str) or not TOKEN_RE.fullmatch(device_id):
                continue
            if not isinstance(values, dict) or set(values) != {"tx", "rx"} or any(
                not bounded_int(values[name], 0, (1 << 63) - 1)
                for name in ("tx", "rx")
            ):
                raise OSError("invalid traffic response")
            cleaned[device_id] = values
        return cleaned

    def validate_online(self, payload):
        if not isinstance(payload, dict) or len(payload) > 4096:
            raise OSError("invalid online response")
        cleaned = {}
        for device_id, count in payload.items():
            if not isinstance(device_id, str) or not TOKEN_RE.fullmatch(device_id):
                continue
            if not bounded_int(count, 1, 100000):
                raise OSError("invalid online response")
            cleaned[device_id] = count
        return cleaned

    def persisted_handoff(self, db):
        raw = meta_value(db, HANDOFF_TRAFFIC_META)
        if raw is None:
            return None
        try:
            handoff = json.loads(raw)
            if (
                not isinstance(handoff, dict)
                or set(handoff) != {
                    "sequence", "traffic", "usage", "hysteria_identity"
                }
                or not bounded_int(handoff["sequence"], 0, (1 << 63) - 1)
            ):
                raise AgentError("invalid handoff checkpoint")
            traffic = self.validate_traffic(handoff["traffic"])
            usage = self.validate_traffic(handoff["usage"])
            identity = validate_hysteria_identity(
                handoff["hysteria_identity"]
            )
            if (
                set(traffic) != set(handoff["traffic"])
                or set(usage) != set(handoff["usage"])
            ):
                raise AgentError("invalid handoff checkpoint")
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            raise AgentError("invalid handoff checkpoint") from None
        return {
            "sequence": handoff["sequence"],
            "traffic": traffic,
            "usage": usage,
            "hysteria_identity": identity,
        }

    def validate_activation_seed(self, document):
        if (
            not isinstance(document, dict)
            or set(document) != {
                "source_sha256", "traffic", "hysteria_identity"
            }
            or not isinstance(document["source_sha256"], str)
            or not re.fullmatch(r"[0-9a-f]{64}", document["source_sha256"])
        ):
            raise AgentError("invalid activation baseline seed")
        try:
            traffic = self.validate_traffic(document["traffic"])
            identity = validate_hysteria_identity(document["hysteria_identity"])
        except (OSError, ValueError):
            raise AgentError("invalid activation baseline seed") from None
        if set(traffic) != set(document["traffic"]):
            raise AgentError("invalid activation baseline seed")
        return document["source_sha256"], traffic, identity

    def persisted_activation_identity(self, db):
        raw = meta_value(db, ACTIVATION_HYSTERIA_IDENTITY_META)
        if raw is None:
            raise AgentError("activation Hysteria identity is missing")
        try:
            return validate_hysteria_identity(json.loads(raw))
        except (TypeError, ValueError, json.JSONDecodeError):
            raise AgentError("invalid activation Hysteria identity") from None

    def persisted_traffic_identity(self, db):
        raw = meta_value(db, TRAFFIC_HYSTERIA_IDENTITY_META)
        if raw is None:
            return None
        try:
            return validate_hysteria_identity(json.loads(raw))
        except (TypeError, ValueError, json.JSONDecodeError):
            raise AgentError("invalid traffic Hysteria identity") from None

    def hysteria_identity(self):
        pid = read_hysteria_main_pid()
        identity = read_hysteria_identity(pid)
        if read_hysteria_main_pid() != pid:
            raise OSError("Hysteria process changed while reading identity")
        return identity

    def stats_sample(self):
        try:
            before = validate_hysteria_identity(self.hysteria_identity())
            traffic = self.validate_traffic(self._stats_json("/traffic"))
            online = self.validate_online(self._stats_json("/online"))
            after = validate_hysteria_identity(self.hysteria_identity())
        except ValueError:
            raise AgentError("invalid Hysteria process identity") from None
        if after != before:
            raise AgentError("Hysteria process changed during Stats sample")
        return traffic, online, before

    @mode_locked
    def seed_activation_baseline(self, document, timestamp=None):
        source_digest, traffic, identity = self.validate_activation_seed(document)
        timestamp = now_ts() if timestamp is None else timestamp
        with closing(db_connect(self.cfg["db"])) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                if meta_value(db, "mode") != "shadow":
                    raise AgentError("Agent is not shadow")
                if meta_value(db, HANDOFF_TRAFFIC_META) is not None:
                    raise AgentError("handoff checkpoint is still present")
                if db.execute("SELECT 1 FROM events LIMIT 1").fetchone():
                    raise AgentError("pending events prevent baseline seed")
                try:
                    last_sync = int(meta_value(db, "last_sync_at"))
                except (TypeError, ValueError):
                    last_sync = None
                if last_sync is None or not (
                    timestamp - CACHE_MAX_AGE <= last_sync <= timestamp + 60
                ):
                    raise AgentError("auth cache is not fresh")
                cached_source = meta_value(db, MIGRATION_SOURCE_SHA256_META)
                if (
                    cached_source is None
                    or not re.fullmatch(r"[0-9a-f]{64}", cached_source)
                    or not hmac.compare_digest(source_digest, cached_source)
                ):
                    raise AgentError("activation source does not match auth cache")
                probe = meta_value(db, "probe_device_id")
                known = {
                    row["device_id"]
                    for row in db.execute("SELECT device_id FROM auth_cache")
                }
                if any(
                    device_id not in known or device_id == probe
                    for device_id in traffic
                ):
                    raise AgentError("activation baseline does not match auth cache")
                db.execute("DELETE FROM traffic_baseline")
                db.execute("DELETE FROM activation_usage")
                db.executemany(
                    "INSERT INTO traffic_baseline (device_id, tx, rx) VALUES (?, ?, ?)",
                    (
                        (device_id, counters["tx"], counters["rx"])
                        for device_id, counters in traffic.items()
                    ),
                )
                previous_source = meta_value(db, ACTIVATION_BASELINE_SOURCE_META)
                identity_text = json.dumps(
                    identity, separators=(",", ":"), sort_keys=True
                )
                previous_identity = meta_value(
                    db, ACTIVATION_HYSTERIA_IDENTITY_META
                )
                try:
                    previous_seeded_at = int(
                        meta_value(db, "last_traffic_sample_at")
                    )
                except (TypeError, ValueError):
                    previous_seeded_at = None
                if (
                    previous_source != source_digest
                    or previous_identity != identity_text
                    or previous_seeded_at is None
                ):
                    set_meta(db, "last_traffic_sample_at", timestamp)
                set_meta(db, ACTIVATION_BASELINE_SOURCE_META, source_digest)
                set_meta(db, ACTIVATION_HYSTERIA_IDENTITY_META, identity_text)
                set_meta(db, TRAFFIC_HYSTERIA_IDENTITY_META, identity_text)
                db.commit()
            except Exception:
                db.rollback()
                raise
        return traffic

    @mode_locked
    def clear_handoff(self, sequence):
        if not bounded_int(sequence, 0, (1 << 63) - 1):
            raise AgentError("invalid handoff sequence")
        with closing(db_connect(self.cfg["db"])) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                if meta_value(db, "mode") != "shadow":
                    raise AgentError("Agent is not shadow")
                handoff = self.persisted_handoff(db)
                if handoff is None:
                    db.commit()
                    return False
                if handoff["sequence"] != sequence:
                    raise AgentError("handoff sequence does not match")
                if db.execute(
                    "SELECT 1 FROM events WHERE sequence = ?", (sequence,)
                ).fetchone():
                    raise AgentError("handoff event is not acknowledged")
                delete_meta(db, HANDOFF_TRAFFIC_META)
                db.commit()
                return True
            except Exception:
                db.rollback()
                raise

    @mode_locked
    def cancel_handoff(self):
        with closing(db_connect(self.cfg["db"])) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                mode = meta_value(db, "mode")
                handoff = self.persisted_handoff(db)
                if handoff is None:
                    if mode != "active":
                        raise AgentError("handoff checkpoint is missing")
                    db.commit()
                    return False
                if mode != "shadow":
                    raise AgentError("Agent is not shadow")
                delete_meta(db, HANDOFF_TRAFFIC_META)
                set_meta(db, "mode", "active")
                db.commit()
                return True
            except Exception:
                db.rollback()
                raise

    def require_activation_seed(self, db, timestamp, require_fresh):
        if meta_value(db, HANDOFF_TRAFFIC_META) is not None:
            raise AgentError("handoff checkpoint is still present")
        cached_source = meta_value(db, MIGRATION_SOURCE_SHA256_META)
        seeded_source = meta_value(db, ACTIVATION_BASELINE_SOURCE_META)
        if (
            cached_source is None
            or seeded_source is None
            or not re.fullmatch(r"[0-9a-f]{64}", cached_source)
            or not re.fullmatch(r"[0-9a-f]{64}", seeded_source)
            or not hmac.compare_digest(cached_source, seeded_source)
        ):
            raise AgentError("activation baseline is not seeded for this source")
        if require_fresh:
            try:
                last_sync = int(meta_value(db, "last_sync_at"))
            except (TypeError, ValueError):
                last_sync = None
            if last_sync is None or not (
                timestamp - CACHE_MAX_AGE <= last_sync <= timestamp + 60
            ):
                raise AgentError("auth cache is not fresh")
        identity = self.persisted_activation_identity(db)
        if self.persisted_traffic_identity(db) != identity:
            raise AgentError("activation traffic generation does not match seed")
        return seeded_source, identity

    def queue_traffic_sample(self, db, traffic, online, timestamp, identity):
        try:
            identity = validate_hysteria_identity(identity)
        except ValueError:
            raise AgentError("invalid traffic Hysteria identity") from None
        previous_identity = self.persisted_traffic_identity(db)
        generation_changed = (
            previous_identity is not None and previous_identity != identity
        )
        probe = meta_value(db, "probe_device_id")
        known = {
            row["device_id"]
            for row in db.execute("SELECT device_id FROM auth_cache")
        }
        traffic = {
            device_id: values
            for device_id, values in traffic.items()
            if device_id in known and device_id != probe
        }
        online = {
            device_id: count
            for device_id, count in online.items()
            if device_id in known and device_id != probe
        }
        try:
            previous_sample = int(meta_value(db, "last_traffic_sample_at"))
            interval = max(1, min(300, timestamp - previous_sample))
        except (TypeError, ValueError):
            interval = 60
        delta = {}
        for device_id, values in traffic.items():
            previous = db.execute(
                "SELECT tx, rx FROM traffic_baseline WHERE device_id = ?",
                (device_id,),
            ).fetchone()
            if generation_changed or previous is None or (
                values["tx"] < previous["tx"]
                or values["rx"] < previous["rx"]
            ):
                tx, rx = values["tx"], values["rx"]
            else:
                tx = values["tx"] - previous["tx"]
                rx = values["rx"] - previous["rx"]
            if tx or rx:
                delta[device_id] = {"tx": tx, "rx": rx}
            db.execute(
                """INSERT INTO traffic_baseline (device_id, tx, rx)
                     VALUES (?, ?, ?)
                     ON CONFLICT(device_id) DO UPDATE SET
                       tx = excluded.tx, rx = excluded.rx""",
                (device_id, values["tx"], values["rx"]),
            )
        missing = [
            (row["device_id"],)
            for row in db.execute("SELECT device_id FROM traffic_baseline")
            if row["device_id"] not in traffic
        ]
        db.executemany(
            "DELETE FROM traffic_baseline WHERE device_id = ?", missing
        )
        ensure_reportable_traffic(delta)
        for device_id, counters in delta.items():
            previous = db.execute(
                "SELECT tx, rx FROM activation_usage WHERE device_id = ?",
                (device_id,),
            ).fetchone()
            tx = counters["tx"] + (0 if previous is None else previous["tx"])
            rx = counters["rx"] + (0 if previous is None else previous["rx"])
            if not all(bounded_int(value, 0, (1 << 63) - 1) for value in (tx, rx)):
                raise OSError("activation usage is too large")
            db.execute(
                """INSERT INTO activation_usage (device_id, tx, rx)
                     VALUES (?, ?, ?)
                     ON CONFLICT(device_id) DO UPDATE SET
                       tx = excluded.tx, rx = excluded.rx""",
                (device_id, tx, rx),
            )
        set_meta(
            db,
            TRAFFIC_HYSTERIA_IDENTITY_META,
            json.dumps(identity, separators=(",", ":"), sort_keys=True),
        )
        sequence = enqueue(
            db,
            "/internal/v1/traffic",
            {
                "sampled_at": timestamp,
                "interval_seconds": interval,
                "traffic": delta,
                "online": online,
            },
            timestamp,
        )
        set_meta(db, "last_traffic_sample_at", timestamp)
        return traffic, sequence

    @mode_locked
    def collect_traffic_once(self, timestamp=None):
        if self.mode() != "active":
            return False
        timestamp = now_ts() if timestamp is None else timestamp
        traffic, online, identity = self.stats_sample()
        with closing(db_connect(self.cfg["db"])) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                self.queue_traffic_sample(
                    db, traffic, online, timestamp, identity
                )
                db.commit()
            except Exception:
                db.rollback()
                raise
        return True

    @mode_locked
    def checkpoint_handoff(self, timestamp=None):
        mode = self.mode()
        if mode == "shadow":
            with closing(db_connect(self.cfg["db"])) as db:
                return self.persisted_handoff(db)
        if mode != "active":
            return None
        timestamp = now_ts() if timestamp is None else timestamp
        traffic, online, identity = self.stats_sample()
        with closing(db_connect(self.cfg["db"])) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                traffic, sequence = self.queue_traffic_sample(
                    db, traffic, online, timestamp, identity
                )
                usage = {
                    row["device_id"]: {"tx": row["tx"], "rx": row["rx"]}
                    for row in db.execute(
                        "SELECT device_id, tx, rx FROM activation_usage"
                    )
                }
                handoff = {
                    "sequence": sequence,
                    "traffic": traffic,
                    "usage": usage,
                    "hysteria_identity": identity,
                }
                set_meta(
                    db,
                    HANDOFF_TRAFFIC_META,
                    json.dumps(handoff, separators=(",", ":"), sort_keys=True),
                )
                set_meta(db, "mode", "shadow")
                db.commit()
            except Exception:
                db.rollback()
                raise
        with self._connections_lock:
            self._connections = None
            self._connections_at = None
        return handoff

    def clear_domain_gap(self):
        with self._connections_lock:
            self._connections = None
            self._connections_at = None
        with closing(db_connect(self.cfg["db"])) as db:
            delete_meta(db, "last_domain_sample_at")

    @mode_locked
    def collect_domains_once(self, timestamp=None):
        if self.mode() != "active":
            return False
        timestamp = now_ts() if timestamp is None else timestamp
        try:
            payload = self._stats_json("/dump/streams")
            if not isinstance(payload, dict) or set(payload) != {"streams"} or not isinstance(
                payload["streams"], list
            ) or len(payload["streams"]) > 20000:
                raise OSError("invalid stream response")
            with closing(db_connect(self.cfg["db"])) as db:
                probe = meta_value(db, "probe_device_id")
                known = {
                    row["device_id"]
                    for row in db.execute("SELECT device_id FROM auth_cache")
                }
            pairs = set()
            connections = {}
            for stream in payload["streams"]:
                if not isinstance(stream, dict):
                    continue
                device_id = stream.get("auth")
                hostname = stream_hostname(stream)
                if (
                    not isinstance(device_id, str)
                    or not TOKEN_RE.fullmatch(device_id)
                    or device_id not in known
                    or device_id == probe
                    or not hostname
                ):
                    continue
                pairs.add((device_id, hostname))
                connections.setdefault(device_id, set()).add(hostname)
                if len(pairs) > DOMAIN_TOTAL_LIMIT:
                    raise OSError("too many stream hostnames")
        except Exception:
            self.clear_domain_gap()
            raise
        bucket = timestamp - timestamp % 300
        with closing(db_connect(self.cfg["db"])) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                try:
                    previous_sample = int(meta_value(db, "last_domain_sample_at"))
                    elapsed = timestamp - previous_sample
                    elapsed = elapsed if 1 <= elapsed <= 10 else 0
                except (TypeError, ValueError):
                    elapsed = 0
                db.execute(
                    "DELETE FROM domain_buckets WHERE bucket_start < ?",
                    (timestamp - DOMAIN_RETENTION,),
                )
                old_buckets = [
                    row[0] for row in db.execute(
                        "SELECT DISTINCT bucket_start FROM domain_buckets "
                        "WHERE bucket_start < ? ORDER BY bucket_start",
                        (bucket,),
                    )
                ]
                for old_bucket in old_buckets:
                    enqueue_domain_rows(
                        db, old_bucket,
                        db.execute(
                            """SELECT device_id, hostname, observed_seconds
                                 FROM domain_buckets WHERE bucket_start = ?
                              ORDER BY device_id, hostname""",
                            (old_bucket,),
                        ),
                        timestamp,
                    )
                    db.execute(
                        "DELETE FROM domain_buckets WHERE bucket_start = ?",
                        (old_bucket,),
                    )
                if elapsed:
                    existing = {
                        (row["device_id"], row["hostname"]): row["observed_seconds"]
                        for row in db.execute(
                            """SELECT device_id, hostname, observed_seconds
                                 FROM domain_buckets WHERE bucket_start = ?""",
                            (bucket,),
                        )
                    }
                    counts = {}
                    for device_id, _ in existing:
                        counts[device_id] = counts.get(device_id, 0) + 1
                    for device_id, hostname in sorted(pairs):
                        key = (device_id, hostname)
                        if key not in existing and (
                            len(existing) >= DOMAIN_TOTAL_LIMIT
                            or counts.get(device_id, 0) >= DOMAIN_DEVICE_LIMIT
                        ):
                            continue
                        seconds = min(300, existing.get(key, 0) + elapsed)
                        db.execute(
                            """INSERT INTO domain_buckets
                                   (bucket_start, device_id, hostname, observed_seconds)
                                 VALUES (?, ?, ?, ?)
                                 ON CONFLICT(bucket_start, device_id, hostname)
                                 DO UPDATE SET observed_seconds = excluded.observed_seconds""",
                            (bucket, device_id, hostname, seconds),
                        )
                        if key not in existing:
                            counts[device_id] = counts.get(device_id, 0) + 1
                        existing[key] = seconds
                set_meta(db, "last_domain_sample_at", timestamp)
                db.commit()
            except Exception:
                db.rollback()
                raise
        with self._connections_lock:
            self._connections = {
                device_id: tuple(sorted(hostnames)[:DOMAIN_DEVICE_LIMIT])
                for device_id, hostnames in connections.items()
            }
            self._connections_at = timestamp
        return True

    def auth_health(self):
        started = time.monotonic()
        connection = http.client.HTTPConnection(
            self.cfg["auth_listen"], self.cfg["auth_port"], timeout=2
        )
        body = b'{"auth":""}'
        try:
            connection.request(
                "POST", "/auth", body,
                {"Content-Type": "application/json", "Content-Length": str(len(body))},
            )
            response = connection.getresponse()
            payload = json.loads(response.read().decode("utf-8"))
            ok = response.status == 200 and payload == {"ok": False, "id": ""}
        except Exception:
            ok = False
        finally:
            connection.close()
        return ok, min(60000, int((time.monotonic() - started) * 1000))

    @mode_locked
    def heartbeat_payload(self, timestamp=None):
        timestamp = now_ts() if timestamp is None else timestamp
        mode = self.mode()
        auth_ok, latency = self.auth_health()
        cache_ok, cache_age, config_version, last_sync = cache_state(
            self.cfg["db"], timestamp
        )
        stats_ok = None
        online = None
        previous_online_observed_at = self._online_observed_at
        if mode == "active":
            try:
                online = self.validate_online(self._stats_json("/online"))
                stats_ok = True
                self._online_observed_at = timestamp
            except Exception:
                stats_ok = False
                self._online_observed_at = None
        else:
            self._online_observed_at = None
        with closing(db_connect(self.cfg["db"])) as db:
            try:
                last_report = int(meta_value(db, "last_report_at"))
            except (TypeError, ValueError):
                last_report = None
            pending_events = db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            try:
                applied_auth_revision = int(
                    meta_value(db, APPLIED_AUTH_REVISION_META)
                )
                if not bounded_int(
                    applied_auth_revision, 1, (1 << 63) - 1
                ):
                    raise ValueError
            except (TypeError, ValueError):
                applied_auth_revision = None
            try:
                last_traffic_ack = int(meta_value(db, LAST_TRAFFIC_ACK_META))
                if not bounded_int(last_traffic_ack, 0, timestamp):
                    delete_meta(db, LAST_TRAFFIC_ACK_META)
                    last_traffic_ack = None
            except (TypeError, ValueError):
                last_traffic_ack = None
            drain = None
            if mode == "active":
                ordinary_online = None
                zero_since = None
                if stats_ok:
                    probe = meta_value(db, "probe_device_id")
                    ordinary_online = sum(
                        device_id != probe for device_id in online
                    )
                    if ordinary_online:
                        delete_meta(db, ONLINE_ZERO_SINCE_META)
                    else:
                        continuous = bounded_int(
                            previous_online_observed_at,
                            timestamp - ONLINE_OBSERVATION_MAX_GAP,
                            timestamp,
                        )
                        try:
                            zero_since = int(meta_value(db, ONLINE_ZERO_SINCE_META))
                            if not continuous or not bounded_int(
                                zero_since, 0, previous_online_observed_at
                            ):
                                raise ValueError
                        except (TypeError, ValueError):
                            zero_since = timestamp
                            set_meta(db, ONLINE_ZERO_SINCE_META, zero_since)
                            delete_meta(db, LAST_TRAFFIC_ACK_META)
                            last_traffic_ack = None
                else:
                    delete_meta(db, ONLINE_ZERO_SINCE_META)
                drain = {
                    "ordinary_online_devices": ordinary_online,
                    "ordinary_online_zero_since": zero_since,
                    "pending_events": pending_events,
                    "last_traffic_sample_acked_at": last_traffic_ack,
                }
            else:
                delete_meta(db, ONLINE_ZERO_SINCE_META)
        connections = None
        if mode == "active" and stats_ok:
            with self._connections_lock:
                if (
                    self._connections is not None
                    and self._connections_at is not None
                    and timestamp - 15 <= self._connections_at <= timestamp + 60
                ):
                    connections = {
                        "observed_at": self._connections_at,
                        "devices": {
                            device_id: list(hostnames)
                            for device_id, hostnames in self._connections.items()
                        },
                    }
        payload = {
            "checked_at": timestamp,
            "agent_version": VERSION,
            "mode": mode,
            "auth": {"ok": auth_ok, "latency_ms": latency},
            "cache": {
                "ok": cache_ok,
                "age_seconds": cache_age,
                "config_version": config_version,
            },
            "stats": {"ok": stats_ok},
            "last_sync_at": last_sync,
            "last_report_at": last_report,
            "connections": connections,
        }
        if applied_auth_revision is not None:
            payload["applied_auth_revision"] = applied_auth_revision
        if drain is not None:
            payload["drain"] = drain
        try:
            with open("/proc/stat", encoding="ascii") as source:
                counters = cpu_counters(source.readline())
            load = cpu_percent(self._cpu_counters, counters)
            self._cpu_counters = counters
        except (OSError, ValueError, IndexError):
            self._cpu_counters = None
            load = None
        payload["cpu_percent"] = load
        return payload

    @mode_locked
    def queue_heartbeat(self, timestamp=None):
        timestamp = now_ts() if timestamp is None else timestamp
        payload = self.heartbeat_payload(timestamp)
        return queue_event(
            self.cfg["db"], "/internal/v1/heartbeat",
            payload, timestamp, True, expected_mode=payload["mode"],
        )

    @mode_locked
    def activate(self, timestamp=None, require_fresh=True):
        timestamp = now_ts() if timestamp is None else timestamp
        if self.mode() == "active":
            return False
        with closing(db_connect(self.cfg["db"])) as db:
            _, expected_identity = self.require_activation_seed(
                db, timestamp, require_fresh
            )
        traffic, _, current_identity = self.stats_sample()
        if current_identity != expected_identity:
            raise AgentError("Hysteria process changed since activation seed")
        with closing(db_connect(self.cfg["db"])) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                if meta_value(db, "mode") != "shadow":
                    raise AgentError("Agent is not shadow")
                _, stored_identity = self.require_activation_seed(
                    db, timestamp, require_fresh
                )
                if stored_identity != expected_identity:
                    raise AgentError("activation Hysteria identity changed")
                probe = meta_value(db, "probe_device_id")
                known = {
                    row["device_id"]
                    for row in db.execute("SELECT device_id FROM auth_cache")
                }
                current = {
                    device_id: counters
                    for device_id, counters in traffic.items()
                    if device_id in known and device_id != probe
                }
                seeded = {
                    row["device_id"]: {"tx": row["tx"], "rx": row["rx"]}
                    for row in db.execute(
                        "SELECT device_id, tx, rx FROM traffic_baseline"
                    )
                }
                if set(current) != set(seeded) or any(
                    current[device_id][name] < counters[name]
                    for device_id, counters in seeded.items()
                    for name in ("tx", "rx")
                ):
                    raise AgentError("traffic counters changed since activation seed")
                self.queue_traffic_sample(
                    db, traffic, {}, timestamp, current_identity
                )
                delete_meta(db, "last_domain_sample_at")
                delete_meta(db, ACTIVATION_BASELINE_SOURCE_META)
                delete_meta(db, ACTIVATION_HYSTERIA_IDENTITY_META)
                set_meta(db, "mode", "active")
                db.commit()
            except Exception:
                db.rollback()
                raise
        return True

    @mode_locked
    def shadow(self):
        with closing(db_connect(self.cfg["db"])) as db:
            set_meta(db, "mode", "shadow")
        with self._connections_lock:
            self._connections = None
            self._connections_at = None

    @mode_locked
    def resume_active(self):
        if self.mode() == "active":
            return False
        with closing(db_connect(self.cfg["db"])) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                delete_meta(db, HANDOFF_TRAFFIC_META)
                delete_meta(db, ACTIVATION_BASELINE_SOURCE_META)
                delete_meta(db, ACTIVATION_HYSTERIA_IDENTITY_META)
                set_meta(db, "mode", "active")
                db.commit()
            except Exception:
                db.rollback()
                raise
        return True

    def status(self, timestamp=None):
        timestamp = now_ts() if timestamp is None else timestamp
        fresh, age, version, last_sync = cache_state(self.cfg["db"], timestamp)
        with closing(db_connect(self.cfg["db"])) as db:
            pending = db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            source_digest = meta_value(db, MIGRATION_SOURCE_SHA256_META)
            if source_digest is not None and not re.fullmatch(
                r"[0-9a-f]{64}", source_digest
            ):
                raise AgentError("invalid cached migration source digest")
            activation_source = meta_value(db, ACTIVATION_BASELINE_SOURCE_META)
            if activation_source is not None and not re.fullmatch(
                r"[0-9a-f]{64}", activation_source
            ):
                raise AgentError("invalid activation baseline source digest")
            handoff = self.persisted_handoff(db)
            handoff_traffic = None
            handoff_usage = None
            handoff_hysteria_identity = None
            handoff_sequence = None
            handoff_pending = None
            if handoff is not None:
                handoff_traffic = handoff["traffic"]
                handoff_usage = handoff["usage"]
                handoff_hysteria_identity = handoff["hysteria_identity"]
                handoff_sequence = handoff["sequence"]
                handoff_pending = db.execute(
                    "SELECT 1 FROM events WHERE sequence = ?",
                    (handoff_sequence,),
                ).fetchone() is not None
        return {
            "mode": self.mode(),
            "instance_id": self.instance_id,
            "cache_fresh": fresh,
            "cache_age_seconds": age,
            "config_version": version,
            "last_sync_at": last_sync,
            "pending_events": pending,
            "migration_source_sha256": source_digest,
            "activation_baseline_source_sha256": activation_source,
            "handoff_traffic": handoff_traffic,
            "handoff_usage": handoff_usage,
            "handoff_hysteria_identity": handoff_hysteria_identity,
            "handoff_sequence": handoff_sequence,
            "handoff_pending": handoff_pending,
        }

    def log_failure(self, operation, error):
        current = time.monotonic()
        if current - self._last_log.get(operation, -300) >= 300:
            print(
                f"{operation} unavailable ({type(error).__name__})",
                file=sys.stderr,
                flush=True,
            )
            self._last_log[operation] = current

    def sender_loop(self, stop_event):
        while not stop_event.is_set():
            try:
                self.flush_kicks()
                if not self.send_once():
                    stop_event.wait(1)
            except Exception as error:
                self.log_failure("central", error)
                stop_event.wait(2)

    def scheduler_loop(self, stop_event):
        next_sync = next_heartbeat = next_domain = next_cleanup = time.monotonic()
        next_traffic = time.monotonic() + 60
        previous_mode = None
        while not stop_event.is_set():
            current = time.monotonic()
            try:
                mode = self.mode()
            except Exception as error:
                self.log_failure("mode", error)
                stop_event.wait(1)
                continue
            if mode != previous_mode:
                if mode == "active":
                    next_domain = current
                    next_traffic = current + 60
                else:
                    with self._connections_lock:
                        self._connections = None
                        self._connections_at = None
                previous_mode = mode
            if current >= next_sync:
                next_sync = current + 30
                try:
                    self.queue_snapshot()
                except Exception as error:
                    self.log_failure("snapshot", error)
            if current >= next_cleanup:
                next_cleanup = current + 300
                try:
                    self.purge_domains()
                except Exception as error:
                    self.log_failure("domain cleanup", error)
            if current >= next_heartbeat:
                next_heartbeat = current + 15
                try:
                    self.queue_heartbeat()
                except Exception as error:
                    self.log_failure("heartbeat", error)
            if mode == "active" and current >= next_domain:
                next_domain = current + 5
                try:
                    self.collect_domains_once()
                except Exception as error:
                    self.log_failure("domains", error)
            if mode == "active" and current >= next_traffic:
                next_traffic = current + 60
                try:
                    self.collect_traffic_once()
                except Exception as error:
                    self.log_failure("traffic", error)
            stop_event.wait(0.5)

    def run(self):
        self.purge_domains()
        server = AuthServer(
            (self.cfg["auth_listen"], self.cfg["auth_port"]),
            make_auth_handler(self.cfg["db"]),
        )
        stop_event = threading.Event()
        threading.Thread(
            target=self.sender_loop, args=(stop_event,), daemon=True
        ).start()
        threading.Thread(
            target=self.scheduler_loop, args=(stop_event,), daemon=True
        ).start()
        try:
            server.serve_forever()
        finally:
            stop_event.set()
            server.server_close()


def self_test():
    with tempfile.TemporaryDirectory() as tmp:
        key = bytes(range(32))
        key_text = base64.urlsafe_b64encode(key).rstrip(b"=").decode()
        key_path = os.path.join(tmp, "node.key")
        stats_secret_path = os.path.join(tmp, "stats.secret")
        with open(key_path, "w", encoding="ascii") as output:
            output.write(key_text + "\n")
        with open(stats_secret_path, "w", encoding="utf-8") as output:
            output.write("stats-secret\n")
        if os.name != "nt":
            os.chmod(key_path, 0o600)
            os.chmod(stats_secret_path, 0o600)

        device = "device_selftest_01"
        blocked_device = "device_selftest_02"
        probe = "probe_selftest_001"
        unknown = "unknown_selftest_1"
        credential = "selftest:raw-credential"
        state = {
            "traffic": {
                device: {"tx": 100, "rx": 200},
                probe: {"tx": 50, "rx": 60},
                unknown: {"tx": 700, "rx": 800},
                "test": {"tx": 1, "rx": 2},
            },
            "online": {device: 1, probe: 1, unknown: 1, "test": 1},
            "streams": [],
            "hits": [],
            "kicks": [],
            "fail_streams": False,
            "fail_online": False,
            "fail_kick": False,
            "block_path": None,
            "block_entered": threading.Event(),
            "block_release": threading.Event(),
        }

        class StatsHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, _format, *args):
                pass

            def reply(self, status, payload=b""):
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_GET(self):
                if self.headers.get("Authorization") != "stats-secret":
                    self.reply(401)
                    return
                state["hits"].append(self.path)
                if self.path == state["block_path"]:
                    state["block_entered"].set()
                    if not state["block_release"].wait(5):
                        self.reply(500)
                        return
                if self.path == "/dump/streams" and state["fail_streams"]:
                    self.reply(500)
                    return
                if self.path == "/online" and state["fail_online"]:
                    self.reply(500)
                    return
                values = {
                    "/traffic": state["traffic"],
                    "/online": state["online"],
                    "/dump/streams": {"streams": state["streams"]},
                }
                if self.path not in values:
                    self.reply(404)
                    return
                self.reply(200, json_body(values[self.path]))

            def do_POST(self):
                state["hits"].append(self.path)
                if (
                    self.path != "/kick"
                    or self.headers.get("Authorization") != "stats-secret"
                ):
                    self.reply(404)
                    return
                if state["fail_kick"]:
                    self.reply(500)
                    return
                length = int(self.headers.get("Content-Length", "0"))
                state["kicks"].append(json.loads(self.rfile.read(length)))
                self.reply(200, b"{}")

        stats_server = http.server.ThreadingHTTPServer(
            ("127.0.0.1", 0), StatsHandler
        )
        stats_thread = threading.Thread(target=stats_server.serve_forever)
        stats_thread.start()
        config = {
            "db": os.path.join(tmp, "agent.db"),
            "node_id": "selftest-node",
            "central_url": "https://central.example.test",
            "node_key": key_path,
            "auth_listen": "127.0.0.1",
            "auth_port": 18081,
            "stats_url": f"http://127.0.0.1:{stats_server.server_port}",
            "stats_secret": stats_secret_path,
        }
        agent = NodeAgent(config)
        first_instance = agent.instance_id
        auth_server = AuthServer(("127.0.0.1", 0), make_auth_handler(config["db"]))
        agent.cfg["auth_port"] = auth_server.server_port
        auth_thread = threading.Thread(target=auth_server.serve_forever)
        auth_thread.start()

        migration_digest = hashlib.sha256(b"sealed migration source").hexdigest()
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

        def make_seed(traffic, source=migration_digest, identity=None):
            return {
                "source_sha256": source,
                "traffic": traffic,
                "hysteria_identity": dict(
                    current_hysteria_identity[0] if identity is None else identity
                ),
            }

        agent.hysteria_identity = fake_hysteria_identity
        proc_root = os.path.join(tmp, "proc")
        os.makedirs(os.path.join(proc_root, "sys", "kernel", "random"))
        os.makedirs(os.path.join(proc_root, "4321"))
        with open(
            os.path.join(proc_root, "sys", "kernel", "random", "boot_id"),
            "w",
            encoding="ascii",
        ) as output:
            output.write(first_hysteria_identity["boot_id"] + "\n")
        with open(
            os.path.join(proc_root, "4321", "stat"), "wb"
        ) as output:
            output.write(
                b"4321 (hy) steria) S " + b"0 " * 18 + b"9876 0\n"
            )
        assert read_hysteria_identity(4321, proc_root) == {
            "boot_id": first_hysteria_identity["boot_id"],
            "pid": 4321,
            "start_ticks": 9876,
        }
        with open(
            os.path.join(proc_root, "4321", "stat"), "wb"
        ) as output:
            output.write(b"9999 (forged) S " + b"0 " * 18 + b"9876 0\n")
        try:
            read_hysteria_identity(4321, proc_root)
            raise AssertionError("forged proc identity was accepted")
        except OSError:
            pass
        snapshot = {
            "full": True,
            "generated_at": now_ts(),
            "config_version": 7,
            "auth_revision": 9,
            "migration_source_sha256": migration_digest,
            "devices": [
                {
                    "device_id": device,
                    "credential_sha256": hashlib.sha256(
                        credential.encode()
                    ).hexdigest(),
                    "status": "allowed",
                    "expires_at": None,
                    "probe": False,
                },
                {
                    "device_id": blocked_device,
                    "credential_sha256": hashlib.sha256(b"blocked").hexdigest(),
                    "status": "disabled",
                    "expires_at": None,
                    "probe": False,
                },
                {
                    "device_id": probe,
                    "credential_sha256": hashlib.sha256(b"probe").hexdigest(),
                    "status": "allowed",
                    "expires_at": None,
                    "probe": True,
                },
            ],
        }
        deliveries = []
        fail_sequences = set()
        traffic_blocks = [device]
        heartbeat_status = [200]
        snapshot_reply = [(200, json_body(snapshot))]

        def fake_post(event):
            deliveries.append(
                (event["sequence"], event["path"], bytes(event["body"]))
            )
            if event["sequence"] in fail_sequences:
                fail_sequences.remove(event["sequence"])
                raise OSError("lost response")
            if event["path"] == "/internal/v1/auth/snapshot":
                return snapshot_reply[0]
            if event["path"] == "/internal/v1/traffic":
                return 200, json_body(
                    {"ok": True, "blocked_device_ids": list(traffic_blocks)}
                )
            if event["path"] == "/internal/v1/domains":
                observations = json.loads(event["body"])["observations"]
                stored = sum(len(hostnames) for hostnames in observations.values())
                return 200, json_body({"ok": True, "stored": stored})
            if event["path"] == "/internal/v1/heartbeat":
                if heartbeat_status[0] == 400:
                    return 400, b'{"error":"invalid request"}'
                return 200, json_body(
                    {
                        "ok": True,
                        "server_time": now_ts(),
                        "node_config_version": 7,
                    }
                )
            raise AssertionError("unexpected fake event")

        agent.post_event = fake_post

        if os.name != "nt":
            race_config = {**config, "db": os.path.join(tmp, "send-race.db")}
            sender_a = NodeAgent(race_config)
            sender_b = NodeAgent(race_config)
            race_sequence = queue_event(
                race_config["db"], "/internal/v1/auth/snapshot", {}, now_ts()
            )
            first_entered = threading.Event()
            first_release = threading.Event()
            second_selected = threading.Event()
            race_posts = []
            race_results = []

            def first_post(event):
                race_posts.append(("a", event["sequence"]))
                first_entered.set()
                if not first_release.wait(5):
                    raise AssertionError("send lock self-test timed out")
                return 200, json_body(snapshot)

            def second_post(event):
                race_posts.append(("b", event["sequence"]))
                return 200, json_body(snapshot)

            second_current = sender_b.current_event

            def observed_second_current():
                second_selected.set()
                return second_current()

            sender_a.post_event = first_post
            sender_b.post_event = second_post
            sender_b.current_event = observed_second_current

            def race_send(label, sender):
                race_results.append((label, sender.send_once()))

            first_thread = threading.Thread(target=race_send, args=("a", sender_a))
            second_thread = threading.Thread(target=race_send, args=("b", sender_b))
            first_thread.start()
            assert first_entered.wait(2)
            second_thread.start()
            try:
                assert not second_selected.wait(0.2)
            finally:
                first_release.set()
            first_thread.join(5)
            second_thread.join(5)
            assert not first_thread.is_alive() and not second_thread.is_alive()
            assert race_posts == [("a", race_sequence)]
            assert sorted(race_results) == [("a", True), ("b", False)]

        def auth_request(value):
            connection = http.client.HTTPConnection(
                "127.0.0.1", auth_server.server_port, timeout=2
            )
            body = json_body({"addr": "127.0.0.1:1", "auth": value, "tx": 0})
            connection.request(
                "POST", "/auth", body, {"Content-Type": "application/json"}
            )
            response = connection.getresponse()
            result = response.status, json.loads(response.read())
            connection.close()
            return result

        try:
            assert request_signature(
                key, "node-1", "instance_1234567", 42,
                "/internal/v1/auth/snapshot", 1_800_000_000,
                b'{"full":true}',
            ) == "5b0fb8284c079713109eb7407cb111c8a591e3d406b803b4b2f90fe6a7d2ec7e"
            canonical = request_canonical(
                "node-1", "instance_1234567", 42,
                "/internal/v1/auth/snapshot", 1_800_000_000,
                b'{"full":true}',
            )
            response_body = b'{"ok":true}'
            response_time = 1_800_000_001
            headers = http.client.HTTPMessage()
            for name, value in (
                ("Content-Length", len(response_body)),
                ("X-Sam-Node", "node-1"),
                ("X-Sam-Instance", "instance_1234567"),
                ("X-Sam-Sequence", 42),
                ("X-Sam-Timestamp", response_time),
                ("X-Sam-Body-SHA256", hashlib.sha256(response_body).hexdigest()),
                (
                    "X-Sam-Signature",
                    response_signature(
                        key, "node-1", "instance_1234567", 42, canonical,
                        200, response_time, response_body,
                    ),
                ),
            ):
                headers.add_header(name, str(value))
            verify_response(
                key, "node-1", "instance_1234567", 42, canonical, 200,
                headers, response_body, response_time,
            )
            try:
                verify_response(
                    key, "node-1", "instance_1234567", 42, canonical, 200,
                    headers, response_body + b"x", response_time,
                )
                raise AssertionError("tampered central response accepted")
            except AgentError:
                pass

            agent.queue_snapshot()
            assert agent.send_once()
            assert validate_snapshot(
                {
                    key: value
                    for key, value in snapshot.items()
                    if key != "migration_source_sha256"
                },
                now_ts(),
            )
            assert validate_snapshot(
                {**snapshot, "migration_source_sha256": None}, now_ts()
            )
            legacy_snapshot = {
                key: value
                for key, value in snapshot.items()
                if key not in {"auth_revision", "migration_source_sha256"}
            }
            assert validate_snapshot(legacy_snapshot, now_ts())
            assert validate_snapshot(
                {
                    key: value
                    for key, value in snapshot.items()
                    if key != "auth_revision"
                },
                now_ts(),
            )
            assert validate_snapshot(
                {
                    key: value
                    for key, value in snapshot.items()
                    if key != "migration_source_sha256"
                },
                now_ts(),
            )
            for invalid_revision in (True, 0, 1 << 63, None, "9"):
                try:
                    validate_snapshot(
                        {**snapshot, "auth_revision": invalid_revision}, now_ts()
                    )
                    raise AssertionError("invalid auth revision accepted")
                except AgentError:
                    pass
            assert auth_request(credential) == (200, {"ok": True, "id": device})
            assert auth_request("wrong") == (200, {"ok": False, "id": ""})
            assert auth_request(None) == (200, {"ok": False, "id": ""})
            with closing(db_connect(config["db"])) as db:
                received = int(meta_value(db, "last_sync_at"))
                assert meta_value(db, MIGRATION_SOURCE_SHA256_META) == migration_digest
                assert meta_value(db, "applied_auth_revision") == "9"
                assert db.execute("SELECT COUNT(*) FROM kick_pending").fetchone()[0] == 1
            assert agent.status()["migration_source_sha256"] == migration_digest
            assert authenticate(config["db"], credential, received + CACHE_MAX_AGE) == device
            assert authenticate(
                config["db"], credential, received + CACHE_MAX_AGE + 1
            ) is None
            with closing(db_connect(config["db"])) as db:
                set_meta(db, "last_sync_at", now_ts())
            invalid = {
                **snapshot,
                "migration_source_sha256": hashlib.sha256(
                    b"invalid migration source"
                ).hexdigest(),
                "devices": snapshot["devices"] * 2,
            }
            try:
                with closing(db_connect(config["db"])) as db:
                    apply_snapshot(db, invalid, now_ts())
                raise AssertionError("duplicate snapshot accepted")
            except AgentError:
                pass
            assert authenticate(config["db"], credential) == device
            assert agent.status()["migration_source_sha256"] == migration_digest
            with closing(db_connect(config["db"])) as db:
                db.execute("BEGIN IMMEDIATE")
                apply_snapshot(db, legacy_snapshot, now_ts())
                db.commit()
                assert meta_value(db, MIGRATION_SOURCE_SHA256_META) is None
                assert meta_value(db, "applied_auth_revision") is None
                assert "applied_auth_revision" not in agent.heartbeat_payload()
                db.execute("BEGIN IMMEDIATE")
                apply_snapshot(db, snapshot, now_ts())
                db.commit()
                assert meta_value(db, MIGRATION_SOURCE_SHA256_META) == migration_digest
                assert meta_value(db, "applied_auth_revision") == "9"

            shadow_hits = len(state["hits"])
            assert agent.collect_traffic_once() is False
            shadow_heartbeat = agent.heartbeat_payload()
            assert shadow_heartbeat["stats"] == {"ok": None}
            assert shadow_heartbeat["connections"] is None
            assert shadow_heartbeat["applied_auth_revision"] == 9
            assert "drain" not in shadow_heartbeat
            assert len(state["hits"]) == shadow_hits
            agent.queue_heartbeat()
            assert agent.send_once()

            superseded_sequence = agent.queue_snapshot()
            snapshot_reply[0] = (409, b'{"error":"snapshot_superseded"}')
            assert agent.send_once()
            replacement = agent.current_event()
            assert replacement["path"] == "/internal/v1/auth/snapshot"
            assert replacement["sequence"] > superseded_sequence
            snapshot_reply[0] = (200, json_body(snapshot))
            assert agent.send_once()

            conflict_sequence = agent.queue_snapshot()
            snapshot_reply[0] = (409, b'{"error":"sequence conflict"}')
            try:
                agent.send_once()
                raise AssertionError("unrelated snapshot conflict was discarded")
            except CentralRejected:
                pass
            assert agent.current_event()["sequence"] == conflict_sequence
            snapshot_reply[0] = (200, json_body(snapshot))
            assert agent.send_once()

            rollback_sequence = agent.queue_snapshot()
            with closing(db_connect(config["db"])) as db:
                original_next_sequence = meta_value(db, "next_sequence")
                set_meta(db, "next_sequence", rollback_sequence)
            snapshot_reply[0] = (409, b'{"error":"snapshot_superseded"}')
            try:
                agent.send_once()
                raise AssertionError("non-increasing replacement sequence was accepted")
            except AgentError:
                pass
            assert agent.current_event()["sequence"] == rollback_sequence
            with closing(db_connect(config["db"])) as db:
                set_meta(db, "next_sequence", original_next_sequence)
            assert agent.send_once()
            assert agent.current_event()["sequence"] > rollback_sequence
            snapshot_reply[0] = (200, json_body(snapshot))
            assert agent.send_once()

            state["fail_kick"] = True
            try:
                agent.activate()
                raise AssertionError("activation without a baseline seed succeeded")
            except AgentError:
                pass
            try:
                agent.seed_activation_baseline({
                    "source_sha256": migration_digest,
                    "traffic": {device: {"tx": 100, "rx": 200}},
                })
                raise AssertionError("legacy activation seed was accepted")
            except AgentError:
                pass
            for invalid_identity in (
                {**first_hysteria_identity, "pid": True},
                {**first_hysteria_identity, "start_ticks": 0},
                {**first_hysteria_identity, "boot_id": "not-a-boot-id"},
            ):
                try:
                    agent.seed_activation_baseline(
                        make_seed(
                            {device: {"tx": 100, "rx": 200}},
                            identity=invalid_identity,
                        )
                    )
                    raise AssertionError("invalid Hysteria identity was accepted")
                except AgentError:
                    pass
            assert agent.seed_activation_baseline(
                make_seed({device: {"tx": 100, "rx": 200}})
            ) == {device: {"tx": 100, "rx": 200}}
            assert agent.status()["activation_baseline_source_sha256"] == (
                migration_digest
            )
            current_hysteria_identity[0] = second_hysteria_identity
            try:
                agent.activate()
                raise AssertionError("activation accepted a changed Hysteria process")
            except AgentError:
                pass
            current_hysteria_identity[0] = first_hysteria_identity
            identity_reads = iter(
                (first_hysteria_identity, second_hysteria_identity)
            )
            agent.hysteria_identity = lambda: dict(next(identity_reads))
            try:
                agent.activate()
                raise AssertionError("activation accepted a mid-read process change")
            except AgentError:
                pass
            finally:
                agent.hysteria_identity = fake_hysteria_identity
            with closing(db_connect(config["db"])) as db:
                assert meta_value(db, "mode") == "shadow"
                assert meta_value(db, ACTIVATION_HYSTERIA_IDENTITY_META) is not None
                assert not db.execute("SELECT 1 FROM activation_usage").fetchone()
            state["traffic"][blocked_device] = {"tx": 1, "rx": 1}
            try:
                agent.activate()
                raise AssertionError("activation accepted a device missing from seed")
            except AgentError:
                pass
            del state["traffic"][blocked_device]
            state["traffic"][device] = {"tx": 99, "rx": 200}
            try:
                agent.activate()
                raise AssertionError("activation accepted regressed traffic counters")
            except AgentError:
                pass
            state["traffic"][device] = {"tx": 100, "rx": 200}
            agent.activate()
            assert agent.mode() == "active"
            assert agent.status()["activation_baseline_source_sha256"] is None
            with closing(db_connect(config["db"])) as db:
                assert meta_value(db, ACTIVATION_HYSTERIA_IDENTITY_META) is None
                assert [row["device_id"] for row in db.execute(
                    "SELECT device_id FROM traffic_baseline ORDER BY device_id"
                )] == [device]
            cutover_event = agent.current_event()
            cutover_payload = json.loads(cutover_event["body"])
            assert cutover_payload["traffic"] == {}
            assert cutover_payload["online"] == {}
            traffic_blocks.clear()
            state["online"][blocked_device] = 1
            assert agent.send_once()
            traffic_blocks.append(device)
            try:
                agent.flush_kicks()
                raise AssertionError("failed kick unexpectedly succeeded")
            except OSError:
                pass
            state["fail_kick"] = False
            assert agent.flush_kicks()
            assert state["kicks"] == [[blocked_device]]
            state["kicks"].clear()
            del state["online"][blocked_device]
            with closing(db_connect(config["db"])) as db:
                db.execute(
                    "INSERT INTO kick_pending (device_id) VALUES (?)",
                    (blocked_device,),
                )
            state["fail_online"] = True
            try:
                agent.flush_kicks()
                raise AssertionError("kick proceeded without online state")
            except OSError:
                pass
            state["fail_online"] = False
            assert agent.flush_kicks()
            assert state["kicks"] == [], "offline kick would poison the next connection"
            with closing(db_connect(config["db"])) as db:
                assert db.execute("SELECT COUNT(*) FROM kick_pending").fetchone()[0] == 0

            bulk_kicks = [
                f"bulk_{index:05d}" + "x" * 118 for index in range(9000)
            ]
            assert len(json.dumps(bulk_kicks, separators=(",", ":")).encode()) > MAX_EVENT_BODY
            with closing(db_connect(config["db"])) as db:
                db.executemany(
                    "INSERT INTO kick_pending (device_id) VALUES (?)",
                    ((device_id,) for device_id in bulk_kicks),
                )
            previous_online = state["online"]
            state["online"] = {device_id: 1 for device_id in bulk_kicks[:4000]}
            while agent.flush_kicks():
                pass
            assert all(len(batch) <= KICK_BATCH_LIMIT for batch in state["kicks"])
            assert [item for batch in state["kicks"] for item in batch] == bulk_kicks[:4000]
            state["online"] = previous_online
            with closing(db_connect(config["db"])) as db:
                assert db.execute(
                    "SELECT COUNT(*) FROM kick_pending"
                ).fetchone()[0] == 0
            state["kicks"].clear()

            state["traffic"][device] = {"tx": 130, "rx": 250}
            state["traffic"][probe] = {"tx": 999, "rx": 999}
            assert agent.activate() is False
            sample_time = now_ts()
            agent.collect_traffic_once(sample_time)
            traffic_event = agent.current_event()
            traffic_payload = json.loads(traffic_event["body"])
            assert traffic_payload["traffic"] == {device: {"tx": 30, "rx": 50}}
            assert traffic_payload["online"] == {device: 1}
            with closing(db_connect(config["db"])) as db:
                ack_before_lost_response = meta_value(db, LAST_TRAFFIC_ACK_META)
            fail_sequences.add(traffic_event["sequence"])
            try:
                agent.send_once()
                raise AssertionError("lost response removed event")
            except OSError:
                pass
            with closing(db_connect(config["db"])) as db:
                assert meta_value(db, LAST_TRAFFIC_ACK_META) == ack_before_lost_response
            restarted = NodeAgent(config)
            restarted.hysteria_identity = fake_hysteria_identity
            restarted.cfg["auth_port"] = auth_server.server_port
            restarted.post_event = fake_post
            assert restarted.instance_id == first_instance
            state["fail_kick"] = True
            assert restarted.send_once()
            assert deliveries[-1] == deliveries[-2]
            with closing(db_connect(config["db"])) as db:
                assert int(meta_value(db, LAST_TRAFFIC_ACK_META)) == sample_time
            assert authenticate(config["db"], credential) is None
            with closing(db_connect(config["db"])) as db:
                assert db.execute("SELECT COUNT(*) FROM kick_pending").fetchone()[0] == 1
            state["fail_kick"] = False
            assert restarted.flush_kicks()
            assert state["kicks"] == [[device]]

            traffic_blocks.clear()
            with closing(db_connect(config["db"])) as db:
                delete_meta(db, TRAFFIC_HYSTERIA_IDENTITY_META)
            state["traffic"] = {device: {"tx": 140, "rx": 260}}
            restarted.collect_traffic_once(sample_time + 1)
            assert json.loads(restarted.current_event()["body"])["traffic"] == {
                device: {"tx": 10, "rx": 10}
            }
            assert restarted.send_once()

            current_hysteria_identity[0] = second_hysteria_identity
            state["traffic"] = {device: {"tx": 500, "rx": 600}}
            restarted.collect_traffic_once(sample_time + 30)
            assert json.loads(restarted.current_event()["body"])["traffic"] == {
                device: {"tx": 500, "rx": 600}
            }
            assert restarted.send_once()
            identity_reads = iter(
                (second_hysteria_identity, first_hysteria_identity)
            )
            restarted.hysteria_identity = lambda: dict(next(identity_reads))
            state["traffic"] = {device: {"tx": 510, "rx": 620}}
            try:
                restarted.collect_traffic_once(sample_time + 45)
                raise AssertionError("mid-read Hysteria restart was accepted")
            except AgentError:
                pass
            finally:
                restarted.hysteria_identity = fake_hysteria_identity
            with closing(db_connect(config["db"])) as db:
                baseline = db.execute(
                    "SELECT tx, rx FROM traffic_baseline WHERE device_id = ?",
                    (device,),
                ).fetchone()
                assert tuple(baseline) == (500, 600)
                assert not db.execute("SELECT 1 FROM events").fetchone()

            state["traffic"] = {device: {"tx": 5, "rx": 6}}
            state["online"] = {device: 1}
            restarted.collect_traffic_once(sample_time + 60)
            reset_event = restarted.current_event()
            assert json.loads(reset_event["body"])["traffic"] == {
                device: {"tx": 5, "rx": 6}
            }
            assert restarted.send_once()

            state["traffic"] = {}
            restarted.collect_traffic_once(sample_time + 120)
            empty_event = restarted.current_event()
            assert json.loads(empty_event["body"])["traffic"] == {}
            assert restarted.send_once()
            state["traffic"] = {device: {"tx": 7, "rx": 9}}
            restarted.collect_traffic_once(sample_time + 180)
            reappeared_event = restarted.current_event()
            assert json.loads(reappeared_event["body"])["traffic"] == {
                device: {"tx": 7, "rx": 9}
            }
            assert restarted.send_once()

            state["online"] = {device: 1}
            online_heartbeat = restarted.heartbeat_payload(sample_time + 181)
            assert online_heartbeat["drain"] == {
                "ordinary_online_devices": 1,
                "ordinary_online_zero_since": None,
                "pending_events": 0,
                "last_traffic_sample_acked_at": sample_time + 180,
            }
            state["online"] = {probe: 1}
            zero_heartbeat = restarted.heartbeat_payload(sample_time + 182)
            assert zero_heartbeat["drain"] == {
                "ordinary_online_devices": 0,
                "ordinary_online_zero_since": sample_time + 182,
                "pending_events": 0,
                "last_traffic_sample_acked_at": None,
            }
            assert restarted.heartbeat_payload(sample_time + 183)["drain"][
                "ordinary_online_zero_since"
            ] == sample_time + 182
            state["online"] = {device: 1}
            assert restarted.heartbeat_payload(sample_time + 184)["drain"][
                "ordinary_online_zero_since"
            ] is None

            state["online"] = {probe: 1}
            assert restarted.heartbeat_payload(sample_time + 185)["drain"][
                "ordinary_online_zero_since"
            ] == sample_time + 185
            with closing(db_connect(config["db"])) as db:
                set_meta(db, LAST_TRAFFIC_ACK_META, sample_time + 186)
            after_restart = NodeAgent(config)
            after_restart.hysteria_identity = fake_hysteria_identity
            after_restart.cfg["auth_port"] = auth_server.server_port
            after_restart.post_event = fake_post
            restarted_heartbeat = after_restart.heartbeat_payload(sample_time + 186)
            assert restarted_heartbeat["drain"]["ordinary_online_zero_since"] == (
                sample_time + 186
            )
            assert restarted_heartbeat["drain"]["last_traffic_sample_acked_at"] is None
            after_restart.collect_traffic_once(sample_time + 187)
            assert after_restart.send_once()
            assert after_restart.heartbeat_payload(sample_time + 188)["drain"][
                "last_traffic_sample_acked_at"
            ] == sample_time + 187
            state["fail_online"] = True
            failed_online = after_restart.heartbeat_payload(sample_time + 189)
            assert failed_online["drain"]["ordinary_online_devices"] is None
            assert failed_online["drain"]["ordinary_online_zero_since"] is None
            with closing(db_connect(config["db"])) as db:
                assert meta_value(db, ONLINE_ZERO_SINCE_META) is None
            state["fail_online"] = False

            pending_sequence = queue_event(
                config["db"], "/internal/v1/auth/snapshot", {}, sample_time + 190
            )
            assert after_restart.heartbeat_payload(sample_time + 190)["drain"][
                "pending_events"
            ] == 1
            with closing(db_connect(config["db"])) as db:
                db.execute("DELETE FROM events WHERE sequence = ?", (pending_sequence,))

            assert after_restart.heartbeat_payload(sample_time + 221)["drain"][
                "ordinary_online_zero_since"
            ] == sample_time + 221
            with closing(db_connect(config["db"])) as db:
                set_meta(db, LAST_TRAFFIC_ACK_META, sample_time + 300)
            assert after_restart.heartbeat_payload(sample_time + 222)["drain"][
                "last_traffic_sample_acked_at"
            ] is None
            assert after_restart.heartbeat_payload(sample_time + 300)["drain"][
                "last_traffic_sample_acked_at"
            ] is None
            with closing(db_connect(config["db"])) as db:
                set_meta(db, LAST_TRAFFIC_ACK_META, sample_time + 180)
            state["online"] = {device: 1}

            with closing(db_connect(config["db"])) as db:
                db.execute(
                    "UPDATE auth_cache SET status = 'allowed' WHERE device_id = ?",
                    (device,),
                )
            domain_time = now_ts()
            with closing(db_connect(config["db"])) as db:
                set_meta(db, "last_domain_sample_at", domain_time - 5)
            state["streams"] = [
                {
                    "auth": device,
                    "hooked_req_addr": "API.Example.COM.:443",
                    "req_addr": "192.0.2.1:443",
                },
                {
                    "auth": device,
                    "hooked_req_addr": "api.example.com:443",
                    "req_addr": "fallback.example.com:443",
                },
                {
                    "auth": device,
                    "hooked_req_addr": "",
                    "req_addr": "fallback.example.com:443",
                },
                {
                    "auth": probe,
                    "hooked_req_addr": "probe.example.com:443",
                    "req_addr": "",
                },
                {
                    "auth": unknown,
                    "hooked_req_addr": "unknown.example.com:443",
                    "req_addr": "",
                },
            ]
            restarted.collect_domains_once(domain_time)
            active_heartbeat = restarted.heartbeat_payload(domain_time)
            assert active_heartbeat["stats"] == {"ok": True}
            assert active_heartbeat["applied_auth_revision"] == 9
            assert "drain" in active_heartbeat
            assert active_heartbeat["connections"] == {
                "observed_at": domain_time,
                "devices": {
                    device: ["api.example.com", "fallback.example.com"]
                },
            }
            boundary = domain_time - domain_time % 300 + 300
            restarted.collect_domains_once(boundary)
            domain_event = restarted.current_event()
            assert domain_event["path"] == "/internal/v1/domains"
            observations = json.loads(domain_event["body"])["observations"]
            assert observations == {
                device: {"api.example.com": 5, "fallback.example.com": 5}
            }
            assert restarted.send_once()

            long_hostname = ".".join(("a" * 63, "b" * 63, "c" * 63, "d" * 61))
            bulk_domain_ids = [
                f"domain_{index:04d}" + "x" * 117
                for index in range(DOMAIN_TOTAL_LIMIT)
            ]
            assert len(long_hostname) == 253
            assert all(len(device_id) == 128 for device_id in bulk_domain_ids)
            with closing(db_connect(config["db"])) as db:
                db.executemany(
                    "INSERT INTO domain_buckets VALUES (?, ?, ?, 5)",
                    (
                        (boundary - 600, device_id, long_hostname)
                        for device_id in bulk_domain_ids
                    ),
                )
            restarted.collect_domains_once(boundary + 5)
            with closing(db_connect(config["db"])) as db:
                domain_events = list(db.execute(
                    "SELECT body FROM events WHERE path = ? ORDER BY sequence",
                    ("/internal/v1/domains",),
                ))
            assert len(domain_events) == 4
            assert all(len(row["body"]) <= MAX_EVENT_BODY for row in domain_events)
            assert sum(
                sum(len(hostnames) for hostnames in json.loads(row["body"])["observations"].values())
                for row in domain_events
            ) == DOMAIN_TOTAL_LIMIT
            for _ in domain_events:
                assert restarted.send_once()

            stale_bucket = (
                (now_ts() - DOMAIN_RETENTION - 300) // 300 * 300
            )
            queue_event(
                config["db"], "/internal/v1/domains",
                {"bucket_start": stale_bucket, "observations": {}}, now_ts(),
            )
            fresh_sequence = queue_event(
                config["db"], "/internal/v1/domains",
                {"bucket_start": now_ts() // 300 * 300, "observations": {}}, 1,
            )
            assert restarted.purge_domains() == 1
            assert restarted.current_event()["sequence"] == fresh_sequence
            assert restarted.send_once()
            state["fail_streams"] = True
            try:
                restarted.collect_domains_once(boundary + 5)
                raise AssertionError("failed stream request accepted")
            except OSError:
                pass
            assert restarted.heartbeat_payload(boundary + 5)["connections"] is None

            restarted.queue_snapshot()
            stale_sequence = queue_event(
                config["db"], "/internal/v1/domains",
                {"bucket_start": stale_bucket, "observations": {}}, now_ts(),
            )
            with closing(db_connect(config["db"])) as db:
                db.execute(
                    "INSERT OR REPLACE INTO domain_buckets VALUES (?, ?, ?, 5)",
                    (stale_bucket, device, "stale.example"),
                )
            assert restarted.purge_domains() == 1
            with closing(db_connect(config["db"])) as db:
                assert not db.execute(
                    "SELECT 1 FROM events WHERE sequence = ?", (stale_sequence,)
                ).fetchone()
                assert not db.execute(
                    "SELECT 1 FROM domain_buckets WHERE bucket_start = ?",
                    (stale_bucket,),
                ).fetchone()
            assert restarted.send_once()

            stale_heartbeat = restarted.heartbeat_payload(now_ts() - 400)
            queue_event(
                config["db"], "/internal/v1/heartbeat", stale_heartbeat,
                now_ts() - 400, True,
            )
            heartbeat_status[0] = 400
            assert restarted.send_once()
            heartbeat_status[0] = 200
            assert restarted.current_event() is None

            shadow_agent = NodeAgent(config)
            state["fail_streams"] = False
            state["block_path"] = "/traffic"
            state["block_entered"].clear()
            state["block_release"].clear()
            failures = []
            shadow_done = threading.Event()

            def blocked_collect():
                try:
                    restarted.collect_traffic_once(now_ts())
                except Exception as error:
                    failures.append(error)

            def wait_then_shadow():
                try:
                    shadow_agent.shadow()
                except Exception as error:
                    failures.append(error)
                finally:
                    shadow_done.set()

            collector = threading.Thread(target=blocked_collect)
            collector.start()
            assert state["block_entered"].wait(2)
            shadow_thread = threading.Thread(target=wait_then_shadow)
            shadow_thread.start()
            time.sleep(0.1)
            assert not shadow_done.is_set()
            state["block_release"].set()
            collector.join(5)
            shadow_thread.join(5)
            assert not collector.is_alive() and not shadow_thread.is_alive()
            assert not failures and shadow_done.is_set()
            assert restarted.mode() == "shadow"
            state["block_path"] = None
            assert restarted.send_once()
            no_stats = len(state["hits"])
            assert restarted.collect_domains_once() is False
            assert restarted.collect_traffic_once() is False
            assert len(state["hits"]) == no_stats
            restarted.seed_activation_baseline(
                make_seed({device: {"tx": 7, "rx": 9}})
            )
            with closing(db_connect(config["db"])) as db:
                set_meta(db, "last_sync_at", now_ts() - CACHE_MAX_AGE - 1)
            try:
                restarted.activate()
                raise AssertionError("stale cache activated normally")
            except AgentError:
                pass
            with closing(db_connect(config["db"])) as db:
                before_baseline = list(db.execute(
                    "SELECT device_id, tx, rx FROM traffic_baseline ORDER BY device_id"
                ))
                before_events = db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            state["traffic"] = {
                device: {"tx": MAX_TRAFFIC_EVENT_BYTES + 8, "rx": 9}
            }
            try:
                restarted.activate(require_fresh=False)
                raise AssertionError("oversized cutover traffic activated")
            except OSError:
                pass
            with closing(db_connect(config["db"])) as db:
                assert meta_value(db, "mode") == "shadow"
                assert list(db.execute(
                    "SELECT device_id, tx, rx FROM traffic_baseline ORDER BY device_id"
                )) == before_baseline
                assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == before_events
            assert restarted.resume_active()
            with closing(db_connect(config["db"])) as db:
                assert list(db.execute(
                    "SELECT device_id, tx, rx FROM traffic_baseline ORDER BY device_id"
                )) == before_baseline
            restarted.shadow()
            state["traffic"] = {device: {"tx": 11, "rx": 12}}
            with closing(db_connect(config["db"])) as db:
                set_meta(db, "last_sync_at", now_ts())
            restarted.seed_activation_baseline(
                make_seed({device: {"tx": 11, "rx": 12}})
            )
            assert restarted.activate(require_fresh=False)
            with closing(db_connect(config["db"])) as db:
                baseline = db.execute(
                    "SELECT tx, rx FROM traffic_baseline WHERE device_id = ?",
                    (device,),
                ).fetchone()
                assert tuple(baseline) == (11, 12)
            assert json.loads(restarted.current_event()["body"])["traffic"] == {}
            assert restarted.send_once()
            state["traffic"] = {device: {"tx": 5, "rx": 6}}
            restarted.collect_traffic_once()
            assert json.loads(restarted.current_event()["body"])["traffic"] == {
                device: {"tx": 5, "rx": 6}
            }
            assert restarted.send_once()
            state["traffic"] = {device: {"tx": 41, "rx": 52}}
            checkpoint_time = now_ts()
            handoff = restarted.checkpoint_handoff(checkpoint_time)
            checkpoint_event = restarted.current_event()
            assert handoff == {
                "sequence": checkpoint_event["sequence"],
                "traffic": {device: {"tx": 41, "rx": 52}},
                "usage": {device: {"tx": 41, "rx": 52}},
                "hysteria_identity": dict(current_hysteria_identity[0]),
            }
            assert NodeAgent(config).checkpoint_handoff(checkpoint_time + 1) == handoff
            checkpoint_hits = len(state["hits"])
            with closing(db_connect(config["db"])) as db:
                checkpoint_events = db.execute(
                    "SELECT COUNT(*) FROM events"
                ).fetchone()[0]
            assert restarted.checkpoint_handoff(checkpoint_time + 1) == handoff
            assert len(state["hits"]) == checkpoint_hits
            with closing(db_connect(config["db"])) as db:
                assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == (
                    checkpoint_events
                )
            assert json.loads(checkpoint_event["body"])["traffic"] == {
                device: {"tx": 36, "rx": 46}
            }
            assert state["traffic"] == {device: {"tx": 41, "rx": 52}}
            assert restarted.mode() == "shadow"
            with closing(db_connect(config["db"])) as db:
                baseline = db.execute(
                    "SELECT tx, rx FROM traffic_baseline WHERE device_id = ?",
                    (device,),
                ).fetchone()
                assert tuple(baseline) == (41, 52)
            handoff_status = restarted.status()
            assert handoff_status["handoff_traffic"] == {
                device: {"tx": 41, "rx": 52}
            }
            assert handoff_status["handoff_usage"] == {
                device: {"tx": 41, "rx": 52}
            }
            assert handoff_status["handoff_hysteria_identity"] == (
                current_hysteria_identity[0]
            )
            assert handoff_status["handoff_sequence"] == checkpoint_event["sequence"]
            assert handoff_status["handoff_pending"] is True
            try:
                restarted.clear_handoff(checkpoint_event["sequence"])
                raise AssertionError("pending handoff checkpoint was cleared")
            except AgentError:
                pass
            assert restarted.cancel_handoff()
            assert restarted.cancel_handoff() is False
            assert restarted.mode() == "active"
            assert restarted.current_event()["sequence"] == checkpoint_event["sequence"]
            with closing(db_connect(config["db"])) as db:
                usage = db.execute(
                    "SELECT tx, rx FROM activation_usage WHERE device_id = ?",
                    (device,),
                ).fetchone()
                assert tuple(usage) == (41, 52)
            assert restarted.send_once()
            handoff_status = restarted.status()
            assert handoff_status["handoff_sequence"] is None
            assert handoff_status["handoff_usage"] is None
            assert handoff_status["handoff_hysteria_identity"] is None
            state["traffic"] = {device: {"tx": 43, "rx": 55}}
            stats_hits = len(state["hits"])
            assert restarted.collect_traffic_once(checkpoint_time + 1)
            assert len(state["hits"]) > stats_hits
            assert json.loads(restarted.current_event()["body"])["traffic"] == {
                device: {"tx": 2, "rx": 3}
            }
            assert restarted.send_once()

            state["traffic"] = {device: {"tx": 44, "rx": 57}}
            second_handoff = restarted.checkpoint_handoff(checkpoint_time + 2)
            second_sequence = second_handoff["sequence"]
            assert second_handoff["traffic"] == {
                device: {"tx": 44, "rx": 57}
            }
            assert second_handoff["usage"] == {
                device: {"tx": 44, "rx": 57}
            }
            assert second_handoff["hysteria_identity"] == (
                current_hysteria_identity[0]
            )
            assert json.loads(restarted.current_event()["body"])["traffic"] == {
                device: {"tx": 1, "rx": 2}
            }
            try:
                restarted.seed_activation_baseline(
                    make_seed(second_handoff["traffic"])
                )
                raise AssertionError("handoff checkpoint allowed baseline seed")
            except AgentError:
                pass
            try:
                restarted.clear_handoff(second_sequence)
                raise AssertionError("unacknowledged handoff was cleared")
            except AgentError:
                pass
            assert restarted.queue_heartbeat() is not None
            try:
                restarted.flush_events(limit=1)
                raise AssertionError("bounded event flush ignored pending work")
            except AgentError:
                pass
            assert restarted.status()["handoff_pending"] is False
            assert restarted.status()["pending_events"] == 1
            try:
                restarted.clear_handoff(second_sequence + 1)
                raise AssertionError("wrong handoff sequence was cleared")
            except AgentError:
                pass
            assert restarted.clear_handoff(second_sequence)
            assert restarted.clear_handoff(second_sequence) is False
            handoff_status = restarted.status()
            assert handoff_status["handoff_traffic"] is None
            assert handoff_status["handoff_usage"] is None
            assert handoff_status["handoff_hysteria_identity"] is None
            assert handoff_status["handoff_sequence"] is None
            assert handoff_status["handoff_pending"] is None

            try:
                restarted.seed_activation_baseline(
                    make_seed({device: {"tx": 43, "rx": 55}})
                )
                raise AssertionError("pending event allowed baseline seed")
            except AgentError:
                pass
            assert restarted.flush_events() == 1
            assert restarted.flush_events() == 0
            try:
                restarted.seed_activation_baseline(
                    make_seed(
                        {device: {"tx": 43, "rx": 55}},
                        hashlib.sha256(b"wrong source").hexdigest(),
                    )
                )
                raise AssertionError("mismatched source allowed baseline seed")
            except AgentError:
                pass

            seed_path = os.path.join(tmp, "activation-baseline.json")
            seed_document = {
                "source_sha256": migration_digest,
                "traffic": {device: {"tx": 42, "rx": 54}},
                "hysteria_identity": dict(current_hysteria_identity[0]),
            }
            with open(seed_path, "w", encoding="utf-8") as output:
                json.dump(seed_document, output)
            if os.name != "nt":
                os.chmod(seed_path, 0o640)
            assert read_activation_seed_file(seed_path) == seed_document
            first_seed_time = now_ts()
            restarted.seed_activation_baseline(
                seed_document, timestamp=first_seed_time
            )
            replacement_seed = {
                "source_sha256": migration_digest,
                "traffic": {device: {"tx": 43, "rx": 55}},
                "hysteria_identity": dict(current_hysteria_identity[0]),
            }
            restarted.seed_activation_baseline(
                replacement_seed, timestamp=first_seed_time + 60
            )
            with closing(db_connect(config["db"])) as db:
                assert int(meta_value(db, "last_traffic_sample_at")) == (
                    first_seed_time
                )
            assert restarted.status()["activation_baseline_source_sha256"] == (
                migration_digest
            )
            state["traffic"] = {device: {"tx": 45, "rx": 58}}
            assert restarted.activate()
            assert json.loads(restarted.current_event()["body"])["traffic"] == {
                device: {"tx": 2, "rx": 3}
            }
            assert restarted.status()["activation_baseline_source_sha256"] is None
            assert restarted.send_once()
            assert build_parser().parse_args(["checkpoint-handoff"]).command == (
                "checkpoint-handoff"
            )
            assert build_parser().parse_args(["flush-events"]).command == (
                "flush-events"
            )
            parsed_cancel = build_parser().parse_args(["cancel-handoff"])
            assert parsed_cancel.command == "cancel-handoff"
            parsed_clear = build_parser().parse_args(
                ["clear-handoff", str(second_sequence)]
            )
            assert parsed_clear.command == "clear-handoff"
            assert parsed_clear.sequence == second_sequence
            parsed_seed = build_parser().parse_args(
                ["seed-activation-baseline", seed_path]
            )
            assert parsed_seed.command == "seed-activation-baseline"
            assert parsed_seed.path == seed_path
            restarted.shadow()
            with closing(db_connect(config["db"])) as db:
                db.execute("DROP TABLE activation_usage")
            init_db(config["db"])
            with closing(db_connect(config["db"])) as db:
                assert db.execute(
                    "SELECT 1 FROM sqlite_master "
                    "WHERE type = 'table' AND name = 'activation_usage'"
                ).fetchone()
        finally:
            auth_server.shutdown()
            auth_server.server_close()
            auth_thread.join()
            stats_server.shutdown()
            stats_server.server_close()
            stats_thread.join()
    print("self-test: OK")


def build_parser():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="/etc/sam-node-agent/config.json")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run")
    sub.add_parser("init")
    sub.add_parser("activate")
    seed = sub.add_parser("seed-activation-baseline")
    seed.add_argument("path")
    sub.add_parser("checkpoint")
    sub.add_parser("checkpoint-handoff")
    sub.add_parser("flush-events")
    clear_handoff = sub.add_parser("clear-handoff")
    clear_handoff.add_argument("sequence", type=int)
    sub.add_parser("cancel-handoff")
    sub.add_parser("recover-active")
    sub.add_parser("resume-active")
    sub.add_parser("shadow")
    sub.add_parser("status")
    sub.add_parser("check-auth")
    sub.add_parser("self-test")
    return parser


def main():
    os.umask(0o077)
    args = build_parser().parse_args()
    if args.command == "self-test":
        self_test()
        return
    agent = NodeAgent(load_config(args.config))
    if args.command == "run":
        agent.run()
    elif args.command == "init":
        print(agent.instance_id)
    elif args.command == "activate":
        agent.activate()
        print("active")
    elif args.command == "seed-activation-baseline":
        agent.seed_activation_baseline(read_activation_seed_file(args.path))
        print("seeded")
    elif args.command == "checkpoint":
        if not agent.collect_traffic_once():
            raise SystemExit("Agent is not active")
        print("checkpointed")
    elif args.command == "checkpoint-handoff":
        handoff = agent.checkpoint_handoff()
        if handoff is None:
            raise SystemExit("Agent is not active")
        print(json.dumps(handoff, separators=(",", ":"), sort_keys=True))
    elif args.command == "flush-events":
        print(f"flushed {agent.flush_events()}")
    elif args.command == "clear-handoff":
        if not agent.clear_handoff(args.sequence):
            raise SystemExit("No handoff checkpoint")
        print("cleared")
    elif args.command == "cancel-handoff":
        if agent.cancel_handoff():
            print("active")
        else:
            print("already active")
    elif args.command == "recover-active":
        agent.activate(require_fresh=False)
        print("active")
    elif args.command == "resume-active":
        agent.resume_active()
        print("active")
    elif args.command == "shadow":
        agent.shadow()
        print("shadow")
    elif args.command == "status":
        print(json.dumps(agent.status(), separators=(",", ":")))
    elif args.command == "check-auth":
        if not agent.auth_health()[0]:
            raise SystemExit("local Auth check failed")
        print("ok")


if __name__ == "__main__":
    main()
