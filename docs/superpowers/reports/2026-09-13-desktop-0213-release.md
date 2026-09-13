# Desktop 0.2.13 publication

Published 2026-09-13 10:35:59 UTC (18:35:59 UTC+8).

Windows x64 and macOS Universal 0.2.13 are live at https://download.samutcheck.pro/ and in https://download.samutcheck.pro/release.json as optional updates. Android remains 0.2.10. Existing installers remain available for rollback.

## Changes

- Strict TUN routing, entry/exit warnings, and the approved connection animation.
- macOS session-scoped authorization, Show in Dock, and launch at login. Launch at login does not auto-connect.
- Fixed repeated frontend bootstrap/listener registration on ordinary clicks and platform selection in the desktop update manifest parser.

## Reproducibility and artifacts

Canonical source commit: `50455e00f201ea37acb9902e5098dc3cd5573a49`.

macOS build source: `84a7957b1ca2662c5fc19832a4411f68ea284ec7` in the private build repository. Compiled sources match the canonical release; the source archive also contains the updated README.

GitHub Actions run: https://github.com/Samwang-afk/Sam-Hysteria-build/actions/runs/34751769439 (success). Artifact ID: `10316506357`.

All files below are under `https://download.samutcheck.pro/files/`, with matching `.sha256` sidecars.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| Sam-Hysteria2-Windows-0.2.13-x64-setup.exe | 14910330 | `6bedcc382925078f9ffa46dd1cd107515cf1e6269bc90921f9cac6cb590ea67f` |
| Sam-Hysteria2-macOS-0.2.13-universal.dmg | 49580360 | `e90afd3fb2d91da3d02e1810f68f7c7c426046e64b6530dbd61892938960d4bd` |
| Sam-Hysteria2-Desktop-0.2.13-source.zip | 937569 | `cfbe4541003385f67e6f7c197de019626495c6d4a2af79ec14030718f475bbf5` |

## Verification completed

- Frontend: 6 tests; TypeScript/Vite production build passed.
- Windows: 38 Rust tests; NSIS build and extraction passed. Extracted executable reports 0.2.13 and matches the release executable after normalization of Tauri's expected bundle-type marker. Bundled core and license payloads verified.
- macOS: 38 Rust tests; session authorization/proxy helper integration and Strict IPv4/IPv6 TUN lifecycle tests passed. Universal Intel/ARM64 builds, DMG verification, bundle version, architectures, core hashes, ad-hoc signatures and license payloads passed CI.
- Each published artifact was independently streamed over public HTTPS on the local machine, and its SHA-256 and sidecar matched the release metadata.
- Browser verified desktop download menu, version 0.2.13, checksums, package sizes and source links. Download homepage, installation pages and Portal returned HTTP 200.
- Update manifest selects Windows/macOS 0.2.13 with `mandatory: false`, preserving Android 0.2.10.
- `sam-control` and `nginx` active after publication. Remaining disk: 203358208 bytes at verification.

## Deployment scope and rollback

Deployed backend had independent changes. The full canonical backend was not deployed: only the live `CLIENT_RELEASE_VERSION` constant changed from 0.2.9 to 0.2.13. Its candidate passed the deployed backend self-test before publication. Config changes were limited to `download_version`, `download_windows`, and `download_windows_sha256`. Portal source remained unchanged (SHA-256 `d982e8008cacc3f0f5c86bb703f178f1c991533269eaf2813035efba78262267`). No account/database migration was performed.

The static download homepage at `/opt/samutcheck-download/current/index.html` was also updated: desktop links/version, macOS package size, and a separate desktop source link. The initial publication detected this independent static page still serving 0.2.9 and automatically rolled back; the second publication included the page and passed.

Successful pre-release backup: `/var/backups/sam-release0213-20260913T103559Z` contains original `control.py`, `config.json`, `release.json`, `index.html`, and publication receipt. To roll back, restore those four files to their original paths and restart `sam-control`; retain existing artifact files. Do not substitute the earlier failed-attempt backup, which did not include the static homepage.

Local build, publisher and verification evidence: `output/delivery-0.2.13/`. Private build PR remains draft; publication was through the existing download site, not a GitHub release.

## Verification limits

- Windows installer was inspected, not installed over the user's running VPN.
- macOS Dock visibility and launch-at-login require physical GUI/session verification. Native CI tests do not establish those GUI behaviors.
- macOS bundle is ad-hoc signed and not notarized; Windows installer is unsigned.
- Real-account tunnel traffic and full physical-network leak testing were not performed. Strict mode is not an independent kill switch; disconnecting/quitting or a core failure may restore direct networking.
