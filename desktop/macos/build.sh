#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
destination="${1:-$HOME/Applications}/Lodge.app"
if [[ -e "$destination" ]]; then
  echo "An app already exists at $destination. Choose an empty output directory." >&2
  exit 1
fi
mkdir -p "$(dirname "$destination")"
stage="$(mktemp -d "$(dirname "$destination")/.lodge-build.XXXXXXXX")"
trap 'rm -rf "$stage"' EXIT
bundle="$stage/Lodge.app/Contents"
mkdir -p "$bundle/MacOS" "$bundle/Resources" "$stage/Lodge.iconset"
cp Info.plist "$bundle/"
xcrun swiftc -O -warnings-as-errors -target "$(uname -m)-apple-macos14" ./*.swift -o "$bundle/MacOS/Lodge"
# 128 px and up show the mark with the name. 16 and 32 px keep the bare mark,
# because the word is unreadable at that size.
for size in 16 32 128 256 512; do
  source_icon=../../frontend/public/favicon/android-chrome-512x512.png
  [[ "$size" -le 32 ]] && source_icon=../../frontend/public/favicon/icon-256.png
  for scale in 1 2; do
    suffix=""; [[ "$scale" == 1 ]] || suffix="@2x"
    sips -z "$((size * scale))" "$((size * scale))" "$source_icon" \
      --out "$stage/Lodge.iconset/icon_${size}x${size}${suffix}.png" >/dev/null
  done
done
iconutil -c icns "$stage/Lodge.iconset" -o "$bundle/Resources/Lodge.icns"
codesign --force --sign - --options runtime --entitlements entitlements.plist "$stage/Lodge.app"
codesign --verify --strict "$stage/Lodge.app"
mv "$stage/Lodge.app" "$destination"
echo "$destination"
