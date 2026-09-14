# Repository and build handoff — 2026-09-14

## Repository roles

| Working tree | Git branch | Role |
| --- | --- | --- |
| `sam-unified-mainline-20260827` | `codex/unified-ui-portal-20260906` | Canonical source and release record. Use this tree for all future builds and deployments. |
| `Sam‘s Private Shadowsocks` | `codex/admin-dashboard` | Historical implementation archive. It preserves earlier Portal, download-site and client work but must not be deployed over production. |
| `output/delivery-0.2.8/macos-ci` | private build repository | macOS CI checkout. Build evidence is recorded in the desktop release report; do not treat this copied checkout as canonical source. |

No secret, private signing key, account database, local cache, output directory, browser trace, or installer binary is tracked in either source handoff.

## Canonical build entry points

### Windows desktop

```powershell
cd windows-client
.\scripts\fetch-runtime.ps1
npm ci
npm run build
npm test
cargo test --manifest-path .\src-tauri\Cargo.toml --lib
npm run tauri build -- --bundles nsis
```

The installer is written below `windows-client/src-tauri/target/release/bundle/nsis/`. It requires the pinned sing-box binary and CN rule resources verified by `fetch-runtime.ps1`.

### macOS desktop

The authoritative workflow is [`.github/workflows/macos-dmg.yml`](../../../.github/workflows/macos-dmg.yml). It runs frontend and Rust tests, validates proxy-helper and Strict routing behavior, creates a Universal DMG, then verifies its architectures, signatures, bundled core and licenses. Trigger it from the private build checkout with a `macos-v<version>` tag only after the source commit is fixed.

### Android

```sh
cd android-client
./gradlew :app:assembleRelease
```

The detailed reproducible-source and toolchain instructions are in [`android-client/SOURCE_BUILD.md`](../../../android-client/SOURCE_BUILD.md). Android source packaging uses `android-client/package-source.ps1` and must be run from a committed revision.

### Backend and public surfaces

- `backend/install-central.sh` provisions the central control plane and static downloads.
- `backend/install.sh` deploys the app code and service configuration.
- `server/install-node-agent.sh` and `server/update-active-node-agent.sh` manage node agents.
- `backend/check_deployment.py`, `backend/check_portal.py`, `backend/check_documentation.py`, and `backend/check_support.py` are the focused validation entry points.
- Public status-site source is a separate repository at `Sam‘s Private Shadowsocks/sites/sams-system-status`; it has its own package manifest and build tooling. Its configured remote is not GitHub, so it is not represented by either SAM GitHub branch below.

## Released desktop baseline

Desktop 0.2.13 is published on the download site. The exact artifacts, hashes, deployment scope, rollback directory, CI run and known validation limits are in [`2026-09-13-desktop-0213-release.md`](2026-09-13-desktop-0213-release.md). Android remains 0.2.10.

The client currently checks the signed project release manifest only to present an update notice and opens the download page. An OTA installer was intentionally not started or included in this handoff.

## Handoff order

1. Start from the canonical tree and the current production download manifest.
2. Read the current project baseline and release report before changing backend or client code.
3. Keep the archived working tree separate; cherry-pick or port specific reviewed changes rather than deploying it wholesale.
4. Build and verify each affected platform before changing the public manifest.
5. Back up production configuration and database before any backend deployment. Do not put them in Git.

## Current known limits

- Windows installer is unsigned; macOS is ad-hoc signed and not notarized.
- Strict routing is not an independent kill switch; an unexpected tunnel stop can restore direct networking.
- macOS Dock visibility and login startup still need physical-Mac acceptance testing.
- Do not infer current production state from historical documents; reconcile it with the live service and the 0.2.13 release record first.
