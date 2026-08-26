# Hong Kong Default Node, Audit Provenance, and Download Release Design

Date: 2026-08-27  
Status: Approved for implementation

## Objective

Deliver three linked production changes:

1. Make `hk-prem` the default node and make all three production nodes selectable after they pass the existing health gates.
2. Fix stale monthly usage in Android and Windows, then publish release 0.2.3 on the public download page.
3. Preserve and display the source node for current connections, domain observations, and hourly traffic audit data.
4. Add coordinated client and node-version readiness gates before production activation.
5. Complete automated, headless real-tunnel, and simulated account-lifecycle acceptance tests.

Existing quota calculation, traffic multipliers, account totals, and explicit client node selections must remain unchanged.

## Current State

- `my-prem` is the healthy default and remains selectable.
- `hk-prem` is switched to HTTP Auth but its Agent is still in `shadow` mode. It is closed centrally and cannot safely become default yet.
- Windows 0.2.2 and its SHA-256 file are already present on the download server. The public page still renders 0.2.1 because the running `sam-control` uses older page code. The next coordinated client release is 0.2.3.
- Signed node requests already carry a verified `node_id`. The central service drops that identity when writing domain and aggregate traffic records.
- Historical domain and traffic rows cannot be attributed reliably to a node.
- Both clients display `subscription.used_bytes` from an encrypted local session snapshot. Neither client refreshes the Profile periodically during a stable connection, so its monthly usage can remain stale until restart, reconnect, or another exceptional refresh trigger.
- Node traffic is sampled every 60 seconds. Central Profile and administrator views both use the same weighted `charged_decibytes` value, so the expected visible delay after this fix is at most roughly two sampling periods rather than indefinite.

## Design

### Node provenance

The authenticated request envelope remains the source of truth. Agent payload formats do not change.

`node_payload` passes its already-verified `node_id` to domain and traffic storage. Node names are resolved from the `nodes` table at read time so renamed nodes do not require rewriting audit rows.

### Domain observations

Rebuild `domain_observations` atomically with this logical key:

```text
(account_id, bucket_start, node_id, hostname)
```

`node_id` is a non-null text value. An empty value represents records created before this migration or by the legacy single-node sampler. Real signed node requests must always store their verified, non-empty node ID.

The migration copies every existing row without changing hostname, timestamp, or observed duration, assigning an empty node ID. The existing retention index is recreated. The per-account, per-bucket hostname capacity remains global across all nodes; opening more nodes must not multiply the limit.

### Hourly traffic audit

Keep `usage_hourly` and `usage_monthly` unchanged as the canonical quota and billing totals. Add a provenance sidecar keyed by:

```text
(device_id, hour, node_id)
```

It stores raw upload, raw download, and online seconds for new reports. `_record_stats` writes the existing aggregate rows and the sidecar in the same transaction. The selected node's multiplier is still applied only by the existing monthly billing path.

For a historical hour, the administrator view calculates an `历史/未知节点` remainder as the canonical aggregate minus the sum of node-tagged sidecar rows. Negative remainders are treated as a consistency error, not silently displayed.

### Current connections and administrator UI

The current-connections response changes from a hostname list to structured entries containing:

```json
{
  "node_id": "hk-prem",
  "node_name": "Kowloon,HongKong",
  "hostname": "api.example.com"
}
```

The account detail page adds a `节点` column to:

- current connections;
- recent domain observations;
- hourly traffic audit.

The same hostname observed through two nodes is displayed as two rows. Historical rows use `历史/未知节点`. Node names are escaped server-side and inserted with `textContent` client-side.

The existing node health and event records already carry node IDs and need no new general-purpose event viewer.

### Client usage synchronization

The central Profile remains the only source of truth for monthly usage. Local Core counters are used only for instantaneous upload/download rates and must never be added to the monthly total because they cannot reproduce multi-device aggregation, Rule-mode bypasses, or per-node billing multipliers.

Android and Windows perform a quiet Profile refresh immediately when their foreground UI becomes active and every 60 seconds while the client is active. A successful response updates account, subscription, billing period, and access state without changing the selected connection or restarting the Core when connection metadata is unchanged. A timeout or ordinary server error keeps the last valid snapshot and does not surface a migration error or interrupt an existing tunnel.

The refresh path is single-flight and uses the existing session revision/token checks so an older response cannot overwrite a concurrent login, line change, reconnect, or logout. If the server reports an expired, disabled, quota-exhausted, or unsupported client, that authoritative denial is committed and the client must not fall back to an older allowed snapshot.

### Version readiness gates

Client minimum versions are stored in the existing central `meta` table with one value for Android and one for Windows. A missing value means the gate is off. Versions use strict three-part numeric comparison.

New Android and Windows clients send their current version on activation/login/upgrade and every authenticated Profile request. If a configured minimum is not met, account endpoints return HTTP 426 with `client_update_required`, the required version, and the HTTPS download-page URL. The clients treat this as the only Profile error that cannot fall back to cached credentials. Node Auth snapshots also mark under-minimum Android/Windows devices disabled, preventing an old Core from bypassing the startup check. iOS and macOS behavior is unchanged.

Production rollout is staged: deploy the central capability with gates off, publish and verify 0.2.3, inspect active-device versions, then enable the lowest minimum that does not unexpectedly disconnect an existing supported device. Raising the minimum to 0.2.3 is a separate operational action after adoption is confirmed.

Node readiness additionally rejects a selectable transition when the reported Agent version is not in the central supported-version set. This check uses the existing heartbeat `agent_version` and does not change the Agent wire format.

### Public download page

Build and publish coordinated Android and Windows 0.2.3 artifacts after the client synchronization and version handling tests pass. Restart `sam-control` with the matching generated page.

The central installer and service startup checks must verify that the configured Android and Windows artifact names, displayed versions, files, and SHA-256 sidecars agree. This keeps the static artifacts and generated page from drifting again without adding a separate release service.

### Hong Kong default transition

The production sequence is intentionally ordered:

1. Deploy and verify the central schema and application update.
2. Verify the supported Agent version on Malaysia, Hong Kong, and Japan.
3. Commit the Hong Kong and Japan standalone Agents one at a time.
4. Wait until each reports Agent `active`, fresh cache, successful Auth/Stats, and a successful central probe.
5. Enable `selectable` for `hk-prem` and `jp-prem` through the existing administrator control.
6. Recheck all three nodes immediately before changing the default.
7. Set `hk-prem` as the sole central `active` node.
8. Verify Hong Kong is default and all three nodes are selectable, healthy, and cache-synchronized.

Malaysia and Japan remain enabled, selectable, and available as manual fallbacks. Existing clients with an explicit saved node retain that choice; Hong Kong becomes the default for new or unselected clients.

## Failure Handling and Rollback

- If Hong Kong commit fails, run the existing standalone-node rollback and leave it closed.
- If Japan commit fails, roll Japan back independently; do not change the healthy Malaysia/Hong Kong state.
- If Hong Kong becomes unhealthy before the default switch, do not change the default.
- If it fails after the switch, restore Malaysia as default before investigating Hong Kong.
- Application deployment uses the existing backup and atomic replacement flow.
- Rolling back the application across the domain-table migration requires a schema rollback that merges node rows with `MIN(300, SUM(observed_seconds))`; replacing only `control.py` is not a valid rollback.
- The new traffic sidecar can be ignored by the previous application without altering canonical quota totals.

## Verification

Automated checks must cover:

- migration of old domain rows to unknown-node rows and repeatable initialization;
- two nodes reporting the same account, bucket, and hostname as separate rows;
- the existing global domain capacity limit across nodes;
- traffic aggregate totals matching the sum of tagged and unknown provenance rows;
- unchanged quota and 2.2x Malaysia billing behavior;
- quiet Android and Windows Profile refresh, single-flight concurrency, ordinary-error fallback, and non-fallback HTTP 426 handling;
- numeric client-version comparisons and disabled Auth snapshots for under-minimum Android/Windows devices;
- node readiness rejection for an unsupported Agent version;
- structured current connections retaining duplicate hostnames from different nodes;
- HTML escaping and four-column empty states in the administrator tables;
- download page references to Android and Windows 0.2.3 and their checksums;
- existing central self-test and migration validator.

Production acceptance requires:

- Android and Windows 0.2.3 page links, displayed versions, Range requests, and SHA-256 sidecars return valid responses;
- `hk-prem` is default, healthy, selectable, and cache-synchronized;
- `my-prem` and `jp-prem` remain healthy and selectable;
- a disposable dedicated account can register, claim/login, obtain each line, establish a real tunnel through each of the three nodes, resolve DNS, reach an external HTTPS endpoint, and produce node-labeled current connection, domain, and hourly traffic rows;
- account quota totals remain consistent before and after deployment.
- simulated unsupported-version, expired, disabled, quota-exhausted, reconnect, and rollback paths behave as specified.

## Non-goals

- Do not change Agent wire payloads.
- Do not infer historical nodes from `devices.last_node_id` or the current default.
- Do not force existing clients away from a manually selected node.
- Do not add a new audit/event page or a release-management service.
- Do not change node pricing or traffic multipliers.
- Do not estimate monthly account usage from local Core counters.
- Do not enable a disruptive 0.2.3 minimum-version cutoff before active-device adoption has been inspected.
