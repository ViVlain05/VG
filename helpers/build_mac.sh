#!/bin/bash
# Portable VG.app for anyone (no Homebrew, no ~/VG checkout): its own Python 3.12 (python-build-standalone via uv)
# with VG's packages in Contents/Resources/python, the code from the last commit in Resources/code, launcher/boot.py
# copies it to ~/Library/Application Support/VG/code and runs it there (so updates can replace it).
# Run on the Mac from ~/VG:  bash helpers/build_mac.sh   ->  ~/VG-releases/VG-<version>.dmg
# The app is ad-hoc signed (no Apple developer ID): on another Mac the first start is right-click → «Открыть».
set -euo pipefail
cd "$(dirname "$0")/.."
UV=$(command -v uv || echo /opt/homebrew/bin/uv)
V=$(cat VERSION); B=$(date +%Y%m%d%H%M)
OUT="$HOME/VG-releases/build-mac"; APP="$OUT/VG.app"; C="$APP/Contents"; R="$C/Resources"
rm -rf "$OUT"; mkdir -p "$C/MacOS" "$R/code"

echo "== python"
"$UV" python install 3.12 >/dev/null
PYBIN=$("$UV" python find --managed-python 3.12)
PYROOT=$(cd "$(dirname "$PYBIN")/.." && pwd -P)
cp -R "$PYROOT" "$R/python"
rm -f "$R/python/lib/python3.12/EXTERNALLY-MANAGED"
"$UV" pip install --quiet --python "$R/python/bin/python3" \
  flask requests pywebview "yt-dlp[default,curl-cffi]" mutagen pycryptodomex brotli websockets certifi
# pip wrote this build folder into the scripts' #! lines (bin/yt-dlp, which VD runs, would break on any other Mac,
# and they'd carry the builder's home path): make them find python3 next to themselves, wherever VG.app lives
for f in "$R/python/bin/"*; do
  if [ -f "$f" ] && head -c 2 "$f" | grep -q '#!' && head -1 "$f" | grep -q "$R"; then
    { printf '#!/bin/sh\n'"'''exec' \"\$(dirname -- \"\$0\")/python3\" \"\$0\" \"\$@\"\n' '''\n"; tail -n +2 "$f"; } > "$f.tmp"
    chmod 755 "$f.tmp"; mv "$f.tmp" "$f"
  fi
done
for p in "$R/python" "$PYROOT"; do                   # build-time prefixes (uv's own folder too) -> the installed one
  sed -i '' "s#$p#/Applications/VG.app/Contents/Resources/python#g" "$R/python/lib/python3.12/_sysconfigdata__darwin_darwin.py"
done

echo "== code"
git archive HEAD VERSION app engines launcher/boot.py bundle/icon_1024.png | tar -x -C "$R/code"
mkdir -p "$R/code/helpers/VG Mic.app/Contents/MacOS"                 # the mic helper (voice commands in VE)
cp helpers/vgmic/Info.plist "$R/code/helpers/VG Mic.app/Contents/Info.plist"
xcrun swiftc -O -o "$R/code/helpers/VG Mic.app/Contents/MacOS/VGMic" helpers/vgmic/main.swift -framework AppKit -framework AVFoundation
codesign --force --sign - --identifier app.vg.desktop.mic "$R/code/helpers/VG Mic.app"
echo "$B" > "$R/code/BUILD"
cp launcher/boot.py "$R/boot.py"
find "$R" -name __pycache__ -type d -prune -exec rm -rf {} +
rm -rf "$R/python/lib/python3.12/test" "$R/python/lib/python3.12/idlelib" "$R/python/lib/python3.12/tkinter" \
       "$R/python/lib/python3.12/turtledemo" "$R/python/share"

echo "== bundle"
clang -O2 -Wall -o "$C/MacOS/VG" launcher/vg_launcher.c
cp bundle/Info.plist "$C/Info.plist"
plutil -replace CFBundleShortVersionString -string "$V" "$C/Info.plist"
plutil -replace CFBundleVersion -string "$B" "$C/Info.plist"
plutil -replace CFBundleIdentifier -string "app.vg.desktop" "$C/Info.plist"
plutil -insert NSMicrophoneUsageDescription -string "VG слушает голосовые команды и диктовку" "$C/Info.plist" 2>/dev/null || true
cp bundle/VG.icns "$R/VG.icns"
xattr -cr "$APP"
codesign --force --deep --sign - "$APP" >/dev/null 2>&1

echo "== dmg"
STAGE="$OUT/dmg"; mkdir -p "$STAGE"; cp -R "$APP" "$STAGE/"; ln -s /Applications "$STAGE/Applications"
DMG="$HOME/VG-releases/VG-$V.dmg"; rm -f "$DMG"
hdiutil create -quiet -volname "VG" -srcfolder "$STAGE" -ov -format UDZO "$DMG"
du -sh "$APP" "$DMG"
