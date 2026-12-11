#!/usr/bin/env bash
# Criolle Pill uninstaller (cleans universal ~/.local install, deb/arch/rpm, config, cache, autostart).
#
#   curl -fsSL https://raw.githubusercontent.com/zer0sh/criolle-pill/main/uninstall.sh | bash
set -euo pipefail

APP_ID="zer0sh.criolle.pill"
NAME="criolle-pill"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}"
CFG_ROOT="${XDG_CONFIG_HOME:-$HOME/.config}"
CACHE_ROOT="${XDG_CACHE_HOME:-$HOME/.cache}"
removed=false

if pgrep -f "$NAME/(gtk_window|server)\.py" >/dev/null 2>&1; then
  pkill -f "$NAME/(gtk_window|server)\.py" 2>/dev/null || true
  sleep 0.3
  echo "Stopped running Criolle Pill processes."
fi

if [[ -e "$HOME/.local/bin/$NAME" || -d "$HOME/.local/lib/$NAME" \
   || -e "$DATA_DIR/applications/$APP_ID.desktop" \
   || -e "$DATA_DIR/icons/hicolor/scalable/apps/$APP_ID.svg" \
   || -e "$DATA_DIR/icons/hicolor/symbolic/apps/$APP_ID-symbolic.svg" ]]; then
  rm -rf "$HOME/.local/bin/$NAME" "$HOME/.local/lib/$NAME" \
    "$DATA_DIR/applications/$APP_ID.desktop" \
    "$DATA_DIR/icons/hicolor/scalable/apps/$APP_ID.svg" \
    "$DATA_DIR/icons/hicolor/symbolic/apps/$APP_ID-symbolic.svg"
  command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t -f "$DATA_DIR/icons/hicolor" 2>/dev/null || true
  command -v update-desktop-database >/dev/null && update-desktop-database -q "$DATA_DIR/applications" 2>/dev/null || true
  echo "Removed universal install from ~/.local"
  removed=true
fi

if command -v dpkg >/dev/null && dpkg -s "$NAME" >/dev/null 2>&1; then
  sudo apt purge -y "$NAME"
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

for user_path in \
  "$CFG_ROOT/$NAME" \
  "$CACHE_ROOT/$NAME" \
  "$CFG_ROOT/autostart/$APP_ID.desktop"; do
  if [[ -e "$user_path" ]]; then
    rm -rf "$user_path"
    echo "Removed $user_path"
    removed=true
  fi
done

if [[ "$removed" == false ]]; then
  echo "Criolle Pill does not appear to be installed."
fi

residuals=()
for check_path in \
  "$HOME/.local/bin/$NAME" \
  "$HOME/.local/lib/$NAME" \
  "$DATA_DIR/applications/$APP_ID.desktop" \
  "$DATA_DIR/icons/hicolor/scalable/apps/$APP_ID.svg" \
  "$DATA_DIR/icons/hicolor/symbolic/apps/$APP_ID-symbolic.svg" \
  "$CFG_ROOT/$NAME" \
  "$CACHE_ROOT/$NAME" \
  "$CFG_ROOT/autostart/$APP_ID.desktop" \
  "/usr/bin/$NAME" \
  "/usr/lib/$NAME" \
  "/usr/share/applications/$APP_ID.desktop" \
  "/usr/share/icons/hicolor/scalable/apps/$APP_ID.svg" \
  "/usr/share/icons/hicolor/symbolic/apps/$APP_ID-symbolic.svg"; do
  if [[ -e "$check_path" ]]; then
    residuals+=("$check_path")
  fi
done

if [[ ${#residuals[@]} -gt 0 ]]; then
  echo ""
  echo "Residual files still present (could not be removed automatically):"
  for r in "${residuals[@]}"; do
    echo "  - $r"
  done
else
  echo "Clean: no residual files found."
fi
