# Dynamic Node Management, 4.3x Billing, and 0.2.4 Delivery Plan

Date: 2026-08-27  
Design: `docs/superpowers/specs/2026-08-27-dynamic-node-management-billing-design.md`

## Success criteria

- Malaysia changes from `2.2x` to `4.3x` without re-rating stored traffic or
  mispricing a delayed/replayed event.
- Admin can edit registered-node metadata, schedule/cancel one future rate,
  select a healthy default, open/close a line, and disable only a drained line.
- Android and Windows 0.2.4 show the purple premium theme, lightning icon, and
  server-composed `4.3× 用量` while dynamically loading registered nodes.
- Android UI refreshes immediately after a background quota/expiry/disable
  rejection; client and admin totals remain identical.
- Startup update notices consume a validated `release.json` without turning an
  unavailable manifest into a connection failure.
- The Android corresponding-source archive is complete and reproducibly
  inspectable, and the runtime migration tests have recorded execution evidence.
- All three production nodes connect, authenticate, report source `node_id`, and
  pass exact raw/charged accounting, audit provenance, download, cleanup, and
  rollback/forward-only gates before the branch and `clients-v0.2.4` tag are
  pushed.

## Task 1: Add versioned node-rate storage and migration

**Files:** `backend/control.py`, `backend/validate-migration.py`

1. Add failing self-tests for legacy seeding, conflicting seeds, copied lock
   time, multiple effective boundaries, delayed traffic, replay idempotency,
   cancellation, and the five-minute safety window.
2. Add `node_usage_rates` to the schema and an idempotent migration from the
   legacy node fields. Make migration fail on a conflicting row.
3. Add one shared lookup by `(node_id, sampled_at)` and make signed traffic use
   it. Update `first_applied_at` once in the same event transaction.
4. Add `node-rate-add` and `node-rate-cancel` functions and CLI commands. Enforce
   server time, one pending future entry, closed/non-default/drained state, and
   immutable billing fields.
5. Extend `validate-migration.py` for the new table and legacy/schedule
   consistency.

**Verify:**

```powershell
py -3 backend/control.py self-test
py -3 backend/validate-migration.py self-test
git diff --check
```

Commit: `feat: add versioned node billing rates`

## Task 2: Return canonical current pricing and metadata

**Files:** `backend/control.py`

1. Add failing directory tests for rate-before/rate-after behavior, base
   descriptions, a composed multiplier suffix, and secret redaction.
2. Use the schedule lookup at directory request time. Return only the currently
   effective rate; never leak a future schedule.
3. Compose the public description on the server. Keep `gold` as the wire token
   for the purple theme.
4. Keep old clients operational and visibly disclose `4.3×` through the existing
   `line_description` field.

**Verify:** backend self-test plus an HTTP fixture using 0.2.3 and 0.2.4 client
version headers.

Commit: `feat: expose canonical node pricing`

## Task 3: Complete admin node lifecycle controls

**Files:** `backend/control.py`

1. Add failing admin POST tests for metadata edit, rate add/cancel, set-default,
   selectable, and disable, including auth, exact Origin, CSRF, bounds, stale
   health, pending Auth revision, undrained state, and invalid time cases.
2. Extend the current node table in place with compact native forms. Label the
   `gold` token as purple; do not create a new page or accept node secrets.
3. Add an atomic set-default operation that reloads current health in
   `BEGIN IMMEDIATE` and reuses the shared availability policy.
4. Reuse existing selectable and drain/disable functions after validating their
   current-state preconditions in the same request.
5. Show current rate, one pending rate, effective/apply timestamps, drain state,
   Agent state, and action-specific flash results.

**Verify:** backend self-test and rendered admin HTML assertions at desktop and
mobile viewport widths.

Commit: `feat: manage registered nodes from admin`

## Task 4: Fix and release Android 0.2.4

**Files:** `android-client/app`, `android-client/SOURCE_BUILD.md`, Android build
and source-archive scripts.

1. Reproduce the stale UI after a background quota/expiry/disable rejection.
   Increment the shared session revision after the committed rejected state and
   clear stale notices after recovery.
2. Change premium detection from `gold && 22` to `gold`, keep the purple palette,
   use the server-composed description, and update offline/demo data to `43`.
3. Implement the approved optional startup/24-hour update notice with strict
   `release.json` parsing and official-host URL validation. Manifest failure is
   non-blocking; mandatory mode blocks only new connections.
4. Bump Android to version name `0.2.4` and a higher version code using the same
   application ID and signing key.
5. Run JVM tests, lint, release build, signing verification, and the existing
   connected migration suite on an emulator/device. Preserve the test report.
6. Build a complete corresponding-source archive containing the declared
   upstream source, executable LF `gradlew`, build instructions, notices, and
   hashes; verify it from a fresh extracted directory.

**Verify:** JVM tests, lint, connected tests, APK package/version/signature,
source rebuild instructions, and a `gold + 43` UI assertion.

Commit: `feat: release Android 0.2.4`

## Task 5: Release Windows 0.2.4

**Files:** `windows-client/src`, `windows-client/src-tauri`, Windows package
metadata and build scripts.

1. Change premium detection from `gold && 22` to `gold`, keep the purple theme,
   display the server-composed description, and update fallback data to `43`.
2. Implement the same strict optional startup/24-hour update notice and official
   download action. Keep manifest failure non-blocking and preserve the current
   Core cleanup/rollback behavior.
3. Clear stale runtime errors after a successful quiet profile refresh.
4. Bump package, Cargo, Tauri, and lock metadata to `0.2.4`.
5. Run frontend, Rust, packaging, install/uninstall, process cleanup, Rule/Global,
   tray, and reconnect checks on a clean Windows user profile.

**Verify:** `npm run build`, Rust tests, NSIS install/uninstall, no locked target
file after exit, no residual proxy/DNS state, and `gold + 43` UI state.

Commit: `feat: release Windows 0.2.4`

## Task 6: Publishable release metadata and installers

**Files:** `backend/control.py`, `backend/install.sh`,
`backend/install-central.sh`, download assets/configuration, release docs.

1. Update download names and backend release metadata to 0.2.4 while keeping
   previous immutable packages available.
2. Generate SHA-256 sidecars and a schema-1 `release.json` from verified hashes.
   Do not publish the manifest yet.
3. Extend central installer self-test for 0.2.4 filenames, source archive,
   manifest validation, and publish order.
4. Build backend/status/source bundles from the clean canonical commit on the
   D: build workspace, not the nearly full C: drive.

**Verify:** shell syntax/self-tests, archive extraction self-tests, exact hashes,
full downloads, and one-byte Range responses in staging.

Commit: `build: prepare 0.2.4 release artifacts`

## Task 7: Local completion audit

1. Run backend control, migration, probe, compatibility, central installer, and
   all node-agent self-tests from both the repository and extracted bundles.
2. Run Android and Windows test/build matrices and inspect version/signing data.
3. Compare the admin page and both selector states against the approved existing
   layout; only the rate text and purple premium behavior may change.
4. Run two independent read-only audits: billing/admin migration and client/
   release artifacts. Fix every P0/P1 and rerun the affected checks.
5. Commit the updated handoff with hashes, limitations, point-of-no-return, and
   exact production runbook.

## Task 8: Staged production cutover

1. Create and verify a central backup before any deployment. Confirm all three
   nodes are healthy, cache-synchronized, and have no pending signed events.
2. Deploy the compatible backend migration without adding the 4.3x row. Verify
   existing 2.2x accounting, clients, admin, Auth, and downloads remain intact.
3. Upload 0.2.4 packages and sidecars under immutable names and verify full/Range
   downloads and hashes. Atomically publish `release.json` last.
4. Move the default away from Malaysia, close it, and wait for drain readiness.
5. Idempotently normalize Malaysia's exact legacy description to the base text,
   schedule `43` at least five minutes ahead, wait for an empty signed sample to
   mark it applied, verify directory disclosure, then reopen Malaysia. Restore
   Hong Kong as default if it was temporarily moved.

Do not activate the new schedule if any pre-boundary check fails. Once the new
row is applied, binary downgrade is forbidden; use a forward fix or the recorded
pre-activation database restore procedure.

## Task 9: Production acceptance and delivery

1. Use a disposable account to connect through Hong Kong, Japan, and Malaysia.
2. Prove exact raw and charged arithmetic, including a delayed pre-boundary
   sample and replay, and match client profile, admin overview/detail, Auth
   snapshot, and quota enforcement.
3. Verify current connections and domain observations carry the correct source
   `node_id`; verify all three node health and cache/Auth revisions.
4. Simulate registration/login, line selection, Rule/Global, reconnect, quota
   exhaustion, expiry/disable, optional update, and download flows on Android and
   Windows.
5. Disable the disposable account, wait for all nodes to apply the revision,
   prove tunnel authentication rejection, delete it, and verify cascade cleanup.
6. Run a final backup/check, public read-only audit, and clean-worktree audit.
7. Push only `codex/unified-mainline-20260827`, create and push
   `clients-v0.2.4`, and record the final commit, artifact hashes, production
   timestamps, and remaining P2 limitations.
