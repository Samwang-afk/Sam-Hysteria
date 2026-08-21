# Sam's Hysteria2 Windows client

Windows 10/11 x64 client with an elevated TUN, system tray, Rule and Global modes.

```powershell
.\scripts\fetch-runtime.ps1
npm ci
cargo test --manifest-path .\src-tauri\Cargo.toml --lib
npm run tauri build
```

`fetch-runtime.ps1` pins and verifies sing-box 1.13.19 and both CN rule sets before packaging. The NSIS installer is written below `src-tauri\target\release\bundle\nsis`.

The release build requests Administrator privileges at launch. Unsigned builds can trigger a Windows SmartScreen unknown-publisher warning.
