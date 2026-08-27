# Sam Hysteria Project Handoff — 2026-08-27

## Scope and source

This handoff covers the central control plane, three Hysteria 2 nodes, Android
and Windows clients, administrator workflow, public download site, and public
status page. All operational times and billing periods use UTC+8. No password,
private key, device credential, session token, or private endpoint is recorded
here.

- Canonical branch: `codex/unified-mainline-20260827`.
- Release source baseline: `68bab6c` (`compat_proxy.py` expansion fix). This
  handoff is the only documentation change after that baseline.
- Publish only the dedicated branch. Do not merge, rebase, force-push, or push
  this release to `origin/main`.
- The original WIP worktree remains historical and must not be released.

Important release commits include:

- `48985af`: dynamic node billing controls;
- `cb8998a`: Android 0.2.4;
- `2a48f4f`: Windows 0.2.4;
- `2dd5be0`: validated release manifest;
- `357df71`: preservation of custom activation quotas during migration;
- `0cadfaa`: public 0.2.4 client release;
- `68bab6c`: compatibility proxy support for expanded Auth status.

## Production state

### Central control plane

- `sam-control.service` is active after the final cache-clearing restart.
- `install-central.sh --check` passes. Existing nginx HTTP/2 deprecation
  warnings remain non-fatal; nginx configuration validation succeeds.
- SQLite `PRAGMA quick_check` returns `ok`.
- The pre-upgrade backup is
  `/var/backups/sam-control/20260827T045942Z`.
- Migration completed without changing existing account, quota, device, usage,
  domain, or activation-code data.
- Android and Windows minimum-version gates remain `off`; release metadata is
  available without forcing old clients to upgrade.
- Public API, administrator login, download manifest, and status JSON return
  HTTP 200.

### Three-node topology

| Node | Display name | Line | Default | Selectable | Health | Billing |
| --- | --- | --- | ---: | ---: | --- | ---: |
| `hk-prem` | `Kowloon,HongKong` | HKB 香港宽频 | yes | yes | `ok` | 1.0× |
| `jp-prem` | `Osaka,Japan` | SoftBank 普通线路 | no | yes | `ok` | 1.0× |
| `my-prem` | `Kumpur,Malaysia` | CN2 GIA 高速跨国专线 | no | yes | `ok` | 4.3× |

Hong Kong is the sole default. All three nodes are available, selectable,
cache-synchronized, and use Agent 0.2.0. Malaysia's versioned 4.3× rate became
effective at 2026-08-27 13:55:30 UTC+8 and was first applied by a signed empty
traffic sample at 13:55:41. The node was drained and isolated before the
boundary, then reopened only after the new rate was locked and its probe had
recovered. Historical 2.2× traffic was not recalculated.

Malaysia's legacy compatibility service was atomically hotfixed from
`68bab6c`; its deployed source SHA-256 is
`148F5AD76CAA3384F0168FDEDE771085D63CC8D9F9460F9C458C98FD96E17957`.
The service is active with no restart loop.

## Production end-to-end acceptance

A disposable account exercised the real public workflow:

1. one-time activation as Android;
2. v2 session upgrade and initial password claim;
3. independent Windows device login with account identity and password;
4. node directory and per-node configuration for HK, JP, and MY;
5. three real Hysteria 2 clients, DNS, HTTPS, and bounded download traffic;
6. signed node traffic and domain-event ingestion;
7. client profile, administrator overview/detail, hourly usage, domain
   provenance, and multiplier arithmetic checks;
8. account disable, all-node disabled-revision confirmation, and real
   credential rejection;
9. permanent deletion through the production safety function, cascade checks,
   and a central process restart to clear the in-memory connection view.

Fresh device credentials are distributed by the Agent's normal 30-second
snapshot cycle. The acceptance client therefore retried Auth 404 only during
that bounded propagation window. This matches the long-running sing-box client
model and did not require a production service or client change.

### Exact billing evidence

| Node | Raw bytes | Multiplier tenths | Charged decibytes |
| --- | ---: | ---: | ---: |
| Hong Kong | 93,878 | 10 | 938,780 |
| Japan | 93,870 | 10 | 938,700 |
| Malaysia | 96,457 | 43 | 4,147,651 |
| **Total** | **284,205** | — | **6,025,131** |

The canonical raw total equals the sum of the three node-labelled rows. Stored
charged usage exactly equals `HK×10 + JP×10 + MY×43`. The client profile
reported 602,513 used bytes (`charged_decibytes // 10`). Administrator hourly
and domain views contained all three source node IDs and no unlabelled usage.

Sanitized evidence:

`D:\codex-build\sam-e2e\production-evidence-0.2.4-final.json`

SHA-256:
`99FF963E54902F86255B79B56A79A78B44512C8F04218DF2F22656BAEA4FDD65`.

The disposable account and its devices, sessions, activation row, monthly and
hourly usage, node usage, domain observations, and migration rows were deleted.
The final production evidence records `permanentDeletionConfirmed=true`, a
successful database quick check, an active control service, and zero `e2e_`
accounts after the control-service restart cleared its runtime cache.

## Client release 0.2.4

| Package | Size | SHA-256 |
| --- | ---: | --- |
| Android `Sam-Hysteria-0.2.4-arm64.apk` | 76,199,792 B | `7DB56F282EABE10671992A106EE9C39A7C8732B5B175595C46BC257915DDB0E2` |
| Android source ZIP | 24,702,015 B | `35C49054566403ABB2422C5915ABFE49CDB57186DCADB59020BAECCFAB69F175` |
| Windows `Sam-Hysteria2-Windows-0.2.4-x64-setup.exe` | 14,821,531 B | `E0607D95D270371BAA80A9DE0786B5F97718A026C41EAF6DC41681DBED4F29DA` |
| macOS `Sam-Hysteria2-macOS-0.1.2-universal.dmg` | 48,778,681 B | `A9A315A9269E7337AE8F25CB05C68875814D3AE4051C063506C9CF3E219DF2C7` |

The public `release.json` publishes Android and Windows 0.2.4, minimum
supported 0.2.3, and `mandatory=false`. Full downloads, byte-range responses,
sizes, and hashes were verified. Android versionCode is 10 and its APK signer
matches 0.2.3.

- Android: 24 JVM tests, lint, release build, and APK v2 signature verification
  passed.
- Windows: 33 Rust tests, 2 frontend tests, formatting, frontend build, and
  NSIS packaging passed.
- Backend: control, compatibility proxy, migration validator, installers, and
  database checks passed.

The Windows package is not Authenticode-signed and may trigger SmartScreen.
There was no spare Android emulator/ADB device for an instrumentation TUN run,
and the build host's active VPN route was not disrupted for a clean-profile
Windows installer run. Production Hysteria data-plane acceptance covers the
shared Auth, node, accounting, and audit paths; those two device-specific smoke
tests remain operator checks, not hidden automated results.

The proposed extra emphasis for the line-switch button and the Android drawer
auto-scroll change were explicitly cancelled and are not part of 0.2.4.

## Public status and operations

- `https://samutcheck.pro/status.json` reports the Auth API and all three VPN
  nodes operational after final cleanup.
- The status frontend still shares the central host. Moving it to an
  independent status-only server remains an operational improvement.
- Rotate every SSH and administrator credential that appeared in chat.
- Add Windows Authenticode signing when a signing certificate is available.
- Keep minimum-version gates off until a forced upgrade is explicitly approved.

## Release gates

The branch may be pushed and tagged only while all of the following remain
true:

- canonical worktree is clean and final independent audit has no P0/P1;
- three nodes are healthy/selectable and Hong Kong is the sole default;
- rates are HK 1.0×, JP 1.0×, MY 4.3× with first-applied evidence;
- central integrity, backup, installer, and public endpoints pass;
- public package hashes and Range downloads pass;
- three-node raw/charged arithmetic and node-labelled traffic/domain evidence
  match exactly;
- no disposable account or secret-bearing test file remains in production;
- push target is only `origin/codex/unified-mainline-20260827`.
