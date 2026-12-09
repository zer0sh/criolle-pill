# Criolle Pill — building the .deb manually

Guide to generate and install the package without GitHub Actions. The workflow
`.github/workflows/criolle-pill-deb.yml` runs exactly the same script.

## What the package contains

| Installed path | Source |
|---|---|
| `/usr/bin/criolle-pill` | `packaging/criolle-pill` (launcher) |
| `/usr/lib/criolle-pill/*.py`, `connectors/` | code from `ai-agent/chat/` |
| `/usr/lib/criolle-pill/icons/` | own icons (broom, etc.) |
| `/usr/share/applications/zer0sh.criolle.pill.desktop` | `packaging/zer0sh.criolle.pill.desktop` |
| `/usr/share/icons/hicolor/scalable/apps/zer0sh.criolle.pill.svg` | the same icon used by the tray and notifications |

`Architecture: all`, because it's pure Python. Dependencies: `python3-gi`,
`gir1.2-gtk-4.0`, `gir1.2-adw-1`, `libx11-6` and `libxext6`. The agents CLIs
(`claude`, `opencode`) **do not** come in the package and are installed separately.

Optional, only for compositors with layer-shell (Hyprland, Sway, KDE): `gir1.2-gtk4layershell-1.0`
and `libgtk4-layer-shell0`. The package only suggests them, so apt does not install them by default. In GNOME they are not used. See [WAYLAND.md](WAYLAND.md).

## Requirements to build

Only `bash` and `dpkg-deb` are needed, which come in any Debian/Ubuntu:

```sh
dpkg-deb --version
```

## Build

```sh
cd ai-agent/chat/packaging
./build-deb.sh               # version taken from VERSION
./build-deb.sh 0.2.0         # explicit version
OUT_DIR=~/debs ./build-deb.sh
```

The script prints the path of the generated package, by default
`packaging/dist/criolle-pill_<version>_all.deb`. The `dist/` folder is not versioned.

To review before installing:

```sh
dpkg-deb --info     dist/criolle-pill_0.1.0_all.deb
dpkg-deb --contents dist/criolle-pill_0.1.0_all.deb
```

## Install, update and uninstall

```sh
sudo apt install ./dist/criolle-pill_0.1.0_all.deb   # installs or updates, resolving dependencies
sudo apt remove criolle-pill
```

Configuration and user data are not touched by the package:

- `~/.config/criolle-pill/` (`config.json`, `guidelines.md`)
- `~/.cache/criolle-pill/` (backend log, attachments, background tasks)

They also do not change between the dotfiles version and the .deb.

## From dotfiles version to .deb

1. Close the pill from the tray (**Quit**).
2. Install the .deb.
3. Open **Criolle Pill** from the application menu or with `criolle-pill`.
4. In ⚙ turn **Start at login** on and off. Thus
   `~/.config/autostart/criolle-pill.desktop` is rewritten with `Exec=criolle-pill --collapsed`.
5. If the keyboard shortcut points to `scripts/ai-chat-popup`, change it to `criolle-pill`.
6. Optional: delete `~/.local/share/applications/zer0sh.criolle.pill.desktop`, which is
   the local copy of dotfiles. If you don't delete it, it will cover the package one.

## Tray

The icon uses StatusNotifierItem, the same protocol as AppIndicator:

- **GNOME:** needs the *AppIndicator and KStatusNotifierItem Support* extension
  (`gnome-shell-extension-appindicator`). In Ubuntu it comes active by default.
- **KDE, waybar, etc.:** works directly.
- **Left click:** shows/hides the pill.
- **Right click:** Hide/Show, Restart, Quit.
- To turn off the tray: `CRIOLLE_PILL_NO_TRAY=1 criolle-pill`.

For Hyprland, Sway or other Wayland compositors, see [WAYLAND.md](WAYLAND.md).

## Publish a version (when the repo has the workflow)

```sh
echo 0.2.0 > ai-agent/chat/packaging/VERSION   # optional, serves as reference
git tag criolle-pill-v0.2.0
git push origin criolle-pill-v0.2.0
```

The tag triggers the workflow: builds the package, uploads it as artifact and creates the
release with the `.deb` attached. From *Run workflow* the build can be done without publishing
a release.