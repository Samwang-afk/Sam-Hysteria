"""Run: python backend/check_plans.py. Real SQLite, isolated from live accounts."""
import concurrent.futures
import os
import tempfile
from contextlib import closing

import control


def run():
    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, 'plans.db')
        control.init_db(path)
        control.account_add(path, 'friend', timestamp=100)
        with closing(control.db_connect(path)) as db:
            account = db.execute('SELECT * FROM accounts').fetchone()
            account_id = account['id']
            assert account['quota_bytes'] == 0
            assert control.account_billing_state(db, account_id, 100)[-1] == 'plan_inactive'
        gb = 1024 ** 3
        for timestamp in (True, -1, 1.5, '100', control.MAX_SQLITE_INTEGER):
            try:
                control.account_topup(path, account_id, gb, timestamp=timestamp)
            except ValueError:
                pass
            else:
                raise AssertionError('Invalid grant timestamp accepted')
        with closing(control.db_connect(path)) as db:
            assert db.execute('SELECT COUNT(*) FROM account_plans').fetchone()[0] == 0
        first = control.account_topup(path, account_id, 200 * gb, timestamp=100, request_id='first-grant-00001')
        control.credential_import(path, 'friend', 'test-device-000001', 'hiddify', 'test-device-secret', timestamp=100)
        assert control.authenticate(path, 'test-device-secret', timestamp=101) == 'test-device-000001'
        control.record_stats(path, {'test-device-000001': {'tx': 20 * gb, 'rx': 180 * gb}}, {'test-device-000001': 1}, timestamp=110)
        with closing(control.db_connect(path)) as db:
            billing = control.account_billing_state(db, account_id, 111)
            assert billing[5] == 200 * gb * 10 and billing[7] == 200 * gb
            assert billing[-1] == 'quota_exhausted'
        assert control.authenticate(path, 'test-device-secret', timestamp=111) is None
        def retry(_):
            return control.account_topup(path, account_id, 10 * gb, timestamp=120, request_id='retry-grant-00001')['plan_id']
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            assert set(pool.map(retry, range(16))) == {first['plan_id']}
        with closing(control.db_connect(path)) as db:
            billing = control.account_billing_state(db, account_id, 120)
            assert billing[7] == 210 * gb and billing[5] == 200 * gb * 10
            assert billing[2] == 100 + 30 * 86400 and billing[-1] is None
        end = billing[2]
        assert control.record_stats(path, {}, {'test-device-000001': 1}, timestamp=end) == ['test-device-000001']
        with closing(control.db_connect(path)) as db:
            billing = control.account_billing_state(db, account_id, end)
            assert billing[1:8] == (0, 0, 0, 0, 0, 0, 0) and billing[-1] == 'plan_inactive'
        second = control.account_topup(path, account_id, gb, timestamp=end, request_id='second-grant-0001')
        assert second['plan_id'] != first['plan_id']
        # Delayed events belong to the historical plan, not the new allowance.
        control.record_stats(path, {'test-device-000001': {'tx': 7, 'rx': 3}}, {}, timestamp=end - 1)
        with closing(control.db_connect(path)) as db:
            assert control.account_billing_state(db, account_id, end)[5] == 0
            assert db.execute('SELECT charged_decibytes FROM account_plans WHERE id = ?', (first['plan_id'],)).fetchone()[0] == 200 * gb * 10 + 100
            assert db.execute('SELECT COUNT(*) FROM plan_grants').fetchone()[0] == 3
        control.init_db(path)
        with closing(control.db_connect(path)) as db:
            assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
            assert not db.execute('PRAGMA foreign_key_check').fetchall()
            assert db.execute('SELECT COUNT(*) FROM account_plans').fetchone()[0] == 2
        try:
            control.account_topup(path, account_id, 2 * gb, timestamp=end, request_id='second-grant-0001')
        except ValueError:
            pass
        else:
            raise AssertionError('Conflicting grant replay accepted')
    print('Mounted plan lifecycle, concurrent retry, expiry, late traffic and schema checks passed')


if __name__ == '__main__':
    run()
