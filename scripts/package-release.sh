#!/bin/bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DIST="$ROOT/dist"
VERSION="$(python3 -c 'import json; print(json.load(open("'"$ROOT"'/extension/manifest.json"))["version"])')"
STAGE="$(mktemp -d)"

cleanup() { rm -rf "$STAGE"; }
trap cleanup EXIT

mkdir -p "$DIST"
rm -f "$DIST"/yt-save-widget-*-"$VERSION".zip

copy_common() {
  local dest="$1"
  mkdir -p "$dest/extension" "$dest/native-host" "$dest/scripts"
  cp -R "$ROOT/extension/." "$dest/extension/"
  cp "$ROOT/native-host/host.py" "$dest/native-host/host.py"
  cp "$ROOT/native-host/extension_id.txt" "$dest/native-host/extension_id.txt"
  cp "$ROOT/README.md" "$dest/README.md"
}

MAC="$STAGE/yt-save-widget-macos-$VERSION"
copy_common "$MAC"
cp "$ROOT/scripts/install-macos.sh" "$MAC/scripts/install-macos.sh"
chmod +x "$MAC/scripts/install-macos.sh" "$MAC/native-host/host.py"
(
  cd "$STAGE"
  zip -qr "$DIST/yt-save-widget-macos-$VERSION.zip" "yt-save-widget-macos-$VERSION"
)

WIN="$STAGE/yt-save-widget-windows-$VERSION"
copy_common "$WIN"
cp "$ROOT/scripts/install-windows.ps1" "$WIN/scripts/install-windows.ps1"
cp "$ROOT/scripts/install-windows.bat" "$WIN/scripts/install-windows.bat"
(
  cd "$STAGE"
  zip -qr "$DIST/yt-save-widget-windows-$VERSION.zip" "yt-save-widget-windows-$VERSION"
)

echo "$DIST/yt-save-widget-macos-$VERSION.zip"
echo "$DIST/yt-save-widget-windows-$VERSION.zip"
