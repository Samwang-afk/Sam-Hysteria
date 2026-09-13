# macOS 0.2.12 session-scoped proxy authorization

## Problem and scope

0.2.11 avoids authorization during node switches, but initial connect and final disconnect still invoke independent privileged AppleScripts. Users therefore repeatedly enter an administrator password. Merely retaining an AuthorizationRef is insufficient: [Apple DTS describes the network-configuration right's 30-second credential timeout](https://developer.apple.com/forums/thread/805149).

The new implementation starts one proxy-only worker on the first operation requiring privileges and retains it until the application exits. Connect, disconnect, reconnect, stale-proxy cleanup, and logout all use this shared worker. Node switching retains the existing SIGHUP path. The GUI, account files, keychain access, and sing-box continue under the regular user. No password, sudoers rule, authorization-database modification, login item, or permanent daemon is installed. A new app session or a failed worker can require fresh authorization.

## Privilege boundary

- The root worker enters a dedicated CLI branch before constructing Tauri, loading account data, or starting the VPN core.
- The app creates a random socket inside a mode-0700 temporary directory, validates the worker's root peer credentials, and removes the socket name after one connection. The worker checks the client UID using kernel peer credentials. The launcher clears inherited environment variables.
- Requests are bounded JSON messages containing only six `networksetup` proxy operations. They cannot execute arbitrary programs, modify DNS, supply shell scripts, or write files. Endpoint setters require an explicit following state. Non-loopback endpoints may only be restored to the worker's captured baseline with state off.
- Normal baselines are read by the privileged worker. Crash recovery additionally accepts a disabled restoration endpoint only for a currently configured loopback proxy whose port exactly matches the recovery request; it cannot enable a proxy. Already enabled/authenticated foreign proxies are refused. External endpoint changes are preserved.
- Graceful exit restores proxies through the existing client cleanup first. Socket EOF also makes the worker attempt restoration of only its still-owned endpoints and then exit. Existing owner records remain the fallback if cleanup fails.
- macOS still decides whether to show an administrator dialog. Cancellation returns an error and does not store credentials or weaken system authorization policy.

## Validation

- Windows: 36 Rust tests, 3 frontend tests, and production TypeScript/Vite build passed.
- Native integration creates an isolated disabled network service, starts the same executable's helper branch as root, runs repeated connect/disconnect after a 35-second pause, checks restoration of all three proxy types, rejects non-proxy/remote-enable requests, preserves an external change, and verifies EOF cleanup and process exit.
- Native unit tests cover kernel peer credentials, bounded messages, operation allowlisting and restoration validation. Existing native node-reload tests remain enabled.
- The previous readiness timeout test used a scheduler-sensitive 80-ms server delay. It now withholds the reply until the client returns, bounded by five seconds, so a timeout is observed deterministically.
- macOS CI [34745814200](https://github.com/Samwang-afk/Sam-Hysteria-build/actions/runs/34745814200), private build commit `c343da8e83399e33c69eca13a3d7032260e78dd4`: 36 Rust tests and 3 frontend tests passed, including native helper integration, mismatched recovery-port rejection, matching recovery-port restoration, and EOF cleanup. Universal DMG build, mounted bundle version, Intel/Apple Silicon binaries, core hash, ad-hoc signatures, fonts and licenses passed. Artifact: `10314421267`.
- The interactive administrator dialog and live account traffic still require reported-machine acceptance; an automated sudo-assisted helper test does not establish their outcome. This is an ad-hoc signed direct hotfix, not a notarized release or a default-download rollout.

## Delivery

- Canonical source commit: `458c574`; all 50 desktop/workflow source files match the clean private checkout used by the successful CI run.
- [macOS universal 0.2.12](https://download.samutcheck.pro/files/Sam-Hysteria2-macOS-0.2.12-universal.dmg), SHA-256 `c882162be8dcb2d1bedc3a0cb776290bb9cbfa7e008c8eff978f71d23b579e77`.
- [Desktop source 0.2.12](https://download.samutcheck.pro/files/Sam-Hysteria2-Desktop-0.2.12-source.zip), SHA-256 `ebc79ad37798f69009705234ae89fe0fa74dc8fbb0193ecb1758c3a59b0c84d0`.
- Published with server-side checksums and no-overwrite checks. Public HTTPS returned 200 and the expected 49,364,676-byte DMG size; public checksum sidecars match. Default download pointers and update manifests remain unchanged until Mac acceptance.
