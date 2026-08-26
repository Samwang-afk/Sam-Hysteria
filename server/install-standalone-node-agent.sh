#!/bin/sh
set -eu

umask 0077

SERVICE_USER=sam-node-agent
AGENT_SERVICE=sam-node-agent.service
CONFIG_DIR=/etc/sam-node-agent
STATE_DIR=/var/lib/sam-node-agent
APP_DIR=/usr/local/lib/sam-node-agent
APP=$APP_DIR/node_agent.py
AGENT_CONFIG=$CONFIG_DIR/config.json
CONTROL_CONFIG=$CONFIG_DIR/standalone.json
ORIGINAL_CONFIG=$CONFIG_DIR/standalone-original.yaml
HTTP_CONFIG=$CONFIG_DIR/standalone-http.yaml
PREPARED_MARKER=$CONFIG_DIR/standalone-prepared
INSTALLING_MARKER=$CONFIG_DIR/standalone-installing
CTL=/usr/local/sbin/sam-standalone-node-agentctl
ALIAS=/etc/systemd/system/hysteria-server.service
LOCK=/run/lock/sam-standalone-node-agent.lock
SOURCE_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

write_auth_configs() {
  /usr/bin/python3 - "$1" "$2" "$3" "$4" <<'PY'
import os, re, stat, sys

source, backup, candidate, stats_output = sys.argv[1:]
details = os.lstat(source)
if (
    not stat.S_ISREG(details.st_mode)
    or details.st_uid != os.geteuid()
    or stat.S_IMODE(details.st_mode) & 0o022
):
    raise SystemExit("Hysteria config must be a caller-owned regular file")
with open(source, "rb") as stream:
    raw = stream.read(1024 * 1024 + 1)
if not raw or len(raw) > 1024 * 1024 or b"\r" in raw or not raw.endswith(b"\n"):
    raise SystemExit("Hysteria config must be non-empty LF-terminated UTF-8")
try:
    raw.decode("utf-8")
except UnicodeError:
    raise SystemExit("Hysteria config must be UTF-8") from None

lines = raw.splitlines(keepends=True)
top = [
    index for index, line in enumerate(lines)
    if line.strip() and not line.startswith((b" ", b"\t", b"#"))
]
starts = [index for index in top if lines[index] == b"auth:\n"]
if len(starts) != 1:
    raise SystemExit("expected exactly one top-level auth block")
start = starts[0]
end = next((index for index in top if index > start), len(lines))
block = lines[start:end]
if (
    len(block) != 5
    or block[0] != b"auth:\n"
    or block[1] != b"  type: userpass\n"
    or block[2] != b"  userpass:\n"
    or not re.fullmatch(rb'    test: "[0-9a-f]{48}"\n', block[3])
    or block[4] != b"\n"
):
    raise SystemExit("expected the standalone test node userpass auth block")

replacement = (
    b"auth:\n"
    b"  type: http\n"
    b"  http:\n"
    b"    url: http://127.0.0.1:18080/auth\n"
    b"    insecure: false\n\n"
)
updated = b"".join(lines[:start]) + replacement + b"".join(lines[end:])
if updated.count(b"auth:\n") != 1 or b"  type: userpass\n" in updated:
    raise SystemExit("invalid HTTP Auth candidate")

stats_starts = [index for index in top if lines[index] == b"trafficStats:\n"]
if len(stats_starts) != 1:
    raise SystemExit("expected exactly one top-level trafficStats block")
stats_start = stats_starts[0]
stats_end = next((index for index in top if index > stats_start), len(lines))
stats_block = lines[stats_start:stats_end]
secret_match = re.fullmatch(rb'  secret: "([0-9a-f]{48})"\n', stats_block[2]) \
    if len(stats_block) == 4 else None
if (
    secret_match is None
    or stats_block[0] != b"trafficStats:\n"
    or stats_block[1] != b"  listen: 127.0.0.1:9999\n"
    or stats_block[3] != b"\n"
):
    raise SystemExit("expected the standalone test node trafficStats block")

for path, payload in (
    (backup, raw), (candidate, updated), (stats_output, secret_match.group(1) + b"\n")
):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        with os.fdopen(fd, "wb", closefd=False) as output:
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
    finally:
        os.close(fd)
PY
}

write_ctl() {
  cat <<'PY'
#!/usr/bin/python3
import http.client
import fcntl
import json
import os
import re
import ssl
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

CONTROL_CONFIG = "/etc/sam-node-agent/standalone.json"
PREPARED = "/etc/sam-node-agent/standalone-prepared"
TRANSITION = "/etc/sam-node-agent/standalone-transition.json"
ACTIVE = "/etc/sam-node-agent/active"
AGENT_SERVICE = "sam-node-agent.service"
AGENT_USER = "sam-node-agent"
AGENT_APP = "/usr/local/lib/sam-node-agent/node_agent.py"
AGENT_CONFIG = "/etc/sam-node-agent/config.json"
AGENT_DB = "/var/lib/sam-node-agent/agent.db"
SYSTEMCTL = "/usr/bin/systemctl"
PYTHON = "/usr/bin/python3"
RUNUSER = "/usr/sbin/runuser"
LOCK = "/run/lock/sam-standalone-node-agent.lock"
EXPECTED_CONTROL_KEYS = {
    "hysteria_service", "hysteria_config", "original_config",
    "http_config", "stats_secret", "node_id", "central_url",
}
CONTROL_PATH_KEYS = {
    "hysteria_config", "original_config", "http_config", "stats_secret",
}


class ControlError(RuntimeError):
    pass


def private_json(path, expected_keys):
    details = os.lstat(path)
    if (
        not stat.S_ISREG(details.st_mode)
        or details.st_uid != 0
        or stat.S_IMODE(details.st_mode) != 0o600
    ):
        raise ControlError(f"insecure state file: {path}")
    with open(path, encoding="utf-8") as source:
        value = json.load(source)
    if not isinstance(value, dict) or set(value) != expected_keys:
        raise ControlError(f"invalid state file: {path}")
    return value


def load_control():
    if not os.path.isfile(PREPARED):
        raise ControlError("standalone Agent prepare is incomplete")
    value = private_json(CONTROL_CONFIG, EXPECTED_CONTROL_KEYS)
    service = value["hysteria_service"]
    if not isinstance(service, str) or not re.fullmatch(
        r"[A-Za-z0-9_.@-]+[.]service", service
    ):
        raise ControlError("invalid Hysteria service")
    for key in CONTROL_PATH_KEYS:
        path = value[key]
        if (
            not isinstance(path, str)
            or not os.path.isabs(path)
            or "\n" in path
            or "\r" in path
        ):
            raise ControlError("invalid standalone path")
    if not isinstance(value["node_id"], str) or not re.fullmatch(
        r"[a-z0-9][a-z0-9_-]{0,63}", value["node_id"]
    ):
        raise ControlError("invalid node id")
    origin = value["central_url"]
    parsed = urllib.parse.urlsplit(origin) if isinstance(origin, str) else None
    if (
        parsed is None
        or parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise ControlError("invalid central URL")
    return value


def acquire_lock():
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(LOCK, flags, 0o600)
    details = os.fstat(descriptor)
    if (
        not stat.S_ISREG(details.st_mode)
        or details.st_uid != 0
        or details.st_gid != 0
        or stat.S_IMODE(details.st_mode) != 0o600
    ):
        os.close(descriptor)
        raise ControlError("insecure standalone transition lock")
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        os.close(descriptor)
        raise ControlError("another standalone transition is running") from error
    return descriptor


def central_transition_gate(config, *, require_cache, require_drain):
    url = config["central_url"].rstrip("/") + "/api/v2/status/auth"
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(
            request, timeout=5, context=ssl.create_default_context()
        ) as response:
            if response.status != 200 or response.geturl() != url:
                raise ControlError("central transition status is unavailable")
            raw = response.read(65537)
    except (OSError, urllib.error.URLError) as error:
        raise ControlError("central transition status is unavailable") from error
    if not raw or len(raw) > 65536:
        raise ControlError("invalid central transition status")
    try:
        central = json.loads(raw)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ControlError("invalid central transition status") from error
    if (
        not isinstance(central, dict)
        or set(central) != {"maintenance", "migration_source_sha256", "nodes"}
        or not isinstance(central["maintenance"], bool)
        or not isinstance(central["nodes"], list)
    ):
        raise ControlError("invalid central transition status")
    nodes = [
        node for node in central["nodes"]
        if isinstance(node, dict) and node.get("id") == config["node_id"]
    ]
    if (
        len(nodes) != 1
        or nodes[0].get("active") is not False
        or nodes[0].get("selectable") is not False
    ):
        raise ControlError("central node must be inactive and closed")
    if require_cache and nodes[0].get("cache_sync") != "ok":
        raise ControlError("central node cache is not synchronized")
    if require_drain and nodes[0].get("drain_ready") is not True:
        raise ControlError("central node is not drained")


def command(arguments, *, capture=False):
    try:
        result = subprocess.run(
            arguments,
            stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
            stderr=subprocess.PIPE if capture else subprocess.DEVNULL,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise ControlError(f"command failed: {arguments[0]}") from error
    if result.returncode:
        detail = result.stderr.decode("utf-8", "replace").strip() if capture else ""
        raise ControlError(detail or f"command failed: {arguments[0]}")
    return result.stdout if capture else b""


def service_is_active(service):
    try:
        state = subprocess.run(
            [SYSTEMCTL, "is-active", service],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=5,
            check=False,
        )
        text = state.stdout.strip()
        if state.returncode == 0 and text == b"active":
            return True
        if text not in {b"inactive", b"failed"}:
            raise ControlError("cannot determine service activity")
        pid = subprocess.run(
            [SYSTEMCTL, "show", "--property=MainPID", "--value", service],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise ControlError("cannot determine service activity") from error
    if pid.returncode or pid.stdout.strip() != b"0":
        raise ControlError("inactive service still has a MainPID")
    return False


def file_bytes(path, limit=1024 * 1024):
    details = os.lstat(path)
    if not stat.S_ISREG(details.st_mode):
        raise ControlError(f"not a regular file: {path}")
    with open(path, "rb") as source:
        value = source.read(limit + 1)
    if not value or len(value) > limit:
        raise ControlError(f"invalid file: {path}")
    return value


def config_kind(config):
    current = file_bytes(config["hysteria_config"])
    if current == file_bytes(config["original_config"]):
        return "userpass"
    if current == file_bytes(config["http_config"]):
        return "http"
    return "drift"


def replace_config(config, expected, replacement):
    path = config["hysteria_config"]
    current = file_bytes(path)
    if current != file_bytes(expected):
        raise ControlError("Hysteria config changed; refusing to overwrite it")
    payload = file_bytes(replacement)
    details = os.lstat(path)
    if not stat.S_ISREG(details.st_mode):
        raise ControlError("Hysteria config is not a regular file")
    descriptor, temporary = tempfile.mkstemp(prefix=".sam-auth-", dir=os.path.dirname(path))
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(payload)
            output.flush()
            os.fchmod(output.fileno(), stat.S_IMODE(details.st_mode))
            os.fchown(output.fileno(), details.st_uid, details.st_gid)
            os.fsync(output.fileno())
        os.replace(temporary, path)
        directory = os.open(os.path.dirname(path), os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def service_identity(config):
    service = config["hysteria_service"]
    if not service_is_active(service):
        raise ControlError("Hysteria service is not active")
    raw = command(
        [SYSTEMCTL, "show", "--property=MainPID", "--value", service],
        capture=True,
    ).strip()
    if not re.fullmatch(rb"[1-9][0-9]{0,9}", raw):
        raise ControlError("Hysteria service has no MainPID")
    pid = int(raw)
    try:
        with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as source:
            boot_id = source.read(64).strip()
        with open(f"/proc/{pid}/stat", "rb") as source:
            process = source.read(65537)
        with open(f"/proc/{pid}/cmdline", "rb") as source:
            command_line = source.read(65537).split(b"\0")
    except OSError as error:
        raise ControlError("cannot inspect Hysteria process") from error
    closing = process.rfind(b") ")
    fields = process[closing + 2:].split() if closing >= 0 else []
    if (
        not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", boot_id)
        or not process.startswith(f"{pid} (".encode("ascii"))
        or len(fields) < 20
        or not fields[19].isdigit()
        or os.fsencode(config["hysteria_config"]) not in command_line
    ):
        raise ControlError("invalid Hysteria process identity")
    identity = {"boot_id": boot_id, "pid": pid, "start_ticks": int(fields[19])}
    confirm = command(
        [SYSTEMCTL, "show", "--property=MainPID", "--value", service],
        capture=True,
    ).strip()
    if confirm != raw:
        raise ControlError("Hysteria process changed while inspecting it")
    return identity


def stats(config, path):
    secret = file_bytes(config["stats_secret"], 512).rstrip(b"\r\n")
    if not secret or b"\r" in secret or b"\n" in secret:
        raise ControlError("invalid Stats secret")
    connection = http.client.HTTPConnection("127.0.0.1", 9999, timeout=5)
    try:
        connection.request("GET", path, headers={"Authorization": secret.decode("ascii")})
        response = connection.getresponse()
        raw = response.read(4 * 1024 * 1024 + 1)
    except (OSError, UnicodeError) as error:
        raise ControlError("Hysteria Stats is unavailable") from error
    finally:
        connection.close()
    if response.status != 200 or not raw or len(raw) > 4 * 1024 * 1024:
        raise ControlError("invalid Hysteria Stats response")
    try:
        value = json.loads(raw)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ControlError("invalid Hysteria Stats response") from error
    if not isinstance(value, dict):
        raise ControlError("invalid Hysteria Stats response")
    return value


def require_offline(config):
    if stats(config, "/online") != {}:
        raise ControlError("Hysteria has online clients; retry after they disconnect")


def agent(*arguments):
    return command(
        [
            RUNUSER, "-u", AGENT_USER, "--", PYTHON, AGENT_APP,
            "--config", AGENT_CONFIG, *arguments,
        ],
        capture=True,
    )


def agent_status():
    try:
        value = json.loads(agent("status"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ControlError("invalid Agent status") from error
    if not isinstance(value, dict):
        raise ControlError("invalid Agent status")
    return value


def require_shadow_ready():
    command([SYSTEMCTL, "is-active", "--quiet", AGENT_SERVICE])
    agent("check-auth")
    agent("flush-events")
    value = agent_status()
    if (
        value.get("mode") != "shadow"
        or value.get("cache_fresh") is not True
        or value.get("pending_events") != 0
    ):
        raise ControlError("Agent must be fresh, empty, and shadow")


def write_record(stage, identity):
    if stage not in {"switching", "switched", "committed"}:
        raise ControlError("invalid transition stage")
    if not isinstance(identity, dict) or set(identity) != {"boot_id", "pid", "start_ticks"}:
        raise ControlError("invalid transition identity")
    record = {"stage": stage, "hysteria_identity": identity}
    descriptor, temporary = tempfile.mkstemp(prefix=".transition-", dir=os.path.dirname(TRANSITION))
    try:
        with os.fdopen(descriptor, "w", encoding="ascii") as output:
            json.dump(record, output, separators=(",", ":"), sort_keys=True)
            output.write("\n")
            output.flush()
            os.fchmod(output.fileno(), 0o600)
            os.fchown(output.fileno(), 0, 0)
            os.fsync(output.fileno())
        os.replace(temporary, TRANSITION)
        directory = os.open(os.path.dirname(TRANSITION), os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def transition():
    return private_json(TRANSITION, {"stage", "hysteria_identity"})


def remove(path):
    try:
        details = os.lstat(path)
        if not stat.S_ISREG(details.st_mode) or details.st_uid != 0:
            raise ControlError(f"unsafe marker: {path}")
        os.unlink(path)
    except FileNotFoundError:
        pass


def marker(path):
    descriptor = os.open(
        path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    try:
        os.write(descriptor, b"active\n")
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    directory = os.open(os.path.dirname(path), os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def wait_hysteria(config):
    last = None
    for _ in range(20):
        try:
            identity = service_identity(config)
            stats(config, "/online")
            return identity
        except ControlError as error:
            last = error
            time.sleep(1)
    raise ControlError("Hysteria did not recover") from last


def wait_agent_shadow():
    last = None
    for _ in range(20):
        try:
            if not service_is_active(AGENT_SERVICE):
                raise ControlError("Agent service is not active")
            agent("check-auth")
            if agent_status().get("mode") != "shadow":
                raise ControlError("Agent is not shadow")
            return
        except ControlError as error:
            last = error
            time.sleep(1)
    raise ControlError("shadow Agent did not recover") from last


def automatic_rollback(config):
    kind = config_kind(config)
    if kind == "http":
        command([SYSTEMCTL, "stop", AGENT_SERVICE])
        replace_config(config, config["http_config"], config["original_config"])
        command([SYSTEMCTL, "restart", config["hysteria_service"]])
        wait_hysteria(config)
        command([SYSTEMCTL, "start", AGENT_SERVICE])
        wait_agent_shadow()
    elif kind != "userpass":
        raise ControlError("automatic rollback found config drift")
    remove(ACTIVE)
    remove(TRANSITION)


def switch(config):
    if os.path.lexists(TRANSITION) or os.path.lexists(ACTIVE):
        raise ControlError("an Auth transition already exists")
    if config_kind(config) != "userpass":
        raise ControlError("Hysteria is not using the prepared userpass config")
    require_offline(config)
    require_shadow_ready()
    before = service_identity(config)
    require_offline(config)
    central_transition_gate(config, require_cache=True, require_drain=False)
    write_record("switching", before)
    try:
        replace_config(config, config["original_config"], config["http_config"])
        command([SYSTEMCTL, "restart", config["hysteria_service"]])
        after = wait_hysteria(config)
        if after == before:
            raise ControlError("Hysteria did not restart onto HTTP Auth")
        write_record("switched", after)
    except Exception as error:
        try:
            automatic_rollback(config)
        except Exception as rollback_error:
            raise ControlError(
                f"switch failed and automatic rollback failed: {rollback_error}"
            ) from error
        raise ControlError("switch failed; userpass Auth was restored") from error
    print("HTTP Auth switched; wait for the central probe, then run commit")


def require_probe_on_switched_process(config, record):
    expected = record.get("hysteria_identity")
    before = service_identity(config)
    if before != expected:
        raise ControlError("Hysteria restarted after the Auth switch")
    with sqlite3.connect(f"file:{AGENT_DB}?mode=ro", uri=True, timeout=5) as database:
        row = database.execute(
            "SELECT value FROM meta WHERE key = 'probe_device_id'"
        ).fetchone()
    probe = None if row is None else row[0]
    if not isinstance(probe, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", probe):
        raise ControlError("central probe is not in the Agent cache")
    traffic = stats(config, "/traffic")
    after = service_identity(config)
    counters = traffic.get(probe)
    if before != after or not isinstance(counters, dict) or set(counters) != {"tx", "rx"}:
        raise ControlError("the switched Hysteria process has not seen the central probe")
    if any(type(counters[name]) is not int or counters[name] < 0 for name in ("tx", "rx")):
        raise ControlError("invalid central probe counters")
    return before


def commit(config):
    record = transition()
    if record.get("stage") != "switched" or config_kind(config) != "http":
        raise ControlError("HTTP Auth is not ready to commit")
    require_shadow_ready()
    identity = require_probe_on_switched_process(config, record)
    central_transition_gate(config, require_cache=True, require_drain=False)
    try:
        agent("resume-active")
        agent("checkpoint")
        agent("flush-events")
        value = agent_status()
        if value.get("mode") != "active" or value.get("pending_events") != 0:
            raise ControlError("Agent did not commit its first traffic checkpoint")
        if service_identity(config) != identity:
            raise ControlError("Hysteria restarted during commit")
        marker(ACTIVE)
        write_record("committed", identity)
    except Exception:
        remove(ACTIVE)
        try:
            agent("shadow")
        except Exception:
            pass
        raise
    print("standalone node Agent committed active")


def rollback(config):
    record = transition()
    if record.get("stage") not in {"switching", "switched", "committed"}:
        raise ControlError("invalid transition state")
    committed = record.get("stage") == "committed"
    central_transition_gate(
        config, require_cache=committed, require_drain=committed
    )
    kind = config_kind(config)
    if kind == "userpass":
        if agent_status().get("mode") != "shadow":
            raise ControlError("interrupted rollback left Agent active")
        command([SYSTEMCTL, "stop", AGENT_SERVICE])
        try:
            before = service_identity(config) if service_is_active(
                config["hysteria_service"]
            ) else None
            if before is not None:
                require_offline(config)
            command([SYSTEMCTL, "restart", config["hysteria_service"]])
            after = wait_hysteria(config)
            if before is not None and after == before:
                raise ControlError("Hysteria did not reload userpass Auth")
            require_offline(config)
            command([SYSTEMCTL, "start", AGENT_SERVICE])
            wait_agent_shadow()
        except Exception:
            # Keep local HTTP Auth closed if the loaded Hysteria config is uncertain.
            raise
        remove(ACTIVE)
        remove(TRANSITION)
        print("interrupted rollback completed; Agent is shadow")
        return
    if kind != "http":
        raise ControlError("Hysteria is not using the prepared HTTP config")
    require_offline(config)
    value = agent_status()
    was_active = value.get("mode") == "active"
    if not was_active and value.get("mode") != "shadow":
        raise ControlError("invalid Agent mode")
    shadowed_from_active = False
    command([SYSTEMCTL, "stop", AGENT_SERVICE])
    try:
        # Closing local Auth first prevents a new session entering after this check.
        require_offline(config)
        if was_active:
            agent("checkpoint")
            agent("flush-events")
            agent("shadow")
            shadowed_from_active = True
            agent("flush-events")
        replace_config(config, config["http_config"], config["original_config"])
        command([SYSTEMCTL, "restart", config["hysteria_service"]])
        wait_hysteria(config)
        require_offline(config)
        if config_kind(config) != "userpass":
            raise ControlError("userpass Auth was not restored")
        command([SYSTEMCTL, "start", AGENT_SERVICE])
        wait_agent_shadow()
    except Exception:
        if config_kind(config) == "http" and not shadowed_from_active:
            try:
                command([SYSTEMCTL, "start", AGENT_SERVICE])
            except ControlError:
                pass
        raise
    remove(ACTIVE)
    remove(TRANSITION)
    print("userpass Auth restored; Agent is shadow")


def status(config):
    record = None
    if os.path.lexists(TRANSITION):
        record = transition()
    try:
        identity = service_identity(config)
        online = len(stats(config, "/online"))
    except ControlError:
        identity, online = None, None
    try:
        current_agent = agent_status()
    except ControlError:
        current_agent = None
    print(json.dumps({
        "state": "prepared" if record is None else record["stage"],
        "config": config_kind(config),
        "hysteria_identity": identity,
        "online_devices": online,
        "agent": current_agent,
    }, separators=(",", ":"), sort_keys=True))


def main():
    if os.geteuid() != 0:
        raise ControlError("run as root")
    if len(sys.argv) != 2 or sys.argv[1] not in {"switch", "commit", "rollback", "status"}:
        raise ControlError("usage: sam-standalone-node-agentctl {switch|commit|rollback|status}")
    lock = acquire_lock() if sys.argv[1] != "status" else None
    config = load_control()
    {"switch": switch, "commit": commit, "rollback": rollback, "status": status}[
        sys.argv[1]
    ](config)
    del lock


try:
    main()
except (ControlError, OSError, ValueError, json.JSONDecodeError, sqlite3.Error) as error:
    print(f"error: {error}", file=sys.stderr)
    raise SystemExit(1)
PY
}

self_test() {
  temporary=$(mktemp -d)
  trap 'rm -rf "$temporary"' EXIT HUP INT TERM
  cat > "$temporary/source.yaml" <<'EOF'
listen: :17744

auth:
  type: userpass
  userpass:
    test: "0123456789abcdef0123456789abcdef0123456789abcdef"

trafficStats:
  listen: 127.0.0.1:9999
  secret: "0123456789abcdef0123456789abcdef0123456789abcdef"

EOF
  write_auth_configs "$temporary/source.yaml" "$temporary/original.yaml" \
    "$temporary/http.yaml" "$temporary/stats.secret"
  cmp "$temporary/source.yaml" "$temporary/original.yaml"
  grep -Fqx '    url: http://127.0.0.1:18080/auth' "$temporary/http.yaml"
  ! grep -Fq 'type: userpass' "$temporary/http.yaml"
  [ "$(cat "$temporary/stats.secret")" = \
    0123456789abcdef0123456789abcdef0123456789abcdef ]
  write_ctl > "$temporary/ctl.py"
  /usr/bin/python3 - "$temporary/ctl.py" <<'PY'
import pathlib, sys
compile(pathlib.Path(sys.argv[1]).read_bytes(), sys.argv[1], "exec")
PY
  echo "self-test: OK"
}

case "${1:-}" in
  self-test)
    [ "$#" -eq 1 ] || { echo "usage: $0 self-test" >&2; exit 2; }
    self_test
    exit
    ;;
  prepare)
    [ "$#" -eq 1 ] || { echo "usage: $0 prepare" >&2; exit 2; }
    ;;
  *)
    echo "usage: $0 {prepare|self-test}" >&2
    exit 2
    ;;
esac

if [ "$(id -u)" -ne 0 ]; then
  echo "run as root" >&2
  exit 1
fi

: "${NODE_ID:?set NODE_ID}"
: "${NODE_KEY_FILE:?set NODE_KEY_FILE}"
: "${HYSTERIA_SERVICE:?set HYSTERIA_SERVICE, including .service}"
: "${HYSTERIA_CONFIG:?set HYSTERIA_CONFIG to the live config path}"
STATS_SECRET_FILE=${STATS_SECRET_FILE:-}
CENTRAL_URL=${CENTRAL_URL:-https://samutcheck.pro}

for command in cmp flock grep install mktemp python3 runuser systemctl systemd-analyze useradd; do
  command -v "$command" >/dev/null 2>&1 || {
    echo "$command is required" >&2
    exit 1
  }
done
if [ ! -s "$SOURCE_DIR/node_agent.py" ]; then
  echo "node_agent.py must be next to this script" >&2
  exit 1
fi

/usr/bin/python3 - "$LOCK" <<'PY'
import os, stat, sys
descriptor = os.open(
    sys.argv[1],
    os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0),
    0o600,
)
try:
    details = os.fstat(descriptor)
    if (
        not stat.S_ISREG(details.st_mode)
        or details.st_uid != 0
        or details.st_gid != 0
        or stat.S_IMODE(details.st_mode) != 0o600
    ):
        raise SystemExit("insecure standalone transition lock")
finally:
    os.close(descriptor)
PY
exec 9<> "$LOCK"
flock -n 9 || {
  echo "another standalone transition is running" >&2
  exit 1
}

for path in "$CONFIG_DIR" "$STATE_DIR" "$APP_DIR" "$CTL" \
  "/etc/systemd/system/$AGENT_SERVICE"; do
  if [ -e "$path" ] || [ -L "$path" ]; then
    echo "standalone Agent state already exists: $path" >&2
    echo "inspect the unfinished state; prepare will not overwrite it" >&2
    exit 1
  fi
done
if [ "$HYSTERIA_SERVICE" != hysteria-server.service ] && \
   { [ -e "$ALIAS" ] || [ -L "$ALIAS" ]; }; then
  echo "$ALIAS already exists" >&2
  exit 1
fi
if [ "$HYSTERIA_SERVICE" != hysteria-server.service ]; then
  alias_load=$(systemctl show --property=LoadState --value \
    hysteria-server.service) || {
    echo "cannot inspect hysteria-server.service" >&2
    exit 1
  }
  alias_fragment=$(systemctl show --property=FragmentPath --value \
    hysteria-server.service) || {
    echo "cannot inspect hysteria-server.service" >&2
    exit 1
  }
  [ "$alias_load" = not-found ] && [ -z "$alias_fragment" ] || {
    echo "hysteria-server.service already resolves to a systemd unit" >&2
    exit 1
  }
fi

/usr/bin/python3 - "$NODE_ID" "$NODE_KEY_FILE" "$HYSTERIA_SERVICE" \
  "$HYSTERIA_CONFIG" "$STATS_SECRET_FILE" "$CENTRAL_URL" <<'PY'
import base64, binascii, os, re, stat, sys, urllib.parse

node_id, key_path, service, hysteria_config, stats_secret, central = sys.argv[1:]
if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", node_id):
    raise SystemExit("invalid NODE_ID")
if not re.fullmatch(r"[A-Za-z0-9_.@-]+[.]service", service):
    raise SystemExit("invalid HYSTERIA_SERVICE")
for name, path in {"HYSTERIA_CONFIG": hysteria_config}.items():
    if not os.path.isabs(path) or "\n" in path or "\r" in path:
        raise SystemExit(f"invalid {name}")
    details = os.lstat(path)
    if not stat.S_ISREG(details.st_mode):
        raise SystemExit(f"{name} must be a regular file")
if stats_secret:
    if not os.path.isabs(stats_secret) or "\n" in stats_secret or "\r" in stats_secret:
        raise SystemExit("invalid STATS_SECRET_FILE")
    if not stat.S_ISREG(os.lstat(stats_secret).st_mode):
        raise SystemExit("STATS_SECRET_FILE must be a regular file")
parsed = urllib.parse.urlsplit(central)
if (
    parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
    or parsed.password is not None or parsed.path not in ("", "/")
    or parsed.query or parsed.fragment
):
    raise SystemExit("CENTRAL_URL must be an HTTPS origin")
if not os.path.isabs(key_path) or "\n" in key_path or "\r" in key_path:
    raise SystemExit("invalid NODE_KEY_FILE")
descriptor = os.open(
    key_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
)
try:
    details = os.fstat(descriptor)
    if (
        not stat.S_ISREG(details.st_mode)
        or details.st_uid != 0
        or stat.S_IMODE(details.st_mode) & 0o077
    ):
        raise SystemExit("NODE_KEY_FILE must be a root-private regular file")
    key_raw = os.read(descriptor, 129)
finally:
    os.close(descriptor)
if not key_raw or len(key_raw) > 128:
    raise SystemExit("invalid node key")
key = key_raw.rstrip(b"\r\n")
if not re.fullmatch(rb"[A-Za-z0-9_-]{43}", key):
    raise SystemExit("invalid node key")
try:
    decoded = base64.b64decode(key + b"=", altchars=b"-_", validate=True)
except (ValueError, binascii.Error):
    raise SystemExit("invalid node key") from None
if len(decoded) != 32 or base64.urlsafe_b64encode(decoded).rstrip(b"=") != key:
    raise SystemExit("invalid node key")
PY

preflight_identity=$(/usr/bin/python3 - "$HYSTERIA_SERVICE" "$HYSTERIA_CONFIG" <<'PY'
import json, os, re, subprocess, sys
service, config = sys.argv[1:]

def pid():
    result = subprocess.run(
        ["/usr/bin/systemctl", "show", "--property=MainPID", "--value", service],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5, check=False,
    )
    value = result.stdout.strip()
    if result.returncode or not re.fullmatch(rb"[1-9][0-9]{0,9}", value):
        raise SystemExit("Hysteria service has no MainPID")
    return int(value)

if subprocess.run(
    ["/usr/bin/systemctl", "is-active", "--quiet", service],
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False,
).returncode:
    raise SystemExit("Hysteria service is not active")
before = pid()
with open(f"/proc/{before}/cmdline", "rb") as source:
    command = source.read(65537).split(b"\0")
if os.fsencode(config) not in command:
    raise SystemExit("HYSTERIA_CONFIG is not used by HYSTERIA_SERVICE")
with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as source:
    boot = source.read(64).strip()
with open(f"/proc/{before}/stat", "rb") as source:
    raw = source.read(65537)
closing = raw.rfind(b") ")
fields = raw[closing + 2:].split() if closing >= 0 else []
if len(fields) < 20 or not fields[19].isdigit() or pid() != before:
    raise SystemExit("Hysteria process changed during preflight")
print(json.dumps({"boot_id": boot, "pid": before, "start_ticks": int(fields[19])},
                 separators=(",", ":"), sort_keys=True))
PY
)

/usr/bin/python3 - "$HYSTERIA_CONFIG" "$STATS_SECRET_FILE" <<'PY'
import hmac, http.client, json, re, sys
config_path, external_path = sys.argv[1:]
with open(config_path, "rb") as source:
    raw = source.read(1024 * 1024 + 1)
if not raw or len(raw) > 1024 * 1024:
    raise SystemExit("invalid Hysteria config")
lines = raw.splitlines(keepends=True)
top = [
    index for index, line in enumerate(lines)
    if line.strip() and not line.startswith((b" ", b"\t", b"#"))
]
starts = [index for index in top if lines[index] == b"trafficStats:\n"]
if len(starts) != 1:
    raise SystemExit("invalid trafficStats block")
start = starts[0]
end = next((index for index in top if index > start), len(lines))
block = lines[start:end]
match = re.fullmatch(rb'  secret: "([0-9a-f]{48})"\n', block[2]) \
    if len(block) == 4 else None
if (
    match is None or block[0] != b"trafficStats:\n"
    or block[1] != b"  listen: 127.0.0.1:9999\n" or block[3] != b"\n"
):
    raise SystemExit("invalid trafficStats block")
secret = match.group(1).decode("ascii")
if external_path:
    with open(external_path, "rb") as source:
        external = source.read(50).strip()
    if not hmac.compare_digest(external, match.group(1)):
        raise SystemExit("STATS_SECRET_FILE differs from Hysteria config")
for path in ("/online", "/traffic"):
    connection = http.client.HTTPConnection("127.0.0.1", 9999, timeout=5)
    try:
        connection.request("GET", path, headers={"Authorization": secret})
        response = connection.getresponse()
        raw = response.read(4 * 1024 * 1024 + 1)
    finally:
        connection.close()
    if response.status != 200 or len(raw) > 4 * 1024 * 1024 or not isinstance(json.loads(raw), dict):
        raise SystemExit("Hysteria Stats preflight failed")
PY

self_test >/dev/null
/usr/bin/python3 "$SOURCE_DIR/node_agent.py" self-test >/dev/null

if ! id "$SERVICE_USER" >/dev/null 2>&1; then
  useradd --system --home-dir /nonexistent --shell /usr/sbin/nologin "$SERVICE_USER"
fi

install -d -m 0755 -o root -g root "$APP_DIR"
install -d -m 0750 -o root -g "$SERVICE_USER" "$CONFIG_DIR"
install -d -m 0700 -o "$SERVICE_USER" -g "$SERVICE_USER" "$STATE_DIR"
install -m 0600 -o root -g root /dev/null "$INSTALLING_MARKER"
install -m 0755 -o root -g root "$SOURCE_DIR/node_agent.py" "$APP"
/usr/bin/python3 - "$NODE_KEY_FILE" "$CONFIG_DIR/node.key" \
  "$(id -u "$SERVICE_USER")" "$(id -g "$SERVICE_USER")" <<'PY'
import base64, binascii, os, re, stat, sys
source, destination, uid, gid = sys.argv[1:]
uid, gid = int(uid), int(gid)
source_fd = os.open(
    source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
)
try:
    details = os.fstat(source_fd)
    if (
        not stat.S_ISREG(details.st_mode)
        or details.st_uid != 0
        or stat.S_IMODE(details.st_mode) & 0o077
    ):
        raise SystemExit("NODE_KEY_FILE must be a root-private regular file")
    raw = os.read(source_fd, 129)
finally:
    os.close(source_fd)
key = raw.rstrip(b"\r\n")
if not raw or len(raw) > 128 or not re.fullmatch(rb"[A-Za-z0-9_-]{43}", key):
    raise SystemExit("invalid node key")
try:
    decoded = base64.b64decode(key + b"=", altchars=b"-_", validate=True)
except (ValueError, binascii.Error):
    raise SystemExit("invalid node key") from None
if len(decoded) != 32 or base64.urlsafe_b64encode(decoded).rstrip(b"=") != key:
    raise SystemExit("invalid node key")
flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
destination_fd = os.open(destination, flags, 0o600)
try:
    os.fchown(destination_fd, uid, gid)
    with os.fdopen(destination_fd, "wb", closefd=False) as output:
        output.write(raw)
        output.flush()
        os.fsync(output.fileno())
finally:
    os.close(destination_fd)
PY
write_auth_configs "$HYSTERIA_CONFIG" "$ORIGINAL_CONFIG" "$HTTP_CONFIG" \
  "$CONFIG_DIR/stats.secret"
chown "$SERVICE_USER":"$SERVICE_USER" "$CONFIG_DIR/stats.secret"

/usr/bin/python3 - "$AGENT_CONFIG" "$NODE_ID" "$CENTRAL_URL" <<'PY'
import json, os, sys
path, node_id, central = sys.argv[1:]
config = {
    "db": "/var/lib/sam-node-agent/agent.db",
    "node_id": node_id,
    "central_url": central.rstrip("/"),
    "node_key": "/etc/sam-node-agent/node.key",
    "auth_listen": "127.0.0.1",
    "auth_port": 18080,
    "stats_url": "http://127.0.0.1:9999",
    "stats_secret": "/etc/sam-node-agent/stats.secret",
}
descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
with os.fdopen(descriptor, "w", encoding="utf-8") as output:
    json.dump(config, output, separators=(",", ":"))
    output.write("\n")
PY
chown root:"$SERVICE_USER" "$AGENT_CONFIG"
chmod 0640 "$AGENT_CONFIG"

/usr/bin/python3 - "$CONTROL_CONFIG" "$HYSTERIA_SERVICE" "$HYSTERIA_CONFIG" \
  "$ORIGINAL_CONFIG" "$HTTP_CONFIG" "$NODE_ID" "$CENTRAL_URL" <<'PY'
import json, os, sys
path, service, live, original, http, node_id, central = sys.argv[1:]
config = {
    "hysteria_service": service,
    "hysteria_config": live,
    "original_config": original,
    "http_config": http,
    "stats_secret": "/etc/sam-node-agent/stats.secret",
    "node_id": node_id,
    "central_url": central.rstrip("/"),
}
descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(descriptor, "w", encoding="utf-8") as output:
    json.dump(config, output, separators=(",", ":"), sort_keys=True)
    output.write("\n")
PY

write_ctl > "$CTL"
chmod 0750 "$CTL"
chown root:root "$CTL"
/usr/bin/python3 - "$CTL" <<'PY'
import pathlib, sys
compile(pathlib.Path(sys.argv[1]).read_bytes(), sys.argv[1], "exec")
PY

cat > "/etc/systemd/system/$AGENT_SERVICE" <<'EOF'
[Unit]
Description=Sam Hysteria node agent
After=network-online.target time-sync.target
Wants=network-online.target time-sync.target

[Service]
User=sam-node-agent
Group=sam-node-agent
ExecStart=/usr/bin/python3 /usr/local/lib/sam-node-agent/node_agent.py --config /etc/sam-node-agent/config.json run
Restart=on-failure
RestartSec=3
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
ProtectKernelLogs=true
ProtectClock=true
CapabilityBoundingSet=
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
ReadWritePaths=/var/lib/sam-node-agent
LockPersonality=true
StandardOutput=null
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF

if [ "$HYSTERIA_SERVICE" != hysteria-server.service ]; then
  fragment=$(systemctl show --property=FragmentPath --value "$HYSTERIA_SERVICE")
  /usr/bin/python3 - "$fragment" <<'PY'
import os, stat, sys
path = sys.argv[1]
if not os.path.isabs(path) or not stat.S_ISREG(os.stat(path).st_mode):
    raise SystemExit("invalid Hysteria unit FragmentPath")
PY
  ln -s "$fragment" "$ALIAS"
fi

systemd-analyze verify "/etc/systemd/system/$AGENT_SERVICE"
systemctl daemon-reload
if [ "$HYSTERIA_SERVICE" != hysteria-server.service ]; then
  [ "$(systemctl show --property=MainPID --value hysteria-server.service)" = \
    "$(systemctl show --property=MainPID --value "$HYSTERIA_SERVICE")" ] || {
    echo "hysteria-server.service alias does not resolve to HYSTERIA_SERVICE" >&2
    exit 1
  }
fi

runuser -u "$SERVICE_USER" -- /usr/bin/python3 "$APP" \
  --config "$AGENT_CONFIG" init >/dev/null
runuser -u "$SERVICE_USER" -- /usr/bin/python3 "$APP" \
  --config "$AGENT_CONFIG" shadow >/dev/null
systemctl enable "$AGENT_SERVICE"
systemctl restart "$AGENT_SERVICE"
systemctl is-active --quiet "$AGENT_SERVICE"

ready=0
attempt=0
while [ "$attempt" -lt 30 ]; do
  if runuser -u "$SERVICE_USER" -- /usr/bin/python3 "$APP" \
       --config "$AGENT_CONFIG" check-auth >/dev/null 2>&1 && \
     runuser -u "$SERVICE_USER" -- /usr/bin/python3 "$APP" \
       --config "$AGENT_CONFIG" status | /usr/bin/python3 -c '
import json, sys
status = json.load(sys.stdin)
raise SystemExit(0 if status.get("mode") == "shadow" and status.get("cache_fresh") is True else 1)
'; then
    ready=1
    break
  fi
  attempt=$((attempt + 1))
  sleep 1
done
[ "$ready" -eq 1 ] || {
  echo "Agent did not obtain a fresh central Auth cache" >&2
  exit 1
}

postflight_identity=$(/usr/bin/python3 - "$HYSTERIA_SERVICE" "$HYSTERIA_CONFIG" <<'PY'
import json, os, re, subprocess, sys
service, config = sys.argv[1:]
result = subprocess.run(
    ["/usr/bin/systemctl", "show", "--property=MainPID", "--value", service],
    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5, check=False,
)
raw_pid = result.stdout.strip()
if result.returncode or not re.fullmatch(rb"[1-9][0-9]{0,9}", raw_pid):
    raise SystemExit("Hysteria service has no MainPID")
pid = int(raw_pid)
with open(f"/proc/{pid}/cmdline", "rb") as source:
    command = source.read(65537).split(b"\0")
with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as source:
    boot = source.read(64).strip()
with open(f"/proc/{pid}/stat", "rb") as source:
    raw = source.read(65537)
closing = raw.rfind(b") ")
fields = raw[closing + 2:].split() if closing >= 0 else []
if os.fsencode(config) not in command or len(fields) < 20 or not fields[19].isdigit():
    raise SystemExit("invalid Hysteria process")
print(json.dumps({"boot_id": boot, "pid": pid, "start_ticks": int(fields[19])},
                 separators=(",", ":"), sort_keys=True))
PY
)
[ "$preflight_identity" = "$postflight_identity" ] || {
  echo "prepare changed the Hysteria process; refusing to continue" >&2
  exit 1
}

install -m 0600 -o root -g root /dev/null "$PREPARED_MARKER"
if ! "$CTL" status | /usr/bin/python3 -c '
import json, sys
status = json.load(sys.stdin)
agent = status.get("agent")
raise SystemExit(0 if (
    status.get("config") == "userpass"
    and isinstance(status.get("hysteria_identity"), dict)
    and isinstance(status.get("online_devices"), int)
    and isinstance(agent, dict)
    and agent.get("mode") == "shadow"
    and agent.get("cache_fresh") is True
) else 1)
'; then
  rm -f "$PREPARED_MARKER"
  echo "postflight failed; prepare remains incomplete" >&2
  exit 1
fi
rm -f "$INSTALLING_MARKER"
echo "standalone node Agent prepared in shadow mode"
echo "switch only after the central node remains unavailable: $CTL switch"
