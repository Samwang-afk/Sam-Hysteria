#!/usr/bin/env python3
import argparse
import base64
import hashlib
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

import control


CORE_TABLES = (
    "accounts",
    "devices",
    "activation_codes",
    "usage_hourly",
    "usage_hourly_nodes",
    "usage_monthly",
    "domain_observations",
)
ADMIN_PRIMARY = {"admin_salt", "admin_hash", "admin_version"}
ADMIN_STEPUP = {"admin_stepup_salt", "admin_stepup_hash"}
EXPECTED_USAGE_MONTHLY_COLUMNS = {
    "account_id", "period_start", "tx", "rx", "charged_decibytes",
}
EXPECTED_ACCOUNT_COLUMNS = {
    "id", "name", "tag", "quota_bytes", "enabled", "created_at",
    "expires_at", "bonus_period_start", "bonus_bytes", "password_salt",
    "password_hash", "password_set_at", "account_uid", "disabled_at",
    "disabled_revision",
}
EXPECTED_USAGE_HOURLY_NODES_COLUMNS = {
    "device_id", "node_id", "hour", "tx", "rx", "online_seconds",
}
EXPECTED_DOMAIN_OBSERVATION_COLUMNS = {
    "account_id", "bucket_start", "node_id", "hostname", "observed_seconds",
}
EXPECTED_NODE_COLUMNS = {
    "id", "display_name", "server_host", "port_start", "port_end", "sni",
    "priority", "active", "enabled", "selectable", "line_description",
    "accent_token", "usage_multiplier_tenths", "usage_multiplier_effective_at",
    "usage_multiplier_locked_at", "drain_started_at", "config_version",
    "key_ref", "probe_credential_hash", "probe_device_id", "last_seen_at",
    "health_status", "health_json", "required_auth_revision",
}
EXPECTED_NODE_USAGE_RATE_COLUMNS = {
    "node_id", "effective_at", "multiplier_tenths", "created_at",
    "first_applied_at", "cancelled_at",
}
EXPECTED_NODE_STATE_TRIGGERS = {
    "nodes_valid_state_insert", "nodes_valid_state_update",
}


class ValidationError(Exception):
    pass


def require(condition, message):
    if not condition:
        raise ValidationError(message)


def quote_identifier(value):
    return '"' + value.replace('"', '""') + '"'


def user_tables(db):
    return [
        row[0]
        for row in db.execute(
            """SELECT name FROM sqlite_master
                 WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
                 ORDER BY name"""
        )
    ]


def table_columns(db, table):
    return sorted(row[1] for row in db.execute(
        f"PRAGMA table_info({quote_identifier(table)})"
    ))


def encode_cell(value):
    if value is None:
        return ["null"]
    if isinstance(value, int):
        return ["integer", str(value)]
    if isinstance(value, float):
        return ["real", value.hex()]
    if isinstance(value, str):
        return ["text", value]
    if isinstance(value, bytes):
        return ["blob", value.hex()]
    raise ValidationError("unsupported SQLite value type")


def row_digest(db, table, columns, where=None):
    require(columns, f"no preserved columns in {table}")
    selected = ", ".join(quote_identifier(column) for column in columns)
    ordered = ", ".join(quote_identifier(column) for column in columns)
    sql = f"SELECT {selected} FROM {quote_identifier(table)}"
    if where:
        sql += f" WHERE {where}"
    sql += f" ORDER BY {ordered}"
    digest = hashlib.sha256()
    digest.update(json.dumps([table, columns], separators=(",", ":")).encode())
    for row in db.execute(sql):
        encoded = json.dumps(
            [encode_cell(value) for value in row],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        digest.update(len(encoded).to_bytes(8, "big"))
        digest.update(encoded)
    return digest.hexdigest()


def digest_parts(parts):
    digest = hashlib.sha256()
    for part in parts:
        encoded = json.dumps(part, separators=(",", ":")).encode()
        digest.update(len(encoded).to_bytes(8, "big"))
        digest.update(encoded)
    return digest.hexdigest()


def count_rows(db, table):
    return db.execute(f"SELECT count(*) FROM {quote_identifier(table)}").fetchone()[0]


def meta_rows(db):
    if "meta" not in user_tables(db):
        return {}
    return dict(db.execute("SELECT key, value FROM meta"))


def decode_record(value, length):
    require(isinstance(value, str), "invalid administrator credential metadata")
    try:
        decoded = base64.b64decode(value, altchars=b"-_", validate=True)
    except (ValueError, UnicodeError):
        raise ValidationError("invalid administrator credential metadata") from None
    require(len(decoded) == length, "invalid administrator credential metadata")


def validate_admin_meta(values, required):
    primary = ADMIN_PRIMARY.intersection(values)
    require(not primary or primary == ADMIN_PRIMARY, "partial administrator metadata")
    require(not required or primary == ADMIN_PRIMARY, "administrator metadata is missing")
    if primary:
        decode_record(values["admin_salt"], 16)
        decode_record(values["admin_hash"], 32)
        try:
            version = int(values["admin_version"])
        except (TypeError, ValueError):
            raise ValidationError("invalid administrator credential metadata") from None
        require(version > 0, "invalid administrator credential metadata")
    stepup = ADMIN_STEPUP.intersection(values)
    require(not stepup or stepup == ADMIN_STEPUP, "partial administrator step-up metadata")
    if stepup:
        decode_record(values["admin_stepup_salt"], 16)
        decode_record(values["admin_stepup_hash"], 32)
    if "admin_nfc_hash" in values:
        decode_record(values["admin_nfc_hash"], 32)
    return bool(primary)


def validate_auth_revision(values):
    value = values.get("auth_revision")
    valid = (
        isinstance(value, str)
        and value.isascii()
        and value.isdecimal()
        and not value.startswith("0")
        and len(value) <= len(str(control.MAX_SQLITE_INTEGER))
    )
    require(valid, "invalid authentication revision metadata")
    revision = int(value)
    require(
        str(revision) == value and 1 <= revision <= control.MAX_SQLITE_INTEGER,
        "invalid authentication revision metadata",
    )
    return revision


def check_integrity(db, stage):
    require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)],
            f"{stage} integrity check failed")
    require(not db.execute("PRAGMA foreign_key_check").fetchone(),
            f"{stage} foreign key check failed")


def usage_totals(db):
    result = {}
    tables = set(user_tables(db))
    for table, columns in (
        ("usage_hourly", ("tx", "rx", "online_seconds")),
        ("usage_monthly", ("tx", "rx")),
        ("domain_observations", ("observed_seconds",)),
    ):
        available = set(table_columns(db, table)) if table in tables else set()
        for column in columns:
            result[f"{table}.{column}"] = 0
            if column in available:
                result[f"{table}.{column}"] = sum(
                    row[0] for row in db.execute(
                        f"SELECT {quote_identifier(column)} FROM {quote_identifier(table)}"
                    )
                )
    return result


def activation_state(db):
    if "activation_codes" not in user_tables(db):
        return {"total": 0, "unused": 0, "used": 0, "linked_account": 0,
                "linked_device": 0}
    columns = set(table_columns(db, "activation_codes"))
    expressions = ["count(*)"]
    for column in ("used_at", "account_id", "device_id"):
        if column in columns:
            expressions.append(f"coalesce(sum({quote_identifier(column)} IS NOT NULL), 0)")
        else:
            expressions.append("0")
    total, used, linked_account, linked_device = db.execute(
        f"SELECT {', '.join(expressions)} FROM activation_codes"
    ).fetchone()
    return {
        "total": total,
        "unused": total - used,
        "used": used,
        "linked_account": linked_account,
        "linked_device": linked_device,
    }


def preservation_plan(db, policy_already_applied):
    plan = {}
    for table in user_tables(db):
        if table in {"meta", "node_usage_rates"}:
            continue
        columns = table_columns(db, table)
        if not policy_already_applied and table in {"accounts", "activation_codes"}:
            columns = [column for column in columns if column != "quota_bytes"]
        plan[table] = columns
    return plan


def node_rate_state(db):
    if "node_usage_rates" not in user_tables(db):
        return {}
    return {
        (row[0], row[1]): tuple(row[2:])
        for row in db.execute(
            """SELECT node_id, effective_at, multiplier_tenths, created_at,
                      first_applied_at, cancelled_at
                 FROM node_usage_rates ORDER BY node_id, effective_at"""
        )
    }


def preserved_digest(db, plan, original_meta):
    tables = set(user_tables(db))
    parts = []
    for table, columns in sorted(plan.items()):
        require(table in tables, f"table disappeared during migration: {table}")
        require(set(columns).issubset(table_columns(db, table)),
                f"legacy columns disappeared from {table}")
        parts.append([table, columns, count_rows(db, table), row_digest(db, table, columns)])
    current_meta = meta_rows(db)
    preserved_meta = {key: current_meta.get(key) for key in original_meta}
    require(preserved_meta == original_meta, "existing metadata changed during migration")
    parts.append(["meta", hashlib.sha256(json.dumps(
        sorted(original_meta.items()), separators=(",", ":")
    ).encode()).hexdigest()])
    return digest_parts(parts)


def database_digest(db):
    schema = list(db.execute(
        """SELECT type, name, tbl_name, sql FROM sqlite_master
             WHERE name NOT LIKE 'sqlite_%'
             ORDER BY type, name"""
    ))
    parts = [["schema", schema]]
    for table in user_tables(db):
        columns = table_columns(db, table)
        parts.append([table, columns, count_rows(db, table), row_digest(db, table, columns)])
    return digest_parts(parts)


def verify_quota_policy(db, enforce_defaults):
    require("quota_policy_200gb_v1" in meta_rows(db), "quota policy marker is missing")
    owner = db.execute(
        "SELECT count(*) FROM accounts WHERE name = ? AND tag = ?",
        control.OWNER_ACCOUNT,
    ).fetchone()[0]
    others = db.execute(
        "SELECT count(*) FROM accounts WHERE NOT (name = ? AND tag = ?)",
        control.OWNER_ACCOUNT,
    ).fetchone()[0]
    account_count = count_rows(db, "accounts")
    unused_codes = db.execute(
        "SELECT count(*) FROM activation_codes WHERE used_at IS NULL"
    ).fetchone()[0]
    require(owner == 1 and others == account_count - 1,
            "owner account identity is inconsistent")
    if enforce_defaults:
        require(db.execute(
            "SELECT quota_bytes FROM accounts WHERE name = ? AND tag = ?",
            control.OWNER_ACCOUNT,
        ).fetchone()[0] == control.OWNER_QUOTA_BYTES,
                "owner quota is not 2 TB")
        require(not db.execute(
            """SELECT 1 FROM accounts
                 WHERE NOT (name = ? AND tag = ?) AND quota_bytes != ? LIMIT 1""",
            (*control.OWNER_ACCOUNT, control.DEFAULT_QUOTA_BYTES),
        ).fetchone(), "a non-owner quota is not 200 GB")
        require(not db.execute(
            """SELECT 1 FROM activation_codes
                 WHERE used_at IS NULL AND account_id IS NULL
                   AND quota_bytes != ? LIMIT 1""",
            (control.DEFAULT_QUOTA_BYTES,),
        ).fetchone(), "an unused activation code quota is not 200 GB")
    return {"owner": owner, "others": others, "unused_codes": unused_codes}


def verify_metered_schema(
    db, backfilled_usage, migrated_selectable, historical_domain_count=None
):
    require(
        set(table_columns(db, "accounts")) == EXPECTED_ACCOUNT_COLUMNS,
        "accounts schema is not current",
    )
    require(
        set(table_columns(db, "usage_monthly"))
        == EXPECTED_USAGE_MONTHLY_COLUMNS,
        "usage_monthly schema is not current",
    )
    require(
        set(table_columns(db, "nodes")) == EXPECTED_NODE_COLUMNS,
        "nodes schema is not current",
    )
    require(
        set(table_columns(db, "node_usage_rates"))
        == EXPECTED_NODE_USAGE_RATE_COLUMNS,
        "node usage rate schema is not current",
    )
    require(
        [
            row[1] for row in sorted(
                db.execute("PRAGMA table_info(node_usage_rates)"),
                key=lambda item: item[5] or 99,
            ) if row[5]
        ] == ["node_id", "effective_at"],
        "node usage rate primary key is invalid",
    )
    uid_index = next(
        (
            row
            for row in db.execute("PRAGMA index_list(accounts)")
            if row[1] == "accounts_account_uid"
        ),
        None,
    )
    require(
        uid_index is not None and uid_index[2] == 1 and uid_index[4] == 0,
        "account UID unique index is missing",
    )
    require(
        [row[2] for row in db.execute("PRAGMA index_info(accounts_account_uid)")]
        == ["account_uid"],
        "account UID unique index is invalid",
    )
    require(
        not db.execute(
            """SELECT 1 FROM accounts
                 WHERE typeof(account_uid) != 'text' OR account_uid = '' LIMIT 1"""
        ).fetchone(),
        "account UID is missing",
    )
    revision = validate_auth_revision(meta_rows(db))
    require(
        not db.execute(
            """SELECT 1 FROM accounts
                 WHERE enabled NOT IN (0, 1)
                    OR (enabled = 1 AND (
                      disabled_at IS NOT NULL OR disabled_revision IS NOT NULL
                    ))
                    OR (enabled = 0 AND (
                      typeof(disabled_at) != 'integer' OR disabled_at < 0
                      OR typeof(disabled_revision) != 'integer'
                      OR disabled_revision < 1 OR disabled_revision > ?
                    ))
                 LIMIT 1""",
            (revision,),
        ).fetchone(),
        "account disabled state is invalid",
    )
    require(
        not db.execute(
            """SELECT 1 FROM nodes
                 WHERE required_auth_revision IS NOT NULL AND (
                   typeof(required_auth_revision) != 'integer'
                   OR required_auth_revision < 1 OR required_auth_revision > ?
                   OR enabled != 1 OR active != 0 OR selectable != 0
                 )
                 LIMIT 1""",
            (revision,),
        ).fetchone(),
        "node required authentication revision is invalid",
    )
    require(
        set(table_columns(db, "usage_hourly_nodes"))
        == EXPECTED_USAGE_HOURLY_NODES_COLUMNS,
        "per-node hourly usage schema is not current",
    )
    require(
        set(table_columns(db, "domain_observations"))
        == EXPECTED_DOMAIN_OBSERVATION_COLUMNS,
        "domain provenance schema is not current",
    )
    triggers = {
        row[0]
        for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'nodes'"
        )
    }
    require(
        EXPECTED_NODE_STATE_TRIGGERS.issubset(triggers),
        "node state triggers are missing",
    )
    if backfilled_usage:
        require(
            not db.execute(
                """SELECT 1 FROM usage_monthly
                     WHERE charged_decibytes != (tx + rx) * 10 LIMIT 1"""
            ).fetchone(),
            "historical billed usage was not backfilled at 1.0x",
        )
    if migrated_selectable:
        require(
            not db.execute(
                "SELECT 1 FROM nodes WHERE selectable != active LIMIT 1"
            ).fetchone(),
            "legacy node selection state was not migrated",
        )
    require(
        not db.execute(
            """SELECT 1 FROM nodes
                 WHERE selectable > enabled OR active > selectable LIMIT 1"""
        ).fetchone(),
        "invalid node state exists",
    )
    require(
        not db.execute(
            """SELECT 1 FROM node_usage_rates
                 WHERE typeof(effective_at) != 'integer' OR effective_at < 0
                    OR typeof(multiplier_tenths) != 'integer'
                    OR multiplier_tenths NOT BETWEEN 1 AND 1000
                    OR typeof(created_at) != 'integer' OR created_at < 0
                    OR (first_applied_at IS NOT NULL AND (
                      typeof(first_applied_at) != 'integer' OR first_applied_at < 0
                    ))
                    OR (cancelled_at IS NOT NULL AND (
                      typeof(cancelled_at) != 'integer' OR cancelled_at < 0
                    ))
                    OR (first_applied_at IS NOT NULL AND cancelled_at IS NOT NULL)
                 LIMIT 1"""
        ).fetchone(),
        "node usage rate state is invalid",
    )
    require(
        not db.execute(
            """SELECT 1 FROM nodes n
            LEFT JOIN node_usage_rates r
                   ON r.node_id = n.id
                  AND r.effective_at = n.usage_multiplier_effective_at
                WHERE n.usage_multiplier_effective_at IS NOT NULL
                  AND (
                    r.node_id IS NULL
                    OR r.multiplier_tenths != n.usage_multiplier_tenths
                    OR (n.usage_multiplier_locked_at IS NOT NULL
                        AND r.first_applied_at IS NOT n.usage_multiplier_locked_at)
                    OR r.cancelled_at IS NOT NULL
                  )
                LIMIT 1"""
        ).fetchone(),
        "legacy node usage rate was not seeded exactly",
    )
    require(
        not db.execute(
            """SELECT 1
                 FROM (
                   SELECT n.device_id, n.hour,
                          SUM(n.tx) AS tx, SUM(n.rx) AS rx,
                          SUM(n.online_seconds) AS online_seconds
                     FROM usage_hourly_nodes n
                 GROUP BY n.device_id, n.hour
                 ) tagged
            LEFT JOIN usage_hourly canonical
                   ON canonical.device_id = tagged.device_id
                  AND canonical.hour = tagged.hour
                WHERE canonical.device_id IS NULL
                   OR tagged.tx > canonical.tx
                   OR tagged.rx > canonical.rx
                   OR tagged.online_seconds > canonical.online_seconds
                LIMIT 1"""
        ).fetchone(),
        "per-node usage cannot be reconciled with canonical usage",
    )
    if historical_domain_count is not None:
        require(
            db.execute(
                "SELECT count(*) FROM domain_observations WHERE node_id = ''"
            ).fetchone()[0] == historical_domain_count,
            "historical domain rows were not preserved as unknown provenance",
        )
    return {
        "account_uids": count_rows(db, "accounts"),
        "auth_revision": revision,
        "charged_rows": count_rows(db, "usage_monthly"),
        "node_rate_rows": count_rows(db, "node_usage_rates"),
        "node_hourly_rows": count_rows(db, "usage_hourly_nodes"),
        "historical_domain_rows": db.execute(
            "SELECT count(*) FROM domain_observations WHERE node_id = ''"
        ).fetchone()[0],
        "active_selectable": db.execute(
            "SELECT count(*) FROM nodes WHERE active = 1 AND selectable = 1"
        ).fetchone()[0],
        "inactive_unselectable": db.execute(
            "SELECT count(*) FROM nodes WHERE active = 0 AND selectable = 0"
        ).fetchone()[0],
        "triggers": sorted(EXPECTED_NODE_STATE_TRIGGERS),
    }


def validate(source_path):
    source_path = os.path.abspath(source_path)
    require(os.path.isfile(source_path), "source database does not exist")
    with tempfile.TemporaryDirectory() as temporary:
        migrated_path = os.path.join(temporary, "control.db")
        uri = Path(source_path).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as source, closing(
            sqlite3.connect(migrated_path)
        ) as target:
            check_integrity(source, "source")
            source.backup(target)
        with closing(sqlite3.connect(migrated_path)) as before:
            check_integrity(before, "backup")
            tables = set(user_tables(before))
            require({"accounts", "devices", "activation_codes"}.issubset(tables),
                    "source database is missing core tables")
            original_meta = meta_rows(before)
            admin_existed = validate_admin_meta(original_meta, False)
            policy_existed = "quota_policy_200gb_v1" in original_meta
            plan = preservation_plan(before, policy_existed)
            before_node_rates = node_rate_state(before)
            before_legacy_rates = {}
            if "nodes" in tables and {
                "usage_multiplier_tenths", "usage_multiplier_effective_at",
                "usage_multiplier_locked_at",
            }.issubset(table_columns(before, "nodes")):
                before_legacy_rates = {
                    (row[0], row[2]): (row[1], row[3])
                    for row in before.execute(
                        """SELECT id, usage_multiplier_tenths,
                                  usage_multiplier_effective_at,
                                  usage_multiplier_locked_at
                             FROM nodes
                            WHERE usage_multiplier_effective_at IS NOT NULL"""
                    )
                }
            before_digest = preserved_digest(before, plan, original_meta)
            counts = {
                table: count_rows(before, table) if table in tables else 0
                for table in CORE_TABLES
            }
            before_activation = activation_state(before)
            before_usage = usage_totals(before)
            backfilled_usage = (
                "usage_monthly" not in tables
                or "charged_decibytes" not in table_columns(before, "usage_monthly")
            )
            migrated_selectable = (
                "nodes" not in tables
                or "selectable" not in table_columns(before, "nodes")
            )
            historical_domain_count = None
            if (
                "domain_observations" not in tables
                or "node_id" not in table_columns(before, "domain_observations")
            ):
                historical_domain_count = counts["domain_observations"]
            used_code_quota_digest = None
            if not policy_existed and "quota_bytes" in table_columns(before, "activation_codes"):
                used_code_quota_digest = row_digest(
                    before, "activation_codes", ["code_hash", "quota_bytes"],
                    "used_at IS NOT NULL",
                )

        generated_password = control.init_db(migrated_path)
        require((generated_password is None) == admin_existed,
                "administrator initialization state is inconsistent")
        generated_password = None
        with closing(sqlite3.connect(migrated_path)) as after:
            check_integrity(after, "migrated")
            migrated_tables = set(user_tables(after))
            require(preserved_digest(after, plan, original_meta) == before_digest,
                    "legacy rows or columns changed during migration")
            for table, count in counts.items():
                require(table in migrated_tables,
                        f"core table is missing after migration: {table}")
                require(count_rows(after, table) == count,
                        f"row count changed in {table}")
            require(activation_state(after) == before_activation,
                    "activation code state changed during migration")
            require(usage_totals(after) == before_usage,
                    "usage totals changed during migration")
            expected_node_rates = dict(before_node_rates)
            for key, (multiplier, locked_at) in before_legacy_rates.items():
                existing = expected_node_rates.get(key)
                if existing is None:
                    expected_node_rates[key] = (
                        multiplier, key[1], locked_at, None,
                    )
                elif existing[2] is None and locked_at is not None:
                    expected_node_rates[key] = (
                        existing[0], existing[1], locked_at, existing[3],
                    )
            require(
                node_rate_state(after) == expected_node_rates,
                "node usage rate rows changed unexpectedly during migration",
            )
            if used_code_quota_digest is not None:
                require(row_digest(
                    after, "activation_codes", ["code_hash", "quota_bytes"],
                    "used_at IS NOT NULL",
                ) == used_code_quota_digest, "a used activation code quota changed")
            validate_admin_meta(meta_rows(after), True)
            quota = verify_quota_policy(after, not policy_existed)
            metered_schema = verify_metered_schema(
                after, backfilled_usage, migrated_selectable,
                historical_domain_count,
            )
            first_digest = database_digest(after)

        require(control.init_db(migrated_path) is None,
                "second initialization created new administrator credentials")
        with closing(sqlite3.connect(migrated_path)) as second:
            check_integrity(second, "second initialization")
            require(database_digest(second) == first_digest,
                    "second initialization was not idempotent")
            require(
                verify_metered_schema(
                    second, backfilled_usage, migrated_selectable,
                    historical_domain_count,
                ) == metered_schema,
                "metered schema changed on second initialization",
            )

        return {
            "activation_codes": before_activation,
            "admin_meta": "preserved" if admin_existed else "created-in-temporary-copy",
            "counts": counts,
            "digests": {"preserved": before_digest, "post_init": first_digest},
            "integrity": "ok",
            "metered_schema": metered_schema,
            "quota_policy": quota,
            "usage_totals": before_usage,
            "idempotent": True,
        }


def self_test():
    with tempfile.TemporaryDirectory() as temporary:
        path = os.path.join(temporary, "fixture.db")
        with closing(sqlite3.connect(path)) as db:
            db.executescript(
                """PRAGMA foreign_keys=ON;
                CREATE TABLE accounts (
                  id INTEGER PRIMARY KEY, name TEXT NOT NULL, tag TEXT NOT NULL UNIQUE,
                  quota_bytes INTEGER NOT NULL, enabled INTEGER NOT NULL, created_at INTEGER NOT NULL,
                  expires_at INTEGER, bonus_period_start INTEGER, bonus_bytes INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE devices (
                  id TEXT PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id),
                  platform TEXT NOT NULL, credential_hash BLOB NOT NULL UNIQUE,
                  enabled INTEGER NOT NULL, activated_at INTEGER NOT NULL, last_seen_at INTEGER);
                CREATE TABLE activation_codes (
                  code_hash BLOB PRIMARY KEY, account_id INTEGER REFERENCES accounts(id),
                  quota_bytes INTEGER NOT NULL, expires_at INTEGER NOT NULL,
                  used_at INTEGER, device_id TEXT REFERENCES devices(id));
                CREATE TABLE nodes (
                  id TEXT PRIMARY KEY, display_name TEXT NOT NULL,
                  server_host TEXT NOT NULL, port_start INTEGER NOT NULL,
                  port_end INTEGER NOT NULL, sni TEXT NOT NULL,
                  priority INTEGER NOT NULL DEFAULT 100,
                  active INTEGER NOT NULL DEFAULT 0,
                  enabled INTEGER NOT NULL DEFAULT 1,
                  config_version INTEGER NOT NULL DEFAULT 1,
                  key_ref TEXT NOT NULL UNIQUE,
                  probe_credential_hash BLOB, probe_device_id TEXT,
                  last_seen_at INTEGER,
                  health_status TEXT NOT NULL DEFAULT 'unknown', health_json TEXT);
                CREATE TABLE usage_hourly (
                  device_id TEXT NOT NULL REFERENCES devices(id), hour INTEGER NOT NULL,
                  tx INTEGER NOT NULL, rx INTEGER NOT NULL, online_seconds INTEGER NOT NULL,
                  PRIMARY KEY (device_id, hour));
                CREATE TABLE usage_monthly (
                  account_id INTEGER NOT NULL REFERENCES accounts(id), period_start INTEGER NOT NULL,
                  tx INTEGER NOT NULL, rx INTEGER NOT NULL, PRIMARY KEY (account_id, period_start));
                CREATE TABLE domain_observations (
                  account_id INTEGER NOT NULL REFERENCES accounts(id),
                  bucket_start INTEGER NOT NULL, hostname TEXT NOT NULL,
                  observed_seconds INTEGER NOT NULL,
                  PRIMARY KEY (account_id, bucket_start, hostname));
                CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"""
            )
            db.executemany(
                "INSERT INTO accounts VALUES (?, ?, ?, ?, ?, 1, NULL, NULL, 0)",
                ((1, "sammod", "6738", 1, 1), (2, "alice", "0001", 2, 0)),
            )
            db.execute("INSERT INTO devices VALUES ('device-1', 2, 'android', ?, 1, 1, 2)",
                       (bytes([1]) * 32,))
            db.executemany(
                "INSERT INTO activation_codes VALUES (?, 2, ?, 99, ?, ?)",
                ((bytes([2]) * 32, 3, None, None),
                 (bytes([3]) * 32, 4, 5, "device-1")),
            )
            db.execute("INSERT INTO usage_hourly VALUES ('device-1', 0, 10, 20, 30)")
            db.execute("INSERT INTO usage_monthly VALUES (2, 0, 10, 20)")
            db.execute(
                "INSERT INTO domain_observations VALUES (2, 0, 'legacy.example', 15)"
            )
            db.executemany(
                """INSERT INTO nodes
                          (id, display_name, server_host, port_start, port_end,
                           sni, priority, active, enabled, config_version, key_ref)
                     VALUES (?, ?, ?, 17729, 17749, ?, ?, ?, 1, 1, ?)""",
                (
                    (
                        "node-active", "Node active", "192.0.2.1",
                        "active.example.test", 10, 1, "/tmp/node-active.key",
                    ),
                    (
                        "node-standby", "Node standby", "192.0.2.2",
                        "standby.example.test", 20, 0, "/tmp/node-standby.key",
                    ),
                ),
            )
            db.executemany(
                "INSERT INTO meta VALUES (?, ?)",
                (("admin_salt", base64.urlsafe_b64encode(bytes(16)).decode()),
                 ("admin_hash", base64.urlsafe_b64encode(bytes(32)).decode()),
                 ("admin_version", "1")),
            )
            db.commit()
        source_digest = hashlib.sha256(Path(path).read_bytes()).digest()
        result = validate(path)
        assert hashlib.sha256(Path(path).read_bytes()).digest() == source_digest
        assert result["counts"] == {
            "accounts": 2, "devices": 1, "activation_codes": 2,
            "usage_hourly": 1, "usage_hourly_nodes": 0,
            "usage_monthly": 1, "domain_observations": 1,
        }
        assert result["activation_codes"] == {
            "total": 2, "unused": 1, "used": 1,
            "linked_account": 2, "linked_device": 1,
        }
        assert result["quota_policy"] == {"owner": 1, "others": 1, "unused_codes": 1}
        assert result["metered_schema"] == {
            "account_uids": 2,
            "auth_revision": 2,
            "charged_rows": 1,
            "node_rate_rows": 0,
            "node_hourly_rows": 0,
            "historical_domain_rows": 1,
            "active_selectable": 1,
            "inactive_unselectable": 1,
            "triggers": ["nodes_valid_state_insert", "nodes_valid_state_update"],
        }
        assert result["idempotent"] is True
        current_path = os.path.join(temporary, "current.db")
        assert control.init_db(current_path) is not None
        with closing(sqlite3.connect(current_path)) as db:
            db.executemany(
                """INSERT INTO accounts
                          (id, name, tag, quota_bytes, enabled, created_at,
                           account_uid, disabled_at, disabled_revision)
                     VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)""",
                (
                    (
                        1, "sammod", "6738", control.OWNER_QUOTA_BYTES, 1,
                        "0" * 32, None, None,
                    ),
                    (
                        2, "alice", "0001", control.DEFAULT_QUOTA_BYTES, 0,
                        "1" * 32, 1, 1,
                    ),
                ),
            )
            db.executemany(
                """INSERT INTO activation_codes
                          (code_hash, account_id, quota_bytes, expires_at)
                     VALUES (?, ?, ?, 9999)""",
                (
                    (bytes.fromhex("22" * 32), None, control.DEFAULT_QUOTA_BYTES),
                    (bytes.fromhex("33" * 32), 1, control.OWNER_QUOTA_BYTES),
                ),
            )
            assert verify_quota_policy(db, True)["unused_codes"] == 2
            db.execute(
                "UPDATE accounts SET quota_bytes = ? WHERE id = 2",
                (control.DEFAULT_QUOTA_BYTES + 1024 ** 3,),
            )
            db.execute(
                "UPDATE activation_codes SET quota_bytes = ? WHERE account_id IS NULL",
                (1024 ** 3,),
            )
            db.commit()
        current_result = validate(current_path)
        assert current_result["metered_schema"] == {
            "account_uids": 2,
            "auth_revision": 1,
            "charged_rows": 0,
            "node_rate_rows": 0,
            "node_hourly_rows": 0,
            "historical_domain_rows": 0,
            "active_selectable": 0,
            "inactive_unselectable": 0,
            "triggers": ["nodes_valid_state_insert", "nodes_valid_state_update"],
        }
        assert current_result["idempotent"] is True
        legacy_rate_path = os.path.join(temporary, "legacy-rate.db")
        with closing(sqlite3.connect(current_path)) as source, closing(
            sqlite3.connect(legacy_rate_path)
        ) as target:
            source.backup(target)
            target.execute(
                """INSERT INTO nodes
                          (id, display_name, server_host, port_start, port_end,
                           sni, priority, active, enabled, selectable,
                           line_description, accent_token,
                           usage_multiplier_tenths,
                           usage_multiplier_effective_at,
                           usage_multiplier_locked_at, config_version, key_ref)
                     VALUES ('legacy-rate', 'Legacy rate', '192.0.2.8', 17729,
                             17749, 'legacy.example.test', 1, 0, 1, 0, '',
                             'gold', 22, 100, 150, 1,
                             '/tmp/legacy-rate.key')"""
            )
            target.execute("DROP TABLE node_usage_rates")
            target.commit()
        legacy_rate_result = validate(legacy_rate_path)
        assert legacy_rate_result["metered_schema"]["node_rate_rows"] == 1
        migrated_rate_path = os.path.join(temporary, "migrated-rate.db")
        with closing(sqlite3.connect(legacy_rate_path)) as source, closing(
            sqlite3.connect(migrated_rate_path)
        ) as target:
            source.backup(target)
        control.init_db(migrated_rate_path)
        with closing(sqlite3.connect(migrated_rate_path)) as db:
            assert db.execute(
                """SELECT multiplier_tenths, first_applied_at
                     FROM node_usage_rates
                    WHERE node_id = 'legacy-rate' AND effective_at = 100"""
            ).fetchone() == (22, 150)
        conflicting_rate_path = os.path.join(temporary, "conflicting-rate.db")
        with closing(sqlite3.connect(migrated_rate_path)) as source, closing(
            sqlite3.connect(conflicting_rate_path)
        ) as target:
            source.backup(target)
            target.execute(
                """UPDATE node_usage_rates SET multiplier_tenths = 23
                    WHERE node_id = 'legacy-rate' AND effective_at = 100"""
            )
            target.commit()
        try:
            validate(conflicting_rate_path)
            raise AssertionError("conflicting legacy rate passed validation")
        except sqlite3.IntegrityError as error:
            assert str(error) == "conflicting legacy node usage rate"
        for invalid in (None, "", "0", "01", "-1", "1.0",
                        str(control.MAX_SQLITE_INTEGER + 1)):
            try:
                validate_auth_revision({"auth_revision": invalid})
                raise AssertionError("invalid authentication revision accepted")
            except ValidationError:
                pass
        unknown_path = os.path.join(temporary, "unknown-column.db")
        with closing(sqlite3.connect(path)) as source, closing(
            sqlite3.connect(unknown_path)
        ) as target:
            source.backup(target)
            target.execute("ALTER TABLE accounts ADD COLUMN unexpected TEXT")
            target.commit()
        try:
            validate(unknown_path)
            raise AssertionError("unknown account column accepted")
        except ValidationError as error:
            assert str(error) == "accounts schema is not current"

        bad_index_path = os.path.join(temporary, "bad-index.db")
        with closing(sqlite3.connect(current_path)) as source, closing(
            sqlite3.connect(bad_index_path)
        ) as target:
            source.backup(target)
            target.execute("DROP INDEX accounts_account_uid")
            target.execute(
                "CREATE UNIQUE INDEX accounts_account_uid ON accounts(tag)"
            )
            target.commit()
        try:
            validate(bad_index_path)
            raise AssertionError("invalid account UID index accepted")
        except sqlite3.IntegrityError as error:
            assert str(error) == "invalid account UID index"

        bad_node_path = os.path.join(temporary, "bad-node-stage.db")
        with closing(sqlite3.connect(current_path)) as source, closing(
            sqlite3.connect(bad_node_path)
        ) as target:
            source.backup(target)
            target.execute("DROP TRIGGER nodes_valid_state_insert")
            target.execute("DROP TRIGGER nodes_valid_state_update")
            target.execute(
                """INSERT INTO nodes
                       (id, display_name, server_host, port_start, port_end, sni,
                        priority, active, enabled, selectable, config_version,
                        key_ref, required_auth_revision)
                     VALUES ('bad-stage', 'Bad stage', '192.0.2.50', 17729,
                             17749, 'bad.example.test', 1, 0, 0, 0, 1,
                             '/tmp/bad-stage.key', 1)"""
            )
            target.commit()
        try:
            validate(bad_node_path)
            raise AssertionError("invalid node authentication stage accepted")
        except sqlite3.IntegrityError as error:
            assert str(error) == "invalid auth revision state"
    print("self-test: OK")


def main():
    parser = argparse.ArgumentParser(
        description="Validate a control database migration on a temporary copy."
    )
    parser.add_argument("source", nargs="?", help="stopped source SQLite database")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        require(args.source is None, "source is not accepted with --self-test")
        self_test()
        return
    require(args.source is not None, "source database is required")
    print(json.dumps(validate(args.source), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    try:
        main()
    except (ValidationError, sqlite3.Error, ValueError) as error:
        raise SystemExit(f"migration validation failed: {error}") from None
