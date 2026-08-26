# Client Update Notice Design

## Decision

Windows and Android releases continue to be distributed only through
`https://download.samutcheck.pro`. The next client feature is a small,
platform-aware update notice that opens the official download. It is not a
general announcement system and it does not download or install code inside
the app.

Full OTA is deferred. The Windows installer is not Authenticode-signed, and
the Android package installer still requires platform-specific installation
handling and may require user confirmation. Tauri's updater also requires its
own update signature and release key lifecycle.

## Release Document

The download host publishes one atomically replaced `release.json`:

```json
{
  "schemaVersion": 1,
  "publishedAt": "2026-08-27T00:00:00Z",
  "platforms": {
    "windows-x64": {
      "version": "0.2.2",
      "minimumSupported": "0.2.0",
      "mandatory": false,
      "url": "https://download.samutcheck.pro/files/PRODUCT-VERSION.exe",
      "sha256": "64 lowercase hex characters",
      "notes": "Short release summary"
    },
    "android-arm64": {
      "version": "0.2.2",
      "versionCode": 8,
      "minimumSupported": "0.2.0",
      "mandatory": false,
      "url": "https://download.samutcheck.pro/files/PRODUCT-VERSION.apk",
      "sha256": "64 lowercase hex characters",
      "notes": "Short release summary"
    }
  }
}
```

Only HTTPS URLs on `download.samutcheck.pro` are accepted. Unknown fields,
invalid versions, invalid hashes, redirects to another host, or an older
Android `versionCode` make the document unusable.

## Client Behaviour

- Check after the main UI is usable and then at most once every 24 hours.
- A normal update shows release notes with `Download` and `Later` actions.
- A mandatory update disables new VPN connections and keeps a download action
  visible. It does not terminate an existing tunnel in the background.
- A failed, missing, stale, or invalid update document never blocks the app.
- `Download` opens the platform package on the official site in the system
  browser. Installation remains an explicit operating-system/user action.
- Android upgrades must keep the same application ID and signing key and use
  a higher `versionCode`.

## Publishing Order

1. Build and test the versioned packages from a clean commit.
2. Verify package signing where applicable and generate SHA-256 sidecars.
3. Upload packages and sidecars under immutable versioned names.
4. Verify HTTPS downloads, content length, Range support, and hashes.
5. Atomically replace `release.json` last.
6. Keep the previous packages available for recovery.

The server must never advertise an artifact that has not completed these
checks. A mandatory Windows release is not published until the Windows
signing and release process is considered trustworthy.

## Deferred OTA

Windows may later adopt Tauri Updater after update-signing key custody,
release signatures, safe tunnel shutdown, and rollback procedures are in
place. Android may later stage an APK through `PackageInstaller`, but user
confirmation and same-key upgrade rules still apply.

Official references:

- https://v2.tauri.app/plugin/updater/
- https://v2.tauri.app/distribute/sign/windows/
- https://developer.android.com/google/play/app-updates

## Verification

- Unit tests cover version comparison, platform selection, mandatory versus
  optional behaviour, invalid manifests, and the 24-hour check limit.
- UI tests cover download, later, offline startup, and connection blocking for
  a valid mandatory release.
- Release tests prove every advertised URL and SHA-256 before publication.

## Out of Scope

- Marketing or operational announcements.
- Silent installation.
- Background tunnel interruption.
- Cross-host download URLs.
- Tauri Updater or Android `PackageInstaller` integration in this phase.
