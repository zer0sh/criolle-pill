#!/usr/bin/env bash
# Criolle Pill uninstaller (supports universal ~/.local install and deb/arch/rpm).
#
#   curl -fsSL https://raw.githubusercontent.com/zer0sh/criolle-pill/main/uninstall.sh | bash
#
# Removes installed Criolle Pill files/packages. Your configuration in
# ~/.config/criolle-pill is kept; delete it manually if you want it gone too.
set -euo pipefail

APP_ID="zer0sh.criolle.pill"
NAME="criolle-pill"
PREFIX="${XDG_DATA_HOME:-$HOME/.local/share}"
removed=false

if [[ -e "$HOME/.local/bin/$NAME" || -d "$HOME/.local/lib/$NAME" ]]; then
  rm -rf "$HOME/.local/bin/$NAME" "$HOME/.local/lib/$NAME" \
    "$PREFIX/applications/$APP_ID.desktop" \
    "$PREFIX/icons/hicolor/scalable/apps/$APP_ID.svg" \
    "$PREFIX/icons/hicolor/symbolic/apps/$APP_ID-symbolic.svg"
  command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t -f "$PREFIX/icons/hicolor" 2>/dev/null || true
  command -v update-desktop-database >/dev/null && update-desktop-database -q "$PREFIX/applications" 2>/dev/null || true
  echo "Removed universal install from ~/.local"
  removed=true
fi

if command -v dpkg >/dev/null && dpkg -s "$NAME" >/dev/null 2>&1; then
  sudo apt remove -y "$NAME"
  removed=true
elif command -v pacman >/dev/null && pacman -Qi "$NAME" >/dev/null 2>&1; then
  sudo pacman -Rns --noconfirm "$NAME"
  removed=true
elif command -v rpm >/dev/null && rpm -q "$NAME" >/dev/null 2>&1; then
  if command -v dnf >/dev/null; then
    sudo dnf remove -y "$NAME"
  else
    sudo rpm -e "$NAME"
  fi
  removed=true
fi

if [[ "$removed" == false ]]; then
  echo "Criolle Pill does not appear to be installed."
fi

echo "Configuration kept in ~/.config/criolle-pill"
echo "(delete it with: rm -rf ~/.config/criolle-pill ~/.cache/criolle-pill)"
