#!/usr/bin/env bash
set -euo pipefail

# One-line installer for PURIFY on Ubuntu / Debian-based Linux.
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/deepak0kr0mishra/PURIFY/main/scripts/bootstrap.sh | bash

REPO_URL="https://github.com/deepak0kr0mishra/PURIFY.git"

# Check required system dependencies; only prompt sudo apt if something is missing.
missing=()
for pkg_check in \
  "python3:python3" \
  "python3-gi:python3-gi" \
  "gir1.2-gtk-4.0:gir1.2-gtk-4.0" \
  "gir1.2-adw-1:gir1.2-adw-1" \
  "python3-apt:python3-apt" \
  "git:git"; do
  pkg="${pkg_check%%:*}"
  if ! dpkg -s "$pkg" >/dev/null 2>&1; then
    missing+=("$pkg")
  fi
done

if ((${#missing[@]} > 0)); then
  echo "Installing required packages: ${missing[*]}"
  sudo apt-get update -qq
  sudo apt-get install -y "${missing[@]}"
fi

TMP_DIR="$(mktemp -d -t purify-install-XXXXXX)"
trap 'rm -rf "$TMP_DIR"' EXIT

echo "Downloading PURIFY..."
git clone --depth 1 "$REPO_URL" "$TMP_DIR/PURIFY"

bash "$TMP_DIR/PURIFY/scripts/install.sh"
echo ""
echo "PURIFY is ready! Launch it from your app menu or run: purify"
