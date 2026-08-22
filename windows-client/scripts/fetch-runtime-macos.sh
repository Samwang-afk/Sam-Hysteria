#!/bin/sh
set -eu

version="1.13.19"
root="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
resources="$root/src-tauri/resources"
binaries="$resources/binaries"
rules="$resources/rules"
licenses="$resources/licenses"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT INT TERM

mkdir -p "$binaries" "$rules" "$licenses"

fetch() {
  url="$1"
  output="$2"
  curl --fail --location --retry 3 --connect-timeout 15 --output "$output" "$url"
}

verify() {
  expected="$1"
  path="$2"
  echo "$expected  $path" | shasum -a 256 --check >/dev/null
}

fetch_core() {
  arch="$1"
  expected="$2"
  archive="$work/sing-box-$arch.tar.gz"
  extracted="$work/$arch"

  fetch "https://github.com/SagerNet/sing-box/releases/download/v$version/sing-box-$version-darwin-$arch.tar.gz" "$archive"
  verify "$expected" "$archive"
  mkdir -p "$extracted"
  tar -xzf "$archive" -C "$extracted"
  find "$extracted" -type f -name sing-box -print -quit
}

amd64="$(fetch_core amd64 31ee722237d95774e101fbffeae6be6776249c5f7db229ad8ff00b45b22e6a00)"
arm64="$(fetch_core arm64 23bf191906f2dfc9f00e9f0092f274f3426ba9377327e903ff94e636b64d0997)"
lipo -create "$amd64" "$arm64" -output "$binaries/sing-box"
chmod 755 "$binaries/sing-box"
lipo -verify_arch x86_64 arm64 "$binaries/sing-box"
codesign --force --sign - "$binaries/sing-box"
shasum -a 256 "$binaries/sing-box" > "$binaries/sing-box.sha256"

fetch "https://raw.githubusercontent.com/SagerNet/sing-geosite/a70ce9f1f078f129cd40500f0bc0aee6eb6d59cd/geosite-cn.srs" "$rules/geosite-cn.srs"
fetch "https://raw.githubusercontent.com/SagerNet/sing-geoip/b9c5e675b4d5359d4b47f4434fa7ae77e9991306/geoip-cn.srs" "$rules/geoip-cn.srs"
verify 40b73b6ceb3571fed76e5811b06865ce4c9a709b7ccfa3297d22656eedf27866 "$rules/geosite-cn.srs"
verify 0acf5dad38fba9db2dade29ce5e4edc6902220944f30628ae46ed16cb0ec5edd "$rules/geoip-cn.srs"

fetch "https://raw.githubusercontent.com/SagerNet/sing-box/v$version/LICENSE" "$licenses/sing-box-LICENSE.txt"
fetch "https://raw.githubusercontent.com/SagerNet/sing-geosite/dd64ae0ebf2ee69166c0510042b3e96c085f27df/LICENSE" "$licenses/sing-geosite-LICENSE.txt"
fetch "https://raw.githubusercontent.com/SagerNet/sing-geoip/ecd02c178af5efbac38d427a8d178f940327de1f/LICENSE" "$licenses/sing-geoip-LICENSE.txt"

echo "Pinned universal macOS runtime is ready."
