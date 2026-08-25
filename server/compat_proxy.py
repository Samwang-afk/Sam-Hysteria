#!/usr/bin/env python3
import argparse
import http.client
import ipaddress
import json
import socket
import ssl
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


MAX_REQUEST_BODY = 64 * 1024
MAX_RESPONSE_BODY = 256 * 1024 * 1024
TIMEOUT = 15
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

    def handle_error(self, request, client_address):
        pass


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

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
    server.socket = cfg["tls_context"].wrap_socket(server.socket, server_side=True)
    server.serve_forever()


def health_check(cfg):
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


def self_test():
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("run", "check", "health-check", "self-test"))
    parser.add_argument("--config")
    args = parser.parse_args()
    if args.command == "self-test":
        self_test()
        return
    if not args.config:
        parser.error("--config is required")
    cfg = load_config(args.config)
    if args.command == "run":
        run(cfg)
    elif args.command == "health-check":
        health_check(cfg)


if __name__ == "__main__":
    main()
