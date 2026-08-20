# Source and build instructions

The public source archive contains the application source in `android-client/`,
sing-box v1.13.19 in `sing-box/`, and the matching Android client source in the
nested `sing-box-android-aed2b6e.zip` archive. The nested archive avoids changing
upstream filenames when the corresponding source is packaged on Windows.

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
