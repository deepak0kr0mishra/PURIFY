#!/usr/bin/env bash
set -euo pipefail

# Self-contained user-level installer for PURIFY.
# Copies the entire application into ~/.local/share/purify/app so deleting
# the source folder will NOT break or remove the installed app.

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_ID="io.purify.Purify"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/purify"
APP_DIR="$DATA_DIR/app"
BIN_DIR="$HOME/.local/bin"
LAUNCHER="$BIN_DIR/purify"
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESKTOP_FILE="$APPS_DIR/${APP_ID}.desktop"
ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
ICON_FILE="$ICON_DIR/${APP_ID}.svg"

echo "Installing PURIFY (self-contained copy)..."

mkdir -p "$APP_DIR" "$BIN_DIR" "$APPS_DIR" "$ICON_DIR"

# Replace previous installed app copy cleanly (leaves user history/settings intact)
rm -rf "$APP_DIR/purify"
cp -a "$SRC_DIR/purify" "$APP_DIR/purify"
find "$APP_DIR/purify" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true

# Copy icon
cp -f "$SRC_DIR/purify/resources/icons/${APP_ID}.svg" "$ICON_FILE"

# Create standalone launcher pointing ONLY to the installed copy
cat > "$LAUNCHER" <<EOF
#!/usr/bin/env bash
export PYTHONPATH="$APP_DIR\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 -m purify "\$@"
EOF
chmod +x "$LAUNCHER"

# Create desktop entry pointing to the standalone launcher & installed icon
cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Type=Application
Name=PURIFY
GenericName=System Cleaner
Comment=Know what's on your system — Ubuntu cleaner and app manager
Exec=$LAUNCHER
Icon=$APP_ID
Terminal=false
Categories=System;Utility;
Keywords=cleaner;cache;storage;packages;apt;snap;flatpak;uninstall;
StartupNotify=true
StartupWMClass=$APP_ID
EOF

# Refresh desktop database and icon cache if available
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor" >/dev/null 2>&1 || true
fi

echo "Done! Installed standalone PURIFY to:"
echo "  App files:     $APP_DIR/purify"
echo "  Launcher:      $LAUNCHER"
echo "  Icon:          $ICON_FILE"
echo "  Desktop entry: $DESKTOP_FILE"
echo "You can safely delete the source folder without breaking the installed app."
