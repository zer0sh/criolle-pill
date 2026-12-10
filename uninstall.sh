#!/usr/bin/env bash
# Criolle Pill one-line uninstaller.
#
#   curl -fsSL https://raw.githubusercontent.com/zer0sh/criolle-pill/main/uninstall.sh | bash
#
# Removes the criolle-pill package with apt. Your configuration in
# ~/.config/criolle-pill is kept; delete it manually if you want it gone too.
set -euo pipefail

command -v sudo >/dev/null || { echo "sudo is required" >&2; exit 1; }

sudo apt remove -y criolle-pill
echo "Criolle Pill removed. Configuration kept in ~/.config/criolle-pill"
echo "(delete it with: rm -rf ~/.config/criolle-pill ~/.cache/criolle-pill)"
