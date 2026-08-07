#!/bin/zsh
set -euo pipefail

PROJECT_DIR="${0:A:h}"
APP_SUPPORT_DIR="$HOME/Library/Application Support/Codex Token Monitor"
APPLICATIONS_DIR="$HOME/Applications"
APP_SOURCE="$PROJECT_DIR/dist/Codex Token Monitor.app"
APP_DESTINATION="$APPLICATIONS_DIR/Codex Token Monitor.app"
COLLECTOR_DESTINATION="$APP_SUPPORT_DIR/collector.py"
LAUNCH_AGENTS_DIR="$HOME/Library/LaunchAgents"
LAUNCH_AGENT="$LAUNCH_AGENTS_DIR/com.kappu.codex-token-monitor.collector.plist"
CODEX_CONFIG_DIR="${CODEX_HOME:-$HOME/.codex}"

"$PROJECT_DIR/build-app.sh"
mkdir -p "$APPLICATIONS_DIR" "$APP_SUPPORT_DIR" "$LAUNCH_AGENTS_DIR"

pkill -x CodexTokenMonitor 2>/dev/null || true
rm -rf "$APP_DESTINATION"
cp -R "$APP_SOURCE" "$APP_DESTINATION"
cp "$PROJECT_DIR/Sources/CodexTokenMonitor/Resources/collector.py" "$COLLECTOR_DESTINATION"
chmod 755 "$COLLECTOR_DESTINATION"

if [[ -d "$CODEX_CONFIG_DIR" ]]; then
    /usr/bin/python3 "$PROJECT_DIR/scripts/install-hooks.py" --collector "$COLLECTOR_DESTINATION"
    HOOK_STATUS="Codex chiederà di esaminare e autorizzare i nuovi hook."
else
    HOOK_STATUS="Codex non rilevato: nessun hook Codex è stato installato."
fi

sed "s|__COLLECTOR_PATH__|$COLLECTOR_DESTINATION|g" \
    "$PROJECT_DIR/scripts/com.kappu.codex-token-monitor.collector.plist" > "$LAUNCH_AGENT"

launchctl bootout "gui/$(id -u)" "$LAUNCH_AGENT" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$LAUNCH_AGENT"
open "$APP_DESTINATION"

echo "Installed: $APP_DESTINATION"
echo "$HOOK_STATUS"
