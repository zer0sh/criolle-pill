#!/usr/bin/env bash
# Build criolle-pill_<version>_all.deb from ai-agent/chat.
#
#   ./build-deb.sh            # version from packaging/VERSION
#   ./build-deb.sh 0.2.0      # explicit version (CI passes the tag's version)
#   OUT_DIR=dist ./build-deb.sh
#
# Only needs bash + dpkg-deb. See BUILD.md.
set -euo pipefail
umask 022

PKG_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_DIR="$(dirname "$PKG_DIR")"
VERSION="${1:-$(tr -d '[:space:]' < "$PKG_DIR/VERSION")}"
VERSION="${VERSION#criolle-pill-v}"
VERSION="${VERSION#v}"
OUT_DIR="${OUT_DIR:-$PKG_DIR/dist}"
NAME="criolle-pill"
APP_ID="zer0sh.criolle.pill"

if ! [[ "$VERSION" =~ ^[0-9]+(\.[0-9]+)*([~+.-][0-9A-Za-z.~+-]+)?$ ]]; then
  echo "Invalid version: '$VERSION'" >&2
  exit 1
fi
command -v dpkg-deb >/dev/null || { echo "dpkg-deb not found (sudo apt install dpkg)" >&2; exit 1; }

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
ROOT="$STAGE/$NAME"
LIB="$ROOT/usr/lib/$NAME"

# ── App files ────────────────────────────────────────────────────────────────
install -d "$LIB/connectors" "$ROOT/usr/bin" "$ROOT/usr/share/applications" \
  "$ROOT/usr/share/icons/hicolor/scalable/apps" "$ROOT/usr/share/doc/$NAME" "$ROOT/DEBIAN"
install -m 0644 "$SRC_DIR"/*.py "$LIB/"
install -m 0644 "$SRC_DIR"/connectors/*.py "$LIB/connectors/"
cp -r "$SRC_DIR/icons" "$LIB/icons"   # also the custom symbolic icons (broom, …)
find "$LIB" -name '__pycache__' -prune -exec rm -rf {} +
find "$LIB" -type d -exec chmod 0755 {} +
find "$LIB" -type f -exec chmod 0644 {} +

# Launcher, desktop entry, app icon (same SVG the tray and notifications use)
install -m 0755 "$PKG_DIR/criolle-pill" "$ROOT/usr/bin/$NAME"
install -m 0644 "$PKG_DIR/$APP_ID.desktop" "$ROOT/usr/share/applications/$APP_ID.desktop"
install -m 0644 "$SRC_DIR/icons/hicolor/scalable/apps/$APP_ID.svg" \
  "$ROOT/usr/share/icons/hicolor/scalable/apps/$APP_ID.svg"
install -D -m 0644 "$SRC_DIR/icons/tray/$APP_ID-symbolic.svg" \
  "$ROOT/usr/share/icons/hicolor/symbolic/apps/$APP_ID-symbolic.svg"   # tray / panel
install -m 0644 "$PKG_DIR/BUILD.md" "$PKG_DIR/WAYLAND.md" "$ROOT/usr/share/doc/$NAME/"
cat > "$ROOT/usr/share/doc/$NAME/copyright" <<EOF
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: criolle-pill
Source: https://github.com/zer0sh/criolle-pill

Files: *
Copyright: 2026 zer0sh
License: GPL-3+
 On Debian systems, the full text of the GNU General Public License
 version 3 can be found in /usr/share/common-licenses/GPL-3.
EOF

# ── Control files ────────────────────────────────────────────────────────────
SIZE_KB="$(du -sk --exclude=DEBIAN "$ROOT" | cut -f1)"
cat > "$ROOT/DEBIAN/control" <<EOF
Package: $NAME
Version: $VERSION
Section: utils
Priority: optional
Architecture: all
Installed-Size: $SIZE_KB
Maintainer: zer0sh (yopi) <noreply@users.noreply.github.com>
Depends: python3 (>= 3.10), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1, libx11-6, libxext6
Recommends: gnome-shell-extension-appindicator | gnome-shell-extension-ubuntu-appindicators | waybar
Suggests: gir1.2-gtk4layershell-1.0, libgtk4-layer-shell0
Description: Floating chat pill for coding agents (Claude Code, OpenCode)
 GTK4/Libadwaita floating chat that talks to the claude and opencode CLIs,
 with a tray icon, background read-only tasks and launch at login.
 The agent CLIs themselves are not included: install them separately.
EOF

cat > "$ROOT/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "configure" ]; then
  command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
  command -v update-desktop-database >/dev/null && update-desktop-database -q /usr/share/applications || true
fi
exit 0
EOF
cp "$ROOT/DEBIAN/postinst" "$ROOT/DEBIAN/postrm"
sed -i 's/= "configure"/= "remove"/' "$ROOT/DEBIAN/postrm"
chmod 0755 "$ROOT/DEBIAN/postinst" "$ROOT/DEBIAN/postrm"

# ── Build ────────────────────────────────────────────────────────────────────
mkdir -p "$OUT_DIR"
DEB="$OUT_DIR/${NAME}_${VERSION}_all.deb"
dpkg-deb --root-owner-group -Zxz --build "$ROOT" "$DEB" >/dev/null
echo "$DEB"
