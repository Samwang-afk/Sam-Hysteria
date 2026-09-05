#!/usr/bin/env python3
import argparse
import datetime
import http.client
import ipaddress
import json
import socket
import ssl
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


MAX_REQUEST_BODY = 64 * 1024
MAX_RESPONSE_BODY = 256 * 1024 * 1024
MAX_THREADS = 32
TLS_HANDSHAKE_TIMEOUT = 3
HEALTH_TIMEOUT = 4
HEALTH_RESPONSE_BODY = 64 * 1024
TIMEOUT = 15
AUTH_STATUS_KEYS = {"maintenance", "migration_source_sha256", "nodes"}
AUTH_NODE_KEYS = {
    "id", "name", "active", "selectable", "drain_ready", "status",
    "auth_latency_ms", "cache_sync", "checked_at",
}
HOP_HEADERS = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailer", "transfer-encoding", "upgrade",
}
REQUEST_HEADERS = {
    "accept", "accept-encoding", "authorization", "content-type", "if-match",
    "if-modified-since", "if-none-match", "if-range", "range", "user-agent",
}


def origin(value):
    parsed = urllib.parse.urlsplit(value)
    try:
        parsed.port
    except ValueError as error:
        raise ValueError("origin must be an HTTPS host") from error
    if (
        parsed.scheme != "https" or not parsed.hostname or parsed.username
        or parsed.password or parsed.path not in ("", "/")
        or parsed.query or parsed.fragment
    ):
        raise ValueError("origin must be an HTTPS host")
    return parsed


def artifact_path(path, prefix):
    encoded = path[len(prefix):]
    decoded = urllib.parse.unquote(encoded)
    if (
        not encoded or len(decoded) > 255 or decoded in {".", ".."}
        or "/" in decoded or "\\" in decoded
        or any(ord(character) < 32 for character in decoded)
    ):
        return None
    return encoded


def route(method, target):
    parsed = urllib.parse.urlsplit(target)
    if parsed.scheme or parsed.netloc or parsed.fragment or not parsed.path.startswith("/"):
        return None
    suffix = ("?" + parsed.query) if parsed.query else ""

    if not parsed.query and (method, parsed.path) in {
        ("POST", "/v1/activate"),
        ("GET", "/v1/profile"),
        ("POST", "/api/v2/session/upgrade"),
    }:
        return "api", parsed.path

    if method in {"GET", "HEAD"} and parsed.path.startswith("/v1/sub/"):
        credential = parsed.path[len("/v1/sub/"):]
        query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        if credential and "/" not in credential and query in ([], [("format", "base64")]):
            return "api", parsed.path + suffix

    if method in {"GET", "HEAD"} and not parsed.query:
        if parsed.path in {"/", "/download", "/download/", "/ios", "/ios/"}:
            return "download", parsed.path
        if parsed.path.startswith("/files/"):
            name = artifact_path(parsed.path, "/files/")
            if name:
                return "download", "/files/" + name
        if parsed.path.startswith("/download/"):
            name = artifact_path(parsed.path, "/download/")
            if name:
                return "download", "/files/" + name
    return None


def load_config(path):
    with open(path, encoding="utf-8") as source:
        cfg = json.load(source)
    expected = {
        "listen", "port", "cert", "key", "legacy_host", "api_origin",
        "download_origin",
    }
    if set(cfg) != expected or cfg["listen"] != "0.0.0.0" or cfg["port"] != 17748:
        raise ValueError("invalid compatibility proxy configuration")
    host = cfg["legacy_host"]
    labels = host.split(".") if isinstance(host, str) else []
    if (
        not labels or len(host) > 253
        or any(
            not label or len(label) > 63 or label[0] == "-" or label[-1] == "-"
            or any(
                not (character.isascii() and (character.isalnum() or character == "-"))
                for character in label
            )
            for label in labels
        )
    ):
        raise ValueError("invalid legacy hostname")
    cfg["api"] = origin(cfg.pop("api_origin"))
    cfg["download"] = origin(cfg.pop("download_origin"))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cfg["cert"], cfg["key"])
    cfg["tls_context"] = context
    return cfg


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, address, handler, max_threads=MAX_THREADS):
        self._slots = threading.BoundedSemaphore(max_threads)
        super().__init__(address, handler)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        secure = None
        try:
            request.settimeout(TLS_HANDSHAKE_TIMEOUT)
            secure = self.cfg["tls_context"].wrap_socket(
                request, server_side=True
            )
            secure.settimeout(TIMEOUT)
            self.finish_request(secure, client_address)
        except Exception:
            self.handle_error(request, client_address)
        finally:
            self.shutdown_request(secure if secure is not None else request)
            self._slots.release()

    def handle_error(self, request, client_address):
        pass


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    request_read_deadline = TIMEOUT

    def handle_one_request(self):
        self._read_lock = threading.Lock()
        self._read_expired = False

        def expire():
            with self._read_lock:
                if self._read_timer is None:
                    return
                self._read_expired = True
                self.close_connection = True
                try:
                    self.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

        self._read_timer = threading.Timer(self.request_read_deadline, expire)
        self._read_timer.daemon = True
        self._read_timer.start()
        try:
            super().handle_one_request()
        finally:
            self.cancel_read_deadline()

    def cancel_read_deadline(self):
        with self._read_lock:
            timer, self._read_timer = self._read_timer, None
            if timer is not None:
                timer.cancel()
            return self._read_expired

    def log_message(self, format, *args):
        pass

    def send_local(self, status, message):
        body = json.dumps({"error": message}, separators=(",", ":")).encode()
        self.send_response_only(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)
        self.close_connection = True

    def request_body(self):
        if self.headers.get("Transfer-Encoding"):
            raise ValueError("chunked request bodies are not supported")
        raw = self.headers.get("Content-Length", "0")
        try:
            length = int(raw)
        except ValueError as error:
            raise ValueError("invalid request length") from error
        if length < 0 or length > MAX_REQUEST_BODY:
            raise OverflowError
        body = self.rfile.read(length)
        if len(body) != length:
            raise ValueError("incomplete request body")
        return body

    def proxy(self, upstream_name, target):
        try:
            body = self.request_body() if self.command == "POST" else None
            if self.cancel_read_deadline():
                return
        except OverflowError:
            self.send_local(413, "request too large")
            return
        except ValueError:
            self.send_local(400, "invalid request")
            return

        upstream = self.server.cfg[upstream_name]
        headers = {
            name: value for name, value in self.headers.items()
            if name.lower() in REQUEST_HEADERS
        }
        if body is not None:
            headers["Content-Length"] = str(len(body))

        connection = http.client.HTTPSConnection(
            upstream.hostname, upstream.port or 443, timeout=TIMEOUT,
            context=ssl.create_default_context(),
        )
        started = False
        try:
            connection.request(self.command, target, body=body, headers=headers)
            response = connection.getresponse()
            raw_length = response.getheader("Content-Length")
            if raw_length is not None:
                try:
                    length = int(raw_length)
                except ValueError as error:
                    raise OSError("invalid upstream response") from error
                if length < 0 or length > MAX_RESPONSE_BODY:
                    self.send_local(502, "upstream response too large")
                    return

            self.send_response_only(response.status, response.reason)
            connection_headers = {
                token.strip().lower()
                for token in response.getheader("Connection", "").split(",")
                if token.strip()
            }
            for name, value in response.getheaders():
                if name.lower() not in HOP_HEADERS | connection_headers:
                    self.send_header(name, value)
            self.send_header("Connection", "close")
            self.end_headers()
            started = True
            if self.command != "HEAD":
                total = 0
                while True:
                    chunk = response.read(64 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_RESPONSE_BODY:
                        raise OSError("upstream response too large")
                    self.wfile.write(chunk)
        except (OSError, TimeoutError, http.client.HTTPException, ssl.SSLError):
            if not started:
                self.send_local(502, "upstream unavailable")
            self.close_connection = True
        finally:
            connection.close()

    def handle_public(self):
        if self.command != "POST" and self.cancel_read_deadline():
            return
        self.connection.settimeout(TIMEOUT)
        if self.path == "/healthz" and self.command in {"GET", "HEAD"}:
            try:
                loopback = ipaddress.ip_address(self.client_address[0]).is_loopback
            except ValueError:
                loopback = False
            if not loopback:
                self.send_local(404, "not found")
                return
            body = b'{"ok":true}'
            self.send_response_only(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
            return

        selected = route(self.command, self.path)
        if not selected:
            self.send_local(404, "not found")
            return
        self.proxy(*selected)

    do_GET = handle_public
    do_HEAD = handle_public
    do_POST = handle_public


def run(cfg):
    server = Server((cfg["listen"], cfg["port"]), Handler)
    server.cfg = cfg
    server.serve_forever()


def local_health_check(cfg):
    context = ssl.create_default_context()
    last_error = None
    for _ in range(10):
        try:
            with socket.create_connection(("127.0.0.1", cfg["port"]), timeout=2) as raw:
                with context.wrap_socket(raw, server_hostname=cfg["legacy_host"]) as secure:
                    secure.sendall(
                        f"GET /healthz HTTP/1.0\r\nHost: {cfg['legacy_host']}\r\n\r\n".encode("ascii")
                    )
                    response = http.client.HTTPResponse(secure)
                    response.begin()
                    if response.status == 200 and response.read(64) == b'{"ok":true}':
                        return
        except (OSError, http.client.HTTPException, ssl.SSLError) as error:
            last_error = error
        time.sleep(0.2)
    raise SystemExit("compatibility proxy health check failed") from last_error


def valid_auth_status(payload):
    if (
        not isinstance(payload, dict) or set(payload) != AUTH_STATUS_KEYS
        or type(payload["maintenance"]) is not bool
        or not isinstance(payload["nodes"], list)
    ):
        return False
    source = payload["migration_source_sha256"]
    if source is not None and (
        not isinstance(source, str) or len(source) != 64
        or any(character not in "0123456789abcdef" for character in source)
    ):
        return False
    for node in payload["nodes"]:
        if not isinstance(node, dict) or set(node) != AUTH_NODE_KEYS:
            return False
        node_id = node["id"]
        latency = node["auth_latency_ms"]
        checked_at = node["checked_at"]
        if (
            not isinstance(node_id, str) or not 1 <= len(node_id) <= 64
            or node_id[0] not in "abcdefghijklmnopqrstuvwxyz0123456789"
            or any(
                character not in "abcdefghijklmnopqrstuvwxyz0123456789_-"
                for character in node_id
            )
            or not isinstance(node["name"], str)
            or not 1 <= len(node["name"]) <= 64 or not node["name"].isprintable()
            or type(node["active"]) is not bool
            or type(node["selectable"]) is not bool
            or type(node["drain_ready"]) is not bool
            or not isinstance(node["status"], str)
            or node["status"] not in {"ok", "degraded", "down"}
            or latency is not None
            and (type(latency) is not int or not 0 <= latency <= 60000)
            or not isinstance(node["cache_sync"], str)
            or node["cache_sync"] not in {"ok", "stale", "unknown"}
        ):
            return False
        if checked_at is not None:
            if not isinstance(checked_at, str) or len(checked_at) > 64:
                return False
            try:
                parsed = datetime.datetime.fromisoformat(checked_at)
            except ValueError:
                return False
            if parsed.tzinfo is None:
                return False
    return True


def upstream_health_check(cfg):
    context = ssl.create_default_context()
    probes = (
        (cfg["api"], "GET", "/api/v2/status/auth"),
        (cfg["download"], "HEAD", "/"),
    )
    for upstream, method, path in probes:
        connection = http.client.HTTPSConnection(
            upstream.hostname, upstream.port or 443, timeout=HEALTH_TIMEOUT,
            context=context,
        )
        try:
            connection.request(
                method, path,
                headers={"Accept": "application/json", "Accept-Encoding": "identity"},
            )
            response = connection.getresponse()
            body = response.read(HEALTH_RESPONSE_BODY + 1)
            if response.status != 200 or len(body) > HEALTH_RESPONSE_BODY:
                raise OSError("upstream readiness failed")
            if method == "GET":
                payload = json.loads(body.decode("utf-8"))
                if not valid_auth_status(payload):
                    raise OSError("upstream readiness failed")
        finally:
            connection.close()


def require_upstream_health(cfg):
    try:
        upstream_health_check(cfg)
    except (
        OSError, TimeoutError, http.client.HTTPException, ssl.SSLError,
        UnicodeError, json.JSONDecodeError,
    ) as error:
        raise SystemExit("compatibility proxy upstream health check failed") from error


def health_check(cfg):
    local_health_check(cfg)
    require_upstream_health(cfg)


def network_self_test(cfg):
    test_cfg = dict(cfg)
    server = Server(("127.0.0.1", 0), Handler, max_threads=2)
    test_cfg["port"] = server.server_port
    server.cfg = test_cfg
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    slow = None
    try:
        slow = socket.create_connection(("127.0.0.1", server.server_port), timeout=1)
        time.sleep(0.1)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        with socket.create_connection(
            ("127.0.0.1", server.server_port), timeout=1
        ) as raw:
            with context.wrap_socket(raw, server_hostname=cfg["legacy_host"]) as secure:
                secure.sendall(
                    f"GET /healthz HTTP/1.0\r\nHost: {cfg['legacy_host']}\r\n\r\n".encode("ascii")
                )
                response = http.client.HTTPResponse(secure)
                response.begin()
                assert response.status == 200
                assert response.read(64) == b'{"ok":true}'

        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        unavailable_port = probe.getsockname()[1]
        probe.close()
        unavailable = urllib.parse.urlsplit(f"https://127.0.0.1:{unavailable_port}")
        unavailable_cfg = {**test_cfg, "api": unavailable, "download": unavailable}
        try:
            health_check(unavailable_cfg)
        except SystemExit as error:
            assert str(error) == "compatibility proxy upstream health check failed"
        else:
            raise AssertionError("unavailable upstream passed readiness")
    finally:
        if slow is not None:
            slow.close()
        server.shutdown()
        server.server_close()
        thread.join(2)
        assert not thread.is_alive()


def slow_read_self_test():
    class FastDeadline(Handler):
        request_read_deadline = 0.3

    class CompletedTLS:
        # Exercise post-handshake reads without certificates or external hosts.
        def wrap_socket(self, request, server_side):
            return request

    server = Server(('127.0.0.1', 0), FastDeadline, max_threads=1)
    server.cfg = {'tls_context': CompletedTLS()}
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        for prefix in (
            b'GET /healthz HTTP/1.0\r\nX-Slow: ',
            b'POST /v1/activate HTTP/1.0\r\nContent-Length: 100\r\n\r\n',
        ):
            with socket.create_connection(server.server_address, timeout=2) as client:
                client.sendall(prefix)
                stop = threading.Event()

                def drip():
                    while not stop.wait(0.05):
                        try:
                            client.sendall(b'x')
                        except OSError:
                            return

                sender = threading.Thread(target=drip, daemon=True)
                sender.start()
                started = time.monotonic()
                try:
                    while client.recv(4096):
                        pass
                except (ConnectionResetError, ConnectionAbortedError):
                    pass
                finally:
                    stop.set()
                    sender.join(1)
                assert time.monotonic() - started < 1.5, 'Slow HTTP read held its worker'
            assert server._slots.acquire(timeout=1), 'Expired request did not release worker'
            server._slots.release()
        connection = http.client.HTTPConnection(*server.server_address, timeout=2)
        try:
            connection.request('GET', '/healthz')
            response = connection.getresponse()
            assert response.status == 200 and response.read() == b'{"ok":true}'
        finally:
            connection.close()
    finally:
        server.shutdown()
        server.server_close()
        worker.join(2)


def self_test(cfg=None):
    slow_read_self_test()
    assert route("POST", "/v1/activate") == ("api", "/v1/activate")
    assert route("GET", "/v1/profile") == ("api", "/v1/profile")
    assert route("POST", "/api/v2/session/upgrade") == (
        "api", "/api/v2/session/upgrade",
    )
    assert route("HEAD", "/v1/sub/secret?format=base64") == (
        "api", "/v1/sub/secret?format=base64",
    )
    assert route("GET", "/download/client.apk") == (
        "download", "/files/client.apk",
    )
    assert route("GET", "/files/client.apk") == ("download", "/files/client.apk")
    assert route("GET", "/admin") is None
    assert route("GET", "/v1/sub/secret?debug=1") is None
    assert route("GET", "/files/../secret") is None
    for value in ("http://example.com", "https://user@example.com", "https://example.com/path"):
        try:
            origin(value)
        except ValueError:
            pass
        else:
            raise AssertionError(value)
    node = {
        "id": "node-a", "name": "Node A", "active": True,
        "selectable": True, "drain_ready": False,
        "status": "ok", "auth_latency_ms": 12, "cache_sync": "ok",
        "checked_at": "2026-08-26T08:00:00+08:00",
    }
    status = {
        "maintenance": False, "migration_source_sha256": "a" * 64,
        "nodes": [node],
    }
    assert valid_auth_status(status)
    assert valid_auth_status({**status, "migration_source_sha256": None})
    for key, value in (
        ("maintenance", 0), ("migration_source_sha256", "A" * 64),
        ("nodes", {}),
    ):
        assert not valid_auth_status({**status, key: value})
    assert not valid_auth_status({**status, "extra": True})
    for key, value in (
        ("id", "Node A"), ("name", ""), ("active", 1),
        ("selectable", 1), ("drain_ready", 1),
        ("status", "unknown"), ("auth_latency_ms", True),
        ("cache_sync", "pending"), ("checked_at", "today"),
    ):
        assert not valid_auth_status({**status, "nodes": [{**node, key: value}]})
    assert not valid_auth_status(
        {**status, "nodes": [{**node, "extra": True}]}
    )
    if cfg is not None:
        network_self_test(cfg)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command",
        choices=("run", "check", "health-check", "upstream-health-check", "self-test"),
    )
    parser.add_argument("--config")
    args = parser.parse_args()
    if args.command == "self-test":
        self_test(load_config(args.config) if args.config else None)
        return
    if not args.config:
        parser.error("--config is required")
    cfg = load_config(args.config)
    if args.command == "run":
        run(cfg)
    elif args.command == "health-check":
        health_check(cfg)
    elif args.command == "upstream-health-check":
        require_upstream_health(cfg)


if __name__ == "__main__":
    main()
