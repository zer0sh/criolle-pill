#!/usr/bin/env bash
# Criolle Pill one-line installer.
#
#   curl -fsSL https://raw.githubusercontent.com/zer0sh/criolle-pill/main/install.sh | bash
#
# Downloads the .deb from the latest GitHub release and installs it with apt.
set -euo pipefail

REPO="zer0sh/criolle-pill"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

command -v curl >/dev/null || { echo "curl is required" >&2; exit 1; }
command -v sudo >/dev/null || { echo "sudo is required" >&2; exit 1; }

URL="$(curl -fsSL "https://api.github.com/repos/$REPO/releases/latest" \
  | grep 'browser_download_url' | grep '\.deb' | head -n 1 | cut -d'"' -f4)"
[ -n "$URL" ] || { echo "No .deb asset found in the latest release" >&2; exit 1; }

echo "Downloading $URL"
curl -fL "$URL" -o "$TMP/criolle-pill.deb"
sudo apt install -y "$TMP/criolle-pill.deb"
echo "Criolle Pill installed. Run it with: criolle-pill"
