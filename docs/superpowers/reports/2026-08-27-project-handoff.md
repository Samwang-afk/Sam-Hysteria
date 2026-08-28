# Sam Hysteria Project Handoff — 2026-08-27

## Scope and source

This handoff covers the production central control plane, three Hysteria 2
customer nodes, one monitored emergency fallback, Android/Windows/macOS
clients, iOS subscriptions, the administrator workflow, public download site,
and status page. All operational times and billing periods use UTC+8. No
password, private key, device credential, session token, or private endpoint is
recorded here.

- Canonical branch: `codex/android-0.2.6-manrope`.
- Android 0.2.6 release source tip: `9f0d04d`.
- Public client tags: `clients-v0.2.5`, `macos-v0.2.5`, and
  `android-v0.2.6`.
- Do not force-push or publish this work to `origin/main`.
- The proposed cross-border data-transfer agreement was cancelled. It has no
  production UI, API, or database implementation.

Important 0.2.5 commits include:

- `4c59d7f`: 0.2.5 delivery design;
- `4801804`: multi-node iOS subscriptions;
- `db73be5`: client guidance and public release pages;
- `db4c4fc`: Android Montserrat integration;
- `e5013a5`: shared Windows/macOS Montserrat integration;
- `cfc559d`: immutable release artifact guard;
- `f9b9a63`: macOS artifact validation hardening;
- `56213a3`: embedded macOS font verification;
- `d448a0b`: eight-component status validation;
- `cd2d668`: macOS tutorial CSP correction.

The status frontend is a companion repository, not part of the canonical
client/control repository. The reproducible status bundle is commit `fc681ef`,
`sams-system-status-fc681ef.tar`, SHA-256
`B659AF857E7668B76AAE1551BAEFB4FF1362D5CE583A3B635A8FED44F01B0892`.
Future standalone deployments must either place that tree at
`sites/sams-system-status` or pass its absolute path through
`STATUS_SOURCE_DIR`.

## Production state

- `sam-control.service`, nginx, and `samutcheck-monitor.timer` are active and
  enabled. `install-central.sh --check` passes.
- Production timezone is `Asia/Shanghai`; Auth status timestamps carry
  `+08:00`, and the status frontend renders with `Asia/Shanghai`.
- SQLite integrity and foreign-key checks pass. Existing accounts, devices,
  quotas, usage, domains, and activation data survived the migration.
- The explicit pre-0.2.5 recovery archive is
  `/var/backups/sam-control/pre-0.2.5-20260827T120440Z.tar.gz`, SHA-256
  `8CD0ACFD10C661A039275257EEC669D06EA0A5645A49319D94B30AEDD1613465`.
- The final installer backup is `/var/backups/sam-control/20260827T122647Z`.
- The verified pre-0.2.6 backup is
  `/var/backups/sam-control/20260828T033244Z`; the 0.2.6 installer backup is
  `/var/backups/sam-control/20260828T033320Z`.
- The status-source mapping backup is
  `/var/backups/samutcheck-monitor/config-pre-0.2.5-fallback-source.json`.
- The one-time plaintext initial-administrator copy was removed after
  verification. The active administrator account is unchanged, and the
  root-only step-up key remains in place.
- nginx's existing `listen ... http2` deprecation warnings are non-fatal;
  configuration validation succeeds.
- Minimum client version is 0.2.3 and the 0.2.5 update is not mandatory.

### Node topology

| Node | Display name | Line | Default | Subscription | Health | Billing |
| --- | --- | --- | ---: | ---: | --- | ---: |
| `hk-prem` | `Kowloon,HongKong` | HKB Hong Kong Broadband | yes | yes | `ok` | 1.0× |
| `jp-prem` | `Osaka,Japan` | SoftBank standard route | no | yes | `ok` | 1.0× |
| `my-prem` | `Kumpur,Malaysia` | CN2 premium international route | no | yes | `ok` | 4.3× |
| `fallback` | `Los Angeles,CA` | monitored manual backup (public status label: `Emergency Fallback`) | no | no | `ok` | — |

Hong Kong is the sole default. HK, JP, and MY are the three customer-selectable
subscription entries. The emergency fallback remains monitored but is not
distributed until an administrator explicitly opens it. Malaysia's effective
4.3× rate is versioned; historical 2.2× traffic was not recalculated.

## Client release 0.2.5

| Package | Size | SHA-256 |
| --- | ---: | --- |
| `Sam-Hysteria-0.2.5-arm64.apk` | 76,426,364 B | `E6246AA420A799017FCDCEDEF61DE2A290D992E399FB692E2B723F657926B1DE` |
| `Sam-Hysteria-0.2.5-source.zip` | 24,936,635 B | `84511B2ED836C0CE940AA05F245794BF0D06BBCFD4F552106767855884581371` |
| `Sam-Hysteria2-Windows-0.2.5-x64-setup.exe` | 15,050,103 B | `3B3A1D4EFC336FE3AE67C1CC7F289A94467C6027F44527222BE1006C3C6E8093` |
| `Sam-Hysteria2-macOS-0.2.5-universal.dmg` | 49,673,733 B | `45C5CBC1BD7737F2FC96AA72A1AAE47428645D7B06086F17545BDAE26B5EA7A1` |

The public site and GitHub release assets match these exact sizes and hashes.
All four files and sidecars return HTTP 200, support byte ranges with HTTP 206,
and passed full streaming hash verification.

- Android: versionName 0.2.5, versionCode 11, minSdk 24, arm64-v8a only; 25 JVM
  tests, lint, release build, debug instrumentation build, and APK v2 signature
  verification passed. The signer matches 0.2.4.
- Windows: 33 Rust tests, two frontend tests, formatting, frontend build, and
  NSIS packaging passed.
- macOS: GitHub Actions run `33070058986` passed universal x86_64/arm64 binary
  verification, core hashing, deep strict ad-hoc signing, Montserrat and license
  hashes, DMG verification, and artifact upload.
- Backend: control, probe, migration validator, installer syntax/self-test, and
  final installed checks passed.

Montserrat is embedded in every official 0.2.5 client. Windows is not
Authenticode-signed. macOS is ad-hoc signed and not Apple-notarized. Android API
24/25 instrumentation compiled but was not run because no emulator/ADB device
was available.

## Android-only release 0.2.6

Android 0.2.6 restores the earlier Manrope presentation without changing the
account registration, first-login migration, device, node-selection, VPN-core,
or updater flows. Windows and macOS remain at 0.2.5.

| Package | Size | SHA-256 |
| --- | ---: | --- |
| `Sam-Hysteria-0.2.6-arm64.apk` | 76,199,744 B | `A96AD5D15197B806FF848EC770526543E1F58AFB9487FAEA543AD64A8CAC7101` |
| `Sam-Hysteria-0.2.6-source.zip` | 24,703,765 B | `2ACEF35BF144DC301EA8B3B3E24830DAB421595F261FF038FF715569EA8CC3C2` |

- Android versionName is 0.2.6 and versionCode is 12; it remains arm64-v8a
  only and uses the same signer as 0.2.5.
- All 25 JVM tests, lint, release packaging, debug instrumentation compilation,
  APK v2 signature verification, embedded-font verification, backend tests,
  migration tests, and installer self-tests passed. Instrumentation compiled
  but was not run because no emulator/ADB device was available.
- Production `release.json` publishes Android 0.2.6 as an optional update while
  Windows remains 0.2.5 and the minimum supported version remains 0.2.3.
- Both public files, their sidecars, HTTP HEAD, HTTP 206 byte ranges, and full
  public re-download hashes were verified. The GitHub release contains the same
  four assets and is published as a stable, non-draft release.
- The accepted customer topology was rechecked after deployment. HK, MY, and JP
  are the only subscription nodes, HK is the sole default, Malaysia's currently
  effective rate is 4.3×, and fallback is monitored but not selectable. The
  status page reports all 8 components operational.

## Production end-to-end acceptance

- `release.json` publishes Android 0.2.6 and Windows 0.2.5, minimum 0.2.3,
  `mandatory=false`, and Android versionCode 12.
- `/`, `/ios/`, `/macos/`, `status.json`, and Auth status return HTTP 200;
  `/macos` redirects to `/macos/`.
- A disposable iOS activation exercised the real public subscription endpoint.
  Plain Hiddify output contained exactly HK → MY → JP, HK first, port 17744,
  correct SNI values, and the Malaysia 4.3× label. Shadowrocket Base64 decoded
  byte-for-byte to the same document; HEAD metadata matched. The account,
  device, activation row, sessions, usage, domains, and snapshots were cleaned
  immediately afterward.
- The status document contains 3 groups and 8 operational components. Auth
  reports maintenance off, all four monitored nodes healthy/cache-synchronized,
  and Hong Kong as the only active default.
- Playwright checked the download, iOS, and macOS pages at desktop and 390 px
  mobile widths. There is no horizontal page overflow; expected controls and
  links are present; the macOS page has zero console errors after the CSP fix.
- The macOS page displays the exact DMG hash, links to Apple support article
  102445, and documents only the app-scoped quarantine removal command. It does
  not recommend globally disabling Gatekeeper.
- Public pages contain no cross-border data-transfer agreement.

Earlier production billing acceptance remains valid: raw traffic is stored per
node, charged usage is calculated with the rate version effective for that
sample, and totals equal HK×10 + JP×10 + MY×43 in decibytes. Administrator usage
and domain views retain the source node ID rather than mixing node data.

## Public URLs and operations

- Download: `https://download.samutcheck.pro/`
- iOS activation/import: `https://download.samutcheck.pro/ios/`
- macOS installation guide: `https://download.samutcheck.pro/macos/`
- Status: `https://samutcheck.pro/`
- Administrator: `https://admin.samutcheck.pro/`
- Client release: `https://github.com/Samwang-afk/Sam-Hysteria/releases/tag/clients-v0.2.5`
- macOS release: `https://github.com/Samwang-afk/Sam-Hysteria/releases/tag/macos-v0.2.5`
- Android release: `https://github.com/Samwang-afk/Sam-Hysteria/releases/tag/android-v0.2.6`

Operational follow-ups that do not block 0.2.5:

- rotate SSH and administrator credentials that appeared in chat;
- add Windows Authenticode and Apple Developer ID/notarization when signing
  credentials are available;
- keep minimum-version gates off until a forced upgrade is explicitly approved;
- move the status site to its intended independent host when scheduled.

## Release gates

The release is complete only while all of the following remain true:

- canonical worktree is clean and the branch is pushed without force;
- production installer and database checks pass;
- HK, JP, and MY remain healthy/selectable, HK is the sole default, and fallback
  stays monitored but undistributed unless intentionally opened;
- rates are HK 1.0×, JP 1.0×, and MY 4.3×;
- public hashes, sidecars, full downloads, and Range responses match;
- subscription output remains exactly three customer nodes in HK → MY → JP
  order, with Base64 parity;
- no disposable account, secret-bearing test file, or deployment staging tree
  remains in production.
