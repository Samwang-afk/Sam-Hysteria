# Sam's Hysteria2 desktop client

Windows 10/11 x64 and macOS 11+ client with the Gen3 interface and Rule, Global and opt-in Strict modes. Closing the window disconnects and exits; Strict mode asks for confirmation, and failed cleanup prevents exit.

## Local verification

Run `npm run dev -- --host 127.0.0.1 --port 1422` and open `http://127.0.0.1:1422/?preview=connected` for simulated UI interactions. The browser root explains that real sign-in requires the desktop runtime. Preview routes are development-only.

Run `npm run build`, `npm test`, and the Rust tests below. With a Playwright CLI browser opened on that Vite origin, run `playwright-cli run-code --filename=windows-client/scripts/check-unified-runtime.js` from the repository root. The other `check-*.js` scripts use the opened origin too. These checks simulate the native bridge; they do not establish a VPN tunnel.

Registration and account recovery open United Portal. Native sign-in uses account identity and password; activation-code and migration-code commands are removed. Optional updates can be dismissed; required updates block new connections while still permitting disconnect. The package version supplies the displayed version.

KL artwork works in both preview and desktop mode. Connection completion comes from the native runtime, never animation timing. Live charts use native upload/download counters, IPv4 ICMP RTT and node-agent CPU samples. Missing or stale samples are unavailable, not fabricated. Node descriptions remain backend-managed. Why/Specs live in United Portal Documentation.

## Windows

```powershell
.\scripts\fetch-runtime.ps1
npm ci
cargo test --manifest-path .\src-tauri\Cargo.toml --lib
npm run tauri build
```

`fetch-runtime.ps1` pins and verifies sing-box 1.13.19 and both CN rule sets before packaging. The NSIS installer is written below `src-tauri\target\release\bundle\nsis`.

The release build requests Administrator privileges at launch. Unsigned builds can trigger a Windows SmartScreen unknown-publisher warning.

## macOS

Push a `macos-v*` tag to build one Universal DMG for Apple Silicon and Intel on GitHub Actions. The workflow pins both sing-box archives, merges them with `lipo`, and publishes the DMG with a SHA-256 file.

Rule and Global use macOS HTTP, HTTPS and SOCKS proxy settings. Apps that ignore those settings and UDP traffic require Strict mode. Administrator authorization is reused by a restricted helper during the application session; reopening the app may ask again. The GUI runs as the logged-in user.

Strict uses an IPv4/IPv6 TUN and remote DNS without the mainland whitelist. It is not an independent kill switch: disconnecting, quitting or losing the core can restore direct networking. Enable and exit dialogs explain this boundary.

Appearance includes Show in Dock (saved and applied immediately) and Launch at login (off by default). Install the app in /Applications before enabling login startup. Startup opens the client without automatically connecting. Dock behavior and logout/login startup still require physical Mac acceptance.

The Universal build is ad-hoc signed and not notarized. Native CI checks the helper, tunnel routing/restoration, architectures, signatures, and mounted DMG contents; it does not certify real account traffic or physical-device behavior.
