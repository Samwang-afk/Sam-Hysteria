#!/usr/bin/env python3
"""Run a short-lived, non-billable Hysteria 2 data-plane probe."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from contextlib import closing
from typing import Any

import control


HYSTERIA_VERSION = "2.12.1"
HYSTERIA_BINARY = f"/usr/local/lib/sam-control/hysteria-{HYSTERIA_VERSION}"
HYSTERIA_SHA256 = "ffc032c7ca6b78676d337097ca7f61bebc3a90a4f3a656693adf368f304cdbc7"
DEFAULT_CONFIG = "/etc/sam-control/probe.json"
CANARY_HOST = "www.gstatic.com"
CANARY_PORT = 443
CANARY_PATH = "/generate_204"
MAX_CONFIG_BYTES = 64 * 1024
MAX_HTTP_HEADER_BYTES = 16 * 1024
MAX_NODES = 32
NODE_ID_RE = control.NODE_ID_RE


class ProbeError(Exception):
    """An expected probe setup or execution failure with a non-secret message."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ProbeError("configuration contains a duplicate field")
        result[key] = value
    return result


def _read_secure_json(path: str) -> Any:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        raise ProbeError("configuration is unavailable") from exc
    try:
        details = os.fstat(descriptor)
        if not stat.S_ISREG(details.st_mode) or details.st_size > MAX_CONFIG_BYTES:
            raise ProbeError("configuration is not a bounded regular file")
        if os.name != "nt" and stat.S_IMODE(details.st_mode) != 0o600:
            raise ProbeError("configuration permissions must be 0600")
        chunks: list[bytes] = []
        remaining = MAX_CONFIG_BYTES + 1
        while remaining:
            chunk = os.read(descriptor, min(16 * 1024, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
        if len(raw) > MAX_CONFIG_BYTES:
            raise ProbeError("configuration is too large")
    finally:
        os.close(descriptor)
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ProbeError("configuration is not valid JSON") from exc


def _hostname(value: Any) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 253:
        raise ProbeError("node SNI is invalid")
    candidate = value.rstrip(".").lower()
    try:
        candidate.encode("ascii")
    except UnicodeError as exc:
        raise ProbeError("node SNI is invalid") from exc
    labels = candidate.split(".")
    if any(
        not 1 <= len(label) <= 63
        or not label[0].isalnum()
        or not label[-1].isalnum()
        or any(not (character.isalnum() or character == "-") for character in label)
        for label in labels
    ):
        raise ProbeError("node SNI is invalid")
    return candidate


def validate_config(document: Any) -> dict[str, Any]:
    if not isinstance(document, dict) or set(document) != {"db", "timeout_seconds", "nodes"}:
        raise ProbeError("configuration fields are invalid")
    db_path = document["db"]
    timeout = document["timeout_seconds"]
    nodes = document["nodes"]
    if (
        not isinstance(db_path, str)
        or not os.path.isabs(db_path)
        or not 1 <= len(db_path) <= 4096
        or "\x00" in db_path
    ):
        raise ProbeError("database path is invalid")
    if type(timeout) is not int or not 3 <= timeout <= 30:
        raise ProbeError("timeout_seconds must be between 3 and 30")
    if not isinstance(nodes, list) or not 1 <= len(nodes) <= MAX_NODES:
        raise ProbeError("nodes must be a non-empty bounded list")

    clean_nodes: list[dict[str, str]] = []
    node_ids: set[str] = set()
    credentials: set[str] = set()
    for node in nodes:
        if not isinstance(node, dict) or set(node) != {"id", "server", "sni", "credential"}:
            raise ProbeError("node fields are invalid")
        node_id = node["id"]
        server = node["server"]
        credential = node["credential"]
        if not isinstance(node_id, str) or not NODE_ID_RE.fullmatch(node_id) or node_id in node_ids:
            raise ProbeError("node id is invalid or duplicated")
        if (
            not isinstance(server, str)
            or not 1 <= len(server) <= 320
            or "://" in server
            or any(character.isspace() or ord(character) < 32 or ord(character) == 127 for character in server)
        ):
            raise ProbeError("node server is invalid")
        if (
            not isinstance(credential, str)
            or not 16 <= len(credential) <= 512
            or credential in credentials
            or any(ord(character) < 33 or ord(character) == 127 for character in credential)
        ):
            raise ProbeError("probe credential is invalid or reused")
        node_ids.add(node_id)
        credentials.add(credential)
        clean_nodes.append(
            {
                "id": node_id,
                "server": server,
                "sni": _hostname(node["sni"]),
                "credential": credential,
            }
        )
    return {"db": db_path, "timeout_seconds": timeout, "nodes": clean_nodes}


def load_config(path: str) -> dict[str, Any]:
    return validate_config(_read_secure_json(path))


def _open_verified_binary(
    path: str = HYSTERIA_BINARY,
    expected_sha256: str = HYSTERIA_SHA256,
    *,
    require_root_owner: bool = True,
) -> int:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        raise ProbeError("Hysteria binary is unavailable") from exc
    digest = hashlib.sha256()
    try:
        details = os.fstat(descriptor)
        if not stat.S_ISREG(details.st_mode) or (
            os.name != "nt" and not details.st_mode & 0o111
        ):
            raise ProbeError("Hysteria binary is not executable")
        if os.name != "nt" and require_root_owner and (
            details.st_uid != 0 or details.st_mode & 0o022
        ):
            raise ProbeError("Hysteria binary ownership or permissions are unsafe")
        while True:
            chunk = os.read(descriptor, 128 * 1024)
            if not chunk:
                break
            digest.update(chunk)
        if not re.fullmatch(r"[0-9a-f]{64}", expected_sha256) or not hmac.compare_digest(
            digest.hexdigest(), expected_sha256
        ):
            raise ProbeError("Hysteria binary checksum mismatch")
        return descriptor
    except Exception:
        os.close(descriptor)
        raise


def verify_binary(
    path: str = HYSTERIA_BINARY,
    expected_sha256: str = HYSTERIA_SHA256,
    *,
    require_root_owner: bool = True,
) -> None:
    descriptor = _open_verified_binary(
        path, expected_sha256, require_root_owner=require_root_owner
    )
    os.close(descriptor)


def _write_client_config(directory: str, node: dict[str, str], port: int) -> str:
    path = os.path.join(directory, "client.json")
    document = {
        "server": node["server"],
        "auth": node["credential"],
        "tls": {"sni": node["sni"]},
        "http": {"listen": f"127.0.0.1:{port}"},
    }
    payload = json.dumps(document, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        offset = 0
        while offset < len(payload):
            written = os.write(descriptor, payload[offset:])
            if written <= 0:
                raise OSError("short client configuration write")
            offset += written
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    return path


def _free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _wait_for_proxy(process: subprocess.Popen[bytes], port: int, deadline: float) -> bool:
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return False
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return True
        except OSError:
            time.sleep(0.05)
    return False


def _remaining_timeout(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    return max(0.1, remaining)


def _read_http_headers(stream: Any, deadline: float) -> bytes:
    received = bytearray()
    while b"\r\n\r\n" not in received:
        if len(received) >= MAX_HTTP_HEADER_BYTES:
            raise ValueError("HTTP response headers are too large")
        stream.settimeout(_remaining_timeout(deadline))
        chunk = stream.recv(min(4096, MAX_HTTP_HEADER_BYTES - len(received)))
        if not chunk:
            raise OSError("HTTP response ended before its headers")
        received.extend(chunk)
    end = received.index(b"\r\n\r\n") + 4
    return bytes(received[:end])


def _http_status(headers: bytes) -> int:
    parts = headers.split(b"\r\n", 1)[0].split(b" ", 2)
    if (
        len(parts) < 2
        or parts[0] not in {b"HTTP/1.0", b"HTTP/1.1"}
        or len(parts[1]) != 3
        or not parts[1].isdigit()
    ):
        raise ValueError("invalid HTTP status line")
    return int(parts[1])


def _https_canary(port: int, deadline: float) -> bool:
    authority = f"{CANARY_HOST}:{CANARY_PORT}"
    proxy = socket.create_connection(
        ("127.0.0.1", port), timeout=_remaining_timeout(deadline)
    )
    with proxy:
        proxy.settimeout(_remaining_timeout(deadline))
        proxy.sendall(
            (
                f"CONNECT {authority} HTTP/1.1\r\n"
                f"Host: {authority}\r\n"
                "User-Agent: sam-probe/1\r\n\r\n"
            ).encode("ascii")
        )
        if _http_status(_read_http_headers(proxy, deadline)) != 200:
            return False
        proxy.settimeout(_remaining_timeout(deadline))
        context = ssl.create_default_context()
        with context.wrap_socket(proxy, server_hostname=CANARY_HOST) as tunnel:
            tunnel.settimeout(_remaining_timeout(deadline))
            tunnel.sendall(
                (
                    f"GET {CANARY_PATH} HTTP/1.1\r\n"
                    f"Host: {CANARY_HOST}\r\n"
                    "User-Agent: sam-probe/1\r\n"
                    "Connection: close\r\n\r\n"
                ).encode("ascii")
            )
            return _http_status(_read_http_headers(tunnel, deadline)) == 204


def _stop_process(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=2)


def probe_node(
    node: dict[str, str],
    timeout: int,
    *,
    binary_path: str = HYSTERIA_BINARY,
    binary_descriptor: int | None = None,
    command_prefix: tuple[str, ...] = (),
    process_env: dict[str, str] | None = None,
    canary: Callable[[int, float], bool] = _https_canary,
) -> bool:
    port = _free_loopback_port()
    with tempfile.TemporaryDirectory(prefix="sam-probe-") as directory:
        config_path = _write_client_config(directory, node, port)
        pass_fds: tuple[int, ...] = ()
        if command_prefix:
            executable = command_prefix
        elif binary_descriptor is not None and os.name == "posix":
            if not os.path.isdir("/proc/self/fd"):
                raise ProbeError("verified binary execution is unavailable")
            executable = (f"/proc/self/fd/{binary_descriptor}",)
            pass_fds = (binary_descriptor,)
        else:
            raise ProbeError("verified binary execution is unavailable")
        command = [*executable, "client", "-c", config_path]
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                pass_fds=pass_fds,
                start_new_session=True,
                env=process_env,
            )
        except OSError as exc:
            raise ProbeError("Hysteria client could not start") from exc
        try:
            deadline = time.monotonic() + timeout
            if not _wait_for_proxy(process, port, deadline):
                return False
            try:
                return bool(canary(port, deadline))
            except (OSError, ssl.SSLError, ValueError):
                return False
        finally:
            _stop_process(process)


def check_installation(
    config_path: str = DEFAULT_CONFIG,
    *,
    binary_path: str = HYSTERIA_BINARY,
    expected_sha256: str = HYSTERIA_SHA256,
    require_root_owner: bool = True,
) -> dict[str, Any]:
    config = load_config(config_path)
    verify_binary(binary_path, expected_sha256, require_root_owner=require_root_owner)
    return config


def run_once(
    config_path: str = DEFAULT_CONFIG,
    *,
    binary_path: str = HYSTERIA_BINARY,
    expected_sha256: str = HYSTERIA_SHA256,
    require_root_owner: bool = True,
    command_prefix: tuple[str, ...] = (),
    process_env: dict[str, str] | None = None,
    canary: Callable[[int, float], bool] = _https_canary,
) -> dict[str, str]:
    config = load_config(config_path)
    descriptor = _open_verified_binary(
        binary_path, expected_sha256, require_root_owner=require_root_owner
    )
    try:
        results: dict[str, str] = {}
        rejected: list[str] = []
        for node in config["nodes"]:
            status = "ok" if probe_node(
                node,
                config["timeout_seconds"],
                binary_path=binary_path,
                binary_descriptor=descriptor,
                command_prefix=command_prefix,
                process_env=process_env,
                canary=canary,
            ) else "down"
            checked_at = int(time.time())
            try:
                control.record_probe_status(config["db"], node["id"], status, checked_at)
            except Exception:
                rejected.append(node["id"])
            results[node["id"]] = status
        if rejected:
            raise ProbeError("probe result rejected for: " + ", ".join(rejected))
        return results
    finally:
        os.close(descriptor)


def _write_test_file(path: str, payload: bytes, mode: int) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        os.write(descriptor, payload)
    finally:
        os.close(descriptor)
    os.chmod(path, mode)


def self_test() -> None:
    fake_source = b'''#!/usr/bin/env python3\nimport json, os, socket, sys\n\npath = sys.argv[sys.argv.index("-c") + 1]\nwith open(path, encoding="utf-8") as source:\n    config = json.load(source)\nif config["auth"] not in {"probe-up-secret-0001", "probe-down-secret-0002"}:\n    raise SystemExit(11)\nif config["server"].startswith("down."):\n    raise SystemExit(12)\nhost, port = config["http"]["listen"].rsplit(":", 1)\nwith open(os.environ["SAM_PROBE_TEST_MARKER"], "a", encoding="ascii") as marker:\n    marker.write("started\\n")\nwith socket.socket() as listener:\n    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)\n    listener.bind((host, int(port)))\n    listener.listen()\n    while True:\n        connection, _ = listener.accept()\n        connection.close()\n'''
    with tempfile.TemporaryDirectory(prefix="sam-probe-self-test-") as directory:
        fake_binary = os.path.join(directory, "fake-hysteria.py")
        marker = os.path.join(directory, "started.txt")
        _write_test_file(fake_binary, fake_source, 0o700)
        fake_sha256 = hashlib.sha256(fake_source).hexdigest()

        db_path = os.path.join(directory, "control.db")
        control.init_db(db_path)
        credentials = {
            "node-up": "probe-up-secret-0001",
            "node-down": "probe-down-secret-0002",
        }
        with closing(control.db_connect(db_path)) as db:
            for index, (node_id, credential) in enumerate(credentials.items()):
                db.execute(
                    """INSERT INTO nodes
                       (id, display_name, server_host, port_start, port_end, sni,
                        priority, active, enabled, config_version, key_ref,
                        probe_credential_hash, probe_device_id)
                       VALUES (?, ?, ?, 17729, 17749, ?, ?, 0, 1, 1, ?, ?, ?)""",
                    (
                        node_id,
                        node_id,
                        f"{node_id}.example.test",
                        f"{node_id}.example.test",
                        index,
                        f"{node_id}.key",
                        control.secret_hash(credential),
                        f"probe_{index:02d}",
                    ),
                )
            account_id = db.execute(
                """INSERT INTO accounts
                       (name, tag, account_uid, quota_bytes, created_at)
                     VALUES ('sentinel', '1234',
                             '00000000000000000000000000000001', 1024, 1)"""
            ).lastrowid
            db.execute(
                """INSERT INTO devices
                   (id, account_id, platform, credential_hash, activated_at)
                   VALUES ('user_device_001', ?, 'test', ?, 1)""",
                (account_id, control.secret_hash("user-credential")),
            )
            db.commit()

        generated_path = os.path.join(directory, "generated-probe.json")
        control.reset_node_probe_to_file(
            db_path, "node-up", generated_path, "probe_generated_001"
        )
        generated = load_config(generated_path)
        assert generated["db"] == db_path
        assert generated["timeout_seconds"] == 10
        assert [node["id"] for node in generated["nodes"]] == ["node-up"]

        config_path = os.path.join(directory, "probe.json")
        config_document = {
            "db": db_path,
            "timeout_seconds": 3,
            "nodes": [
                {
                    "id": node_id,
                    "server": f"{'up' if node_id == 'node-up' else 'down'}.example.test:17729-17749",
                    "sni": f"{node_id}.example.test",
                    "credential": credential,
                }
                for node_id, credential in credentials.items()
            ],
        }
        _write_test_file(
            config_path,
            json.dumps(config_document, separators=(",", ":")).encode("utf-8"),
            0o600,
        )

        checked = check_installation(
            config_path,
            binary_path=fake_binary,
            expected_sha256=fake_sha256,
            require_root_owner=False,
        )
        assert [node["id"] for node in checked["nodes"]] == ["node-up", "node-down"]
        with closing(control.db_connect(db_path)) as db:
            assert all(row[0] is None for row in db.execute("SELECT health_json FROM nodes"))

        def fake_canary(port: int, deadline: float) -> bool:
            assert deadline > time.monotonic()
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True

        environment = dict(os.environ)
        environment["SAM_PROBE_TEST_MARKER"] = marker
        results = run_once(
            config_path,
            binary_path=fake_binary,
            expected_sha256=fake_sha256,
            require_root_owner=False,
            command_prefix=() if os.name == "posix" else (sys.executable, fake_binary),
            process_env=environment,
            canary=fake_canary,
        )
        assert results == {"node-up": "ok", "node-down": "down"}
        assert open(marker, encoding="ascii").read() == "started\n"
        with closing(control.db_connect(db_path)) as db:
            rows = db.execute("SELECT id, health_json FROM nodes ORDER BY id").fetchall()
            stored = {row["id"]: json.loads(row["health_json"])["probe"] for row in rows}
            assert stored["node-up"]["status"] == "ok"
            assert stored["node-down"]["status"] == "down"
            assert all(set(value) == {"status", "checked_at"} for value in stored.values())
            serialized = json.dumps(stored)
            assert "credential" not in serialized and "example.test" not in serialized
            assert db.execute("SELECT count(*) FROM usage_hourly").fetchone()[0] == 0
            assert db.execute("SELECT count(*) FROM usage_monthly").fetchone()[0] == 0
            assert db.execute("SELECT count(*) FROM domain_observations").fetchone()[0] == 0
            assert db.execute(
                "SELECT last_seen_at FROM devices WHERE id = 'user_device_001'"
            ).fetchone()[0] is None

        with closing(control.db_connect(db_path)) as db:
            db.execute("UPDATE nodes SET enabled = 0 WHERE id = 'node-up'")
            db.execute("UPDATE nodes SET health_json = NULL WHERE id = 'node-down'")
            db.commit()
        try:
            run_once(
                config_path,
                binary_path=fake_binary,
                expected_sha256=fake_sha256,
                require_root_owner=False,
                command_prefix=() if os.name == "posix" else (sys.executable, fake_binary),
                process_env=environment,
                canary=fake_canary,
            )
            raise AssertionError("stale node did not reject the probe batch")
        except ProbeError as exc:
            assert "node-up" in str(exc)
        with closing(control.db_connect(db_path)) as db:
            assert json.loads(db.execute(
                "SELECT health_json FROM nodes WHERE id = 'node-down'"
            ).fetchone()[0])["probe"]["status"] == "down"

        if os.name == "posix" and os.path.isdir("/proc/self/fd"):
            descriptor = _open_verified_binary(
                fake_binary, fake_sha256, require_root_owner=False
            )
            replacement = os.path.join(directory, "replacement-hysteria")
            _write_test_file(replacement, b"#!/bin/sh\nexit 99\n", 0o700)
            os.replace(replacement, fake_binary)
            try:
                assert probe_node(
                    config_document["nodes"][0],
                    3,
                    binary_descriptor=descriptor,
                    process_env=environment,
                    canary=fake_canary,
                )
            finally:
                os.close(descriptor)
            assert open(marker, encoding="ascii").read() == "started\nstarted\nstarted\n"

        try:
            verify_binary(fake_binary, "0" * 64, require_root_owner=False)
            raise AssertionError("wrong binary checksum accepted")
        except ProbeError:
            pass
        if os.name != "nt":
            os.chmod(config_path, 0o640)
            try:
                load_config(config_path)
                raise AssertionError("insecure configuration permissions accepted")
            except ProbeError:
                pass

        calls: list[tuple[Any, ...]] = []

        class FakeStream:
            def __init__(self, name: str, response: bytes):
                self.name = name
                midpoint = max(1, len(response) // 2)
                self.chunks = [response[:midpoint], response[midpoint:]]

            def settimeout(self, value: float) -> None:
                calls.append(("timeout", self.name, value))

            def sendall(self, payload: bytes) -> None:
                calls.append(("send", self.name, payload))

            def recv(self, _size: int) -> bytes:
                return self.chunks.pop(0) if self.chunks else b""

            def close(self) -> None:
                calls.append(("close", self.name))

            def __enter__(self) -> FakeStream:
                return self

            def __exit__(self, *_args: Any) -> None:
                self.close()

        proxy_stream = FakeStream("proxy", b"HTTP/1.1 200 Connection established\r\n\r\n")
        tls_stream = FakeStream("tls", b"HTTP/1.1 204 No Content\r\nContent-Length: 0\r\n\r\n")

        def fake_create_connection(address: tuple[str, int], timeout: float) -> FakeStream:
            calls.append(("connect", address, timeout))
            return proxy_stream

        class FakeSSLContext:
            @staticmethod
            def wrap_socket(stream: FakeStream, *, server_hostname: str) -> FakeStream:
                calls.append(("wrap", stream.name, server_hostname))
                return tls_stream

        original_create_connection = socket.create_connection
        original_default_context = ssl.create_default_context
        try:
            socket.create_connection = fake_create_connection  # type: ignore[assignment]
            ssl.create_default_context = FakeSSLContext  # type: ignore[assignment]
            assert _https_canary(12345, time.monotonic() + 1)
        finally:
            socket.create_connection = original_create_connection
            ssl.create_default_context = original_default_context
        assert ("wrap", "proxy", CANARY_HOST) in calls
        assert any(
            call[0:2] == ("send", "proxy")
            and call[2].startswith(f"CONNECT {CANARY_HOST}:{CANARY_PORT} ".encode("ascii"))
            for call in calls
        )
        assert any(
            call[0:2] == ("send", "tls")
            and call[2].startswith(f"GET {CANARY_PATH} ".encode("ascii"))
            for call in calls
        )
    print("self-test: OK")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the Sam Hysteria 2 data-plane probe")
    parser.add_argument("command", nargs="?", choices=("run", "self-test"), default="run")
    parser.add_argument("--config", default=DEFAULT_CONFIG)
    parser.add_argument(
        "--check",
        action="store_true",
        help="validate the secure config and pinned Hysteria binary without probing or writing",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "self-test":
        if args.check:
            raise SystemExit("self-test and --check cannot be combined")
        self_test()
        return 0
    try:
        if args.check:
            check_installation(args.config)
            print("check: OK")
        else:
            run_once(args.config)
        return 0
    except ProbeError as error:
        print(f"probe: {error}", file=sys.stderr)
        return 1
    except Exception:
        print("probe: failed", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
