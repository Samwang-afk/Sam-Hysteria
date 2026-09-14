# Sam Hysteria Project Handoff — 2026-09-05 Pre-refactor Baseline

> Snapshot time: 2026-09-05 21:24 UTC+8. This refresh supersedes the
> 2026-08-27 production claims in the previous revision of this file. Historical
> release evidence is retained below, but anything marked historical must not be
> treated as a current runtime check.

## Executive status

- Production is serving traffic. Maintenance is off, the public status page is
  `operational`, and all five registered nodes currently report healthy Auth
  and synchronized caches.
- `hk-prem` remains the sole default node.
- The normal Hiddify/Shadowrocket subscription currently contains four nodes in
  this order: `hk-prem`, `my-prem`, `jp-prem`, `fallback`.
- `hk_game` (`HK Game Optimised`) is installed, centrally registered, probed,
  and healthy, but it is currently `selectable=false`; it is not in customer
  subscriptions.
- Production publishes Windows and Android 0.2.7 as optional upgrades. The
  macOS 0.2.7 DMG is downloadable but is not represented in `release.json`.
- Do not begin a schema or control-plane rewrite until the P0 pre-refactor gates
  in this document are closed. The deployed `control.py` and `probe.py` do not
  match the canonical worktree, and the deployed control self-test currently
  fails.

No password, private key, node key, device credential, activation code, session
token, probe credential, or administrator step-up secret belongs in this file.

## Source of truth and repository state

The intended canonical repository is:

```text
C:\Users\wangm\Documents\ChatGPT\sam-unified-mainline-20260827
```

- Branch: `codex/android-0.2.6-manrope`.
- HEAD before this handoff edit: `44a1fce` (`docs: describe the 0.2.7 client updates`).
- Remote tracking branch was aligned and the worktree was clean before this
  handoff edit.
- The branch name is stale: it still says Android 0.2.6 although the tree and
  public releases are 0.2.7. Create a new `codex/...` branch for the major
  refactor after production/source reconciliation; do not rename or force-push
  the existing published branch in place.
- Do not deploy from
  `C:\Users\wangm\Documents\ChatGPT\Sam‘s Private Shadowsocks`. That older
  workspace contains stale backend and Node Agent files. It caused the initial
  `hk_game` Auth snapshot failure because its Agent rejected the production
  `auth_revision` field.

### Deployed/source hash comparison

| Component | Production SHA-256 | Canonical SHA-256 | Match |
| --- | --- | --- | --- |
| `backend/control.py` | `ddf00c597f60d33876a1c1a9f18f8072756facef0a85aad770bd9b9563ea92cf` | `5bb70caf4a8c74c4ba830e3b1c9b20d0da3cf9b688c79395376cd138c560ff3c` | no |
| `backend/probe.py` | `bdb0a09ac11b6c4f62c7f771267eab167e28260eb1b50ed47e11e51ceb21c3ce` | `f17c9e2ffef6369a4400fc4712794ffc1450b755d6cb52300f0bf30ae222426b` | no |
| `server/node_agent.py` | `d9158be96fb5e8ce5cb8aa1f25af720bf05067ffc6098fd88a3b4f5ec4721c0a` | `d9158be96fb5e8ce5cb8aa1f25af720bf05067ffc6098fd88a3b4f5ec4721c0a` | yes |

The deployed central files are therefore part of the current production source
of truth until their diff is reviewed and committed. A clean canonical Git tree
does not prove that it can reproduce production.

## Runtime architecture

```mermaid
flowchart LR
    C[Official client or Hiddify/Shadowrocket]
    A[Central control plane]
    N[Selected Hysteria 2 node]
    G[Local Node Agent]
    P[Central end-to-end probe]

    C -->|register, login, profile, node directory, subscription| A
    C -->|direct QUIC/UDP data plane| N
    N -->|localhost HTTP Auth and Stats| G
    G -->|HMAC-signed snapshots, heartbeat, usage, domains| A
    P -->|real HY2 Auth, TLS and HTTPS egress check| N
```

The central server is a control plane, not a relay. Customer traffic goes
directly from the client to the selected node. A central outage can prevent new
login/profile refreshes while an already-running node may continue from its
fresh local Auth cache. It does not transparently relay or fail over existing
QUIC sessions.

### Public contracts

- `POST /v1/activate`: legacy activation and 0.2.7 account registration.
- `GET /v1/sub/<credential>`: Hiddify/Shadowrocket subscription. Query handling
  includes the existing Base64 format and one-node automatic mode.
- `/api/v2/session/*`: account/password sessions.
- `GET /api/v2/profile`: account, quota and default connection profile.
- `GET /api/v2/nodes`: authenticated node directory.
- `POST /api/v2/nodes/config`: revalidates node availability and returns the
  selected connection profile.
- `/api/v2/status/auth`: redacted node/Auth status; contains no connection
  credential.

### Internal contracts

- Nodes authenticate to the central service with a root-protected per-node key
  and HMAC-SHA256 over node ID, instance ID, sequence, method, path, timestamp,
  and body.
- The central service sends versioned Auth snapshots. Current production
  snapshots may include `auth_revision`; every Agent deployed during the
  refactor must accept the current schema before the central producer changes.
- Node traffic events are idempotent by `(node_id, instance_id, sequence)`.
- Hysteria listens on UDP 17744. Customer nodes normally expose UDP
  17729–17749 through nftables port hopping to 17744.
- A node is customer-selectable only after Agent freshness, matching config
  version, Stats reporting, and the real central HY2 probe pass the shared
  availability gate.

## Current production inventory

All operational timestamps and billing periods use `Asia/Shanghai` / UTC+8.

### Central services

| Service | Enabled | Current state | Purpose |
| --- | ---: | --- | --- |
| `sam-control.service` | yes | active | API, Auth, accounts, subscriptions and admin |
| `sam-probe.timer` | yes | active | real Hysteria/TLS/egress probes |
| `sam-node-agent.service` | yes | active | local fallback-node Agent on the central host |
| `nginx.service` | yes | active | public TLS reverse proxy and downloads |
| `samutcheck-monitor.timer` | yes | active | public status document collector |

The public Auth status currently reports maintenance off and all five nodes as
`status=ok`, `cache_sync=ok`.

### Node topology

| Node ID | Display name | Configured host/SNI | Priority | Default | Selectable | Health | Effective billing |
| --- | --- | --- | ---: | ---: | ---: | --- | ---: |
| `my-prem` | `Kumpur,Malaysia` | `hy2.localhost.gs.cn` | 10 | no | yes | `ok` | 4.3× |
| `hk-prem` | `Kowloon,HongKong` | `retard.asia` | 20 | yes | yes | `ok` | 1.0× |
| `hk_game` | `HK Game Optimised` | `221-128-248-74.sslip.io` | 25 | no | **no** | `ok` | 1.0× |
| `jp-prem` | `Osaka,Japan` | `teineki.com` | 30 | no | yes | `ok` | 1.0× |
| `fallback` | `Los Angeles,CA` | `samutcheck.pro` | 900 | no | yes | `ok` | 1.0× |

Important differences from the 2026-08-27 handoff:

- `fallback` is now customer-selectable and is present in normal subscriptions.
- `hk_game` is the fifth registered/probed node but is currently closed to
  customers.
- Subscription output is currently four nodes, not three and not five. The
  active default is emitted first, followed by the remaining eligible nodes.
- The one-node automatic subscription mode means “refresh subscription, obtain
  the first healthy/default candidate, then reconnect.” It is not seamless
  session failover and not a central relay.

### `hk_game` deployment details

The node was installed on 2026-09-05 without changing or releasing any client.

- Hysteria service: `hysteria-hk_game-test.service`.
- Port hopping: `hysteria-hk_game-test-port-hopping.service`.
- Node Agent: `sam-node-agent.service`.
- Live Hysteria config: `/etc/hysteria-hk_game-test/config.yaml`.
- Agent config and protected key material: `/etc/sam-node-agent/`.
- Certificate lineage:
  `/etc/letsencrypt/live/221-128-248-74.sslip.io/`.
- Current certificate expiry: 2026-12-04; `certbot.timer` is enabled and active.
- The port-hopping rule and central probe both recorded real UDP traffic.
- The Agent is committed in active HTTP-Auth mode with a fresh central cache.

`sslip.io` is a third-party DNS dependency. Before treating this as a durable
production node, replace it with an owned hostname, issue a matching certificate,
update central host/SNI atomically, and rerun the real probe. Do not work around
this by enabling insecure TLS in clients.

The public status page now exposes `hk_game` as `Kuai Tsing HKT Node`, sourced
from the redacted central Auth status. Monitoring began at 2026-09-05 22:48
UTC+8; the public page now contains nine components without exposing node keys
or private Auth errors.

## Identity, registration and device lifecycle

0.2.7 has two explicit unauthenticated paths:

1. **Create account:** activation code + account name + user-selected
   four-character tag + password of at least eight characters.
2. **Existing account login:** account name + tag + password.

`POST /v1/activate` remains the registration boundary. Registration validates
the requested identity, hashes the password, creates the account/device/session,
and consumes the activation code in one SQLite transaction. Repeating the same
request after a lost response must be idempotent; changing identity fields must
not reuse the consumed code.

Legacy activation requests without the new fields remain compatible. For a
legacy account that must enter the new account model, the administrator cleanup
flow revokes its devices and sessions, clears its password, and creates a
one-time code bound to that retained account/tag. Quota, expiry, usage and audit
history are preserved. The bound code must not be usable to create a different
account.

Each device has its own credential. Official clients store session/device
secrets in platform-protected storage; they must not appear in logs, exported
configuration, public subscription metadata, or this repository.

## Billing, quotas and audit data

- Raw upload/download counters are retained per node.
- Charged usage is stored in decibytes and resolved from the versioned node rate
  effective at the sample timestamp.
- Current effective rates are HK 1.0×, JP 1.0×, MY 4.3×, fallback 1.0× and
  `hk_game` 1.0×.
- Historical 2.2× Malaysia traffic is not recalculated after the 4.3× rate took
  effect.
- The effective-rate source of truth is `node_usage_rates`. Production currently
  has a stale legacy/cache value of 2.2× in
  `nodes.usage_multiplier_tenths` for `my-prem`, while
  `node_usage_rate(...)` and subscription labels correctly resolve 4.3×. A
  refactor must remove or formally define this duplication; it must not switch
  billing back to the stale column.
- Admin usage and domain views retain the source `node_id`; observations from
  different nodes are not merged without provenance.
- Domain observation records hostname, time bucket/duration and node identity.
  It does not perform TLS content decryption and does not reveal page contents.

Read-only migration baseline at the snapshot time:

| Table | Rows |
| --- | ---: |
| `accounts` | 20 |
| `devices` | 28 |
| `activation_codes` | 28 |
| `account_sessions` | 12 |
| `migration_codes` | 3 |
| `nodes` | 5 |
| `node_events` | 176 |
| `node_usage_rates` | 4 |
| `usage_hourly` | 137 |
| `usage_hourly_nodes` | 162 |
| `usage_monthly` | 16 |
| `domain_observations` | 10,972 |

These counts are a point-in-time migration checksum, not product metrics. They
will naturally change while production remains writable.

## Current client release baseline

`release.json` was published at `2026-08-30T12:43:23Z` and currently advertises
Windows and Android 0.2.7, `minimumSupported=0.2.3`, `mandatory=false`.

| Package | Size | SHA-256 | Delivery state |
| --- | ---: | --- | --- |
| `Sam-Hysteria-0.2.7-arm64.apk` | 76,199,744 B | `9f6ce45bbffd7879950ae2540542c09d770bc904b0ec2a15efb7b183775b45d6` | stable Android release and manifest |
| `Sam-Hysteria-0.2.7-source.zip` | 24,704,046 B | `67339c3a04e767a524a45a6f1b616e7e2581697ebb2317289f2591484f01b7c1` | public source artifact |
| `Sam-Hysteria2-Windows-0.2.7-x64-setup.exe` | 15,049,272 B | `1d701fbd5d8e3e94e0c41fe01fbc3df78bce6979be0965eed4aad8aa297285b1` | pre-release and manifest |
| `Sam-Hysteria2-macOS-0.2.7-universal.dmg` | 49,675,129 B | `f36e832b4c24ea398ccfce1579dc18bd9b00a4bb905a23b6bea46efb68c2f702` | downloadable pre-release; not in manifest |

All four public files returned HTTP 200 and advertised byte-range support during
this refresh. Their published sidecars match the hashes above. Full artifact
re-download hashing and real-device runtime tests were not repeated during this
documentation-only refresh.

0.2.7 behavior relevant to the refactor:

- Android: activation-backed account registration and one automatic VPN Core
  recovery attempt after an unexpected exit; a failed recovery must leave a
  usable stopped UI.
- Windows: activation-backed account registration; existing Rule/Global and
  system-TUN behavior must not regress.
- macOS: shared account/registration UI and system HTTP/HTTPS/SOCKS proxy. Apps
  that ignore the system proxy and UDP traffic are not tunneled.
- Windows is not Authenticode-signed.
- macOS is ad-hoc signed and not Apple-notarized. The public guide uses Apple’s
  normal “Open Anyway” path and an app-scoped quarantine command; it must not
  recommend disabling Gatekeeper globally.
- Android remains arm64-v8a with `minSdk 24`; 0.2.7 is versionCode 13.

### Public URLs

- Download: `https://download.samutcheck.pro/`
- iOS/Hiddify/Shadowrocket: `https://download.samutcheck.pro/ios/`
- macOS guide: `https://download.samutcheck.pro/macos/`
- Status: `https://samutcheck.pro/`
- Administrator: `https://admin.samutcheck.pro/`
- GitHub releases: `https://github.com/Samwang-afk/Sam-Hysteria/releases`

## Verification performed for this refresh

Passed:

- public `release.json`, Auth status and `status.json` returned HTTP 200;
- public status is `operational` with 3 groups and 8 components;
- all five registered nodes report `status=ok` and `cache_sync=ok`;
- `hk-prem` is the sole default;
- the resolved subscription node set is exactly
  `hk-prem`, `my-prem`, `jp-prem`, `fallback`;
- the effective Malaysia rate resolves to 4.3× and the label ends in
  `4.3× 用量`;
- SQLite `integrity_check` returned `ok` and `foreign_key_check` returned zero
  errors;
- `probe.py --check` returned `check: OK`;
- central services and timers listed above are enabled and active;
- all current 0.2.7 download files and SHA-256 sidecars are reachable.

Failed or not repeated:

- The deployed `control.py self-test` fails at the administrator login
  rate-limit scenario (`control.py:10574`, expected HTTP 401). The failed test
  leaves test threads alive until interrupted. Online `sam-control.service`
  stayed active, but this is a real regression-gate failure.
- Canonical `control.py` and `probe.py` hashes do not match production.
- No full post-`hk_game` central backup was found. The newest verified full
  central backup directory is `/var/backups/sam-control/20260904T202856Z`, which
  predates the new node registration.
- Windows, Android and macOS real-device connection, DNS, egress-IP, MTU and
  reconnect tests were not rerun during this documentation refresh.

## P0 gates before the major refactor

Complete these in order. Do not combine them with the feature rewrite.

1. **Reconcile deployed source.** Copy the deployed `control.py` and `probe.py`
   into a private comparison area, diff them against `44a1fce`, identify every
   production-only change, then commit an audited canonical equivalent. Do not
   overwrite production with the current worktree merely because Git is clean.
2. **Restore a green control self-test.** Reproduce the admin rate-limit failure
   locally with the deployed source, fix the shared root cause, and verify the
   test process exits without orphaned threads.
3. **Create a post-node backup.** Back up `control.db`, `config.json`, master key,
   node-key directory and `probe.json` after quiescing the write window. Record
   hashes and prove the backup can initialize a staging instance.
4. **Freeze topology intent.** Record whether `fallback` should remain publicly
   selectable and whether `hk_game` should stay closed or enter subscriptions.
   The current live values are fallback open, `hk_game` closed.
5. **Replace third-party node DNS or accept it explicitly.** An owned hostname
   is required before `hk_game` can be considered a durable customer line.

Until these five gates pass, the safe refactor scope is local design, tests and
staging only.

## Contracts the refactor must preserve

- Never mutate or recalculate historical usage when changing a current rate.
- Resolve billable multipliers by sample time from versioned rate history.
- Preserve account IDs, tags, password hashes, quota, expiry, bonus traffic,
  device credentials, sessions, migration codes, node provenance and domain
  history through migrations.
- Keep migrations idempotent and validate both schema and data digests on a
  production backup before applying them live.
- Keep `hk-prem` as default unless a separate operator action changes it.
- Preserve each node’s `enabled`, `selectable`, `active` and drain state; do not
  infer one flag from another during migration.
- Preserve old activation/subscription compatibility while 0.2.3–0.2.6 remain
  supported.
- Preserve Base64 parity: Shadowrocket output must decode byte-for-byte to the
  plain subscription document.
- Preserve one-node auto mode semantics; do not describe it as transparent
  failover.
- Never publish a node until TLS/SNI, UDP/QUIC, HTTP Auth, Auth revision,
  config-version sync, Stats, egress probe and reconnect all pass.
- Keep client update gates optional until a mandatory upgrade is explicitly
  approved.
- Do not make insecure TLS a production fallback.
- Do not expose raw infrastructure details, keys, credentials or internal
  errors on the public status/download pages.

## Safe change and rollback sequence

### Before coding

1. Create a new `codex/...` branch from the reconciled canonical commit.
2. Capture the public release manifest, node/Auth status, table counts, database
   integrity results and current file hashes.
3. Produce and restore-test the new full backup.
4. Build a staging central service from that backup with external sending and
   customer node mutation disabled.
5. Add one disposable account/device and one non-customer test node to staging;
   remove both after acceptance.

### Deployment order

1. Ship backward-compatible central readers before new writers.
2. Upgrade Node Agents and confirm they accept both old and new snapshot shapes.
3. Apply the database migration once, then rerun it to prove idempotence.
4. Verify Auth cache freshness and real probes on every node.
5. Keep customer topology unchanged while backend acceptance runs.
6. Publish clients only after old clients and third-party subscriptions pass
   against the new backend.

### Rollback

- If no schema write occurred, restore the previous central code as one atomic
  unit and restart only the affected service.
- If schema or billing data changed, restore code, database, config and key
  references from the same backup generation. Do not mix a new database with an
  old Auth snapshot producer.
- Close a failing non-default node before disabling it. Drain and checkpoint its
  final usage before removal.
- After rollback, verify the default profile, normal subscription, Base64
  subscription, Auth snapshot, one real client session and node Stats before
  ending maintenance.

## Final acceptance gate for the future refactor

The refactor is deliverable only when all of these are current, not historical:

- canonical worktree is clean, pushed without force and hashes match deployed
  central/Agent/probe files;
- control, probe, Node Agent, migration validator and installers pass and exit
  cleanly;
- database integrity, foreign keys and pre/post migration data digests pass;
- all five registered nodes have the intended default/selectable state and all
  enabled nodes are healthy/cache-synchronized;
- real Hysteria probe passes TLS, Auth and HTTPS egress for every enabled node;
- current billing resolves HK/JP/fallback/`hk_game` at 1.0× and MY at the
  explicitly approved effective rate without changing history;
- normal and Base64 subscriptions contain exactly the approved nodes in the
  approved order, and auto mode contains exactly one eligible node;
- Android, Windows and macOS complete login/registration, connect, DNS, public
  egress-IP, large-transfer/MTU, disconnect and reconnect tests;
- Android unexpected-Core recovery is exercised on a real device;
- Windows Rule/Global, TUN cleanup, system proxy cleanup, installer upgrade and
  uninstall are exercised on a clean Windows 10/11 machine;
- macOS login persistence, proxy cleanup and Gatekeeper instructions are checked
  on Apple Silicon and Intel where available;
- published files, sidecars, full downloads and HTTP Range responses match;
- public pages and status JSON contain no credentials or private diagnostics;
- no disposable account, probe credential copy, staging directory or temporary
  deployment key remains.

## Operational paths and recovery material

Central host:

- Control config: `/etc/sam-control/config.json`.
- Database: `/var/lib/sam-control/control.db`.
- Node keys: `/etc/sam-control/node-keys/`.
- Probe config: `/etc/sam-control/probe.json`.
- Installed control: `/usr/local/lib/sam-control/control.py`.
- Installed probe: `/usr/local/lib/sam-control/probe.py`.
- Installed Agent: `/usr/local/lib/sam-node-agent/node_agent.py`.
- Latest located full central backup:
  `/var/backups/sam-control/20260904T202856Z`.
- Probe configuration backup created while adding `hk_game`:
  `/etc/sam-control/probe.json.bak-20260905210053`.

The older 0.2.5/0.2.6 backups remain useful historical checkpoints but do not
contain the current accounts, events or `hk_game` registration. Never restore
one directly over live production without a rehearsed data-forward plan.

## Security follow-up

SSH and administrator credentials have appeared in chat during operations.
Rotate them before or as the first isolated step of the major refactor. Rotation
must be separate from schema/code deployment so a failed application rollback
does not also roll credentials backward. Keep administrator step-up material and
node keys root-protected and out of shell history, Git, issue trackers and this
handoff.
