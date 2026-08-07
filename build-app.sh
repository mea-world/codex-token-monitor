#!/bin/zsh
set -euo pipefail

PROJECT_DIR="${0:A:h}"
APP_NAME="Codex Token Monitor.app"
DIST_DIR="$PROJECT_DIR/dist"
APP_DIR="$DIST_DIR/$APP_NAME"

cd "$PROJECT_DIR"
mkdir -p "$PROJECT_DIR/.build/module-cache" "$PROJECT_DIR/.build/swiftpm-cache"
export CLANG_MODULE_CACHE_PATH="$PROJECT_DIR/.build/module-cache"
export SWIFTPM_MODULECACHE_OVERRIDE="$PROJECT_DIR/.build/module-cache"
export XDG_CACHE_HOME="$PROJECT_DIR/.build/swiftpm-cache"

swift build -c release --disable-sandbox
BIN_DIR="$(swift build -c release --disable-sandbox --show-bin-path)"

rm -rf "$APP_DIR"
mkdir -p "$APP_DIR/Contents/MacOS" "$APP_DIR/Contents/Resources"
cp "$BIN_DIR/CodexTokenMonitor" "$APP_DIR/Contents/MacOS/CodexTokenMonitor"
cp "$PROJECT_DIR/Info.plist" "$APP_DIR/Contents/Info.plist"

for resource_bundle in "$BIN_DIR"/*.bundle; do
    if [[ -d "$resource_bundle" ]]; then
        cp -R "$resource_bundle" "$APP_DIR/Contents/Resources/"
    fi
done

codesign --force --deep --sign - "$APP_DIR"
codesign --verify --deep --strict "$APP_DIR"
echo "$APP_DIR"
