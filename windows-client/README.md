# Sam's Hysteria2 desktop client

Windows 10/11 x64 and macOS 11+ client with a tray/menu-bar icon and Rule/Global modes.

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
