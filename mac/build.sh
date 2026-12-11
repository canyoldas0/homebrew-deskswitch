#!/bin/bash
# Build DeskSwitch.app from mac/Sources with swiftc (Command Line Tools are enough, no Xcode project).
# usage: build.sh [out_dir] [version]
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
out="${1:-$here/build}"
version="${2:-$(cat "$here/VERSION")}"
app="$out/DeskSwitch.app"
rm -rf "$app"
mkdir -p "$app/Contents/MacOS" "$out/ModuleCache"
swiftc -O -swift-version 5 -target "$(uname -m)-apple-macos13.0" \
  -module-cache-path "$out/ModuleCache" \
  -framework AppKit -framework IOKit -framework CoreGraphics -framework Network \
  -o "$app/Contents/MacOS/DeskSwitch" "$here"/Sources/*.swift
sed "s/__VERSION__/$version/g" "$here/Info.plist" > "$app/Contents/Info.plist"
codesign --force --sign - "$app"
echo "built $app ($version)"
