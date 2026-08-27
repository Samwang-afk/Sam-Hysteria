# Sam Hysteria Project Handoff — 2026-08-27

## Purpose

This is the release handoff for the VPN control plane, three data-plane nodes,
Android and Windows clients, administrator workflow, download site, and public
status page. Times and billing periods use UTC+8. No password, private key,
device credential, session token, or private node endpoint is recorded here.

## Canonical Source

| Area | Canonical source | Verified state |
| --- | --- | --- |
| Control plane, node agents, clients, docs | `codex/unified-mainline-20260827` | Clean at `42b27f1` before this report update |
| Public status site | Separate `sites/sams-system-status` repository | Clean `main` at `c88429e`; generated `dist/` is ignored |
| Historical WIP | Original `codex/admin-dashboard` worktree | Preserved and dirty; never release from it |

The parent repository's `origin/main` has unrelated history. Publish only
`origin/codex/unified-mainline-20260827`; do not merge, rebase, force-push, or
target `main`. The status repository remains separate.

Relevant release-hardening commits include:

- `bde6ec6` / `a962628`: Android and Windows account-usage refresh;
- `a80a4e0`: node-labelled traffic and domain audit;
- `4c0fd5d`: line selector design alignment;
- `78e9bbc` / `a67fcde`: client account refresh and Windows enforcement;
- `ec47dfa` / `1872ed3`: active-node completeness and audit fail-closed;
- `f5d0133` / `44a5f67`: central upgrade and migration fail-stop;
- `d791dff`: probe self-test fixture repair;
- `8cec6d8` / `95a67d8` / `ed2ced3`: service-owned SQLite access,
  staged migration validation, and backup privilege drop;
- `42b27f1`: service-owned legacy-node SQLite sidecars during rollback checks.

## Production State

### Central control plane

- `sam-control.service` is active.
- The public API, administrator login page, and download page each return HTTP
  `200`.
- `/usr/local/lib/sam-control/install-central.sh --check` passes. Nginx emits
  deprecation warnings for its existing HTTP/2 syntax, but configuration
  validation succeeds.
- SQLite `PRAGMA quick_check` returns `ok`; the state directory is
  `sam-control:sam-control` mode `0700` and `control.db` is mode `0600`.
- The backup timer is active. A real systemd backup completed with
  `Result=success`, and `/usr/local/sbin/sam-control-backup --check` passed for
  `/var/backups/sam-control/20260827T034449Z`.
- Android and Windows minimum-version gates are explicitly `off`. Version
  metadata is published, but old clients are not currently forced to update.
- Administrator credential verification succeeds directly and through the
  public login route (`303` to `/admin/`). Repeated failed attempts triggered
  the intended 15-minute per-source limiter during testing; restarting the
  service cleared only this in-memory limiter.

### Three-node topology

| Node | Display name | Line | Default | Selectable | Health/cache | Billing |
| --- | --- | --- | ---: | ---: | --- | ---: |
| `hk-prem` | `Kowloon,HongKong` | HKB Hong Kong Broadband | yes | yes | `ok` / `ok` | 1.0× |
| `jp-prem` | `Osaka,Japan` | SoftBank standard line | no | yes | `ok` / `ok` | 1.0× |
| `my-prem` | `Kumpur,Malaysia` | CN2 GIA premium line | no | yes | `ok` / `ok` | 2.2× |

The public node API contains exactly these three nodes, Hong Kong is the sole
active default, and all three are healthy, selectable, and cache-synchronized.
Direct node status checks show active Auth caches and zero pending events.

Hong Kong and Japan use committed standalone HTTP Auth agents. Malaysia uses
the original migration controller; its installed controller was atomically
updated with the `42b27f1` service-user SQLite fix and passed shell syntax and
live WAL-sidecar ownership checks. No service restart was needed.

## End-to-End User Simulation

A disposable account was exercised and then removed:

1. one-time activation and v2 session upgrade;
2. initial password claim;
3. second-device account/password login with an independent device credential;
4. Auth-cache synchronization on all three nodes;
5. a real Hysteria 2 tunnel through Hong Kong, Japan, and Malaysia;
6. DNS resolution and external HTTPS traffic through each tunnel;
7. profile, node-directory, current-connection, traffic, and domain-audit
   refreshes;
8. account disable, all-node disabled-revision confirmation, real tunnel
   rejection, permanent deletion, and cascade verification.

After disable, the real client failed Auth and could not open its local SOCKS
listener. The account was deleted only after every enabled node confirmed the
disabled revision. The account, its two devices, monthly/hourly/node traffic,
sessions, and domain rows were confirmed absent afterward. All three nodes then
applied the resulting Auth revision.

### Exact billing evidence

| Node | Raw bytes | Multiplier tenths | Charged decibytes |
| --- | ---: | ---: | ---: |
| Hong Kong | 2,139,652 | 10 | 21,396,520 |
| Japan | 2,133,051 | 10 | 21,330,510 |
| Malaysia | 2,133,000 | 22 | 46,926,000 |
| **Total** | **6,405,703** | — | **89,653,030** |

The monthly raw total equals the sum of the three node rows. The stored charged
total exactly equals the formula above, and the client profile reports
`8,965,303` used bytes (`charged_decibytes // 10`). Domain observations include
non-empty source IDs for all three nodes; the administrator current-connection
view also returned simultaneous Hong Kong, Japan, and Malaysia rows during the
test.

Sanitized evidence is stored outside the repository at:

`D:\codex-build\sam-production-delivery-0.2.3-20260827-final\production-evidence.json`

SHA-256:
`25996E0CA89415D22A2E85CCD4279B2012D6C8E9BBED37B61064EB3D6466CAF6`.
The secret-bearing remote simulation state and temporary clients were deleted
after this evidence was copied. The disposable account is not present in
production.

## Client Release 0.2.3

### Public packages

| Package | Size | SHA-256 | Public verification |
| --- | ---: | --- | --- |
| Android `Sam-Hysteria-0.2.3-arm64.apk` | 76,183,408 B | `0EF4A1D14285EDBA9D32580F0D49FE90AE6CAAE50072D9096DBC951BE4AD105C` | HTTP 200, Range 206/1 B, sidecar match |
| Android `Sam-Hysteria-0.2.3-source.zip` | 22,690,307 B | `2D64DF6E6BB5AB0CF8BA966F62113F3AB97E6831BE570EE79D75CBD166AA0448` | HTTP 200, Range 206/1 B, sidecar match |
| Windows `Sam-Hysteria2-Windows-0.2.3-x64-setup.exe` | 14,792,261 B | `DA15E7175AAEF09FEE5566D345E32C9CF52857408786C32BB04646D3DAAB5094` | HTTP 200, Range 206/1 B, sidecar match |
| macOS `Sam-Hysteria2-macOS-0.1.2-universal.dmg` | 48,778,681 B | `A9A315A9269E7337AE8F25CB05C68875814D3AE4051C063506C9CF3E219DF2C7` | HTTP 200, Range 206/1 B, sidecar match |

The public download page shows Android and Windows `0.2.3`; ordinary users can
download both now. Android passed 19 tests/lint/release build and APK v2
signature verification. Windows passed 28 Rust tests, formatting, frontend
build, and NSIS packaging during the release build. The Windows binary remains
unsigned and can trigger SmartScreen. macOS remains at `0.1.2`.

### Delivery bundle

`D:\codex-build\sam-production-delivery-0.2.3-20260827-final`

| File | SHA-256 |
| --- | --- |
| `backend-source.zip` (contains `backend/` and `server/`) | `5CE11B5031104DBE256EE7F5BA0CC346DE34DE6084716F9290B2BF1F09F55C10` |
| `status-source.zip` | `F61D3A42AB3DE544B66B242CC0BDEFEA67E3FD3A269F056FD5AE8F7F4C6B675B` |
| `status-dist.zip` | `91D12F7D566B1A3E808432C9DAB2EAB7C0A0964EB18EB965579A28F17A9AC5B6` |
| `production-evidence.json` | `25996E0CA89415D22A2E85CCD4279B2012D6C8E9BBED37B61064EB3D6466CAF6` |

The source archive contains LF shell files, the `42b27f1` SQLite fix, all ten
shell scripts pass syntax checks, `install-central.sh --self-test` passes, and
the control, probe, migration validator, node agent, and compatibility proxy
self-tests pass from the extracted archive. Build and verification work stays
on `D:`; the local `C:` drive has limited free space.

## Public Status

- `https://samutcheck.pro/` is live and reads sanitized status data.
- All three VPN nodes and central Auth currently report operational.
- The status frontend remains on the central server. A central-host failure can
  therefore remove both the service and its public status page.
- Independent mainland-China and overseas probes and an out-of-band alert
  channel are still operations improvements, not release dependencies.

## Deliberately Not Shipped in 0.2.3

The proposed “unclaimed account, any new device, username-only first step” is
not part of this release. The selected interaction is being specified as:

1. require the exact full `name#tag` identity;
2. return only a set-initial-password step for an unclaimed account;
3. do not expose quota, nodes, profile, session, or VPN credentials before the
   password is atomically set;
4. require identity plus password for every later login.

This still permits the first person who guesses an unclaimed identity to claim
it. It must not be implemented or released until that residual takeover risk
and the detailed design are explicitly approved.

## Remaining Operational Actions

1. Push the clean source only to
   `origin/codex/unified-mainline-20260827`; never target `origin/main`.
2. After the final source audit, create the annotated release tag
   `clients-v0.2.3` on the exact pushed release commit and verify the remote tag
   target. This tag does not invoke the current macOS-only workflow.
3. Rotate every SSH and administrator password that appeared in chat. Remove or
   secure stale root-only initial credential files after the replacement
   credentials are recorded safely.
4. Keep Android and Windows minimum-version gates `off` until forced upgrade is
   explicitly requested and both current public packages have been tested on
   the intended real devices.
5. Add Windows Authenticode signing and move the public status frontend to an
   independent host when those operational investments are available.

## Release Gates

The 0.2.3 source may be tagged only while all of these remain true:

- canonical worktree clean and all final audits have no P0/P1;
- three public nodes `ok`, selectable, cache-synchronized, and Hong Kong is the
  sole default;
- central DB integrity, ownership, backup, installer, and public endpoints pass;
- public Android/Windows packages, hashes, and Range downloads pass;
- exact raw-versus-charged billing and node-labelled traffic/domain evidence is
  preserved;
- disposable accounts and secret test files are absent;
- branch push target is the dedicated unified branch, never `main`.
