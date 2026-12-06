#!/bin/bash
# Builds ~/VG/helpers/VG Mic.app (separate tiny app; VG.app is never touched).
set -euo pipefail
cd "$(dirname "$0")"
APP="../VG Mic.app"
rm -rf "$APP.tmp" && mkdir -p "$APP.tmp/Contents/MacOS"
cp Info.plist "$APP.tmp/Contents/Info.plist"
xcrun swiftc -O -o "$APP.tmp/Contents/MacOS/VGMic" main.swift -framework AppKit -framework AVFoundation
codesign --force --sign - --identifier ru.hivi.vg.mic "$APP.tmp"
rm -rf "$APP" && mv "$APP.tmp" "$APP"
echo "built $APP"
