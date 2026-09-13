"""Disposable macOS CI runner only: briefly route into an unreachable test tunnel.

No live account credentials. Always stop the helper and verify route restoration.
"""
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

assert sys.platform == 'darwin' and os.environ.get('GITHUB_ACTIONS') == 'true'
assert os.getuid() != 0
binary = Path(sys.argv[1]).resolve(strict=True)

def route(destination):
    result = subprocess.check_output(['/sbin/route', '-n', 'get', '-inet6' if ':' in destination else '-inet', destination], text=True)
    return next(line.split(':', 1)[1].strip() for line in result.splitlines() if 'interface:' in line)

def ready(port, secret):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        try:
            client = http.client.HTTPConnection('127.0.0.1', port, timeout=.3)
            client.request('GET', '/connections', headers={'Authorization':'Bearer ' + secret})
            status = client.getresponse().status
            client.close()
            if status == 200:
                return
        except OSError:
            pass
        time.sleep(.1)
    raise AssertionError('Strict core was not ready')

before = route('8.8.8.8')
assert before != 'utun99'
with socket.socket() as port_socket:
    port_socket.bind(('127.0.0.1', 0))
    api_port = port_socket.getsockname()[1]
parameters = dict(server='192.0.2.1', ports='443', password='ci-config-only',
                  sni='node.invalid', api_port=api_port, secret='strict-ci-controller-secret')
with tempfile.TemporaryDirectory(prefix='sam-strict-ci-', dir='/tmp') as directory:
    server = socket.socket(socket.AF_UNIX)
    server.settimeout(15)
    path = str(Path(directory) / 'socket')
    server.bind(path)
    server.listen(1)
    worker = subprocess.Popen(['sudo', '-n', str(binary), '--proxy-helper', path, str(os.getuid())],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    stream = connection = None
    try:
        stream, _ = server.accept()
        stream.settimeout(20)
        connection = stream.makefile('rwb', buffering=0)
        assert json.loads(connection.readline()) == 'sam-proxy-helper-v1'
        def exchange(operation):
            connection.write(json.dumps({'tunnel':operation}).encode() + b'\n')
            return json.loads(connection.readline())
        started = exchange({'action':'start', 'parameters':parameters})
        assert 'Ok' in started, started
        pid = started['Ok']
        ready(api_port, parameters['secret'])
        assert route('8.8.8.8') == 'utun99'
        assert route('2606:4700:4700::1111') == 'utun99'
        assert exchange({'action':'poll', 'pid':pid}) == {'Ok':None}
        assert 'Err' in exchange({'action':'stop', 'pid':pid + 1})
        parameters['secret'] = 'strict-ci-reloaded-secret'
        assert exchange({'action':'reload', 'pid':pid, 'parameters':parameters}) == {'Ok':None}
        ready(api_port, parameters['secret'])
        assert route('8.8.8.8') == 'utun99'
        assert exchange({'action':'stop', 'pid':pid}) == {'Ok':None}
        assert route('8.8.8.8') == before
        # EOF must stop a live root core as well, restoring routes on app exit.
        started = exchange({'action':'start', 'parameters':parameters})
        assert 'Ok' in started, started
        ready(api_port, parameters['secret'])
    finally:
        if connection is not None:
            connection.close()
        if stream is not None:
            stream.close()
        server.close()
        stdout, stderr = worker.communicate(timeout=25)
        assert worker.returncode == 0, stderr.decode(errors='replace')
        assert route('8.8.8.8') == before
print('PASS: root TUN, IPv4/IPv6 default routes, controller, reload, PID guard, stop and EOF restoration')
