# Source and build instructions

The public source archive contains the application source in `android-client/`
and the complete sing-box v1.13.19 source in `sing-box/`. The matching Android
submodule source is included as the official pinned
`sing-box-for-android-aed2b6ea126e627fca2c6189a944000dcf5315b5.tar.gz` snapshot.
Keeping that snapshot nested preserves upstream filenames that Windows cannot
extract; no network checkout is required to rebuild the distributed client.

Pinned revisions:

- sing-box: `b5ebaa1fc0f2b94256180b95468e73ef53caa27d`
- sing-box Android: `aed2b6ea126e627fca2c6189a944000dcf5315b5`
- gomobile/gobind: `v0.1.12`

Required tools are JDK 17, Go 1.24.13, Android SDK 36, Android NDK 29, and the
Android SDK command-line tools. Set `ANDROID_HOME`, `ANDROID_NDK_HOME`, and put
the Go bin directory on `PATH`.

Build `libbox.aar`:

```sh
cd sing-box
go install github.com/sagernet/gomobile/cmd/gomobile@v0.1.12
go install github.com/sagernet/gomobile/cmd/gobind@v0.1.12
go run ./cmd/internal/build_libbox -target android
cp libbox.aar ../android-client/app/libs/libbox.aar
```

The nested Android snapshot is corresponding source for the pinned upstream
submodule. On a case-sensitive Unix filesystem it can be restored in place when
needed:

```sh
tar -xzf sing-box-for-android-aed2b6ea126e627fca2c6189a944000dcf5315b5.tar.gz
mv sing-box-for-android-aed2b6ea126e627fca2c6189a944000dcf5315b5 sing-box/clients/android
```

Build the Android app:

```sh
cd ../android-client
./gradlew :app:assembleRelease
```

Without the owner's private signing properties, Gradle produces an unsigned
release. Use your own Android signing key for a signed derivative. The owner's
signing key, activation codes, server credentials, and local caches are not part
of the corresponding source.

The application and embedded libbox are distributed under GPL-3.0-or-later.
See `THIRD_PARTY_NOTICES.md` and the license files in the source archive.

## Create the corresponding-source archive

From a committed project revision, use PowerShell 7 and place all temporary
and output data on a volume with enough free space:

```powershell
./android-client/package-source.ps1 `
  -OutputPath D:/release/Sam-Hysteria-0.2.10-source.zip `
  -WorkDirectory D:/release/source-work `
  -Revision HEAD `
  -Version 0.2.10
```

The script downloads only the two pinned official GitHub source snapshots,
keeps the Android snapshot intact, writes their SHA-256 values to
`UPSTREAM_SOURCES.sha256`, and refuses to overwrite an existing output. It also
verifies that `gradlew` has LF line endings and executable ZIP metadata and that
the build instructions, third-party notices, and upstream license are present.
