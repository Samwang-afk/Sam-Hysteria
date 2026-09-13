"""Native CI only: exercise the root helper on a disposable, disabled network service."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import uuid

assert sys.platform == 'darwin' and os.getuid() != 0
binary = Path(sys.argv[1]).resolve(strict=True)
service = 'Sam Helper Test ' + uuid.uuid4().hex[:12]

def network(*args):
    return subprocess.check_output(['sudo', '-n', '/usr/sbin/networksetup', *args], text=True, timeout=15)

def state(kind):
    result = network('-get' + kind + 'proxy', service)
    return dict(line.split(': ', 1) for line in result.splitlines() if ': ' in line)

def setting(host, port, enabled):
    commands = []
    for kind in ('web', 'secureweb', 'socksfirewall'):
        commands.extend([['-set' + kind + 'proxy', service, host, str(port)],
                         ['-set' + kind + 'proxystate', service, 'on' if enabled else 'off']])
    return commands

def exchange(connection, commands, restore_port=None):
    connection.write(json.dumps({'commands': commands, 'restore_port': restore_port}).encode() + b'\n')
    return json.loads(connection.readline())

hardware = network('-listallhardwareports')
device = next(line.split(': ', 1)[1] for line in hardware.splitlines() if line.startswith('Device: en'))
created = False
worker = None
connection = None
try:
    network('-createnetworkservice', service, device)
    created = True
    network('-setnetworkserviceenabled', service, 'off')
    # Distinct disabled baseline checks restoration of pre-existing user settings.
    for args in setting('198.51.100.42', 8080, False):
        network(*args)
    with tempfile.TemporaryDirectory(prefix='sam-helper-ci-', dir='/tmp') as directory:
        server = socket.socket(socket.AF_UNIX)
        server.settimeout(15)
        path = str(Path(directory) / 'socket')
        server.bind(path)
        server.listen(1)
        worker = subprocess.Popen(['sudo', '-n', str(binary), '--proxy-helper', path, str(os.getuid())],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        stream, _ = server.accept()
        stream.settimeout(30)
        connection = stream.makefile('rwb', buffering=0)
        assert json.loads(connection.readline()) == 'sam-proxy-helper-v1'
        server.close()
        for index in range(4):
            if index == 1:
                time.sleep(35)  # Beyond the system network-right credential timeout.
            assert worker.poll() is None
            assert exchange(connection, setting('127.0.0.1', 19091 + index, True)) == {'Ok': None}
            for kind in ('web', 'secureweb', 'socksfirewall'):
                assert state(kind)['Enabled'] == 'Yes'
                assert state(kind)['Port'] == str(19091 + index)
            assert exchange(connection, setting('198.51.100.42', 8080, False)) == {'Ok': None}
            for kind in ('web', 'secureweb', 'socksfirewall'):
                assert state(kind)['Enabled'] == 'No'
                assert state(kind)['Server'] == '198.51.100.42'
                assert state(kind)['Port'] == '8080'
        assert 'Err' in exchange(connection, [['-setdnsservers', service, '1.1.1.1']])
        assert 'Err' in exchange(connection, setting('198.51.100.99', 9999, True))
        assert state('web')['Enabled'] == 'No'
        # Recovery after a previous worker/app was lost can only touch its exact local port.
        for args in setting('127.0.0.1', 19099, True):
            network(*args)
        assert 'Err' in exchange(connection, setting('198.51.100.42', 8080, False), 19098)
        assert state('web')['Enabled'] == 'Yes'
        assert 'Err' in exchange(connection, setting('127.0.0.1', 19099, True), 19099)
        assert exchange(connection, setting('198.51.100.42', 8080, False), 19099) == {'Ok': None}
        assert state('web')['Enabled'] == 'No'
        assert exchange(connection, setting('127.0.0.1', 19100, True)) == {'Ok': None}
        # An external change must survive both a rejected mutation and crash cleanup.
        network('-setwebproxy', service, '198.51.100.99', '9999')
        network('-setwebproxystate', service, 'on')
        assert 'Err' in exchange(connection, setting('127.0.0.1', 19101, True))
        connection.close()
        connection = None
        stream.close()
        stdout, stderr = worker.communicate(timeout=20)
        assert worker.returncode == 0, stderr.decode(errors='replace')
        assert state('web')['Server'] == '198.51.100.99'
        assert state('web')['Enabled'] == 'Yes'
        for kind in ('secureweb', 'socksfirewall'):
            assert state(kind)['Enabled'] == 'No'
            assert state(kind)['Server'] == '198.51.100.42'
        print('PASS: one root worker, repeated connect/disconnect beyond 30 seconds, strict IPC, external proxy preserved, EOF restore and exit')
finally:
    if connection is not None:
        connection.close()
    if worker is not None and worker.poll() is None:
        worker.terminate()
        worker.wait(timeout=15)
    if created:
        network('-removenetworkservice', service)
