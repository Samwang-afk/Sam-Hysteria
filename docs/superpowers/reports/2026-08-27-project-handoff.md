# Sam Hysteria Project Handoff — 2026-08-27

## Purpose

This is the single execution thread for the VPN control plane, clients,
administrator workflow, public status page, and release work. It records
verified state, separates production facts from local work, and names the next
safe action. It contains no passwords, private node endpoints, or credentials.

## Canonical Source Layout

| Area | Canonical line | State |
| --- | --- | --- |
| VPN, backend, admin, clients | `codex/unified-mainline-20260827` | Clean integration branch based on deployed production line |
| Public status page | Separate repo `sites/sams-system-status`, `main` at `c88429e` | Deployed; 20 local commits ahead of its recorded origin |
| Client/UI work in progress | Original `codex/admin-dashboard` worktree | Preserved, dirty, not releaseable |

Local source locations:

- Unified parent worktree:
  `C:\Users\wangm\Documents\ChatGPT\sam-unified-mainline-20260827`
- Status repository:
  `C:\Users\wangm\Documents\ChatGPT\Sam‘s Private Shadowsocks\sites\sams-system-status`
- Preserved dirty worktree:
  `C:\Users\wangm\Documents\ChatGPT\Sam‘s Private Shadowsocks`

The status project remains a separate repository. Its history is referenced
here rather than flattened into the parent repository. The original parent
worktree has 14 modified tracked files and 6 untracked entries, including
uncommitted `0.2.2` work; do not build a production release from it.

The parent repository's `origin/main` has unrelated history and must not be
merged, rebased, or force-updated from this line. Publish the unified line only
as its own `origin/codex/unified-mainline-20260827` branch. The nested `sites`
repository and the private `.secrets/github-public` repository must never be
staged as ordinary parent-repository directories.

The unified branch contains the committed production merge through `525c2e7`
plus the line-selector reference alignment formerly at `2a62c75`. No
uncommitted file was copied or overwritten.

Some older specs retain historical `pending` or `not implemented` wording.
When they conflict with this handoff, verified commits and the latest
production audits recorded here take precedence.

## Verified Production State

### Control Plane and Nodes

- The central control service is active with zero observed restarts at the
  latest audit.
- The dedicated Hysteria 2 probe timer is active. It creates a real tunnel with
  a non-billable probe credential and requests a small HTTPS canary through it.
- Malaysia is `ok`, active, and selectable.
- Hong Kong and Japan are intentionally inactive and unselectable. Their
  `degraded` public state reflects shadow/closed operation, not an unexplained
  host outage.
- Node lists, manual selection, raw and charged traffic, the 2.2× data model,
  safe drain, standalone agents, and central lifecycle gates are implemented.
- Production evidence for the Malaysia gold presentation and the exact 2.2×
  effective/locked timestamps is still missing.

### Administrator Workflow

- Administrator access uses the single-password flow; the previous 2FA step-up
  was removed.
- Disabled-account deletion waits for every enabled node to confirm the
  disabled revision before permanent removal.
- Domain observations are retained for two days and the account detail uses
  fixed UTC+8 hourly ranges.
- Zero-traffic hours remain in storage but are hidden from the administrator
  table. The production `control.py` rollout is commit `525c2e7`.
- Central rollback backup: `/var/backups/sam-control/20260826T164837Z`.

### Client Releases

- The clean unified line describes Windows and Android `0.2.1`.
- The public download page currently serves the Windows `0.2.1` installer and
  its SHA-256 sidecar.
- The public Android download is still `0.2.0`; an Android `0.2.1` candidate
  exists locally but has not been proven published.
- The Windows package is not Authenticode-signed and may show SmartScreen.
- The original dirty worktree has already moved both clients toward `0.2.2`.
  That work needs an isolated review and clean commit before use.

### Public Status

- `https://samutcheck.pro/` is live and reads a sanitized generated JSON file.
- VPN Auth and Malaysia are currently operational; Hong Kong and Japan are
  degraded while closed. The overall banner is therefore degraded.
- User-confirmed VPN history covers 2026-05-29 through 2026-08-25. Malaysia has
  one `major-outage` day on 2026-08-25 and publishes `98.889%`; the other VPN
  components publish `100.000%` for the current 90-day window.
- This confirmed history is not fabricated probe data and does not create an
  incident narrative. Live measurements are authoritative from 2026-08-26.
- The last deployment passed TypeScript checking, 14 Node/UI/Sites tests,
  12 collector tests, a production build, two scheduled collector cycles, and
  an HTTPS/public-field audit.
- Status rollback backup:
  `/var/backups/samutcheck-status/20260826T170148Z-c88429e`.

## Known Monitoring Gaps

1. The public page and collector still share the central host. A central host
   failure can remove both the service and its status page.
2. `VPN Auth API` is derived from the central node aggregate. It does not yet
   combine `/health/live`, `/health/ready`, and a dedicated authentication
   canary.
3. There is no independent mainland-China and overseas probe pair, so
   `Regional Issue` and `Partial Outage` cannot be asserted from real regional
   evidence.
4. An unavailable or malformed central status response eventually becomes
   `Unknown`; it does not currently create a thresholded incident.
5. Telegram, email, or webhook alerts are not configured.
6. Uptime Kuma and Beszel remain optional operations enhancements, not current
   dependencies.

## Approved Client Update Direction

The approved next release feature is an in-app update notice backed by an
atomic `release.json` on `download.samutcheck.pro`. Users explicitly download
and install the platform package. It is not a general announcement centre and
not OTA. Normal releases can be deferred; a valid security/backend-incompatible
release may block new connections. See
`docs/superpowers/specs/2026-08-27-client-update-notice-design.md`.

## One Execution Line

### 0. Security closure

- Rotate every root password that appeared in chat, even if it was described
  as temporary.
- Confirm and remove exact temporary node-key copies after read-only path
  verification. Keep public-key SSH access and do not record secrets here.

### 1. Close the current 0.2.1 release

- Decide whether Android `0.2.1` is still published or superseded by `0.2.2`.
- Run Windows and Android real-device login, connect, manual line selection,
  failover, drain, and 1.0×/2.2× billing checks.
- Record the Malaysia gold and multiplier effective/locked timestamps.
- Keep Hong Kong and Japan closed until all checks pass; then promote shadow
  agents and explicitly make the nodes selectable.

### 2. Normalize source control

- Treat `codex/unified-mainline-20260827` as the integration source.
- Review the dirty `0.2.2` diff in isolation; split only verified changes into
  small commits and cherry-pick them onto the unified branch.
- Push `origin/codex/unified-mainline-20260827` and the status repo separately
  after credentials are confirmed safe. Do not target the unrelated parent
  `origin/main`. Tag only a clean, tested release commit.

### 3. Add update notices

- Implement and test the approved `release.json` contract.
- Remove the remaining non-central GitHub client download fallback so every
  client path uses `download.samutcheck.pro`.
- Publish packages and hashes first; atomically publish the release document
  last.

### 4. Finish status resilience

- Host the public frontend independently from the central service.
- Add true Auth live/ready/canary checks.
- Add independent China and overseas probes, then map regional/partial states.
- Record central-source failures and connect an out-of-band alert channel.

### 5. Optional OTA and operations tooling

- Consider Tauri Updater only after Windows code signing, update-key custody,
  safe tunnel shutdown, and rollback are proven.
- Consider Android `PackageInstaller`, Uptime Kuma, and Beszel only when their
  operational benefit justifies their maintenance cost.

## Release Gates

Do not claim completion unless all relevant gates are evidenced:

- no password or temporary key remains exposed;
- clean commit and reproducible artifacts;
- artifact signatures/hashes verified;
- real-device connection and billing checks recorded;
- node promotion explicitly confirmed;
- rollback path retained and tested;
- public responses contain no private endpoints, credentials, providers, raw
  errors, or internal identifiers.

Do not claim Hong Kong/Japan are open, Android `0.2.1` is published, 90 days of
history were all directly measured, or the status page is independent until
those facts are separately verified.
