"""Retire explicitly mapped old accounts; default is a read-only plan.

Manifest: {"schema": 1, "accounts": [{"old_uid": "...", "replacement_uid": "..."}]}.
Protection file: {"account_uid": "..."}, refreshed from the working client before cutover.
Never copies quotas, passwords, sessions or devices. Replacements must already be usable.
"""
import argparse
import json
import re
from contextlib import closing

import control


def inspect(db_path, manifest, protected_uid):
    if not isinstance(manifest, dict) or set(manifest) != {'schema', 'accounts'} or type(manifest['schema']) is not int or manifest['schema'] != 1:
        raise ValueError('Invalid retirement manifest')
    pairs = manifest['accounts']
    if not isinstance(pairs, list) or not 1 <= len(pairs) <= 1000:
        raise ValueError('Manifest must contain 1–1000 account mappings')
    for pair in pairs:
        if not isinstance(pair, dict) or set(pair) != {'old_uid', 'replacement_uid'} or any(not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{32}', value) for value in pair.values()):
            raise ValueError('Invalid account mapping')
    old = [pair['old_uid'] for pair in pairs]
    new = [pair['replacement_uid'] for pair in pairs]
    if len(set(old)) != len(old) or len(set(new)) != len(new) or set(old) & set(new):
        raise ValueError('Mappings must be unique and cannot form chains')
    if protected_uid in old:
        raise ValueError('The working network account is protected')
    result = []
    with closing(control.db_connect(db_path)) as db:
        if not db.execute('SELECT 1 FROM accounts WHERE account_uid = ? AND enabled = 1', (protected_uid,)).fetchone():
            raise ValueError('Protection file does not identify a current enabled account')
        for pair in pairs:
            replacement = db.execute('SELECT * FROM accounts WHERE account_uid = ?', (pair['replacement_uid'],)).fetchone()
            if not replacement or not replacement['enabled'] or not replacement['password_hash'] or replacement['quota_bytes'] != 0:
                raise ValueError('Replacement must have a password and zero base quota')
            if not db.execute('SELECT 1 FROM devices WHERE account_id = ? AND enabled = 1', (replacement['id'],)).fetchone():
                raise ValueError('Sign in to the replacement account before retiring the old account')
            previous = db.execute('SELECT * FROM accounts WHERE account_uid = ?', (pair['old_uid'],)).fetchone()
            result.append(pair | {'old_id': previous['id'] if previous else None,
                                 'old_name': previous['name'] if previous else None,
                                 'state': 'absent' if not previous else 'enabled' if previous['enabled'] else 'disabled',
                                 'delete_ready': bool(previous and control.account_delete_readiness(db, previous, control.now_ts())['ready'])})
    return result


def apply(db_path, manifest, protected_uid, action='plan'):
    if action not in ('plan', 'disable', 'delete'):
        raise ValueError('Invalid retirement action')
    rows = inspect(db_path, manifest, protected_uid)
    if action == 'delete' and any(row['state'] != 'absent' and not row['delete_ready'] for row in rows):
        raise ValueError('Wait for all enabled nodes to confirm account revocation before deleting')
    for row in rows:
        # Re-check every mapping before each irreversible action; reruns skip absent accounts.
        if action != 'plan':
            inspect(db_path, manifest, protected_uid)
        if action == 'disable' and row['state'] == 'enabled':
            control.account_disable(db_path, row['old_name'], account_uid=row['old_uid'])
        elif action == 'delete' and row['state'] != 'absent':
            control.account_delete(db_path, row['old_id'], row['old_uid'])
    return inspect(db_path, manifest, protected_uid)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', required=True)
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--protect-file', required=True)
    parser.add_argument('--action', choices=('plan', 'disable', 'delete'), default='plan')
    args = parser.parse_args()
    with open(args.manifest, encoding='utf-8') as source:
        manifest = json.load(source)
    with open(args.protect_file, encoding='utf-8') as source:
        protected_uid = json.load(source)['account_uid']
    print(json.dumps(apply(args.db, manifest, protected_uid, args.action), indent=2))
