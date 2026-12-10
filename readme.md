# Criolle Pill

<p align="center">
  <a href="https://github.com/zer0sh/criolle-pill/actions/workflows/criolle-pill-deb.yml"><img src="https://img.shields.io/github/actions/workflow/status/zer0sh/criolle-pill/criolle-pill-deb.yml?label=build%20deb" alt="Build status"></a>
  <a href="https://github.com/zer0sh/criolle-pill/releases/latest"><img src="https://img.shields.io/github/v/release/zer0sh/criolle-pill?label=latest" alt="Release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/zer0sh/criolle-pill" alt="License"></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-%E2%89%A53.10-blue" alt="Python"></a>
</p>

A small floating chat for coding agents on the Linux desktop. It sits at the edge of the
screen as a notch, expands into a chat panel when you need it, and talks to the agent CLIs
you already use: **Claude Code**, **OpenCode** and **Ollama**.

Built with GTK4 + Libadwaita and Python. No Electron, no web view.

<p align="center">
  <img src="img/notch.png" alt="Collapsed notch" width="167"><br>
  <sub>Collapsed: a notch at the edge of the screen</sub>
</p>

<p align="center">
  <img src="img/chat.png" alt="Chat panel with the Ollama engine" width="420">
  <img src="img/settings.png" alt="Settings drawer with the Ollama engine selected" width="420">
</p>
<p align="center"><sub>Chat with tables and code blocks · Settings: engine, model, position, background tasks and a resource snapshot</sub></p>

## About the name

**Criolle** comes from *Créole*, the creole languages spoken across the Caribbean, which were
born from mixing and are made to be understood. The double **ll** is a wink to *criollo*, the
Spanish word for something homegrown, local, ours: a nod to Colombia.

---

## Tested Compatibility

- **Ubuntu 24.04 LTS** with **GNOME Wayland** — transparency and CSS priority work correctly
- **Hyprland** — configuration in `~/.config/hypr/window.conf` with `ignore_alpha 0`, no `blur on`, and `workspaceRule = move` (see `docs/hyprland_config.md`)

## Demo

A demo video showing Criolle Pill on the desktop (workspace 4): the collapsed notch, the expanded chat panel and the settings drawer (Engine: Ollama).

[Watch demo WebM video →](https://raw.githubusercontent.com/zer0sh/criolle-pill/main/demo_webm.webm)

*Lightweight WebM format (916 KiB) for easy viewing.*
---

## Hyprland Configuration

If you're running Criolle Pill on Hyprland, check the dedicated guide in `docs/hyprland_config.md`
for configuration details to avoid common issues with transparency, borders, and workspace
behavior. The guide covers:

- `ignore_alpha 0` instead of the problematic `0.5` float value
- Removing `blur on` to eliminate visual artifacts
- `workspaceRule = move` to keep the window following you between desktops

See [docs/hyprland_config.md](/home/zero/Workspace/personal/criolle/docs/hyprland_config.md) for the full guide.
A system runbook for simple models (to give a simple model enough instructions) is in [docs/runbook.md](docs/runbook.md).

## Features

- **Floating pill:** collapses to a notch when you click elsewhere and expands with a spring
  animation. It can sit at the top, at the bottom or anywhere you drag it, on the monitor you
  choose. If that monitor is unplugged, the pill falls back to another one.
- **Engines:** Claude Code, OpenCode or Ollama, switchable at any time. Each engine keeps its own
  session, which is restored when you switch back, with a "resumed session" divider.
- **Model and effort:** a searchable model list per engine, plus an effort level for Claude.
- **Ollama:** local models with tools (read, list, write, edit and run a command);
  the model list comes from the running Ollama server. Models without tool support
  fall back to plain chat.
- **Streaming answers:** a live tool-status line ("Reading config.py…"), and a Stop button
  that kills the agent process with nothing left orphaned.
- **Markdown rendering:** headings, lists, inline code, code blocks with a copy button,
  links, and real tables with aligned numeric columns.
- **Attachments:** drag & drop, the clip button or Ctrl+V. Files are inserted as `@path`.
  Pasted images are saved to a cache folder and shared with the agent.
- **Background tasks:** `/bg <task>` runs a separate **read-only** session in parallel, up
  to 3 at a time.
  - The notch shows a ⧗ counter while tasks run.
  - When a task finishes you get a desktop notification and its result can be continued
    in the main chat.
  - The main chat is told which tasks are running or recently finished, so it can refer
    to them.
- **Guidelines file:** one Markdown file of rules that every engine receives (tone,
  formatting, what background tasks may do).
- **Tray icon:** left click shows or hides the pill; right click opens Hide/Show, Restart
  and Quit.
- **Start at login:** a toggle in settings (⚙).
- **Resume in terminal:** opens the current session in `claude --resume` / `opencode -s` in
  the right folder.
- **Resource snapshot:** ⚙ shows RAM and CPU of the pill, backend and agents, measured only
  when you open it. Nothing polls in the background.
- **Sizes in `em`:** the whole UI follows your text scaling, live.

## Requirements

- Linux with GNOME (Wayland or X11), or a compositor with layer-shell support (Hyprland,
  Sway, KDE Plasma 6, etc.). See [packaging/WAYLAND.md](packaging/WAYLAND.md).
- Python ≥ 3.10, PyGObject, GTK 4 and Libadwaita 1:
  ```sh
  sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 libx11-6 libxext6
  ```
- At least one agent CLI, signed in:
  - [Claude Code](https://claude.com/claude-code): `claude auth login`
  - [OpenCode](https://opencode.ai): `curl -fsSL https://opencode.ai/v2/install | bash`, then `opencode auth login`
- Local model server (optional, for the Ollama engine):
  [Ollama](https://ollama.com) running (`ollama serve`).
- Optional:
  - a tray host: the *AppIndicator* extension on GNOME, or waybar's tray module;
  - `gtk4-layer-shell` for native Wayland on non-GNOME compositors.

## Install

### From the .deb

```sh
sudo apt install ./criolle-pill_0.1.0_all.deb
criolle-pill
```

To build the package yourself, see [packaging/BUILD.md](packaging/BUILD.md). It only needs
`dpkg-deb`:

```sh
./packaging/build-deb.sh          # → packaging/dist/criolle-pill_<version>_all.deb
```

### From source

```sh
git clone https://github.com/zer0sh/criolle-pill.git
cd criolle-pill
python3 gtk_window.py
```

The backend server starts by itself on first use.

## Usage

```sh
criolle-pill                    # open, or toggle if it's already running
criolle-pill --collapsed        # start as the notch (used at login)
criolle-pill --prompt "…"       # open and send a message
criolle-pill --draft "…"        # open with text in the input, not sent
```

Bind `criolle-pill` to a shortcut (e.g. <kbd>Super</kbd>+<kbd>Alt</kbd>+<kbd>Space</kbd>)
to summon it from anywhere.

### In the chat

| Input | What it does |
|---|---|
| <kbd>Enter</kbd> / <kbd>Shift</kbd>+<kbd>Enter</kbd> | send / new line |
| `/bg <task>` | run a read-only background task |
| `/clear`, `/new` | start a new session (also the broom button) |
| <kbd>Ctrl</kbd>+<kbd>V</kbd> | paste files or images as attachments |
| Folder field in ⚙ | working directory; <kbd>Tab</kbd> autocompletes |

## Configuration

| Path | Contents |
|---|---|
| `~/.config/criolle-pill/config.json` | engine, model, effort, folder, window position, last session of each engine |
| `~/.config/criolle-pill/guidelines.md` | rules for the agents: `## All` (every chat) and `## Background` (`/bg` tasks) |
| `~/.config/autostart/criolle-pill.desktop` | written by the *Start at login* toggle |
| `~/.cache/criolle-pill/server.log` | backend log (rotated) |
| `~/.cache/criolle-pill/jobs.json` | background tasks (last 20) |
| `~/.cache/criolle-pill/attachments/` | pasted images (cleaned after 7 days) |

The config is written atomically under a file lock. If it is ever corrupted, the broken file
is kept as `config.json.broken-<timestamp>` and the defaults are restored.

Edits to `guidelines.md` apply from the next message.

### Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `AI_CHAT_BACKEND` | auto | force `x11` or `wayland` |
| `AI_CHAT_PORT` / `AI_CHAT_HOST` | `17890` / `127.0.0.1` | backend address |
| `AI_CHAT_URL` | `http://127.0.0.1:17890` | backend URL used by the window |
| `CRIOLLE_PILL_NO_TRAY` | unset | set to disable the tray icon |
| `AI_CHAT_DEBUG` | unset | print the chosen display backend and placement |

## How it works

```
criolle-pill (GTK4 window) ──HTTP/NDJSON──▶ server.py (127.0.0.1:17890)
                                                 │
                                                 ├─ connectors/claude.py   → claude -p --output-format stream-json
                                                 ├─ connectors/opencode.py → opencode run --format json
                                                 └─ jobs.py                → background read-only sessions
```

| File | Role |
|---|---|
| `gtk_window.py` | the window: pill and notch, chat, settings, placement, tray wiring |
| `server.py` | local HTTP backend: `/chat` (streaming), `/jobs`, `/history`, `/settings`, `/engines`, `/health` |
| `connectors/` | one file per engine, all on the same `Connector` interface (`base.py`) |
| `jobs.py` | background task registry (max 3 running, persisted) |
| `config.py` | config, guidelines and paths |
| `tray.py` | StatusNotifierItem + dbusmenu over plain Gio D-Bus (libappindicator is GTK3-only) |
| `chat_client.py` | starts the backend on demand |
| `packaging/` | `.deb` build script, launcher, desktop entry, docs |

### Safety

- **Background tasks are read-only, enforced by the agent itself:** Claude runs with
  `--permission-mode plan` and OpenCode with `--agent plan`.
- **No orphaned agents:** agent processes die with the backend (`PR_SET_PDEATHSIG`), and
  Stop terminates them.
- **Local only:** the backend listens only on `127.0.0.1`.

### Display backends

| Session | Mode |
|---|---|
| GNOME (Wayland or X11) | XWayland/X11: positioning, always-on-top and click-through via Xlib |
| Hyprland, Sway, KDE, … with `gtk4-layer-shell` | native Wayland overlay (layer-shell) |
| Wayland compositor without layer-shell | falls back to XWayland automatically |

## Adding an engine

Create `connectors/<name>.py` with a `Connector` subclass and register it in
`connectors/__init__.py`. A connector must:

- set `id`, `name` and `binary`, and `selectable = True` to show it in the engine selector;
- return its models from `models()`;
- implement `stream()`, yielding the events `init`, `status`, `delta`, `tool`, `done`,
  `error` and `cancelled` (see `connectors/base.py`);
- optionally implement `history()` (to restore past sessions) and set `resume_template`.

## Releases

`packaging/VERSION` holds the version. The workflow `.github/workflows/criolle-pill-deb.yml` builds the `.deb` from a `criolle-pill-v*` tag and
attaches it to the GitHub release. For manual builds, see
[packaging/BUILD.md](packaging/BUILD.md).

## License

Criolle Pill is free software: you can redistribute it and/or modify it under the terms of
the **GNU General Public License** as published by the Free Software Foundation, either
version 3 of the License, or (at your option) any later version. See [LICENSE](LICENSE).
