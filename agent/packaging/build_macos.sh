#!/bin/bash
# Builds dist/DeskSwitchAgent.app (menu-bar app, no Dock icon). Run on the Mac, from agent/:
#   ./packaging/build_macos.sh
# Needs: python3 (3.11+). Optional: m1ddc (brew install m1ddc) — bundled into the app if found.
set -euo pipefail
cd "$(dirname "$0")/.."

PY=${PYTHON:-python3}
if [ ! -d .venv-mac ]; then "$PY" -m venv .venv-mac; fi
VPY=.venv-mac/bin/python
$VPY -m pip install -q --upgrade pip
$VPY -m pip install -q -e ".[tray,macos,dev]" pyinstaller

# icon: png -> icns
$VPY packaging/make_icon.py build/icons
ICONSET=build/icons/icon.iconset
rm -rf "$ICONSET"; mkdir -p "$ICONSET"
for s in 16 32 128 256; do
  sips -z $s $s build/icons/icon.png --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  sips -z $((s*2)) $((s*2)) build/icons/icon.png --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o build/icons/icon.icns

EXTRA=()
M1DDC=$(command -v m1ddc || true)
if [ -n "$M1DDC" ]; then
  echo "bundling m1ddc from $M1DDC"
  EXTRA+=(--add-binary "$M1DDC:.")
else
  echo "WARNING: m1ddc not found; the app will look for it in Homebrew at runtime (brew install m1ddc)"
fi

$VPY -m PyInstaller --noconfirm --clean --windowed \
  --name DeskSwitchAgent \
  --osx-bundle-identifier com.deskswitch.agent \
  --icon "$PWD/build/icons/icon.icns" \
  --hidden-import pystray._darwin \
  --distpath dist --workpath build/pyinstaller --specpath build \
  ${EXTRA[@]+"${EXTRA[@]}"} \
  packaging/launcher.py

APP=dist/DeskSwitchAgent.app
/usr/libexec/PlistBuddy -c "Add :LSUIElement bool true" "$APP/Contents/Info.plist" 2>/dev/null \
  || /usr/libexec/PlistBuddy -c "Set :LSUIElement true" "$APP/Contents/Info.plist"
codesign --force --deep --sign - "$APP"   # ad-hoc signature so macOS runs it locally

# Disk image for the other Macs: open it, drag the app onto Applications.
VERSION=$($VPY -c "import deskswitch_agent as d; print(d.__version__)")
DMG=dist/DeskSwitchAgent-$VERSION-$(uname -m).dmg
STAGE=build/dmg
rm -rf "$STAGE" "$DMG"; mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -volname "DeskSwitch Agent" -srcfolder "$STAGE" -fs HFS+ -format UDZO -ov "$DMG" >/dev/null

echo
echo "Built $APP and $DMG"
echo "Install:  cp -R $APP /Applications/ && open /Applications/DeskSwitchAgent.app"
echo "Other Macs: open $DMG, drag DeskSwitchAgent to Applications. Unsigned app: the first launch needs"
echo "  System Settings > Privacy & Security > 'Open Anyway' (or: xattr -dr com.apple.quarantine /Applications/DeskSwitchAgent.app)"
echo "Then enable 'Oturum açılınca başlat' from the menu-bar icon (writes ~/Library/LaunchAgents/com.deskswitch.agent.plist)."
