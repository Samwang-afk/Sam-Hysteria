# Hong Kong Default Node, Audit Provenance, and Download Release Design

Date: 2026-08-27  
Status: Approved for implementation

## Objective

Deliver three linked production changes:

1. Make `hk-prem` the default node after it passes the existing health gates.
2. Publish the already-built Windows 0.2.2 client on the public download page.
3. Preserve and display the source node for current connections, domain observations, and hourly traffic audit data.

Existing quota calculation, traffic multipliers, account totals, and explicit client node selections must remain unchanged.

## Current State

- `my-prem` is the healthy default and remains selectable.
- `hk-prem` is switched to HTTP Auth but its Agent is still in `shadow` mode. It is closed centrally and cannot safely become default yet.
- Windows 0.2.2 and its SHA-256 file are already present on the download server. The public page still renders 0.2.1 because the running `sam-control` uses older page code.
- Signed node requests already carry a verified `node_id`. The central service drops that identity when writing domain and aggregate traffic records.
- Historical domain and traffic rows cannot be attributed reliably to a node.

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

### Public download page

Deploy the current Windows 0.2.2 page code and restart `sam-control`; the binary does not need to be rebuilt or uploaded again.

The central installer check must verify that the live page contains both the configured Windows artifact name and its displayed version. This keeps the static artifact and generated page from drifting again without adding a separate release service.

### Hong Kong default transition

The production sequence is intentionally ordered:

1. Deploy and verify the central schema and application update.
2. Run `sam-standalone-node-agentctl commit` on Hong Kong.
3. Wait until Hong Kong reports Agent `active`, fresh cache, successful Auth/Stats, and a successful central probe.
4. Enable `selectable` for `hk-prem` through the existing administrator control.
5. Recheck health immediately before changing the default.
6. Set `hk-prem` as the sole central `active` node.
7. Verify Hong Kong is default and both Hong Kong and Malaysia are selectable and cache-synchronized.

Malaysia remains enabled, selectable, and available as a manual fallback. Existing clients with an explicit saved node retain that choice; Hong Kong becomes the default for new or unselected clients.

## Failure Handling and Rollback

- If Hong Kong commit fails, run the existing standalone-node rollback and leave it closed.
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
- structured current connections retaining duplicate hostnames from different nodes;
- HTML escaping and four-column empty states in the administrator tables;
- download page references to Windows 0.2.2 and its checksum;
- existing central self-test and migration validator.

Production acceptance requires:

- Windows 0.2.2 page link and displayed version return HTTP 200;
- the remote Windows SHA-256 remains `1c7720680e512d06c939cbf98e1e02aba9a49671cf08788296ac9d40f992c82d`;
- `hk-prem` is default, healthy, selectable, and cache-synchronized;
- `my-prem` remains healthy and selectable;
- a dedicated test account can connect through Hong Kong and produce node-labeled current connection, domain, and hourly traffic rows;
- account quota totals remain consistent before and after deployment.

## Non-goals

- Do not change Agent wire payloads.
- Do not infer historical nodes from `devices.last_node_id` or the current default.
- Do not force existing clients away from a manually selected node.
- Do not add a new audit/event page or a release-management service.
- Do not change node pricing or traffic multipliers.
