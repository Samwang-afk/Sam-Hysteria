# Sam's Hysteria2 desktop client

Windows 10/11 x64 and macOS 11+ client with Rule/Global modes. Closing the window disconnects and exits.

## UI preview

```powershell
npm run dev -- --host 127.0.0.1
```

Open `http://127.0.0.1:1420/?preview=login` for the offline interactive prototype. Other useful initial states are `register`, `idle`, `nodes`, `connecting`, `auth`, `node`, `authorized`, `connected`, `reconnecting`, `failed`, and `settings`.

The preview marks all simulated account, quota, node, and connection values. `Prototype lab` appears only on preview URLs.

The connection screen follows the local `sams-hy2-restudy.html` reference: warm dark surfaces, a capsule that becomes the local endpoint, and progressively revealed links. The connection DOM persists across runtime updates, so status polling and settings do not restart its animations. Dark is the initial theme; saved appearance preferences and reduced motion are respected.

For the connection interaction check, start Vite, open an installed `playwright-cli` session, then run `playwright-cli run-code --filename=scripts/check-connection.js` from this directory. It covers cancellation races, persistent DOM, recovery, settings, keyboard navigation, and 320/390px layouts. The preview uses simulated connections; this check does not establish a real VPN tunnel.

Current production boundaries:

- Connection stages map to Rust runtime states; `connected` is never inferred from animation timing.
- The backend does not expose RTT yet, so the UI shows `not measured`.
- Unexpected disconnect retry limits and Windows traffic blocking are not implemented and are not claimed by the UI.
- Registration uses the existing activation flow and claims the account password when the returned session requires it.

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

The macOS build uses the operating system's HTTP, HTTPS and SOCKS proxy settings. It asks for an administrator password while connecting and restoring those settings. Apps that ignore the system proxy and UDP traffic are not tunneled. The current test build is ad-hoc signed and not notarized.
