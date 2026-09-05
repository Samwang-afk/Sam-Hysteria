# United Portal IP deployment and 0.2.8 delivery

User approved deferring email and using the server IP while DNS is unavailable.
Canonical workspace remains `sam-unified-mainline-20260827`.

## Production

- Portal: `https://45.249.90.140/`, using a trusted Let's Encrypt IP certificate.
  No insecure HTTP login, TLS bypass, passwordless claim or test account was added.
- Stable client entry: `https://download.samutcheck.pro/portal`; the control
  service sends an uncached redirect to its configured `portal_origin`.
  When DNS is ready, provision the domain certificate, configure its Nginx host
  and change `portal_origin`; client installers need no URL change.
- Deployed the reconciled control/Portal source and assets. Existing account IDs,
  credentials, quotas, billing history and five node visibility states remain.
  Admin Portal actions and the larger node-guide form body limit are enabled.
- Mail configuration is absent by user choice. Existing password login works
  independently of mail; initial email claim, email binding and reset delivery
  remain unavailable. Support forwarding is also deferred.
- Full backup before the stopped-service migration:
  `/var/backups/sam-control-full/20260905T181404Z`. Includes all SQLite data,
  `/etc/sam-control` (master key, node keys, probe config), deployed app, Nginx and
  service unit, with a hash manifest. Never substitute the routine sanitized
  backup for this rollback set.
- Fresh backup migration passed integrity, foreign keys, historical data digests
  and repeated initialization. Counts at cutover: 20 accounts, 28 devices,
  5 nodes, 11,636 domain observations. A restored copy also started successfully
  as `sam-control` on loopback with production artifact/config validation.
- Linux control self-test and Portal checks passed as the service user. SMTP in
  the checks is mocked. Production probe service subsequently exited successfully.
- Public IP HTTPS returns 200 with CSP; stable entry returns 302 to IP. Browser
  login page checked at desktop and 390px widths. No real user's password was
  used; authenticated Portal actions have fixture coverage, not live-user acceptance.

## IP certificate operation

IP clients do not send SNI. The IP TLS server owns only the IPv4 default; the
old reject-handshake host retains its IPv6 default. Unexpected Host values are
rejected. Existing named HTTPS servers retain their routing.

Certbot 5.4.0 is isolated in `/opt/sam-certbot-ip`, with separate configuration
in `/etc/letsencrypt-ip`; the existing domain certificate timer is untouched.
`sam-portal-cert-renew.timer` runs twice daily with a deployment hook to validate
and reload Nginx. An initial scheduled-service invocation passed.
The first IP certificate expires on 2026-09-12.

Reference: [Let's Encrypt IP certificate instructions](https://letsencrypt.org/2026/03/11/shorter-certs-certbot).

## Client release candidate

- Version 0.2.8; Android versionCode 14. Portal buttons use the stable entry above.
- Android release APK built; its signing certificate matches the actual hosted
  0.2.7 APK (SHA-256 `903ee8098bb6a1eae2f7b0352a8317599f768ae5825a63260ded0353b919c9a8`).
  This verifies signer continuity, not a physical device upgrade.
- Windows NSIS installer built. It has no Authenticode signature; do not describe
  it as commercially signed. Android 29 tests and Windows Rust 34 tests passed,
  along with the two frontend tests and Rust formatting checks.
- macOS builds use the new private `Samwang-afk/Sam-Hysteria-build` repository,
  containing only the desktop source and workflow, without production data,
  credentials or the monorepo's operational history. Builds are manual workflow
  dispatches and do not publish GitHub releases. First run caught three stale
  version-test expectations; fixed in the canonical source and rebuilt.
- The public release manifest and minimum supported versions remain unchanged.
  Do not force old users to upgrade while email claim is unavailable.

## Remaining acceptance

Email/support and domain DNS are explicitly deferred. OnePlus background/lock,
network switching, repeated operations and upgrade; Mac connection/login
persistence/proxy restoration; Windows real connection/upgrade/exit cleanup;
Shadowrocket/Hiddify imports still require their actual devices. These cannot
be inferred from compilation, browser mocks or a server-side probe.

## Final verification and download candidates

- macOS run [33983505012](https://github.com/Samwang-afk/Sam-Hysteria-build/actions/runs/33983505012)
  passed 32 native tests and built/verified the universal DMG, both architectures,
  pinned runtime, embedded font/licenses and ad-hoc signatures. It is not Apple
  Developer ID signed or notarized; actual Mac VPN behavior remains untested.
- Desktop `check-unified-runtime.js` and `check-account-recovery.js` passed again
  on the final local build using the mocked native bridge. The canonical preview
  is available at `http://127.0.0.1:1422/`.
- IP certificate `renew --dry-run` passed. Five production nodes report current
  successful Hysteria/HTTPS probes; `hk_game` remains unselectable as before.
- Profile serialization succeeded for all 18 enabled production accounts without
  changing account data. Four have passwords; 14 cannot complete first password
  setup until the deferred email service is available. No claim bypass was added.
- Canonical and deployed control SHA-256:
  `5d9f526a92b879a36e28abe4783b42b282b57d42d260b3ce930767186de2085d`;
  Portal SHA-256: `9051023496ea88c065d0ad4f1cf6cfd7f274ff6929714279a14427b88c5165d8`.
- Temporary production database copies and server transfer helpers were removed.
  Full backups remain protected on the server. IP certificate configuration and
  its renewal timer are persistent production components.
- Candidate assets were fetched from the private draft build release, verified
  and installed into the download directory. The old release manifest remains
  unchanged. All four complete public downloads, SHA-256 sidecars and HTTP Range
  byte comparisons passed from the local machine.

| Candidate | SHA-256 |
| --- | --- |
| [Android 0.2.8, arm64](https://download.samutcheck.pro/files/Sam-Hysteria-0.2.8-arm64.apk) | `ec11bbcc176b63bed593bad54cfd3e02562f3758982077c000a4f9d482a2dfaa` |
| [Windows 0.2.8, x64](https://download.samutcheck.pro/files/Sam-Hysteria2-Windows-0.2.8-x64-setup.exe) | `bcdf1c1845d9ee4579f3110ec2610fbfc3da289b30f74b3fed925e967d149249` |
| [macOS 0.2.8, universal](https://download.samutcheck.pro/files/Sam-Hysteria2-macOS-0.2.8-universal.dmg) | `6bd57d5a5513eea4e624d27b399a8d455657ab987852b5ebaf03fcccb52518a3` |
| [Corresponding client/runtime source](https://download.samutcheck.pro/files/Sam-Hysteria-0.2.8-source.zip) | `adb8a84ab2886693880a01d41d47b44a762dd19a9094dd4c5bd95e4534165765` |

Each URL has a matching `.sha256` URL. The source archive contains both client
trees and pinned upstream runtime sources; it excludes backend operations,
production data and signing credentials. These are device-acceptance candidates,
not evidence that the OnePlus or Mac incident has been reproduced and resolved.
