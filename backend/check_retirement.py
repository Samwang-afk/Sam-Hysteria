"""Run: python backend/check_retirement.py. Isolated account retirement rehearsal."""
import json
import tempfile
from contextlib import closing
from pathlib import Path

import control
import retire_accounts


def rejects(call):
    try:
        call()
    except ValueError:
        return
    raise AssertionError('Unsafe retirement was accepted')


def run():
    with tempfile.TemporaryDirectory() as directory:
        path = str(Path(directory) / 'retirement.db')
        control.init_db(path)
        for name in ('old', 'new', 'working'):
            control.account_add(path, name)
        with closing(control.db_connect(path)) as db:
            accounts = {row['name']: dict(row) for row in db.execute('SELECT * FROM accounts')}
        for name, account in accounts.items():
            control.account_set_password(path, account['id'], 'fixture-password')
            control.credential_import(path, name, name + '-device-00001', 'windows', name + '-secret')
        control.account_topup(path, accounts['old']['id'], 200 * 1024 ** 3)
        control.account_topup(path, accounts['working']['id'], 1024 ** 3)
        manifest = {'schema': 1, 'accounts': [{'old_uid': accounts['old']['account_uid'], 'replacement_uid': accounts['new']['account_uid']}]}
        protected = accounts['working']['account_uid']
        assert retire_accounts.apply(path, manifest, protected)[0]['state'] == 'enabled'
        assert control.authenticate(path, 'old-secret')
        rejects(lambda: retire_accounts.apply(path, manifest, accounts['old']['account_uid'], 'disable'))
        rejects(lambda: retire_accounts.apply(path, manifest, protected, 'delete'))
        rejects(lambda: control.account_disable(path, 'old', account_uid='0' * 32))
        assert control.authenticate(path, 'old-secret')
        with closing(control.db_connect(path)) as db:
            db.execute("INSERT INTO nodes(id, display_name, server_host, port_start, port_end, sni, key_ref) VALUES ('node', 'Node', 'node.test', 443, 443, 'node.test', '/fixture/key')")
        assert retire_accounts.apply(path, manifest, protected, 'disable')[0]['state'] == 'disabled'
        assert not control.authenticate(path, 'old-secret')
        assert control.authenticate(path, 'working-secret')
        rejects(lambda: retire_accounts.apply(path, manifest, protected, 'delete'))
        # Simulate the signed node heartbeat only in this disposable database.
        with closing(control.db_connect(path)) as db:
            now = control.now_ts()
            health = {'agent': {'checked_at': now, 'auth_ok': True, 'cache_ok': True,
                                'last_sync_at': now, 'applied_auth_revision': control.auth_revision(db)}}
            db.execute('UPDATE nodes SET last_seen_at = ?, health_json = ?', (now, json.dumps(health)))
        assert retire_accounts.apply(path, manifest, protected, 'delete')[0]['state'] == 'absent'
        assert retire_accounts.apply(path, manifest, protected, 'delete')[0]['state'] == 'absent'
        with closing(control.db_connect(path)) as db:
            assert not db.execute('SELECT 1 FROM accounts WHERE account_uid = ?', (accounts['old']['account_uid'],)).fetchone()
            assert not db.execute('SELECT 1 FROM devices WHERE account_id = ?', (accounts['old']['id'],)).fetchone()
            assert control.account_billing_state(db, accounts['new']['id'], control.now_ts())[-1] == 'plan_inactive'
            assert db.execute('SELECT COUNT(*) FROM account_plans WHERE account_id = ?', (accounts['new']['id'],)).fetchone()[0] == 0
            assert not db.execute('PRAGMA foreign_key_check').fetchall()
        assert control.authenticate(path, 'working-secret')
    print('Retirement mapping, protected network, node confirmation, idempotency and zero carry-over passed')


if __name__ == '__main__':
    run()
