# Unified local baseline — 2026-09-06

Canonical workspace: `C:\Users\wangm\Documents\ChatGPT\sam-unified-mainline-20260827`.
Branch: `codex/unified-ui-portal-20260906`, based on `44a1fce` (0.2.7).

This is a local integration checkpoint, not a production deployment or a new
published release. The existing uncommitted September 5 handoff refresh was
preserved separately. No production accounts, quotas, rates, topology, services,
DNS records or mail-provider configuration changed in this integration.

## Source reconciliation

Production source was downloaded again read-only during this integration:

| File | Downloaded SHA-256 | Reviewed result |
| --- | --- | --- |
| `control.py` | `ddf00c597f60d33876a1c1a9f18f8072756facef0a85aad770bd9b9563ea92cf` | Production-only `mode=auto` subscription handling and its checks were incorporated. |
| `probe.py` | `bdb0a09ac11b6c4f62c7f771267eab167e28260eb1b50ed47e11e51ceb21c3ce` | Text matches canonical after newline normalization; no functional patch needed. |
| `node_agent.py` | `d9158be96fb5e8ce5cb8aa1f25af720bf05067ffc6098fd88a3b4f5ec4721c0a` | Byte-for-byte match with the canonical Windows worktree. |

Git checkout newline conversion can change byte hashes without changing source.
Deployment verification must hash the actual release artifact. The unified
control source additionally contains Portal and therefore intentionally differs
from the currently deployed control source.

## Integrated behavior

- The approved Gen3 UI, animations, charts, node cards, settings and attribution
  now use the 0.2.7 native runtime. Existing native update checks, session fixes,
  Windows Job Object cleanup and Rule/Global behavior were retained.
- Registration now sends code, account name, tag and password in one native
  `activate` call. The old UI's activate-then-claim sequence was removed.
- Native optional/required update notices are visible before and after login.
  Required updates block new connections but permit disconnect. Polling does not
  replace an unfinished sign-in form. Displayed version comes from package.json;
  package version remains 0.2.7 until a release version is chosen.
- Approved close-to-disconnect-and-exit behavior and explicit sign-out were
  carried over. The old tray/hide-on-close behavior was not reintroduced.
- KL artwork and purple node-card treatment work outside preview. Completion
  still waits for the runtime's connected state. Backend descriptions are
  displayed as supplied; live RTT/load remain unavailable rather than simulated.
- Portal and its Admin actions are in `backend/portal.py`, with the real UI in
  `backend/static/portal`. Sections are Overview, Connect, Devices, Security and
  Documentation. Client settings remain Account, Appearance, Connection and
  Attribution; node Why/Specs live in Portal Documentation.
- Portal preserves account IDs, versioned usage rates and legacy subscription
  credentials. Password/disable/cleanup operations also invalidate Portal
  sessions. New Portal tables are added by the shared schema initializer.
- Normal subscriptions remain multi-node; Base64 is the same document encoded.
  `mode=auto` deliberately returns one eligible node at refresh time.
- Both existing installers include Portal dependencies and assets. The central
  installer's isolated migration validator also receives `portal.py`, and its
  original stop/backup/validate/start safeguards remain in place.
- The Admin node-guide proxy accepts up to 40 KiB so URL-encoded Chinese
  Why/Specs forms can reach the backend's 40,000-byte check. Other proxy body
  limits remain unchanged; the final Linux Nginx config test remains a deploy gate.

## Verification

Passed locally on Windows:

- `python backend/control.py self-test` — including administrator rate limiting
  and subscription checks; normal process exit.
- `python backend/check_portal.py` — mail, token/session lifecycle, quotas,
  replacement accounts, legacy credentials, HTTP guards and Admin actions.
  SMTP is mocked; no actual mail was sent.
- `python backend/probe.py self-test`.
- `python server/node_agent.py self-test`.
- `python backend/validate-migration.py --self-test` — preservation and repeated
  initialization checks against disposable databases.
- `bash backend/install-central.sh --self-test` and legacy installer syntax.
  These do not constitute an installation on a clean Linux server.
- `npm run build` and `npm test` in windows-client.
- `cargo test --manifest-path src-tauri/Cargo.toml --lib --locked` — 33 tests,
  including DPAPI and bundled-core configuration validation on this machine.
- Playwright: browser-runtime guard, connection/cancellation/node switching,
  30-second traffic chart, Rule annotation, responsive settings/attribution,
  and the new native-bridge contract check in `check-unified-runtime.js`.
- Portal browser check against the canonical backend's disposable HTTP fixture:
  real API login/profile, five tabs at 1280/390/320 px, subscription rotation,
  escaped guide text, missing-mail state and logout. This does not validate
  actual provider delivery or third-party client imports.

The handoff's production-host self-test failure was not reproduced locally.
That does not establish that the deployment environment has been repaired.

## Run the browser checks

Start the canonical Vite server, open its origin in Playwright CLI, then run the
`windows-client/scripts/check-*.js` files via `run-code --filename=...`.
They use the origin of the opened page, allowing another preview server to keep
running on port 1420 while this branch uses 1422.

For Portal, run `python backend/check_portal.py --serve-browser`, open its
loopback origin in a separate Playwright session, and run
`backend/check_portal_browser.js`. Default port is 8767; set
`SAM_PORTAL_TEST_PORT` when occupied. The test routes virtual HTTPS portal.test
to that local fixture. Stop the fixture after acceptance; its database is
disposable and contains no production data.

## Still required before publication or production activation

1. Recheck production drift and produce a full restore-tested migration backup
   containing the database (including domain observations), config, master key,
   node keys, probe config and matching code. The existing routine backup script
   deliberately removes domain observations and omits probe.json; it is not by
   itself a full migration rollback set.
2. Complete provider login, DNS/HTTPS, SMTP delivery and Support forwarding.
   Leave portal_origin unset until ready; no migration-code handout is required
   by the new Portal claim flow. Existing client APIs remain compatible.
3. Verify migration on a fresh production backup and verify Linux service-user
   installation/startup. Prior isolated candidate validation is historical
   evidence, not a new validation of today's production data.
4. Choose a new release version and build installation artifacts; test real
   Windows connections, upgrade/uninstall and proxy/TUN cleanup. macOS and
   Android device validation and old-client/Shadowrocket/Hiddify imports remain
   outstanding. No new package or release manifest was published here.
5. Resolve HK game-node openness, owned hostname and its proposed 1.4x rate in a
   separate operator change; do not infer those changes from this code merge.

Maintain this canonical source from now on. The older workspace and its isolated
candidate are provenance, not the source for the next deployment.

## Android UI follow-up — 2026-09-06

- Retained Compose Material 3 and Manrope, with neutral surfaces, restrained
  purple, system light/dark themes and matching system bars. The home screen
  prioritizes connection, node selection and remaining traffic; native buttons
  and scrollable layouts replace fixed-size decorative controls.
- Node names, descriptions and usage multipliers still come from the backend.
  Premium nodes use a purple name and bolt. Removed the placeholder RTT value,
  decorative faces, tips and inert app-routing/subscription controls.
- Login is the initial unauthenticated screen. Migration-code and in-app claim
  forms are replaced by the United Portal entry; activation-code registration,
  password login, credential storage and tunnel lifecycle remain on existing APIs.
  Portal recovery is a release dependency, not verified live functionality.
- Verified with `gradlew.bat :app:testDebugUnitTest :app:assembleDebug :app:lintDebug`:
  28 tests passed; Lint reported 0 errors and 12 warnings on existing code/assets.
  Added quota-boundary and light/dark text-contrast checks. Compose previews cover
  light, dark and 1.5x font scale; they were not rendered in this environment.
- Local artifact: `android-client/app/build/outputs/apk/debug/app-debug.apk`
  (arm64, debug signature, unchanged 0.2.7 / version code 13). This is not a
  production upgrade package. No connected Android device was available for
  visual, VPN or upgrade validation; those release checks remain outstanding.
