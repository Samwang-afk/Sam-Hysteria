"""Run: python backend/check_portal_devices.py. No network or production data."""
import concurrent.futures
import os
import json
import tempfile
from unittest.mock import patch

import control
import portal


def rejected(callback):
    try:
        callback()
    except (portal.Error, ValueError):
        return
    raise AssertionError('Operation should have been rejected')


def run():
    with tempfile.TemporaryDirectory() as directory:
        cfg = {'db': os.path.join(directory, 'test.db'), 'portal_origin': 'https://portal.example.com',
               'api_host': 'api.example.com', 'mail': {'host': 'smtp.example.com', 'username': 'test', 'password_file': 'unused', 'from': 'test@example.com'}}
        control.init_db(cfg['db'])
        service = portal.Portal(control, cfg, b'x' * 32)
        messages = []
        with patch.object(service, 'send_mail', lambda email, token: messages.append((email, token))):
            service.register('new-friend', 'friend@example.com')
            token = messages[-1][1]
            with service.db() as db:
                assert not db.execute('SELECT 1 FROM accounts').fetchone(), 'Unverified signup allocated an account'
            def verify(_):
                try:
                    return service.finish_mail(token, 'correct-password')
                except portal.Error:
                    return None
            with concurrent.futures.ThreadPoolExecutor(4) as pool:
                identities = list(filter(None, pool.map(verify, range(4))))
            assert len(identities) == 1
            rejected(lambda: service.register('other-name', 'friend@example.com'))
            session = service.login(identities[0], 'correct-password')
            account = service.session(session)
            assert service.profile(account, session)['subscription']['status'] == 'plan_inactive'
            control.account_topup(cfg['db'], account['id'], 200 * 1024 ** 3)
            first = service.subscription(account['id'], name='My iPhone')
            second = service.subscription(account['id'], name='My iPad')
            assert first != second
            with patch.object(control, 'MAX_ACTIVE_ACCOUNT_DEVICES', 2):
                rejected(lambda: service.subscription(account['id'], name='Extra device'))
                rejected(lambda: control.credential_import(cfg['db'], 'new-friend', 'over-limit-import-01', 'windows', 'unused-secret'))
            second_device = control.authenticate(cfg['db'], second.rsplit('/', 1)[1])
            for limit in ('MAX_ACCOUNT_DEVICE_RECORDS', 'MAX_DEVICE_RECORDS'):
                with patch.object(control, limit, 2):
                    rejected(lambda: service.subscription(account['id'], rotate=True, device_id=second_device))
                assert control.authenticate(cfg['db'], second.rsplit('/', 1)[1]) == second_device, 'Failed rotation revoked the original subscription'
            with service.db() as db:
                assert db.execute('SELECT COUNT(*) FROM devices').fetchone()[0] == 2
            assert control.authenticate(cfg['db'], first.rsplit('/', 1)[1])
            device_id = control.authenticate(cfg['db'], first.rsplit('/', 1)[1])
            service.device_action(account['id'], device_id, 'rename', 'Travel iPhone')
            assert any(item['display_name'] == 'Travel iPhone' for item in service.profile(account, session)['devices'])
            service.admin_action('create', {'name': 'outsider'})
            with service.db() as db:
                outsider = db.execute("SELECT id FROM accounts WHERE name = 'outsider'").fetchone()[0]
            rejected(lambda: service.device_action(outsider, device_id, 'revoke'))
            rejected(lambda: service.subscription(outsider, device_id=device_id))
            with service.db() as db:
                db.execute("INSERT INTO nodes(id, display_name, server_host, port_start, port_end, sni, key_ref) VALUES ('revoke-test', 'Test', 'node.test', 443, 443, 'node.test', '/fixture/key')")
            def snapshot(sequence):
                return control.process_node_event(cfg['db'], 'revoke-test', 'revocation-fixture', sequence,
                    'POST', '/internal/v1/auth/snapshot', b'{}', b'fixture', '/fixture/key',
                    control.now_ts(), control.NodeRuntimeState())
            before_revoke = snapshot(1)
            assert before_revoke[0] == 200
            assert next(item for item in json.loads(before_revoke[1])['devices'] if item['device_id'] == device_id)['status'] == 'allowed'
            service.device_action(account['id'], device_id, 'revoke')
            assert snapshot(1)[:2] == (409, b'{"error":"snapshot_superseded"}'), 'Cached snapshot resurrected revoked credentials'
            assert next(item for item in json.loads(snapshot(2)[1])['devices'] if item['device_id'] == device_id)['status'] == 'disabled'
            assert not control.authenticate(cfg['db'], first.rsplit('/', 1)[1])
            assert control.authenticate(cfg['db'], second.rsplit('/', 1)[1])
            assert service.session(session)['id'] == account['id'], 'Device revoke logged out Portal'
            second_id = control.authenticate(cfg['db'], second.rsplit('/', 1)[1])
            replacement = service.subscription(account['id'], rotate=True, device_id=second_id, expected_password=account['password_hash'])
            assert replacement != second
            assert not control.authenticate(cfg['db'], second.rsplit('/', 1)[1])
            assert control.authenticate(cfg['db'], replacement.rsplit('/', 1)[1])
            rejected(lambda: service.device_action(account['id'], second_id, 'rename', '\x00invalid'))
            control.init_db(cfg['db'])
            assert service.subscription(account['id']) == replacement
            replacement_id = control.authenticate(cfg['db'], replacement.rsplit('/', 1)[1])
            control.account_set_password(cfg['db'], account['id'], 'changed-password')
            rejected(lambda: service.device_action(account['id'], replacement_id, 'revoke', expected_password=account['password_hash']))
            assert control.authenticate(cfg['db'], replacement.rsplit('/', 1)[1]), 'Stale session revoked a current device'
            native_auth = 'native-device-secret'
            control.credential_import(cfg['db'], 'new-friend', 'native-device-0001', 'windows', native_auth)
            with service.db() as db:
                before_revision = control.auth_revision(db)
                control.issue_account_session(db, account['id'], replacement_id, control.now_ts())
                native_session = control.issue_account_session(db, account['id'], 'native-device-0001', control.now_ts())
            service.admin_action('revoke-subscriptions', {'account_id': str(account['id'])})
            assert not control.authenticate(cfg['db'], replacement.rsplit('/', 1)[1])
            assert control.authenticate(cfg['db'], native_auth) == 'native-device-0001'
            with service.db() as db:
                assert control.auth_revision(db) == before_revision + 1
                assert not db.execute('SELECT 1 FROM account_sessions WHERE device_id = ?', (replacement_id,)).fetchone()
                assert control.account_session(db, native_session['token'], control.now_ts())['device_id'] == 'native-device-0001'
        with patch.object(service, 'send_mail', side_effect=OSError('SMTP unavailable')):
            try:
                service.register('mail-failed', 'failed@example.com')
            except OSError:
                pass
            else:
                raise AssertionError('SMTP failure hidden')
            with service.db() as db:
                assert not db.execute("SELECT 1 FROM portal_registrations WHERE name = 'mail-failed'").fetchone()
                assert not db.execute('PRAGMA foreign_key_check').fetchall()
    print('Registration, concurrent verification, device isolation/rename/revoke/rotation and SMTP rollback passed')


if __name__ == '__main__':
    run()
