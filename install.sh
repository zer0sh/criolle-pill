#!/usr/bin/env bash
# Criolle Pill installer (universal by default, or --dist deb|arch|rpm).
# Packager: zer0sh (yopi)
#
#   curl -fsSL https://raw.githubusercontent.com/zer0sh/criolle-pill/main/install.sh | bash
#   curl -fsSL https://raw.githubusercontent.com/zer0sh/criolle-pill/main/install.sh | bash -s -- --dist deb
#   curl -fsSL https://raw.githubusercontent.com/zer0sh/criolle-pill/main/install.sh | bash -s -- --dist arch
#   curl -fsSL https://raw.githubusercontent.com/zer0sh/criolle-pill/main/install.sh | bash -s -- --dist rpm
set -euo pipefail

REPO="zer0sh/criolle-pill"
APP_ID="zer0sh.criolle.pill"
NAME="criolle-pill"
DIST="universal"

usage() {
  cat <<EOF
Usage: install.sh [--dist universal|deb|arch|rpm]

Options:
  --dist <target>  Installation method (default: universal)
                   universal : User-local install in ~/.local (no sudo, any Linux distro)
                   deb       : Download latest .deb release and install via apt
                   arch      : Build and install Arch package via makepkg
                   rpm       : Install latest .rpm release (or build via rpmbuild)
  -h, --help       Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dist)
      [[ $# -ge 2 ]] || { echo "Missing value for --dist" >&2; exit 1; }
      DIST="$2"
      shift 2
      ;;
    --dist=*)
      DIST="${1#--dist=}"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

command -v curl >/dev/null || { echo "curl is required" >&2; exit 1; }

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

latest_release_json() {
  curl -fsSL "https://api.github.com/repos/$REPO/releases/latest" 2>/dev/null || true
}

check_deps_hint() {
  if python3 -c "import gi; gi.require_version('Gtk', '4.0'); gi.require_version('Adw', '1')" 2>/dev/null; then
    return 0
  fi
  echo ""
  echo "Missing GTK4/Libadwaita Python bindings. Install them with your package manager:"
  if command -v apt >/dev/null; then
    echo "  sudo apt install -y python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-gtk4layershell-1.0"
  elif command -v pacman >/dev/null; then
    echo "  sudo pacman -S --needed python-gobject gtk4 libadwaita gtk4-layer-shell"
  elif command -v dnf >/dev/null; then
    echo "  sudo dnf install -y python3-gobject gtk4 libadwaita gtk4-layer-shell"
  elif command -v zypper >/dev/null; then
    echo "  sudo zypper install -y python3-gobject typelib-1_0-Gtk-4_0 typelib-1_0-Adw-1 gtk4-layer-shell"
  else
    echo "  Install: python3, python3-gobject/pygobject, gtk4, libadwaita (and gtk4-layer-shell for Wayland)"
  fi
}

restart_if_running() {
  local bin_path="$1"
  if ! pgrep -f "$NAME/(gtk_window|server)\.py" >/dev/null 2>&1; then
    return 0
  fi
  echo "Restarting running Criolle Pill instance..."
  pkill -f "$NAME/(gtk_window|server)\.py" 2>/dev/null || true
  sleep 0.3
  if [[ -n "${DISPLAY:-}" || -n "${WAYLAND_DISPLAY:-}" ]]; then
    nohup "$bin_path" --collapsed >/dev/null 2>&1 < /dev/null &
    echo "Criolle Pill restarted."
  else
    echo "Stopped previous instance (no display detected; start 'criolle-pill' in your graphical session)."
  fi
}

install_universal() {
  local json url src="$TMP/src"
  json="$(latest_release_json)"
  url="$(printf '%s\n' "$json" | grep 'browser_download_url' | grep '\.tar\.gz"' | head -n 1 | cut -d'"' -f4 || true)"
  if [[ -z "$url" ]]; then
    url="$(printf '%s\n' "$json" | grep '"tarball_url"' | head -n 1 | cut -d'"' -f4 || true)"
  fi
  if [[ -z "$url" ]]; then
    url="https://github.com/$REPO/archive/refs/heads/main.tar.gz"
  fi

  echo "Downloading $url"
  mkdir -p "$src"
  curl -fL "$url" -o "$TMP/src.tar.gz"
  tar -xzf "$TMP/src.tar.gz" -C "$src" --strip-components=1

  local prefix="${XDG_DATA_HOME:-$HOME/.local/share}"
  local bin_dir="$HOME/.local/bin"
  local lib_dir="$HOME/.local/lib/$NAME"

  rm -rf "$lib_dir"
  mkdir -p "$lib_dir/connectors" "$bin_dir" "$prefix/applications" \
    "$prefix/icons/hicolor/scalable/apps" "$prefix/icons/hicolor/symbolic/apps"

  install -m 0644 "$src"/*.py "$lib_dir/"
  install -m 0644 "$src"/connectors/*.py "$lib_dir/connectors/"
  cp -r "$src/icons" "$lib_dir/icons"
  find "$lib_dir" -name '__pycache__' -prune -exec rm -rf {} +
  find "$lib_dir" -type d -exec chmod 0755 {} +
  find "$lib_dir" -type f -exec chmod 0644 {} +

  cat > "$bin_dir/$NAME" <<EOF
#!/bin/sh
exec python3 "$lib_dir/gtk_window.py" "\$@"
EOF
  chmod 0755 "$bin_dir/$NAME"

  sed "s|^Exec=.*|Exec=$bin_dir/$NAME|" "$src/packaging/$APP_ID.desktop" \
    > "$prefix/applications/$APP_ID.desktop"
  chmod 0644 "$prefix/applications/$APP_ID.desktop"

  install -m 0644 "$src/icons/hicolor/scalable/apps/$APP_ID.svg" \
    "$prefix/icons/hicolor/scalable/apps/$APP_ID.svg"
  install -m 0644 "$src/icons/tray/$APP_ID-symbolic.svg" \
    "$prefix/icons/hicolor/symbolic/apps/$APP_ID-symbolic.svg"

  command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t -f "$prefix/icons/hicolor" || true
  command -v update-desktop-database >/dev/null && update-desktop-database -q "$prefix/applications" || true

  echo "Criolle Pill installed (universal) in $bin_dir/$NAME"
  if [[ ":$PATH:" != *":$bin_dir:"* ]]; then
    echo "Note: add $bin_dir to your PATH to run 'criolle-pill' directly."
  fi
  check_deps_hint
  restart_if_running "$bin_dir/$NAME"
}

install_deb() {
  command -v sudo >/dev/null || { echo "sudo is required" >&2; exit 1; }
  command -v apt >/dev/null || { echo "apt is required for --dist deb" >&2; exit 1; }
  local url
  url="$(latest_release_json | grep 'browser_download_url' | grep '\.deb"' | head -n 1 | cut -d'"' -f4 || true)"
  [[ -n "$url" ]] || { echo "No .deb asset found in the latest release" >&2; exit 1; }
  echo "Downloading $url"
  curl -fL "$url" -o "$TMP/criolle-pill.deb"
  sudo apt install -y "$TMP/criolle-pill.deb"
  echo "Criolle Pill installed (.deb). Run it with: criolle-pill"
  restart_if_running "$NAME"
}

install_arch() {
  command -v makepkg >/dev/null || { echo "makepkg is required for --dist arch" >&2; exit 1; }
  mkdir -p "$TMP/arch"
  curl -fsSL "https://raw.githubusercontent.com/$REPO/main/packaging/arch/PKGBUILD" -o "$TMP/arch/PKGBUILD"
  (cd "$TMP/arch" && makepkg -si --noconfirm)
  echo "Criolle Pill installed (Arch). Run it with: criolle-pill"
  restart_if_running "$NAME"
}

install_rpm() {
  command -v sudo >/dev/null || { echo "sudo is required" >&2; exit 1; }
  local url
  url="$(latest_release_json | grep 'browser_download_url' | grep '\.rpm"' | head -n 1 | cut -d'"' -f4 || true)"
  if [[ -n "$url" ]]; then
    echo "Downloading $url"
    curl -fL "$url" -o "$TMP/criolle-pill.rpm"
    if command -v dnf >/dev/null; then
      sudo dnf install -y "$TMP/criolle-pill.rpm"
    else
      sudo rpm -Uvh "$TMP/criolle-pill.rpm"
    fi
  else
    command -v rpmbuild >/dev/null || { echo "rpmbuild is required when no .rpm release asset exists" >&2; exit 1; }
    mkdir -p "$TMP/rpmbuild"/{BUILD,RPMS,SOURCES,SPECS,SRPMS}
    curl -fsSL "https://raw.githubusercontent.com/$REPO/main/packaging/rpm/criolle-pill.spec" \
      -o "$TMP/rpmbuild/SPECS/criolle-pill.spec"
    local ver
    ver="$(awk '/^Version:/ {print $2}' "$TMP/rpmbuild/SPECS/criolle-pill.spec")"
    curl -fL "https://github.com/$REPO/archive/refs/tags/criolle-pill-v${ver}.tar.gz" \
      -o "$TMP/rpmbuild/SOURCES/criolle-pill-v${ver}.tar.gz"
    rpmbuild --define "_topdir $TMP/rpmbuild" -bb "$TMP/rpmbuild/SPECS/criolle-pill.spec"
    local rpm_file
    rpm_file="$(find "$TMP/rpmbuild/RPMS" -name '*.rpm' | head -n 1)"
    if command -v dnf >/dev/null; then
      sudo dnf install -y "$rpm_file"
    else
      sudo rpm -Uvh "$rpm_file"
    fi
  fi
  echo "Criolle Pill installed (.rpm). Run it with: criolle-pill"
  restart_if_running "$NAME"
}

case "$DIST" in
  universal) install_universal ;;
  deb)       install_deb ;;
  arch)      install_arch ;;
  rpm)       install_rpm ;;
  *)
    echo "Unsupported --dist '$DIST'. Use: universal, deb, arch, or rpm." >&2
    exit 1
    ;;
esac
