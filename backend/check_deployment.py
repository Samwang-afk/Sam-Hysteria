"""Run: python backend/check_deployment.py. Execute installer templates in a temp directory."""
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path


def run():
    script = Path(__file__).with_name('install-central.sh').read_text(encoding='utf-8')
    blocks = re.findall(r"<<'PY'\n(.*?)\nPY", script, re.S)
    config_code, = [code for code in blocks if '\nconfig = {' in code]
    publish_code, = [code for code in blocks if 'output, host, desktop_version' in code]
    verify_code, = [code for code in blocks if 'manifest, host, desktop_version' in code]

    def execute(code, args, expected=0):
        result = subprocess.run([sys.executable, '-c', code, *map(str, args)],
                                capture_output=True, text=True)
        assert (result.returncode == 0) == (expected == 0), result.stderr

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        current, output = root / 'current.json', root / 'prepared.json'
        args = [current, output, 'api.example.com', 'admin.example.com', 'download.example.com',
                'node.example.com:443', 'node.example.com', 'client.apk', 'a' * 64,
                'source.zip', 'b' * 64, 'client.exe', 'c' * 64, '0.2.9', '0.2.10']
        execute(config_code, args)
        baseline = json.loads(output.read_text())
        settings = {'portal_origin': 'https://192.0.2.1', 'support_email': 'support@example.com',
                    'mail': {'host': 'smtp.example.com', 'password_file': '/private/smtp-password'},
                    'resend_receive': {'api_key_file':'/private/receive-key', 'webhook_secret_file':'/private/webhook', 'forward_to':'owner@example.com'}}
        current.write_text(json.dumps(baseline | settings))
        execute(config_code, args)
        assert json.loads(output.read_text()) == baseline | settings
        # Older desktop fields may be absent; private Portal configuration must survive.
        older = baseline | settings
        for key in ('download_windows', 'download_windows_sha256', 'download_android_version'):
            older.pop(key)
        current.write_text(json.dumps(older))
        execute(config_code, args)
        assert json.loads(output.read_text()) == baseline | settings
        prepared = output.read_bytes()
        for invalid in (baseline | {'central_port': 9999}, baseline | {'unknown_setting': True}):
            current.write_text(json.dumps(invalid))
            execute(config_code, args, expected=1)
            assert output.read_bytes() == prepared

        artifacts = [root / name for name in ('client.apk', 'client.exe', 'client.dmg')]
        for artifact in artifacts:
            artifact.write_bytes(artifact.name.encode())
        manifest = root / 'release.json'
        args = [manifest, 'download.example.com', '0.2.9', '0.2.10', '0.2.3', '16', *artifacts]
        execute(publish_code, args)
        execute(verify_code, args)
        data = json.loads(manifest.read_text(encoding='utf-8'))
        assert set(data['platforms']) == {'windows-x64', 'android-arm64', 'macos-universal'}
        assert data['platforms']['android-arm64']['version'] == '0.2.10'
        assert data['platforms']['android-arm64']['versionCode'] == 16
        assert data['platforms']['windows-x64']['version'] == data['platforms']['macos-universal']['version'] == '0.2.9'
        assert data['platforms']['macos-universal']['sha256'] == hashlib.sha256(artifacts[2].read_bytes()).hexdigest()
        artifacts[2].write_bytes(b'changed package')
        execute(verify_code, args, expected=1)
    print('Installer configuration preservation and three-platform manifest checks passed')


if __name__ == '__main__':
    run()
