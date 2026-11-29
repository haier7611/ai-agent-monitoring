#!/bin/bash
# Builds the menu bar app (ADR-013, spec 4.7) with the installed Xcode
# toolchain - no Xcode project, no third-party packages.
#
#   scripts/build_menubar.sh           release build: build/AI Agent Monitoring.app (universal, ad-hoc signed)
#   scripts/build_menubar.sh --debug   debug build:   build/debug/AI Agent Monitoring.app (test hooks, fake login item)
#   scripts/build_menubar.sh --test    compiles and runs the unit tests in menubar/Tests
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/menubar/Sources"
MODE="${1:-release}"
NAME="AI Agent Monitoring"
EXE="AIAgentMonitoring"
MIN_MACOS="13.0"

SWIFTC="$(xcrun --find swiftc)"
SDK="$(xcrun --sdk macosx --show-sdk-path)"
HOST_ARCH="$(uname -m)"

if [ "$MODE" = "--test" ]; then
    OUT="$ROOT/build/tests"
    mkdir -p "$OUT"
    "$SWIFTC" -swift-version 5 -sdk "$SDK" -target "$HOST_ARCH-apple-macos$MIN_MACOS" \
        "$SRC/Model.swift" "$SRC/LoginItem.swift" "$SRC/TokenStore.swift" "$SRC/Supervisor.swift" \
        "$SRC/Logo.swift" "$ROOT/menubar/Tests/main.swift" -o "$OUT/menubar-tests"
    "$OUT/menubar-tests"
    exit $?
fi

case "$MODE" in
    release|--release) OUT="$ROOT/build"; FLAGS=(-Osize -Xlinker -dead_strip); ARCHS=(arm64 x86_64) ;;
    --debug) OUT="$ROOT/build/debug"; FLAGS=(-Onone -g -D DEBUG); ARCHS=("$HOST_ARCH") ;;
    *) echo "usage: $0 [--debug | --test]" >&2; exit 2 ;;
esac

APP="$OUT/$NAME.app"
TMP="$OUT/.obj"
rm -rf "$APP" "$TMP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources" "$TMP"

BINS=()
for arch in "${ARCHS[@]}"; do
    "$SWIFTC" -swift-version 5 "${FLAGS[@]}" -sdk "$SDK" -target "$arch-apple-macos$MIN_MACOS" \
        -framework AppKit -framework ServiceManagement \
        "$SRC"/*.swift -o "$TMP/$EXE-$arch"
    BINS+=("$TMP/$EXE-$arch")
done
lipo -create "${BINS[@]}" -output "$APP/Contents/MacOS/$EXE"
if [ "$MODE" != "--debug" ]; then
    strip -x "$APP/Contents/MacOS/$EXE"   # local symbols only; smaller file, nothing else changes
fi

# App icon (ADR-016): drawn from the colour mark in Logo.swift by a small
# build-time tool (CoreGraphics), packed by iconutil. System tools only, offline.
"$SWIFTC" -swift-version 5 -sdk "$SDK" -target "$HOST_ARCH-apple-macos$MIN_MACOS" \
    "$SRC/Logo.swift" "$ROOT/menubar/Tools/make_icon/main.swift" -o "$TMP/make_icon"
"$TMP/make_icon" "$TMP/AppIcon.iconset"
iconutil -c icns "$TMP/AppIcon.iconset" -o "$APP/Contents/Resources/AppIcon.icns"
rm -rf "$TMP"

# Info.plist with the package version.
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROOT/ai_agent_monitoring/__init__.py")"
cp "$ROOT/menubar/Info.plist" "$APP/Contents/Info.plist"
if [ -n "$VERSION" ]; then
    plutil -replace CFBundleShortVersionString -string "$VERSION" "$APP/Contents/Info.plist"
fi
plutil -lint "$APP/Contents/Info.plist" >/dev/null

# The Python monitor (stdlib only), without caches.
rsync -a --delete --exclude '__pycache__' --exclude '*.pyc' \
    "$ROOT/ai_agent_monitoring" "$APP/Contents/Resources/"
cp "$ROOT/LICENSE" "$APP/Contents/Resources/LICENSE"

codesign --force --sign - --timestamp=none "$APP"
codesign --verify --strict "$APP"
echo "built: $APP ($(lipo -archs "$APP/Contents/MacOS/$EXE"), version ${VERSION:-unknown})"
