#!/usr/bin/env bash
set -euo pipefail

# Uninstall the standalone PURIFY installation.
APP_ID="io.purify.Purify"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/purify"
APP_DIR="$DATA_DIR/app"
LAUNCHER="$HOME/.local/bin/purify"
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESKTOP_FILE="$APPS_DIR/${APP_ID}.desktop"
ICON_FILE="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps/${APP_ID}.svg"

rm -f "$DESKTOP_FILE" "$LAUNCHER" "$ICON_FILE"
rm -rf "$APP_DIR"

if [[ "${1:-}" == "--purge-data" ]]; then
  rm -rf "${XDG_CONFIG_HOME:-$HOME/.config}/purify"
  rm -f "$DATA_DIR/history.db"
fi

if [[ -d "$DATA_DIR" ]] && [[ -z "$(ls -A "$DATA_DIR")" ]]; then
  rmdir "$DATA_DIR"
fi

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
fi

echo "PURIFY has been uninstalled."
