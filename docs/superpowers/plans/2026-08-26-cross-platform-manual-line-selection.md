# Cross-platform Manual Line Selection and Metered Usage Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a true per-device manual line selector to the existing Android and Windows clients, expose a safe multi-node directory from the control plane, and charge Malaysia traffic at 2.2× while preserving auditable raw traffic.

**Architecture:** Keep the current SQLite control plane, signed Node Agent event queue, Tauri runtime, and Android encrypted session store. The backend remains the only authority for node availability and billing. Clients fetch a redacted directory, request one selected configuration, and commit the new local preference only after the replacement Core is ready; failure restores the old Core. Raw `tx`/`rx` remains unchanged while `charged_decibytes` becomes the single quota source.

**Tech Stack:** Python 3 stdlib + SQLite, Hysteria Node Agent, Rust/Tauri 2 + TypeScript/Vite, Kotlin/Jetpack Compose + libbox, existing self-tests/JUnit/Cargo tests.

---

## Before implementation

Administrator-login simplification is separate work already recorded in commits `65aa002` and `c31b996`; do not rewrite or revert it. Before every task, inspect `git status --short`, preserve any new unrelated work, stage backend hunks with `git add -p`, and inspect `git diff --cached` before committing.

Keep these deliberately small boundaries throughout the work:

- No Auto mode, latency ranking, failover, account-level line preference, or new client state-management dependency.
- No floating-point billing and no client-supplied multiplier.
- No new backend service or ORM; extend the existing SQLite schema and self-test.
- No new frontend test runner; use Rust/JUnit tests for behavior and the existing TypeScript/Gradle builds for UI compilation.
- Deploy the backend's backward-compatible protocol changes before agents or clients start sending/expecting the new fields.

## Task 1: Add migration-safe node metadata and billed-usage storage

**Files:**

- Modify: `backend/control.py` (`SCHEMA`, `apply_current_schema`, `self_test`)
- Modify: `backend/validate-migration.py` (`EXPECTED_TABLES`, schema checks, migration fixture)

- [ ] **Step 1: Add failing migration assertions**

In `backend/control.py:self_test`, assert that a migrated active node is selectable, a non-active node is not, and historical monthly usage is backfilled:

```python
with closing(db_connect(db_path)) as db:
    columns = table_columns(db, "usage_monthly")
    assert "charged_decibytes" in columns
    assert db.execute(
        "SELECT charged_decibytes FROM usage_monthly WHERE account_id = 11"
    ).fetchone()[0] == 300
    assert db.execute(
        "SELECT selectable FROM nodes WHERE active = 1"
    ).fetchone()[0] == 1
```

In `backend/validate-migration.py:self_test`, require the copied database to contain `charged_decibytes == (tx + rx) * 10`, the new node columns, and valid state triggers after the second idempotent migration.

- [ ] **Step 2: Run the tests and confirm the intended failure**

Run:

```powershell
py -3 backend/control.py self-test
py -3 backend/validate-migration.py --self-test
```

Expected: both fail because `charged_decibytes` and the node catalog columns do not exist.

- [ ] **Step 3: Extend new-database schema**

Add these columns to `nodes` in `SCHEMA`:

```sql
selectable INTEGER NOT NULL DEFAULT 0 CHECK (selectable IN (0, 1)),
line_description TEXT NOT NULL DEFAULT '',
accent_token TEXT NOT NULL DEFAULT 'blue'
  CHECK (accent_token IN ('gold', 'blue', 'orange')),
usage_multiplier_tenths INTEGER NOT NULL DEFAULT 10
  CHECK (usage_multiplier_tenths BETWEEN 1 AND 1000),
usage_multiplier_effective_at INTEGER,
usage_multiplier_locked_at INTEGER,
drain_started_at INTEGER,
CHECK (selectable <= enabled),
CHECK (active <= selectable),
```

Add the billed field to `usage_monthly`:

```sql
charged_decibytes INTEGER NOT NULL DEFAULT 0 CHECK (charged_decibytes >= 0)
```

- [ ] **Step 4: Migrate existing databases without rebuilding referenced tables**

In `apply_current_schema`, after `execute_schema(db)`:

1. Add each missing node column with `ALTER TABLE`.
2. Add `charged_decibytes` when missing.
3. Backfill historical rows with Python-checked integer values, then `UPDATE usage_monthly SET charged_decibytes = (tx + rx) * 10` only after confirming every result fits signed 64-bit SQLite integers.
4. Set `selectable = 1` for the current `active = 1` node.
5. Create idempotent `BEFORE INSERT` and `BEFORE UPDATE` triggers for old databases:

```sql
CREATE TRIGGER IF NOT EXISTS nodes_valid_state_insert
BEFORE INSERT ON nodes
WHEN NEW.selectable > NEW.enabled OR NEW.active > NEW.selectable
BEGIN
  SELECT RAISE(ABORT, 'invalid node state');
END
```

Create the corresponding `nodes_valid_state_update` trigger with the same predicate. This provides the same database-level invariant as the new-table `CHECK` clauses without dropping `nodes`, which is already referenced by `devices` and `node_events`.

- [ ] **Step 5: Update migration validation**

Add `charged_decibytes` to the expected `usage_monthly` columns and add the new `nodes` columns to the exact schema validation. Preserve the existing raw `tx`/`rx` digest checks so migration validation proves the audit counters did not change.

- [ ] **Step 6: Run migration checks**

Run:

```powershell
py -3 -m py_compile backend/control.py backend/validate-migration.py
py -3 backend/control.py self-test
py -3 backend/validate-migration.py --self-test
```

Expected: both print `self-test: OK`; a second migration makes no further changes.

- [ ] **Step 7: Commit only Task 1 hunks**

```powershell
git add -p backend/control.py
git add backend/validate-migration.py
git diff --cached --check
git commit -m "feat: store node catalog and billed usage metadata"
```

## Task 2: Make billed usage the single quota authority

**Files:**

- Modify: `backend/control.py` (`account_limits`, `account_payload`, `subscription_info`, `v2_payload`, `_record_stats`, `node_auth_snapshot`, admin usage queries, `self_test`)

- [ ] **Step 1: Add failing mixed-rate tests to the existing self-test**

Create signed node events in the existing central-server fixture with this arithmetic:

```python
# Raw bytes: HK 120 + MY-before 50 + MY-after 50 = 220.
# Charged decibytes: 120*10 + 50*10 + 50*22 = 2800.
assert tuple(db.execute(
    "SELECT tx + rx, charged_decibytes FROM usage_monthly "
    "WHERE account_id = ? AND period_start = ?",
    (central_account_id, period_start),
).fetchone()) == (220, 2800)
```

Cover all of these in the same fixture:

- retrying the identical `(node_id, instance_id, sequence)` does not add another 2.2× charge;
- an event delivered late but sampled before `usage_multiplier_effective_at` is 1.0×;
- the first event sampled at or after the effective time sets `usage_multiplier_locked_at`;
- the next UTC+8 month starts with zero billed usage;
- Profile, v2 Profile, legacy subscription header, Auth snapshot, online kick list, admin overview, and account detail agree on billed used/quota status.

- [ ] **Step 2: Run the backend self-test and verify it fails**

```powershell
py -3 backend/control.py self-test
```

Expected: the new assertions fail because all consumers still use raw `tx + rx`.

- [ ] **Step 3: Add one shared billing-state helper**

Add one helper rather than repeating quota arithmetic:

```python
def account_billing_state(db, account_id, timestamp):
    account = db.execute(
        """SELECT name, tag, quota_bytes, enabled, expires_at,
                  bonus_period_start, bonus_bytes
             FROM accounts WHERE id = ?""",
        (account_id,),
    ).fetchone()
    if not account:
        raise ActivationError
    period_start, period_end = month_bounds(timestamp)
    usage = db.execute(
        """SELECT tx, rx, charged_decibytes FROM usage_monthly
            WHERE account_id = ? AND period_start = ?""",
        (account_id, period_start),
    ).fetchone()
    tx, rx, charged = (0, 0, 0) if usage is None else tuple(usage)
    bonus = account["bonus_bytes"] if account["bonus_period_start"] == period_start else 0
    quota = account["quota_bytes"] + bonus
    reason = (
        "disabled" if not account["enabled"] else
        "expired" if account["expires_at"] is not None and account["expires_at"] <= timestamp else
        "quota_exhausted" if charged >= quota * 10 else
        None
    )
    return account, period_start, period_end, tx, rx, charged, bonus, quota, reason
```

Make `account_limits`, `account_payload`, and `v2_payload` call this helper. `account_payload.subscription.used_bytes` is `charged_decibytes // 10`; the enforcement comparison remains in decibytes and must not use the rounded display value.

- [ ] **Step 4: Charge each signed node event by sampled time**

Pass server-owned rate data into `_record_stats`:

```python
effective_rate = (
    node["usage_multiplier_tenths"]
    if node["usage_multiplier_effective_at"] is not None
    and sampled_at >= node["usage_multiplier_effective_at"]
    else 10
)
charged_delta = (tx + rx) * effective_rate
```

Reject an event before SQLite mutation if `tx + rx`, multiplication, or account aggregation would exceed `(1 << 63) - 1`. Update raw hourly/monthly `tx` and `rx` exactly as today, and atomically add `charged_delta` only to `usage_monthly.charged_decibytes`.

For `/internal/v1/traffic`, look up multiplier fields using the authenticated `node_id`; never read a multiplier from the event body. Legacy `record_stats` and legacy handoff paths pass a fixed rate of `10`.

When `sampled_at >= usage_multiplier_effective_at`, set `usage_multiplier_locked_at` once in the same transaction, even when the traffic map is empty.

- [ ] **Step 5: Switch every quota consumer in the same commit**

Change these paths to billed usage:

- `account_limits` / v1 Profile;
- `account_payload` and every v2 session/Profile response;
- `subscription_info` / `Subscription-Userinfo`: return `upload = 0`, `download = charged_decibytes // 10`, so standard clients still compute the correct billed total without inventing a billed direction split;
- `_record_stats` blocked-device query and kick response;
- `node_auth_snapshot` allowed/quota state;
- `authenticate` through `account_limits`;
- `admin_overview`, `account_admin_view`, and `admin_account_detail` used/remaining/status fields.

Keep the admin 24-hour metric and charts on raw hourly traffic and label them `原始流量`. Rename the accumulated time label to `设备-线路在线时长`; it is not a billing field.

- [ ] **Step 6: Run billing and migration regression checks**

```powershell
py -3 -m py_compile backend/control.py
py -3 backend/control.py self-test
py -3 backend/validate-migration.py --self-test
```

Expected: all tests print `self-test: OK`; the mixed fixture reports raw 220 bytes and 2800 charged decibytes.

- [ ] **Step 7: Commit only billing hunks**

```powershell
git add -p backend/control.py
git diff --cached --check
git commit -m "feat: bill traffic with server-side node multipliers"
```

## Task 3: Expose the authenticated node directory and safe admin controls

**Files:**

- Modify: `backend/control.py` (node helpers, v2 routes, admin overview/routes, CLI, `self_test`)

- [ ] **Step 1: Add failing API and admin tests**

Extend the central HTTP fixture to assert:

```python
status, _, raw = central_http(
    "GET", "/api/v2/nodes", headers={"Authorization": f"Bearer {session_token}"}
)
directory = json.loads(raw)
assert status == 200
assert set(directory["nodes"][0]) == {
    "node_id", "display_name", "line_description", "accent_token",
    "usage_multiplier_tenths", "default", "selectable", "available",
    "status", "unavailable_reason",
}
assert central_device_auth.encode() not in raw
assert b"server_host" not in raw and b"sni" not in raw
```

Also assert:

- no/expired account session returns 401;
- disabled, shadow, stale, and maintenance lines remain visible but `available` is false;
- `POST /api/v2/nodes/config` accepts exactly `{"node_id": "hk-prem"}`;
- a directory-to-config availability race returns 409 `{"error":"node_unavailable"}`;
- a successful config response contains no device auth;
- admin cannot open a line until every hard gate passes;
- `selectable=0` still accepts signed traffic/heartbeat events;
- rate/effective time cannot change after `usage_multiplier_locked_at` is set.

- [ ] **Step 2: Run the backend self-test and verify 404/failing assertions**

```powershell
py -3 backend/control.py self-test
```

Expected: `/api/v2/nodes` is not routed and the new admin assertions fail.

- [ ] **Step 3: Add validated catalog metadata management**

Add `node_metadata_set` for deployment-time metadata and a CLI command `node-metadata-set` with:

```text
node_id display_name line_description accent_token usage_multiplier_tenths usage_multiplier_effective_at
```

Validation rules:

- display name and description are printable and at most 64/128 characters;
- accent is exactly `gold`, `blue`, or `orange`;
- multiplier is an integer from 1 through 1000;
- effective time is a non-negative signed 64-bit Unix timestamp;
- after `usage_multiplier_locked_at` is set, changing multiplier or effective time is rejected, while display text/accent may still change.

Add `node_selectable_set(db_path, node_id, selectable, timestamp)` for the admin toggle. Opening requires the availability hard gates and clears `drain_started_at`; closing rejects the current default node so the operator must move `nodes.active` first and sets `drain_started_at = timestamp` only on the 1→0 transition.

Update `node_config_set(active=True)` to require `selectable=1`. At this stage, update `node_disable` to require `active=0` and `selectable=0`; Task 4 adds the final drain prerequisite after its telemetry exists.

- [ ] **Step 4: Implement one availability helper used by both endpoints**

`node_availability(node, timestamp, maintenance)` is the only policy source. A line is available only when all are true:

```text
enabled=1
selectable=1
global maintenance is off
Agent mode=active
Agent/auth/cache/stats are healthy
cache_config_version == nodes.config_version
last_seen_at and agent.checked_at are fresh
last_report_at is within 180 seconds
health is neither unknown nor down
```

A `degraded` probe status may remain selectable only when all hard gates above pass. Return a stable reason such as `closed`, `maintenance`, `shadow`, `stale`, `stats_unavailable`, `cache_stale`, or `down`; clients display it but do not reproduce this logic.

- [ ] **Step 5: Implement the authenticated APIs**

Use the existing `account_session(db, bearer, timestamp)` lookup.

`GET /api/v2/nodes` returns all `enabled=1` nodes, ordered by priority/display name, with no connection secrets.

`POST /api/v2/nodes/config`:

1. requires exact body keys `{"node_id"}`;
2. validates the account/device is still allowed through `account_billing_state`;
3. re-runs `node_availability` in the same request;
4. updates only that device's `last_profile_at`/`last_node_id` after success;
5. returns:

```json
{
  "connection": {
    "node_id": "hk-prem",
    "server": "example.invalid:17729-17749",
    "tls": {"sni": "example.invalid"},
    "config_version": 7
  }
}
```

Return 409 `node_unavailable` if the hard gate changes between directory and config calls. Existing `GET /api/v2/profile` and old subscriptions remain unchanged and continue using the single `nodes.active` default.

- [ ] **Step 6: Add the admin node toggle without a new UI framework**

Extend the existing node table with line description, accent, multiplier, effective time, and `客户端可选`. Add a small POST form per row to `/admin/node/<node_id>/selectable`, using the existing admin session, exact Origin check, and CSRF validation. The form only toggles selectable; multiplier/effective time remain CLI-managed and read-only.

- [ ] **Step 7: Run API/admin regression checks**

```powershell
py -3 -m py_compile backend/control.py
py -3 backend/control.py self-test
```

Expected: `self-test: OK`, credentials never appear in the directory, and old Profile tests still pass.

- [ ] **Step 8: Commit only Task 3 hunks**

```powershell
git add -p backend/control.py
git diff --cached --check
git commit -m "feat: expose selectable node directory"
```

## Task 4: Add drain telemetry and merge current connections across nodes

**Files:**

- Modify: `server/node_agent.py` (traffic acknowledgement metadata, heartbeat payload, self-test)
- Modify: `backend/control.py` (heartbeat validation/storage, drain gate, connection merge, status payload/tests)
- Modify: `server/install-node-agent.sh` (handoff gate and fixture)

- [ ] **Step 1: Add failing Agent and central tests**

In `server/node_agent.py:self_test`, assert an active heartbeat includes:

```python
assert heartbeat["drain"] == {
    "ordinary_online_devices": 0,
    "ordinary_online_zero_since": boundary,
    "pending_events": 0,
    "last_traffic_sample_acked_at": boundary - 1,
}
```

Also cover online transitions, exclusion of the probe device, pending queue count, and recording the traffic event's `sampled_at` only after its signed 200 response is committed.

In `backend/control.py:self_test`, assert every drain prerequisite can independently block handoff/disable and that two active Agent snapshots union hostnames. Removing either fresh snapshot must yield `connections_incomplete`, not an empty list.

- [ ] **Step 2: Run tests and verify exact-key protocol failures**

```powershell
py -3 server/node_agent.py self-test
py -3 backend/control.py self-test
```

Expected: Agent assertions fail because `drain` is absent; central rejects the new heartbeat shape until its validator is updated.

- [ ] **Step 3: Add minimal, backward-compatible Agent drain telemetry**

Do not add a second policy sync protocol. Reuse data the Agent already owns:

- after a traffic event receives a valid signed 200 response, parse its queued body and persist `last_traffic_sample_acked_at = sampled_at` in the same transaction that removes the event;
- while building an active heartbeat, retain the already-fetched `/online` map, exclude the probe, count ordinary online device IDs, and maintain a persisted `ordinary_online_zero_since` timestamp;
- query the existing `events` table for `pending_events` before enqueueing the heartbeat itself;
- attach the four-field `drain` object only for active mode.

Update central `validate_heartbeat` to accept both the old exact shape and the new shape with optional `drain`. Store valid drain data inside the existing `health_json.agent` object. This rollout remains compatible with old Agents.

- [ ] **Step 4: Implement the central drain predicate**

`node_drain_ready` returns true only when:

```text
active=0
selectable=0
drain_started_at is set
Agent mode=active and heartbeat/stats are fresh
ordinary_online_devices=0
pending_events=0
last_traffic_sample_acked_at >= max(drain_started_at, ordinary_online_zero_since)
```

Do not reject internal traffic/snapshot/heartbeat events when `selectable=0`; internal delivery continues to depend only on `enabled=1` and signed node identity.

Now tighten `node_disable` to require `node_drain_ready`; this replaces Task 3's temporary active/selectable-only guard.

- [ ] **Step 5: Merge current connections under one runtime lock**

Extend `NodeRuntimeState` with one method that receives all expected active node IDs, validates every snapshot's heartbeat/observed/received freshness under the same lock, unions hostnames, sorts once, then applies the existing global cap.

`current_account_connections` derives expected IDs from all `enabled=1`, fresh, Agent-`active` nodes. Any missing expected snapshot raises `connections_incomplete`; the admin endpoint maps it to 503 and the page renders `数据不完整`.

- [ ] **Step 6: Harden operational handoff gates**

Add `selectable` and `drain_ready` to the existing redacted `/api/v2/status/auth` node records. Update `server/install-node-agent.sh:transition_gate` to require both `active=false`, `selectable=false`, and `drain_ready=true` before `checkpoint-handoff`. Do not change the existing handoff counter algorithm.

- [ ] **Step 7: Run Python and shell checks**

```powershell
py -3 -m py_compile backend/control.py server/node_agent.py
py -3 backend/control.py self-test
py -3 server/node_agent.py self-test
bash -n server/install-node-agent.sh backend/install-central.sh
```

Expected: both self-tests print `self-test: OK`; shell syntax checks are silent.

- [ ] **Step 8: Commit Agent and backend hunks**

```powershell
git add server/node_agent.py server/install-node-agent.sh
git add -p backend/control.py
git diff --cached --check
git commit -m "feat: drain nodes without losing final usage"
```

## Task 5: Add Windows node models, scoped version history, and API calls

**Files:**

- Modify: `windows-client/src-tauri/src/lib.rs` (models, Settings, API calls, merge logic, tests)

- [ ] **Step 1: Add failing Rust tests**

Add tests to the existing `tests` module:

```rust
#[test]
fn node_versions_are_scoped_by_node() {
    let mut known = BTreeMap::new();
    known.insert("my-prem".into(), known_config(10, "my.example:17744", "my.example"));
    assert!(validate_known_node(&known, "hk-prem", 2, "hk.example:17744", "hk.example").is_ok());
    assert!(validate_known_node(&known, "my-prem", 9, "my.example:17744", "my.example").is_err());
    assert!(validate_known_node(&known, "my-prem", 10, "changed.example:17744", "my.example").is_err());
}
```

Also test:

- legacy `settings.json` retains its device ID while defaulting new fields;
- selected node survives serialization;
- Profile's global default cannot overwrite an existing selected node;
- node config response must match the requested node ID;
- the remote config never replaces the local HY2 device auth.

- [ ] **Step 2: Run Cargo tests and verify compilation fails**

```powershell
cargo test --manifest-path windows-client/src-tauri/Cargo.toml --lib
```

Expected: new test helpers/types are undefined.

- [ ] **Step 3: Extend Settings and API models**

Add defaults so old settings continue to deserialize:

```rust
#[derive(Clone, Default, Serialize, Deserialize)]
struct KnownNodeConfig {
    config_version: u64,
    server: String,
    sni: String,
}

#[derive(Clone, Serialize, Deserialize)]
struct Settings {
    device_id: String,
    mode: String,
    tip_seen: bool,
    #[serde(default)]
    selected_node_id: String,
    #[serde(default)]
    known_node_configs: BTreeMap<String, KnownNodeConfig>,
}
```

Add `NodeEntry`, `NodeDirectoryPayload`, and `NodeConfigPayload`. `NodeEntry` includes the backend fields and serializes to camelCase for TypeScript. Keep `ClientState.node_id` as the actually committed line and add `selected_node_id` for the saved preference.

Change `Runtime::save_settings` to reuse existing `atomic_private_write` instead of plain `fs::write`.

- [ ] **Step 4: Add authenticated directory/config requests**

Next to `v2_profile_request`, add:

```rust
fn nodes_request(token: &str) -> Result<Vec<NodeEntry>, String> {
    Ok(api_client()?
        .get(format!("{ACCOUNT_API}/api/v2/nodes"))
        .bearer_auth(token)
        .send()
        .and_then(|response| response.error_for_status())
        .map_err(|_| "线路目录暂时不可用".to_string())?
        .json::<NodeDirectoryPayload>()
        .map_err(|_| "线路目录响应无效".to_string())?
        .nodes)
}
```

`node_config_request` posts `{"node_id": requested}` with the account-session token, requires response `connection.node_id == requested`, validates server/SNI/version, and merges only the existing local `connection.auth`.

- [ ] **Step 5: Scope downgrade protection by node**

Replace the current global comparison in `merge_v2` with these rules:

- compare version and same-version endpoint conflict only against `known_node_configs[node_id]`;
- never compare the numeric version of different node IDs;
- update a node's high-water record only after its Core is ready and the selection transaction commits;
- on the first valid v2 connection, initialize an empty `selected_node_id` from that default node so later Profile refreshes cannot silently move the device;
- when `selected_node_id` is non-empty, v2 Profile updates account/subscription/session/access only and cannot replace the connection with the global default.

After refreshing account metadata, request the selected node's current configuration. If it is unchanged, keep the running Core. If it changed while connected, Task 6 applies it through the same ready/rollback transaction. `node_unavailable` preserves the saved selection and old running configuration; it never triggers an automatic third-line choice.

The per-node map is required for `A10 → B2 → A9`; remembering only the current line would incorrectly accept A9.

- [ ] **Step 6: Add read-only Tauri directory command**

Add `list_nodes`, requiring an account session, and register it in `tauri::generate_handler!`. Do not duplicate backend availability logic; return the server's `available` and `unavailable_reason` unchanged.

- [ ] **Step 7: Run Rust regression tests**

```powershell
cargo test --manifest-path windows-client/src-tauri/Cargo.toml --lib
```

Expected: all tests pass, including A10 → B2 allowed and B2 → A9 rejected.

- [ ] **Step 8: Commit Windows data/API work**

```powershell
git add windows-client/src-tauri/src/lib.rs
git diff --cached --check
git commit -m "feat: add Windows node directory client"
```

## Task 6: Serialize the complete Windows Core lifecycle and add rollback

**Files:**

- Modify: `windows-client/src-tauri/src/lib.rs` (lifecycle gate, ready probe, `select_node`, tray/exit reuse, tests)

- [ ] **Step 1: Add failing lifecycle helper tests**

Add small tests around pure helpers, not a new framework:

- an authenticated 2xx local `/connections` response is ready;
- 401, timeout, or early child exit is not ready;
- a failed target start leaves old Session/Settings unchanged;
- target failure followed by old success reports restored/connected;
- target and old failure reports error and never calls a third start lambda.

- [ ] **Step 2: Run Cargo tests and confirm failure**

```powershell
cargo test --manifest-path windows-client/src-tauri/Cargo.toml --lib
```

Expected: lifecycle transaction helpers do not exist.

- [ ] **Step 3: Add one lifecycle gate and one lock order**

Manage one shared gate beside `Mutex<Runtime>`:

```rust
struct LifecycleGate(Mutex<()>);
```

The only allowed order is `LifecycleGate → Mutex<Runtime>`. Make connect, disconnect, and node selection async Tauri commands whose blocking bodies run through `tauri::async_runtime::spawn_blocking`, take the gate first, and call one shared synchronous implementation. Route connected-mode change, account refresh that may stop Core, tray actions, traffic-triggered Core cleanup, and exit cleanup through that same implementation/gate. `get_state` uses `try_lock`; while another lifecycle action is active it returns a Runtime snapshot without refreshing traffic.

Do not hold the Runtime mutex during HTTP, process start, sleep/poll, or disk I/O.

- [ ] **Step 4: Replace the fixed 700 ms sleep with a real local ready probe**

Extract `start_core_ready`. Every 100 ms for at most 8 seconds:

1. fail immediately if `child.try_wait()` reports exit;
2. send bearer-authenticated `GET http://127.0.0.1:<api_port>/connections`;
3. accept only a 2xx response.

Keep the new `CoreProcess` local until ready. On failure its existing Drop/Job behavior kills it and removes the runtime config.

- [ ] **Step 5: Implement `select_node` as one transaction**

Inside the gate:

1. clone old Session, Settings, and connected state;
2. request and validate the target while old Core remains running;
3. if disconnected, atomically persist target Session then Settings and roll Session back if Settings fails;
4. if connected, stop old Core, set `reconnecting`, start target from memory, and wait for ready;
5. only after ready, atomically persist Session and Settings, update the per-node high-water map, install Core into Runtime, and expose the new node;
6. on target start or persistence failure, stop target and start the old Session;
7. if old ready succeeds, remain connected with `切换失败，已恢复原线路`;
8. if old also fails, remain stopped/error with both causes; never try a third line.

Register `select_node(node_id, app)` as a Tauri command. Tray and UI must call this same implementation rather than copy switching logic.

- [ ] **Step 6: Run Rust tests and format check**

```powershell
cargo fmt --manifest-path windows-client/src-tauri/Cargo.toml -- --check
cargo test --manifest-path windows-client/src-tauri/Cargo.toml --lib
```

Expected: all tests pass; no path can publish a Core before the local API returns 2xx.

- [ ] **Step 7: Commit Windows lifecycle work**

```powershell
git add windows-client/src-tauri/src/lib.rs
git diff --cached --check
git commit -m "feat: switch Windows nodes with rollback"
```

## Task 7: Add the Windows selector UI and offline Manrope

**Files:**

- Add: `windows-client/src/assets/manrope-latin.woff2`
- Add: `windows-client/src-tauri/resources/licenses/Manrope-OFL.txt`
- Modify: `windows-client/src/main.ts`
- Modify: `windows-client/src/styles.css`
- Modify: `windows-client/src-tauri/tauri.conf.json`
- Modify: `windows-client/THIRD-PARTY-NOTICES.md`

- [ ] **Step 1: Bundle the already-vetted font bytes and license**

Copy `backend/static/admin/manrope-latin.woff2` byte-for-byte to the Windows asset path and verify SHA-256 remains:

```text
A30DDCD349703AFF7464C34BEF3FFFDFF405EE50C113440D7C8693C02D210972
```

Copy the Manrope OFL text already present in `backend/THIRD-PARTY-NOTICES.md` into `Manrope-OFL.txt`, add it to Tauri bundle resources, and append the Manrope attribution to Windows notices.

- [ ] **Step 2: Apply Manrope without changing the face glyph**

Add:

```css
@font-face {
  font-family: Manrope;
  src: url("./assets/manrope-latin.woff2") format("woff2");
  font-style: normal;
  font-weight: 200 800;
  font-display: swap;
}

:root {
  font-family: Manrope, "PingFang SC", "PingFang TC", "Microsoft YaHei UI", "Microsoft YaHei", sans-serif;
}
```

Leave `.face` on its existing monospace stack and do not change current sizes, spacing, cards, avatar, Rule/Global controls, or tray behavior.

- [ ] **Step 3: Render the selector inside the existing connection card**

Add TypeScript `NodeEntry`, `nodes`, `nodesOpen`, `nodesError`, and selection busy state. Fetch once after activation/login and again each time the trigger opens.

Replace only the current `${state.nodeId} ◈ Hysteria 2` paragraph with an accessible button showing `<displayName> · 线路`. The in-card menu must:

- use `aria-expanded`, Escape-to-close, and normal keyboard buttons;
- retain every returned line;
- disable when either `selectable` or `available` is false;
- escape every server-returned string before inserting into `innerHTML`;
- call `select_node` and wait for the complete backend rollback result.

- [ ] **Step 4: Add the approved narrow styles**

Add only `.node-trigger`, `.node-menu`, and `.node-option` styles. Each row has a 5 px left stripe. Tokens map to gold `#C79B3B`, the existing blue, and a warm orange. Gold changes the Malaysia node name color; other node names use normal ink. The Malaysia description is exactly `CN2 GIA 高速跨国专线 · 2.2× 用量`.

Update preview data to:

```text
Kumpur,Malaysia — CN2 GIA 高速跨国专线 · 2.2× 用量
Kowloon,HongKong — HKB 香港宽频
Osaka,Japan — SoftBank 普通线路
```

- [ ] **Step 5: Build the Windows frontend and Rust client**

```powershell
npm --prefix windows-client ci
npm --prefix windows-client run build
cargo test --manifest-path windows-client/src-tauri/Cargo.toml --lib
```

Expected: TypeScript/Vite build succeeds and all Rust tests pass.

- [ ] **Step 6: Commit Windows UI/font work**

```powershell
git add windows-client/src windows-client/src-tauri/tauri.conf.json windows-client/src-tauri/resources/licenses/Manrope-OFL.txt windows-client/THIRD-PARTY-NOTICES.md
git diff --cached --check
git commit -m "feat: show manual line selector on Windows"
```

## Task 8: Add Android node models, encrypted preference, and scoped versions

**Files:**

- Modify: `android-client/app/src/main/java/win/niin/sam/hysteria/ClientData.kt`
- Modify: `android-client/app/src/test/java/win/niin/sam/hysteria/ConnectionUiStateTest.kt`

- [ ] **Step 1: Add failing Android data tests**

Extend the existing JUnit file to cover:

```kotlin
@Test
fun explicitCrossNodeSelectionAllowsLowerVersion() {
    val malaysia = session("auth", 10, "my-prem")
    val hongKong = session("auth", 2, "hk-prem")
    assertEquals("hk-prem", selectExplicitConnection(malaysia, hongKong).connection.nodeId)
}
```

Also assert:

- old encrypted-session JSON loads with `selectedNodeId == null`;
- first v2 profile initializes the preference from its connection node;
- selected node round-trips inside the same AES-GCM session blob;
- same-node stale and same-version endpoint conflict are rejected;
- a Profile default cannot overwrite an existing selected node;
- node config response must match the requested ID and must reuse local auth;
- only `selectable == true && available == true` is clickable.

- [ ] **Step 2: Run JUnit tests and verify compilation fails**

```powershell
android-client\gradlew.bat -p android-client testDebugUnitTest
```

Expected: new models/helpers do not exist.

- [ ] **Step 3: Store selection in the existing encrypted session**

Add `selectedNodeId: String? = null` to `ClientSession` and serialize it as top-level `selected_node_id`. This reuses the existing Android Keystore AES-GCM blob and lets connection + preference commit together; do not add another SharedPreferences file.

Add `NodeInfo` with server fields and validate `accentToken` against `gold`, `blue`, `orange`. Keep backend `selectable` and `available` as separate fields; expose a local `canSelect` getter equal to `selectable && available` and do not recreate backend health rules.

- [ ] **Step 4: Add directory and node-config API calls**

Add:

```kotlin
suspend fun nodes(session: ClientSession): List<NodeInfo>
suspend fun nodeConfig(session: ClientSession, nodeId: String): ConnectionInfo
```

Both require `accountSession.token`. `nodeConfig` posts only `node_id`, requires the response node ID to match, and copies `session.connection.auth` locally. Map 409 `node_unavailable` to a clear Chinese message; never use a credential returned by the server.

- [ ] **Step 5: Split fetch from commit and scope versions by node**

Current `SessionStore.update` writes before Core ready, so switching must not use it. Add `commitSelectedConnection(expected, target)` that performs the existing compare-and-swap save only after the Service reports ready.

Change `withV2Profile` so:

- same-node versions retain downgrade/same-version conflict protection;
- explicit different-node selection can use a smaller numeric version;
- an existing `selectedNodeId` prevents the Profile global default from replacing the connection;
- first v2 migration initializes `selectedNodeId` from the received connection.

After Profile refresh, fetch the saved selected node's current config. If connected and it changed, pass it to the Task 9 lifecycle transaction before committing. If the backend returns `node_unavailable`, keep the old encrypted Session/preference and leave an already-running Core alone.

- [ ] **Step 6: Run Android unit tests**

```powershell
android-client\gradlew.bat -p android-client testDebugUnitTest
```

Expected: all JUnit tests pass and old sessions remain readable.

- [ ] **Step 7: Commit Android data/API work**

```powershell
git add android-client/app/src/main/java/win/niin/sam/hysteria/ClientData.kt android-client/app/src/test/java/win/niin/sam/hysteria/ConnectionUiStateTest.kt
git diff --cached --check
git commit -m "feat: add Android node directory client"
```

## Task 9: Serialize Android Service switching and add rollback

**Files:**

- Modify: `android-client/app/src/main/java/win/niin/sam/hysteria/TunnelService.kt`
- Modify: `android-client/app/src/main/java/win/niin/sam/hysteria/ClientData.kt` (`runSwitchTransaction` only if needed for testability)
- Modify: `android-client/app/src/test/java/win/niin/sam/hysteria/ConnectionUiStateTest.kt`

- [ ] **Step 1: Add failing transaction-order tests**

Use one small lambda-driven helper, not interfaces/factories, to assert event order:

```kotlin
assertEquals(
    listOf("fetch-target", "check-target", "stop-old", "start-target", "commit-target"),
    events,
)
```

Add target-start failure → old restart, commit failure → old restart, and double failure → stopped/error cases. Assert no third node is attempted.

- [ ] **Step 2: Run JUnit tests and verify failure**

```powershell
android-client\gradlew.bat -p android-client testDebugUnitTest
```

Expected: switch transaction helper/actions are absent.

- [ ] **Step 3: Put every Core path behind one re-entrant monitor**

Add one `lifecycleLock = Any()` and ensure these execute inside `synchronized(lifecycleLock)`:

- start and stop intents;
- new switch intent;
- Profile refresh/reload after network changes;
- `serviceStop` recovery;
- revoke/destroy cleanup.

Keep `profileRefreshRunning` only to coalesce refresh requests; it is not the lifecycle lock. Rename internal methods `startCoreLocked`/`closeCoreLocked` so lock ownership is visible.

- [ ] **Step 4: Define Android ready at the strongest API currently available**

The bundled libbox AAR has no simple local readiness ping. Treat the target as ready only after:

1. `SingBoxConfig.build` succeeds;
2. native config validation succeeds;
3. `CommandServer.start()` returns;
4. `startOrReloadService()` returns;
5. `openTun()` has produced a non-null file descriptor.

Publish `commandServer`, `connected`, notification, and Session only after all five. If device testing later proves this synchronous boundary too early, add a CommandClient probe then; do not add that boilerplate speculatively.

- [ ] **Step 5: Implement the switch intent transaction**

Add `ACTION_SWITCH` with a validated `node_id` extra and `TunnelService.switchNode(context, nodeId)`.

While holding the lifecycle lock:

1. load old Session;
2. fetch and validate target while old Core remains active;
3. validate the target native config;
4. mark STARTING, stop old Core, start target;
5. after ready, call `commitSelectedConnection(old, target)`;
6. update notification/runtime with the committed node;
7. on target or commit failure, close target and restart old Session without changing preference;
8. if old succeeds, report `切换失败，已恢复原线路` while staying connected;
9. if old fails, stop with a combined explicit error and never try another line.

Add `TunnelRuntime.activeNodeId` and `sessionRevision`; the Compose layer reloads the encrypted session when the revision changes.

- [ ] **Step 6: Run Android unit tests and build**

```powershell
android-client\gradlew.bat -p android-client testDebugUnitTest lintDebug assembleDebug
```

Expected: tests, lint, and debug APK build pass.

- [ ] **Step 7: Commit Android lifecycle work**

```powershell
git add android-client/app/src/main/java/win/niin/sam/hysteria/TunnelService.kt android-client/app/src/main/java/win/niin/sam/hysteria/ClientData.kt android-client/app/src/test/java/win/niin/sam/hysteria/ConnectionUiStateTest.kt
git diff --cached --check
git commit -m "feat: switch Android nodes with rollback"
```

## Task 10: Add the Android bottom sheet and offline Manrope

**Files:**

- Add: `android-client/app/src/main/res/font/manrope_variable.ttf`
- Add: `android-client/app/src/main/res/raw/manrope_ofl.txt`
- Modify: `android-client/app/src/main/java/win/niin/sam/hysteria/HomeScreen.kt`
- Modify: `android-client/THIRD_PARTY_NOTICES.md`

- [ ] **Step 1: Add pinned Manrope assets and attribution**

Use `ofl/manrope/Manrope[wght].ttf` from Google Fonts commit `8f9a401dbb3793e0d1264b15d96aa253f05280f5`. Require SHA-256 `d0639be45d0af36e798172419d7bd173c4bd4f29e2b76cbb69db1d11bf8b0a40`, record the source/commit/hash in `android-client/THIRD_PARTY_NOTICES.md`, and place that commit's full OFL in `res/raw/manrope_ofl.txt` so it is inside the APK.

- [ ] **Step 2: Apply Manrope through the existing Material theme**

Create one Manrope `FontFamily(Font(R.font.manrope_variable))` and copy the current Material3 Typography styles with that family. Pass it to the existing root `MaterialTheme`. Preserve all current font sizes, line heights, letter spacing, and weights; unsupported Chinese glyphs continue through Android's system fallback. Keep the connection face styling unchanged.

- [ ] **Step 3: Add directory state without a new state framework**

In `SamHysteriaApp`, add remembered directory/loading/sheet/error state. Refresh after an account session exists and every time the sheet opens. A failed refresh keeps the last known list and current Session; it must not overwrite the active connection.

Observe `TunnelRuntime.sessionRevision` and reload `SessionStore` after a Service commit so the displayed node always matches the actually running Core.

- [ ] **Step 4: Replace only the current node row**

Change `ConnectionCard` to receive current `NodeInfo` and `onOpenNodes`. Replace the existing `nodeId` plus `Hysteria 2` detail row with one clickable `<displayName> · 线路` row. Do not add another home card or move Traffic/Settings.

- [ ] **Step 5: Build the Material3 bottom sheet**

Use the already-installed `ModalBottomSheet`. Each `NodeRow` has:

- a 5 dp left stripe;
- exact name and line description from the backend;
- gold Malaysia name and stripe;
- blue Hong Kong stripe;
- warm-orange Osaka stripe;
- disabled/grey state with the server reason when unavailable;
- no auto option and no latency-based selection.

Disconnected selection validates config then commits it. Connected selection calls only `TunnelService.switchNode`; the Service owns stop/start/rollback and disk commit.

- [ ] **Step 6: Build and visually inspect Android**

```powershell
android-client\gradlew.bat -p android-client testDebugUnitTest lintDebug assembleDebug
```

Expected: all checks pass; the debug APK contains both `manrope_variable.ttf` and `manrope_ofl.txt`.

If an Android device is attached:

```powershell
android-client\gradlew.bat -p android-client connectedDebugAndroidTest
```

Expected: connected tests pass. Manually verify the current home layout is unchanged except font and the node trigger/bottom sheet.

- [ ] **Step 7: Commit Android UI/font work**

```powershell
git add android-client/app/src/main/java/win/niin/sam/hysteria/HomeScreen.kt android-client/app/src/main/res/font/manrope_variable.ttf android-client/app/src/main/res/raw/manrope_ofl.txt android-client/THIRD_PARTY_NOTICES.md
git diff --cached --check
git commit -m "feat: show manual line selector on Android"
```

## Task 11: Seed the three lines, perform cross-stack verification, and release safely

**Files:**

- Modify if needed: `docs/superpowers/specs/2026-08-26-cross-platform-client-ui-refresh-design.md` only for verified deviations
- Create: `docs/superpowers/reports/2026-08-26-manual-line-selection-verification.md`

- [ ] **Step 1: Deploy protocol-compatible backend first**

Deploy Task 1–4 backend changes while all nodes remain unselectable except the existing default. Verify old Android/Windows clients still receive the default Profile and signed Agent events still settle.

- [ ] **Step 2: Upgrade every node Agent and verify active metering**

Upgrade Malaysia, Hong Kong, and Japan Agents. Keep all three Agents in Stats `active` mode. Verify each heartbeat is fresh, `stats.ok=true`, cache version matches, pending events are zero, and traffic acknowledgement advances.

- [ ] **Step 3: Seed immutable catalog metadata before Malaysia's effective sample**

On the central host, resolve the already-registered IDs by their known server IPs, calculate one effective time five minutes ahead, and use it for all three exact records:

```bash
mapfile -t node_ids < <(runuser -u sam-control -- /usr/bin/python3 - <<'PY'
import sqlite3

hosts = ("168.93.198.4", "108.165.155.107", "136.0.11.72")
with sqlite3.connect("/var/lib/sam-control/control.db") as db:
    for host in hosts:
        row = db.execute("SELECT id FROM nodes WHERE server_host = ?", (host,)).fetchone()
        if row is None:
            raise SystemExit(f"registered node not found for {host}")
        print(row[0])
PY
)
[ "${#node_ids[@]}" -eq 3 ]
my_node_id=${node_ids[0]}
hk_node_id=${node_ids[1]}
jp_node_id=${node_ids[2]}
effective_at=$(( $(date -u +%s) + 300 ))
/usr/local/sbin/samctl node-metadata-set \
  "$my_node_id" 'Kumpur,Malaysia' 'CN2 GIA 高速跨国专线 · 2.2× 用量' gold 22 "$effective_at"
/usr/local/sbin/samctl node-metadata-set \
  "$hk_node_id" 'Kowloon,HongKong' 'HKB 香港宽频' blue 10 "$effective_at"
/usr/local/sbin/samctl node-metadata-set \
  "$jp_node_id" 'Osaka,Japan' 'SoftBank 普通线路' orange 10 "$effective_at"
```

Record the resulting integer `effective_at` in the verification report. Finish all three commands before that time; otherwise choose a new later value before any rate becomes locked. Confirm the subsequent event sets `usage_multiplier_locked_at` with the intended 22/effective pair.

- [ ] **Step 4: Open lines only after their hard gates pass**

Use the admin `客户端可选` toggle for each ready line. Confirm unavailable lines can be viewed but cannot be opened. Preserve exactly one `nodes.active` default for old clients; changing the default must not change any Agent mode.

- [ ] **Step 5: Run the complete local regression matrix**

```powershell
py -3 -m py_compile backend/control.py backend/validate-migration.py server/node_agent.py
py -3 backend/control.py self-test
py -3 backend/validate-migration.py --self-test
py -3 server/node_agent.py self-test
bash -n server/install-node-agent.sh backend/install-central.sh
npm --prefix windows-client ci
npm --prefix windows-client run build
cargo fmt --manifest-path windows-client/src-tauri/Cargo.toml -- --check
cargo test --manifest-path windows-client/src-tauri/Cargo.toml --lib
android-client\gradlew.bat -p android-client testDebugUnitTest lintDebug assembleDebug
```

Expected: all three Python self-tests print `self-test: OK`; all remaining commands exit 0.

- [ ] **Step 6: Perform failure-path device tests**

On Windows and Android verify:

1. one account on two devices can keep different selected nodes;
2. A10 → B2 succeeds, but a later A9 is rejected;
3. target start failure restores old line and preference;
4. target and old failure ends disconnected with an explicit error;
5. rapid connect/disconnect/select attempts never create two Cores;
6. closing `selectable` blocks new config fetches but does not kill an already running Core;
7. unavailable/maintenance/shadow lines stay visible and disabled;
8. offline startup displays Manrope and Chinese fallback correctly.

On Windows, check after each transition:

```powershell
(Get-Process sing-box -ErrorAction SilentlyContinue | Measure-Object).Count
```

Expected: never greater than 1.

- [ ] **Step 7: Verify billing and drain with production-like samples**

Generate a small known transfer on a 1.0× line and Malaysia, then assert:

- raw `tx`/`rx` equals Agent deltas;
- billed decibytes equal raw × 10 or × 22 by event `sampled_at`;
- Profile, subscription header, Auth snapshot, kick status, admin list, and account detail agree;
- duplicate signed event does not double-charge;
- disabling/handoff is refused until online=0, pending=0, and final traffic sample is acknowledged;
- all active-node connection snapshots are unioned, and a missing snapshot says `数据不完整`.

- [ ] **Step 8: Build signed release artifacts only after verification**

Fetch pinned Windows runtime assets, build the installer, and build the signed Android release using the repository's existing signing setup:

```powershell
.\windows-client\scripts\fetch-runtime.ps1
npm --prefix windows-client run tauri build
android-client\gradlew.bat -p android-client assembleRelease
```

Expected: installer/APK builds exit 0, include Manrope licenses, and no credentials appear in Settings, directory responses, logs, or artifacts.

- [ ] **Step 9: Record evidence and commit the verification report**

The report must contain command results, artifact hashes, selected effective timestamp, the three final node records, mixed-rate arithmetic, failure-path results, and any verified deviation from the design.

```powershell
git add docs/superpowers/reports/2026-08-26-manual-line-selection-verification.md
git diff --cached --check
git commit -m "docs: verify manual line selection release"
```
