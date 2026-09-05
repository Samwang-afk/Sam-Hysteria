"""Run: python backend/check_plan_migration.py. Old constraints, subscription migration and SQLite restore."""
import os
import sqlite3
import tempfile
from contextlib import closing

import control

with tempfile.TemporaryDirectory() as directory:
    path = os.path.join(directory, 'pre-plans.db')
    with closing(sqlite3.connect(path)) as db:
        db.executescript('''
            CREATE TABLE accounts(id INTEGER PRIMARY KEY, name TEXT NOT NULL, tag TEXT NOT NULL UNIQUE,
                account_uid TEXT NOT NULL, quota_bytes INTEGER NOT NULL CHECK (quota_bytes > 0),
                enabled INTEGER NOT NULL DEFAULT 1, created_at INTEGER NOT NULL);
            CREATE TABLE devices(id TEXT PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id),
                platform TEXT NOT NULL, credential_hash BLOB NOT NULL UNIQUE, enabled INTEGER NOT NULL,
                activated_at INTEGER NOT NULL, last_seen_at INTEGER);
            CREATE TABLE portal_subscriptions(account_id INTEGER PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
                device_id TEXT NOT NULL UNIQUE REFERENCES devices(id) ON DELETE CASCADE);
            CREATE TABLE activation_codes(code_hash BLOB PRIMARY KEY, account_id INTEGER REFERENCES accounts(id),
                quota_bytes INTEGER NOT NULL, expires_at INTEGER NOT NULL, used_at INTEGER, device_id TEXT REFERENCES devices(id));
        ''')
        db.execute("INSERT INTO accounts VALUES (1,'existing','1234','0123456789abcdef0123456789abcdef',?,1,100)", (200*1024**3,))
        db.execute("INSERT INTO devices VALUES ('existing-device-01',1,'hiddify',?,1,100,NULL)", (control.secret_hash('fixture-subscription-secret'),))
        db.execute("INSERT INTO portal_subscriptions VALUES (1,'existing-device-01')")
        db.commit()
    control.init_db(path)
    control.init_db(path)
    control.account_add(path, 'new-account', timestamp=200)
    with closing(control.db_connect(path)) as db:
        assert db.execute("SELECT quota_bytes FROM accounts WHERE name = 'new-account'").fetchone()[0] == 0
        assert control.account_billing_state(db, 1, 200)[-1] == 'plan_inactive', 'Old balance was carried over'
        assert db.execute('SELECT device_id FROM portal_subscriptions').fetchone()[0] == 'existing-device-01'
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
        db.execute("INSERT INTO devices(id,account_id,platform,credential_hash,enabled,activated_at) VALUES ('second-device-0001',1,'hiddify',?,1,200)", (control.secret_hash('second-fixture-secret'),))
        db.execute("INSERT INTO portal_subscriptions VALUES (1,'second-device-0001')")
        db.commit()
        backup = os.path.join(directory, 'snapshot.db')
        with closing(sqlite3.connect(backup)) as destination:
            db.backup(destination)
    control.account_topup(path, 1, 200*1024**3, timestamp=200, request_id='migration-test-grant')
    assert control.authenticate(path, 'fixture-subscription-secret', timestamp=201) == 'existing-device-01'
    # Restoring the pre-grant snapshot removes the grant and preserves independent subscriptions.
    with closing(sqlite3.connect(backup)) as source, closing(sqlite3.connect(path)) as target:
        source.backup(target)
    control.init_db(path)
    with closing(control.db_connect(path)) as db:
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
        assert db.execute('SELECT COUNT(*) FROM portal_subscriptions').fetchone()[0] == 2
        assert control.account_billing_state(db, 1, 201)[-1] == 'plan_inactive'
print('PASS: legacy constraints, zero initial allowance, multi-device migration, idempotence and restore')
