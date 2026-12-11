#!/usr/bin/env python3
"""Criolle Pill — GTK4 + Libadwaita floating chat for coding agents (Claude Code, OpenCode…).

Placement modes: top-center, bottom-center or free (draggable). When the
window loses focus it collapses into a small always-on-top "notch".

Display backends (Wayland first):
  * Wayland + layer-shell (Hyprland, KDE, Sway…): native overlay surface via
    gtk4-layer-shell (`apt install gir1.2-gtk4layershell-1.0`).
  * GNOME Wayland: Mutter has no layer-shell, so the window runs through
    XWayland, the only way to position it and keep it on top there.
  * Xorg: plain X11.
Override with AI_CHAT_BACKEND=wayland|x11.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import sys


# ── Backend selection (must happen before Gtk is imported) ───────────────────
def _layer_shell_lib() -> str | None:
    return ctypes.util.find_library("gtk4-layer-shell")


def _choose_backend() -> str:
    forced = os.environ.get("AI_CHAT_BACKEND", "").strip().lower()
    if forced in ("wayland", "x11"):
        return forced
    if os.environ.get("WAYLAND_DISPLAY"):
        # GNOME/Mutter never implements layer-shell, even with the library installed.
        if "GNOME" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper() and os.environ.get("DISPLAY"):
            return "x11"
        if _layer_shell_lib():
            return "wayland"
        # No layer-shell (e.g. GNOME/Mutter): XWayland lets us place the window.
        if os.environ.get("DISPLAY"):
            return "x11"
        return "wayland"
    return "x11"


BACKEND = _choose_backend()
os.environ["GDK_BACKEND"] = BACKEND

if BACKEND == "wayland":
    _lib = _layer_shell_lib()
    # gtk4-layer-shell must be loaded before libwayland-client → re-exec with LD_PRELOAD.
    if _lib and "gtk4-layer-shell" not in os.environ.get("LD_PRELOAD", "") and not os.environ.get("AI_CHAT_REEXEC"):
        os.environ["LD_PRELOAD"] = f"{_lib} {os.environ.get('LD_PRELOAD', '')}".strip()
        os.environ["AI_CHAT_REEXEC"] = "1"
        os.execv(sys.executable, [sys.executable, *sys.argv])

import argparse  # noqa: E402
import re  # noqa: E402
import urllib.error  # noqa: E402
import urllib.parse  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
import weakref  # noqa: E402
import math  # noqa: E402
import random  # noqa: E402
import shlex  # noqa: E402
import shutil  # noqa: E402
import signal  # noqa: E402
import subprocess  # noqa: E402
import json  # noqa: E402
import warnings  # noqa: E402

# GdkX11 helpers (get_xid, skip hints, workarea) are deprecated but still the only API.
warnings.filterwarnings("ignore", category=DeprecationWarning)
import threading  # noqa: E402
import urllib.request  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any, Dict, List, Optional, Tuple  # noqa: E402

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Graphene", "1.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gdk, Gio, GLib, Graphene, Gsk, Gtk, Pango  # noqa: E402

GdkX11 = None
if BACKEND == "x11":
    try:
        gi.require_version("GdkX11", "4.0")
        from gi.repository import GdkX11  # type: ignore  # noqa: E402
    except (ValueError, ImportError):
        GdkX11 = None

Gtk4LayerShell = None
if BACKEND == "wayland":
    try:
        gi.require_version("Gtk4LayerShell", "1.0")
        from gi.repository import Gtk4LayerShell  # type: ignore  # noqa: E402
    except (ValueError, ImportError):
        Gtk4LayerShell = None
    # Library installed but the compositor lacks layer-shell: restart through XWayland
    # (unless the backend was forced) instead of running as an unplaceable window.
    if (not os.environ.get("AI_CHAT_BACKEND") and os.environ.get("DISPLAY")
            and (Gtk4LayerShell is None or not Gtk4LayerShell.is_supported())):
        os.environ["AI_CHAT_BACKEND"] = "x11"
        os.environ["LD_PRELOAD"] = " ".join(
            p for p in os.environ.get("LD_PRELOAD", "").split() if "gtk4-layer-shell" not in p)
        os.execv(sys.executable, [sys.executable, *sys.argv])

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as pill_config  # noqa: E402
from chat_client import BASE_URL, ensure_server  # noqa: E402
from tray import TrayIcon  # noqa: E402

POSITIONS = ["top", "bottom", "free"]
POSITION_LABELS = ["Top", "Bottom", "Free"]
# Fallbacks until the backend answers /engines (names, effort levels, resume command).
ENGINE_FALLBACK: Dict[str, Dict[str, Any]] = {
    "claude": {"id": "claude", "name": "Claude Code", "efforts": ["low", "medium", "high", "xhigh", "max"],
               "resume": "claude --resume {id}", "models": [], "available": True},
    "opencode": {"id": "opencode", "name": "OpenCode", "efforts": [], "resume": "opencode -s {id}",
                 "models": [], "available": True},
    "ollama": {"id": "ollama", "name": "Ollama", "efforts": [], "resume": "",
               "models": [], "available": True},
    "agy": {"id": "agy", "name": "Antigravity", "efforts": ["none", "low", "medium", "high", "xhigh", "max"],
            "resume": "agy --conversation {id}", "models": [], "available": True},
}
DEFAULT_ENGINE = "claude"
APP_NAME = "Criolle Pill"
APP_ID = "zer0sh.criolle.pill"
APP_VERSION = "0.2.0"
HERE = Path(__file__).resolve().parent
ICONS_DIR = HERE / "icons"
AUTOSTART_FILE = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "autostart" / "criolle-pill.desktop"


def _app_version() -> str:
    try:
        v = (HERE / "packaging" / "VERSION").read_text(encoding="utf-8").strip()
        if v:
            return v
    except OSError:
        pass
    return APP_VERSION


def launch_command() -> str:
    """How to start this copy: the installed `criolle-pill`, the dotfiles launcher, or python."""
    installed = shutil.which("criolle-pill")
    if installed and str(HERE).startswith("/usr/"):
        return "criolle-pill"
    dev_launcher = HERE.parents[1] / "scripts" / "ai-chat-popup"
    if dev_launcher.is_file():
        return shlex.quote(str(dev_launcher))
    return f"{shlex.quote(sys.executable)} {shlex.quote(str(HERE / 'gtk_window.py'))}"


def autostart_enabled() -> bool:
    try:
        text = AUTOSTART_FILE.read_text(encoding="utf-8")
    except OSError:
        return False
    return "Hidden=true" not in text and "X-GNOME-Autostart-enabled=false" not in text


def set_autostart(enabled: bool) -> None:
    if not enabled:
        AUTOSTART_FILE.unlink(missing_ok=True)
        return
    AUTOSTART_FILE.parent.mkdir(parents=True, exist_ok=True)
    AUTOSTART_FILE.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={APP_NAME}\n"
        "Comment=Floating chat for coding agents\n"
        f"Exec={launch_command()} --collapsed\n"
        f"Icon={APP_ID}\n"
        "Terminal=false\n"
        "X-GNOME-Autostart-enabled=true\n"
        "X-GNOME-Autostart-Delay=5\n",
        encoding="utf-8",
    )
# All sizes are in em (relative to the system UI font, including GNOME's
# text-scaling factor) so the pill scales with the screen and accessibility settings.
EDGE_GAP = 0  # gap between the window and the work-area edge (the pill padding already adds room)
PAD_EM = 0.7  # transparent margin around the pill (visual gap to the edge + shadow room)
RADIUS_EM = 1.4
PANEL_EM = (41, 38)  # preferred panel size (width, height)
PANEL_MAX_SCREEN = (0.92, 0.85)  # …but never more than this share of the monitor

_EM_PX: Optional[float] = None


def em(value: float) -> int:
    """`value` em in pixels: 1em = system font size × DPI (text scaling included)."""
    global _EM_PX
    if _EM_PX is None:
        _EM_PX = 14.67  # 11pt @ 96dpi fallback
        try:
            settings = Gtk.Settings.get_default()
            desc = Pango.FontDescription.from_string(settings.props.gtk_font_name or "")
            size = desc.get_size() / Pango.SCALE
            if size > 0:
                if desc.get_size_is_absolute():
                    _EM_PX = size
                else:
                    xft = settings.props.gtk_xft_dpi
                    dpi = xft / 1024 if xft and xft > 0 else 96.0
                    _EM_PX = size * dpi / 72
        except Exception:
            pass
    return max(1, int(round(value * _EM_PX)))


_SCALED: List[Tuple["weakref.ref[Gtk.Widget]", str, Tuple[float, ...]]] = []


def scaled(widget: Any, setter: str, *em_values: float) -> Any:
    """Call widget.<setter>(em(v)…) now and again whenever the font/scale changes."""
    getattr(widget, setter)(*(em(v) for v in em_values))
    _SCALED.append((weakref.ref(widget), setter, em_values))
    if len(_SCALED) % 512 == 0:  # chat bubbles come and go: drop dead entries now and then
        _SCALED[:] = [entry for entry in _SCALED if entry[0]() is not None]
    return widget


def rescale_all() -> None:
    """Re-read the system font metrics and re-apply every registered em size."""
    global _EM_PX
    _EM_PX = None
    alive = []
    for ref, setter, values in _SCALED:
        widget = ref()
        if widget is not None:
            getattr(widget, setter)(*(em(v) for v in values))
            alive.append((ref, setter, values))
    _SCALED[:] = alive
DRAG_THRESHOLD = 6
SERVER_LOG = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "criolle-pill" / "server.log"


def load_window_state() -> Dict[str, Any]:
    state = pill_config.section("window")
    if state.get("position") not in POSITIONS:
        state["position"] = "top"
    return state


def save_window_state(state: Dict[str, Any]) -> None:
    try:
        pill_config.update("window", {k: state.get(k) for k in pill_config.DEFAULTS["window"]})
    except Exception:
        pass


# ── Markdown → widgets ───────────────────────────────────────────────────────
FENCE_RE = re.compile(r"```([^\n`]*)\n(.*?)(?:```|\Z)", re.S)


TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _table_cells(line: str) -> List[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|") and not line.endswith("\\|"):
        line = line[:-1]
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line)]


def _split_tables(text: str) -> List[Tuple[str, str, str]]:
    """Cut GFM tables (header row + |---| row + body rows) out of a text chunk."""
    lines = text.split("\n")
    parts: List[Tuple[str, str, str]] = []
    buf: List[str] = []
    i = 0
    while i < len(lines):
        if ("|" in lines[i] and i + 1 < len(lines) and TABLE_SEP_RE.match(lines[i + 1])
                and "|" in lines[i + 1]):
            j = i + 2
            while j < len(lines) and "|" in lines[j] and lines[j].strip():
                j += 1
            if buf:
                parts.append(("text", "\n".join(buf), ""))
                buf = []
            parts.append(("table", "\n".join(lines[i:j]), ""))
            i = j
            continue
        buf.append(lines[i])
        i += 1
    if buf:
        parts.append(("text", "\n".join(buf), ""))
    return parts


def split_markdown(text: str) -> List[Tuple[str, str, str]]:
    """[(kind, body, lang)] with kind 'text', 'code' (fenced blocks) or 'table'."""
    parts: List[Tuple[str, str, str]] = []
    pos = 0
    for m in FENCE_RE.finditer(text):
        if m.start() > pos:
            parts.extend(_split_tables(text[pos:m.start()]))
        parts.append(("code", m.group(2).rstrip("\n"), m.group(1).strip()))
        pos = m.end()
    if pos < len(text):
        parts.extend(_split_tables(text[pos:]))
    return parts


def _md_inline(escaped: str) -> str:
    out = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2">\1</a>', escaped)
    out = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: f"<b>{m.group(1) or m.group(2)}</b>", out)
    out = re.sub(r"(?<![\w*])\*(?![\s*])(.+?)(?<![\s*])\*(?![\w*])", r"<i>\1</i>", out)
    return out


def _md_line(line: str) -> str:
    # Swap inline code for placeholders first so **bold `code`** still pairs up.
    codes: List[str] = []

    def stash(m: "re.Match[str]") -> str:
        codes.append(m.group(1))
        return f"\ue000{len(codes) - 1}\ue001"

    line = re.sub(r"`([^`]+)`", stash, line)
    out = _md_inline(GLib.markup_escape_text(line, -1))
    return re.sub(
        "\ue000(\\d+)\ue001",
        lambda m: f"<tt>{GLib.markup_escape_text(codes[int(m.group(1))], -1)}</tt>",
        out,
    )


def md_to_markup(text: str) -> str:
    lines = []
    for line in text.split("\n"):
        if m := re.match(r"^#{1,6}\s+(.*)$", line):
            lines.append(f"<b>{_md_line(m.group(1))}</b>")
        elif m := re.match(r"^(\s*)[-*+]\s+(.*)$", line):
            lines.append(f"{m.group(1)}• {_md_line(m.group(2))}")
        elif re.match(r"^\s*([-*_])(\s*\1){2,}\s*$", line):
            lines.append('<span alpha="35%">────────────</span>')
        elif m := re.match(r"^>\s?(.*)$", line):
            lines.append(f'<span alpha="70%"><i>{_md_line(m.group(1))}</i></span>')
        else:
            lines.append(_md_line(line))
    return "\n".join(lines)


class CodeBlock(Gtk.Box):
    def __init__(self, code: str, lang: str) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        scaled(self, "set_spacing", 0.14)
        self.add_css_class("ai-code")
        head = scaled(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL), "set_spacing", 0.41)
        lang_lbl = Gtk.Label(label=lang or "code", xalign=0)
        lang_lbl.add_css_class("caption")
        lang_lbl.add_css_class("dim-label")
        lang_lbl.set_hexpand(True)
        head.append(lang_lbl)
        copy_btn = Gtk.Button(icon_name="edit-copy-symbolic")
        copy_btn.add_css_class("flat")
        copy_btn.set_tooltip_text("Copy")
        copy_btn.connect("clicked", self._on_copy, code)
        head.append(copy_btn)
        self.append(head)
        body = Gtk.Label(label=code, xalign=0)
        body.add_css_class("monospace")
        body.set_selectable(True)
        body.set_wrap(True)
        body.set_wrap_mode(Pango.WrapMode.CHAR)
        body.set_max_width_chars(46)
        self.append(body)

    def _on_copy(self, btn: Gtk.Button, code: str) -> None:
        btn.get_clipboard().set(code)
        btn.set_icon_name("object-select-symbolic")
        GLib.timeout_add(1200, lambda: (btn.set_icon_name("edit-copy-symbolic"), False)[1])


def _safe_markup(label: Gtk.Label, text: str) -> None:
    markup = _md_line(text)
    try:
        Pango.parse_markup(re.sub(r"</?a\b[^>]*>", "", markup), -1, "\x00")
        label.set_markup(markup)
    except GLib.Error:
        label.set_text(text)


NUMERIC_RE = re.compile(r"^[~≈<>+\-]?\s*[\d.,]+\s*(%|[kKMGT]i?B|B|ms|s|MB|GB|x)?$")


class TableBlock(Gtk.Box):
    """A Markdown table as a real grid: aligned columns, bold header, cells that wrap."""

    MAX_COLS = 8

    def __init__(self, source: str) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.add_css_class("ai-table")
        self.set_halign(Gtk.Align.START)  # compact: as wide as its columns, not the bubble
        rows = [ln for ln in source.split("\n") if ln.strip()]
        header = _table_cells(rows[0])[: self.MAX_COLS]
        aligns = []
        for spec in _table_cells(rows[1])[: len(header)]:
            aligns.append(0.5 if spec.startswith(":") and spec.endswith(":")
                          else 1.0 if spec.endswith(":") else None)
        body = [_table_cells(r)[: len(header)] for r in rows[2:]]
        body = [r + [""] * (len(header) - len(r)) for r in body]
        aligns += [None] * (len(header) - len(aligns))
        # No explicit alignment: right-align columns whose cells are all numbers.
        for c in range(len(header)):
            if aligns[c] is None:
                values = [r[c].strip("`* ") for r in body if r[c].strip()]
                aligns[c] = 1.0 if values and all(NUMERIC_RE.match(v) for v in values) else 0.0

        grid = Gtk.Grid()
        scaled(grid, "set_column_spacing", 0.82)
        for c, text in enumerate(header):
            grid.attach(self._cell(text, aligns[c], "ai-table-head"), c, 0, 1, 1)
        for r, row in enumerate(body, start=1):
            for c, text in enumerate(row):
                grid.attach(self._cell(text, aligns[c], ""), c, r, 1, 1)
        self.append(grid)

    @staticmethod
    def _cell(text: str, xalign: float, css: str) -> Gtk.Label:
        lbl = Gtk.Label(xalign=xalign)
        lbl.set_wrap(True)
        lbl.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        lbl.set_max_width_chars(28)
        lbl.set_selectable(True)
        lbl.set_valign(Gtk.Align.START)
        lbl.add_css_class("ai-table-cell")
        if css:
            lbl.add_css_class(css)
        _safe_markup(lbl, f"**{text}**" if css == "ai-table-head" and text else text)
        return lbl


class MessageView(Gtk.Box):
    """A chat bubble: plain text while streaming, formatted Markdown when done."""

    def __init__(self, css_class: str) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        scaled(self, "set_spacing", 0.41)
        self.add_css_class(css_class)
        self._plain: Optional[Gtk.Label] = None

    @staticmethod
    def _label() -> Gtk.Label:
        lbl = Gtk.Label(xalign=0)
        lbl.set_wrap(True)
        lbl.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        lbl.set_selectable(True)
        lbl.set_max_width_chars(46)
        return lbl

    def clear(self) -> None:
        child = self.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.remove(child)
            child = nxt
        self._plain = None

    def set_plain(self, text: str) -> None:
        if self._plain is None:
            self.clear()
            self._plain = self._label()
            self.append(self._plain)
        self._plain.set_text(text)

    def set_markdown(self, text: str) -> None:
        self.clear()
        self.append_markdown(text)

    def append_markdown(self, text: str) -> None:
        """Append formatted Markdown after whatever the bubble already holds."""
        self._plain = None
        for kind, body, lang in split_markdown(text.strip()):
            if kind == "code":
                self.append(CodeBlock(body, lang))
                continue
            if kind == "table":
                # Too many columns to read in a narrow panel: show it verbatim (nothing dropped).
                too_wide = len(_table_cells(body.split("\n", 1)[0])) > TableBlock.MAX_COLS
                self.append(CodeBlock(body, "table") if too_wide else TableBlock(body))
                continue
            chunk = body.strip("\n")
            if not chunk.strip():
                continue
            lbl = self._label()
            markup = md_to_markup(chunk)
            try:
                # Pango doesn't know <a>; GtkLabel does — validate without links.
                Pango.parse_markup(re.sub(r"</?a\b[^>]*>", "", markup), -1, "\x00")
                lbl.set_markup(markup)
            except GLib.Error:
                lbl.set_text(chunk)
            self.append(lbl)
        if self.get_first_child() is None:
            self.set_plain(text)

    def add_note(self, text: str) -> None:
        note = Gtk.Label(label=text, xalign=0)
        note.add_css_class("caption")
        note.add_css_class("dim-label")
        self.append(note)
        self._plain = None


# ── Placement backends ───────────────────────────────────────────────────────
class _XEvent(ctypes.Union):
    class _ClientMessage(ctypes.Structure):
        _fields_ = [
            ("type", ctypes.c_int),
            ("serial", ctypes.c_ulong),
            ("send_event", ctypes.c_int),
            ("display", ctypes.c_void_p),
            ("window", ctypes.c_ulong),
            ("message_type", ctypes.c_ulong),
            ("format", ctypes.c_int),
            ("data", ctypes.c_long * 5),
        ]

    _fields_ = [("xclient", _ClientMessage), ("pad", ctypes.c_long * 24)]


class Placement:
    """No-op placement: the compositor decides where the window goes."""

    name = "none"
    handles_drag_itself = False  # True → we move the surface ourselves while dragging

    def setup(self, win: "AiChatWindow") -> None:
        pass

    def on_mapped(self, win: "AiChatWindow") -> None:
        pass

    def place(self, win: "AiChatWindow") -> None:
        pass

    def set_above(self, win: "AiChatWindow", above: bool) -> None:
        """Always-on-top on/off (off while one of our dialogs is open)."""

    def position(self, win: "AiChatWindow") -> Optional[Tuple[int, int]]:
        return None

    def drag_update(self, win: "AiChatWindow", dx: float, dy: float) -> None:
        pass

    def set_input_rect(self, win: "AiChatWindow", x: int, y: int, w: int, h: int, commit: bool = True) -> None:
        """Only this rect receives clicks; the transparent rest passes through."""
        surface = win.get_surface()
        if surface is None:
            return
        try:
            import cairo  # needs python3-gi-cairo

            gi.require_foreign("cairo")
            surface.set_input_region(cairo.Region(cairo.RectangleInt(x, y, w, h)))
            if commit:
                # Wayland double-buffers input regions; a redraw ensures wl_surface.commit().
                win.queue_draw()
        except Exception:
            pass


class _XRectangle(ctypes.Structure):
    _fields_ = [("x", ctypes.c_short), ("y", ctypes.c_short), ("width", ctypes.c_ushort), ("height", ctypes.c_ushort)]


class X11Placement(Placement):
    """Xorg or XWayland: move with XMoveWindow, keep above via _NET_WM_STATE."""

    name = "x11"

    def __init__(self) -> None:
        self.x = None
        self.dpy = None
        path = ctypes.util.find_library("X11")
        if not path:
            return
        x = ctypes.cdll.LoadLibrary(path)
        x.XOpenDisplay.restype = ctypes.c_void_p
        x.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x.XInternAtom.restype = ctypes.c_ulong
        x.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        x.XDefaultRootWindow.restype = ctypes.c_ulong
        x.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x.XMoveWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int]
        x.XSendEvent.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long, ctypes.c_void_p]
        x.XFlush.argtypes = [ctypes.c_void_p]
        x.XTranslateCoordinates.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_ulong),
        ]
        dpy = x.XOpenDisplay(None)
        if dpy:
            self.x, self.dpy = x, dpy
        self.xext = None
        ext_path = ctypes.util.find_library("Xext")
        if ext_path:
            xext = ctypes.cdll.LoadLibrary(ext_path)
            xext.XShapeCombineRectangles.argtypes = [
                ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                ctypes.POINTER(_XRectangle), ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ]
            self.xext = xext

    def set_input_rect(self, win: "AiChatWindow", x: int, y: int, w: int, h: int, commit: bool = True) -> None:
        xid = self._xid(win)
        if not self.dpy or self.xext is None or xid is None:
            return super().set_input_rect(win, x, y, w, h, commit=commit)
        s = self._scale(win)
        rect = _XRectangle(x * s, y * s, max(1, w * s), max(1, h * s))
        # ShapeInput=2, ShapeSet=0, Unsorted=0
        self.xext.XShapeCombineRectangles(self.dpy, xid, 2, 0, 0, ctypes.byref(rect), 1, 0, 0)
        self.x.XFlush(self.dpy)

    def _xid(self, win: "AiChatWindow") -> Optional[int]:
        surface = win.get_surface()
        if surface is None or GdkX11 is None:
            return None
        try:
            return GdkX11.X11Surface.get_xid(surface)
        except Exception:
            return None

    def _scale(self, win: "AiChatWindow") -> int:
        surface = win.get_surface()
        return surface.get_scale_factor() if surface else 1

    def _add_wm_state(self, xid: int, *names: str, action: int = 1) -> None:
        x, dpy = self.x, self.dpy
        net_wm_state = x.XInternAtom(dpy, b"_NET_WM_STATE", 0)
        for name in names:
            ev = _XEvent()
            ev.xclient.type = 33  # ClientMessage
            ev.xclient.send_event = 1
            ev.xclient.window = xid
            ev.xclient.message_type = net_wm_state
            ev.xclient.format = 32
            ev.xclient.data[0] = action  # 1 = _NET_WM_STATE_ADD, 0 = _NET_WM_STATE_REMOVE
            ev.xclient.data[1] = x.XInternAtom(dpy, name.encode(), 0)
            ev.xclient.data[3] = 1  # source: application
            mask = (1 << 19) | (1 << 20)  # SubstructureNotify | SubstructureRedirect
            x.XSendEvent(dpy, x.XDefaultRootWindow(dpy), 0, mask, ctypes.byref(ev))
        x.XFlush(dpy)

    def on_mapped(self, win: "AiChatWindow") -> None:
        xid = self._xid(win)
        if not self.dpy or xid is None:
            return
        surface = win.get_surface()
        try:
            GdkX11.X11Surface.set_skip_taskbar_hint(surface, True)
            GdkX11.X11Surface.set_skip_pager_hint(surface, True)
        except Exception:
            pass
        self._add_wm_state(xid, "_NET_WM_STATE_ABOVE", "_NET_WM_STATE_STICKY")

    def set_above(self, win: "AiChatWindow", above: bool) -> None:
        xid = self._xid(win)
        if self.dpy and xid is not None:
            self._add_wm_state(xid, "_NET_WM_STATE_ABOVE", action=1 if above else 0)

    def _workarea(self, win: "AiChatWindow") -> Optional[Gdk.Rectangle]:
        surface = win.get_surface()
        display = win.get_display()
        if surface is None or display is None:
            return None
        monitor = win.target_monitor()
        if monitor is None:
            return None
        try:
            return GdkX11.X11Monitor.get_workarea(monitor)
        except Exception:
            return monitor.get_geometry()

    def place(self, win: "AiChatWindow") -> None:
        xid = self._xid(win)
        area = self._workarea(win)
        if not self.dpy or xid is None or area is None:
            return
        x, y = win.target_origin(area.x, area.y, area.width, area.height)
        s = self._scale(win)
        self.x.XMoveWindow(self.dpy, xid, int(x * s), int(y * s))
        self.x.XFlush(self.dpy)

    def position(self, win: "AiChatWindow") -> Optional[Tuple[int, int]]:
        xid = self._xid(win)
        if not self.dpy or xid is None:
            return None
        rx, ry, child = ctypes.c_int(), ctypes.c_int(), ctypes.c_ulong()
        root = self.x.XDefaultRootWindow(self.dpy)
        self.x.XTranslateCoordinates(self.dpy, xid, root, 0, 0, ctypes.byref(rx), ctypes.byref(ry), ctypes.byref(child))
        s = self._scale(win)
        return rx.value // s, ry.value // s


class LayerShellPlacement(Placement):
    """Native Wayland overlay surface (wlr-layer-shell compositors)."""

    name = "wayland-layer-shell"
    handles_drag_itself = True

    def __init__(self) -> None:
        self.margin_left = 0
        self.margin_top = 0

    def setup(self, win: "AiChatWindow") -> None:
        ls = Gtk4LayerShell
        ls.init_for_window(win)
        ls.set_namespace(win, "ai-chat")
        ls.set_layer(win, ls.Layer.OVERLAY)
        ls.set_keyboard_mode(win, ls.KeyboardMode.ON_DEMAND)
        self.place(win)

    def set_above(self, win: "AiChatWindow", above: bool) -> None:
        ls = Gtk4LayerShell
        ls.set_layer(win, ls.Layer.OVERLAY if above else ls.Layer.BOTTOM)

    def _monitor_geometry(self, win: "AiChatWindow") -> Optional[Gdk.Rectangle]:
        monitor = win.target_monitor()
        return monitor.get_geometry() if monitor else None

    def place(self, win: "AiChatWindow") -> None:
        ls, E = Gtk4LayerShell, Gtk4LayerShell.Edge
        mon = win.target_monitor() if win.state.get("monitor") else None
        if mon is not None:
            ls.set_monitor(win, mon)
        for edge in (E.TOP, E.BOTTOM, E.LEFT, E.RIGHT):
            ls.set_anchor(win, edge, False)
            ls.set_margin(win, edge, 0)
        mode = win.state["position"]
        if mode == "top":
            ls.set_anchor(win, E.TOP, True)
            ls.set_margin(win, E.TOP, EDGE_GAP)
        elif mode == "bottom":
            ls.set_anchor(win, E.BOTTOM, True)
            ls.set_margin(win, E.BOTTOM, EDGE_GAP)
        else:
            geo = self._monitor_geometry(win)
            if geo is None:
                return
            # Layer-surface margins are relative to the output, so use a 0-origin area.
            x, y = win.target_origin(0, 0, geo.width, geo.height)
            self.margin_left, self.margin_top = x, y
            ls.set_anchor(win, E.TOP, True)
            ls.set_anchor(win, E.LEFT, True)
            ls.set_margin(win, E.LEFT, x)
            ls.set_margin(win, E.TOP, y)

    def position(self, win: "AiChatWindow") -> Optional[Tuple[int, int]]:
        if win.state["position"] != "free":
            geo = self._monitor_geometry(win)
            if geo is None:
                return None
            return win.target_origin(0, 0, geo.width, geo.height)
        return self.margin_left, self.margin_top

    def drag_update(self, win: "AiChatWindow", dx: float, dy: float) -> None:
        # The surface moves under the pointer, so each offset is incremental.
        ls, E = Gtk4LayerShell, Gtk4LayerShell.Edge
        self.margin_left = max(0, int(self.margin_left + dx))
        self.margin_top = max(0, int(self.margin_top + dy))
        ls.set_margin(win, E.LEFT, self.margin_left)
        ls.set_margin(win, E.TOP, self.margin_top)


def make_placement() -> Placement:
    if BACKEND == "wayland" and Gtk4LayerShell is not None and Gtk4LayerShell.is_supported():
        return LayerShellPlacement()
    if BACKEND == "x11" and GdkX11 is not None:
        placement = X11Placement()
        if placement.dpy:
            return placement
    return Placement()


# ── Window ───────────────────────────────────────────────────────────────────
CSS = """
window.ai-chat-window,
window.ai-chat-window.background,
window.ai-chat-window.csd {
    background: transparent;
    box-shadow: none;
    border: none;
    border-radius: 0;
    outline: none;
}
.ai-morph {
    background-color: @window_bg_color;
    border-radius: 1.43em;
    border: 1px solid alpha(@window_fg_color, 0.14);
    box-shadow: 0 0.14em 0.41em alpha(black, 0.28);
}
.ai-morph.attention {
    border-color: @accent_color;
}
@keyframes ai-busy-pulse {
    0%   { border-color: alpha(@accent_color, 0.25); }
    50%  { border-color: @accent_color; }
    100% { border-color: alpha(@accent_color, 0.25); }
}
.ai-morph.busy {
    animation: ai-busy-pulse 1.4s ease-in-out infinite;
}
.ai-panel {
    color: @window_fg_color;
    padding: 0.82em;
}
.ai-notch {
    color: @window_fg_color;
    /* em-based so it scales with the system font / text-scaling factor */
    padding: 0.3em 1.25em 0.3em 0.6em;
}
.ai-notch-jobs { font-size: 0.85em; opacity: 0.8; font-feature-settings: "tnum"; }
.ai-notch-label {
    font-weight: 800;
}
.ai-title { font-weight: 700; }
.ai-drawer {
    background-color: alpha(@window_fg_color, 0.05);
    border-radius: 0.95em;
    padding: 0.55em;
}
.ai-chat-frame {
    background-color: @view_bg_color;
    border-radius: 1.09em;
    border: 1px solid alpha(@window_fg_color, 0.10);
}
.ai-bubble-user {
    background-color: @accent_bg_color;
    color: @accent_fg_color;
    border-radius: 1.02em;
    padding: 0.55em 0.82em;
}
.ai-bubble-assistant {
    background-color: @card_bg_color;
    color: @card_fg_color;
    border-radius: 1.02em;
    border: 1px solid alpha(@window_fg_color, 0.08);
    padding: 0.55em 0.82em;
}
.ai-input-bar {
    background-color: alpha(@window_fg_color, 0.06);
    border-radius: 1.5em;
    padding: 0.27em 0.27em 0.27em 0.95em;
    transition: border-radius 150ms ease;
}
.ai-input-bar.multiline { border-radius: 1em; }
textview.ai-input, textview.ai-input > text {
    background-color: transparent;
    color: @window_fg_color;
}
.ai-code {
    background-color: alpha(@window_fg_color, 0.07);
    border-radius: 0.68em;
    padding: 0.14em 0.27em 0.55em 0.68em;
}
.ai-code button { min-height: 1.64em; min-width: 1.64em; padding: 0; }
.ai-terminal {
    background-color: rgba(0, 0, 0, 0.28);
    color: @window_fg_color;
    border: 1px solid alpha(@window_fg_color, 0.12);
    border-radius: 0.68em;
    padding: 0.55em 0.68em;
}
.ai-table {
    background-color: alpha(@window_fg_color, 0.04);
    border: 1px solid alpha(@window_fg_color, 0.10);
    border-radius: 0.68em;
    padding: 0.2em 0.55em 0.3em 0.55em;
}
.ai-table-cell { padding: 0.22em 0; }
.ai-table-head { border-bottom: 1px solid alpha(@window_fg_color, 0.18); padding-bottom: 0.3em; }
.ai-bubble-error {
    background-color: alpha(@error_color, 0.12);
    color: @window_fg_color;
    border: 1px solid alpha(@error_color, 0.55);
    border-radius: 1.02em;
    padding: 0.55em 0.82em;
}
.ai-bubble-error .ai-title { color: @error_color; }
@keyframes ai-error-pulse {
    0%   { border-color: @error_color; }
    50%  { border-color: alpha(@error_color, 0.25); }
    100% { border-color: @error_color; }
}
.ai-morph.error {
    border-color: @error_color;
    animation: ai-error-pulse 0.8s ease-in-out 4;
}
.ai-divider { margin: 0.27em 0; }
.ai-drawer entry.error { box-shadow: inset 0 0 0 1px @error_color; }
.ai-denial {
    background-color: alpha(@warning_color, 0.12);
    border: 1px solid alpha(@warning_color, 0.5);
    border-radius: 0.68em;
    padding: 0.41em 0.68em;
}
.ai-denial .ai-title { color: @warning_color; }
.ai-panel.ai-drop-hover {
    border-radius: 1.43em;
    box-shadow: inset 0 0 0 0.14em alpha(@accent_color, 0.7);
    background-color: alpha(@accent_color, 0.06);
}
"""



class BlobAvatar(Gtk.Widget):
    """Accent-colored cloud with two eyes that wander around and blink.

    Drawn natively with GSK paths. While running it only redraws during a gaze
    transition or a blink; when stopped it has no timers and draws nothing new.
    """

    # Cloud lobes on a 40×40 grid: (cx, cy, r)
    LOBES = ((12, 23, 8.5), (20, 16.5, 10.5), (29, 21.5, 8.5), (20, 26, 10), (11, 28, 6), (30, 28, 6))
    EYES = ((15.5, 22.5), (24.5, 22.5))
    EYE_W, EYE_H = 4.0, 7.2
    BLINK_SECONDS = 0.16
    FRAME_SECONDS = 1 / 30  # an idle mascot doesn't need 60 fps

    def __init__(self, size_em: float) -> None:
        super().__init__()
        scaled(self, "set_size_request", size_em, size_em)
        self.set_valign(Gtk.Align.CENTER)
        self.gaze = [0.0, 0.0]
        self.target = [0.0, 0.0]
        self.blink_start: Optional[float] = None
        self.blinks_left = 0
        self.running = False
        self._glance_src = 0
        self._blink_src = 0
        self._tick_id = 0
        self._last_frame: Optional[float] = None
        self._last_draw = 0.0

    # ── run / stop ───────────────────────────────────────────────────────
    def set_running(self, running: bool) -> None:
        if running == self.running:
            return
        self.running = running
        if running:
            self._glance_src = GLib.timeout_add(int(random.uniform(500, 1200)), self._next_glance)
            self._blink_src = GLib.timeout_add(int(random.uniform(1500, 3000)), self._next_blink)
            return
        for src in (self._glance_src, self._blink_src):
            if src:
                GLib.source_remove(src)
        self._glance_src = self._blink_src = 0
        if self._tick_id:
            self.remove_tick_callback(self._tick_id)
            self._tick_id = 0
        self.gaze, self.target = [0.0, 0.0], [0.0, 0.0]
        self.blinks_left, self.blink_start = 0, None
        self.queue_draw()

    def _next_glance(self) -> bool:
        if random.random() < 0.3:
            self.target = [0.0, 0.0]  # look back at the user
        else:
            angle = random.uniform(0, 2 * math.pi)
            dist = random.uniform(0.45, 1.0)
            self.target = [math.cos(angle) * dist, math.sin(angle) * dist * 0.7]
        self._animate()
        self._glance_src = GLib.timeout_add(int(random.uniform(1200, 3500)), self._next_glance)
        return False

    def _next_blink(self) -> bool:
        self.blinks_left = 2 if random.random() < 0.2 else 1
        self.blink_start = None
        self._animate()
        self._blink_src = GLib.timeout_add(int(random.uniform(2500, 6000)), self._next_blink)
        return False

    def _animate(self) -> None:
        if not self._tick_id:
            self._last_frame = None
            self._tick_id = self.add_tick_callback(self._on_tick)

    def _on_tick(self, _widget: Gtk.Widget, clock: Gdk.FrameClock) -> bool:
        now = clock.get_frame_time() / 1_000_000
        if self._last_frame is not None and now - self._last_draw < self.FRAME_SECONDS:
            return True  # skip this frame: no state change, no redraw
        dt = 0.033 if self._last_frame is None else min(now - self._last_frame, 0.1)
        self._last_frame = now
        self._last_draw = now
        k = 1 - math.exp(-dt * 11)  # smooth ease toward the target
        self.gaze[0] += (self.target[0] - self.gaze[0]) * k
        self.gaze[1] += (self.target[1] - self.gaze[1]) * k
        if self.blinks_left and self.blink_start is None:
            self.blink_start = now
        if self.blink_start is not None and now - self.blink_start > self.BLINK_SECONDS:
            self.blinks_left -= 1
            self.blink_start = now + 0.09 if self.blinks_left > 0 else None
        self.queue_draw()
        settled = abs(self.target[0] - self.gaze[0]) < 0.03 and abs(self.target[1] - self.gaze[1]) < 0.03
        if settled and not self.blinks_left:
            self.gaze = list(self.target)  # snap the last bit (invisible at this size)
            self._tick_id = 0
            return False
        return True

    def _blink_factor(self) -> float:
        if self.blink_start is None or self._last_frame is None:
            return 1.0
        t = (self._last_frame - self.blink_start) / self.BLINK_SECONDS
        if t < 0 or t > 1:
            return 1.0
        return 1.0 - 0.88 * math.sin(math.pi * t)

    # ── drawing ──────────────────────────────────────────────────────────
    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        w, h = self.get_width(), self.get_height()
        scale = min(w, h) / 40.0
        ox, oy = (w - 40 * scale) / 2, (h - 40 * scale) / 2

        def pt(x: float, y: float) -> Graphene.Point:
            p = Graphene.Point()
            p.x, p.y = ox + x * scale, oy + y * scale
            return p

        # The body leans a little toward where the eyes look.
        lean_x, lean_y = self.gaze[0] * 1.1, self.gaze[1] * 0.7
        builder = Gsk.PathBuilder.new()
        for cx, cy, r in self.LOBES:
            builder.add_circle(pt(cx + lean_x, cy + lean_y), r * scale)
        ok, body = self.get_style_context().lookup_color("accent_color")
        if not ok:
            body = Adw.StyleManager.get_default().get_accent_color_rgba()
        snapshot.append_fill(builder.to_path(), Gsk.FillRule.WINDING, body)

        fg = self.get_color()
        eye = Gdk.RGBA()
        eye.red, eye.green, eye.blue, eye.alpha = fg.red, fg.green, fg.blue, 0.92
        ew, eh = self.EYE_W * scale, self.EYE_H * scale * self._blink_factor()
        dx, dy = self.gaze[0] * 3.6, self.gaze[1] * 2.6
        for ex, ey in self.EYES:
            c = pt(ex + dx, ey + dy)
            rect = Graphene.Rect().init(c.x - ew / 2, c.y - eh / 2, ew, eh)
            rounded = Gsk.RoundedRect()
            rounded.init_from_rect(rect, min(ew, eh) / 2)
            snapshot.push_rounded_clip(rounded)
            snapshot.append_color(eye, rect)
            snapshot.pop()


class MorphBox(Gtk.Widget):
    """Lays out the pill background, the panel and the notch from one geometry.

    The widget is sized like the panel. The background ("morph") interpolates
    between the notch size and the panel's *actual* allocation, the panel is
    clipped to it, and the notch sits on its top/bottom-center edge — so the
    three layers can never drift apart, whatever the fonts or screen.
    """

    H, V = Gtk.Orientation.HORIZONTAL, Gtk.Orientation.VERTICAL

    def __init__(self, panel: Gtk.Widget, notch: Gtk.Widget, on_resize: Any) -> None:
        super().__init__()
        self.panel, self.notch = panel, notch
        self.bg = Gtk.Box()
        self.bg.add_css_class("ai-morph")
        for child in (self.bg, panel, notch):
            child.set_parent(self)
        self.progress = 1.0  # 0 = notch, 1 = panel
        self.bottom = False
        self.notch_size = (1, 1)
        self._alloc = (0, 0)
        self._on_resize = on_resize

    def do_measure(self, orientation: Gtk.Orientation, for_size: int) -> Tuple[int, int, int, int]:
        mn, nat, _, _ = self.panel.measure(orientation, for_size)
        return mn, nat, -1, -1

    def morph_rect(self, w: Optional[int] = None, h: Optional[int] = None) -> Tuple[float, float, float, float]:
        w = self.get_width() if w is None else w
        h = self.get_height() if h is None else h
        nw, nh = self.notch_size
        p = self.progress
        # Spring overshoot is allowed but kept inside the transparent padding.
        mw = max(nw * 0.85, min(nw + (w - nw) * p, w + em(PAD_EM)))
        mh = max(nh * 0.85, min(nh + (h - nh) * p, h + em(PAD_EM)))
        return (w - mw) / 2, (h - mh if self.bottom else 0.0), mw, mh

    @staticmethod
    def _at(x: float, y: float) -> Gsk.Transform:
        point = Graphene.Point()
        point.x, point.y = x, y
        return Gsk.Transform.new().translate(point)

    def do_size_allocate(self, w: int, h: int, baseline: int) -> None:
        self.panel.allocate(w, h, -1, None)
        nw = self.notch.measure(self.H, -1)[1]
        nh = self.notch.measure(self.V, nw)[1]
        self.notch_size = (nw, nh)
        x, y, mw, mh = self.morph_rect(w, h)
        self.bg.allocate(int(round(mw)), int(round(mh)), -1, self._at(x, y))
        ny = y + mh - nh if self.bottom else y
        self.notch.allocate(nw, nh, -1, self._at((w - nw) / 2, ny))
        if (w, h) != self._alloc:
            self._alloc = (w, h)
            GLib.idle_add(self._on_resize)

    def set_progress(self, value: float) -> None:
        self.progress = value
        self.queue_allocate()
        self.queue_draw()

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        self.snapshot_child(self.bg, snapshot)
        x, y, mw, mh = self.morph_rect()
        rect = Graphene.Rect().init(x, y, mw, mh)
        rounded = Gsk.RoundedRect()
        rounded.init_from_rect(rect, min(em(RADIUS_EM), mw / 2, mh / 2))
        snapshot.push_rounded_clip(rounded)
        self.snapshot_child(self.panel, snapshot)
        snapshot.pop()
        self.snapshot_child(self.notch, snapshot)

    def do_dispose(self) -> None:
        for child in (self.bg, self.panel, self.notch):
            if child is not None and child.get_parent() is self:
                child.unparent()


def _clamp01(v: float) -> float:
    return 0.0 if v < 0 else 1.0 if v > 1 else v


class AiChatWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application, initial_prompt: str = "", start_collapsed: bool = False) -> None:
        super().__init__(application=app)
        self.session_id: Optional[str] = None
        self.session_cwd: Optional[str] = None
        cfg = pill_config.load()
        chat_cfg = cfg.get("chat") or {}
        self.engine: str = str(chat_cfg.get("engine") or DEFAULT_ENGINE)
        self.engines_info: Dict[str, Dict[str, Any]] = {k: dict(v) for k, v in ENGINE_FALLBACK.items()}
        if self.engine not in self.engines_info:
            self.engine = DEFAULT_ENGINE
        self.settings: Dict[str, Any] = {
            "cwd": chat_cfg.get("cwd") or str(Path.home()),
            "engines": {eid: dict(cfg.get(eid) or {}) for eid in self.engines_info},
        }
        self._engine_ids: List[str] = list(self.engines_info)
        self._model_ids: List[str] = []
        self._syncing_ui = False
        self.state = load_window_state()
        self.busy = False
        self.collapsed = False
        self._dragging = False
        self._drag_moved = False
        self._collapse_pending = 0
        self._dialog_open = False
        self._request_id: Optional[str] = None
        self._run_gen = 0  # bumped when the conversation is reset under a running answer
        self._jobs: Dict[str, Dict[str, Any]] = {}  # background tasks by id (from the backend)
        self._jobs_src = 0         # the one pending jobs-poll timer
        self._jobs_inflight = False  # a /jobs request is on its way
        self._jobs_seen_done: set = set()  # finished jobs already announced

        self.placement = make_placement()
        self.placement.setup(self)

        self.set_title(APP_NAME)
        # The window keeps a fixed size; a "morph" pill animates between notch and
        # panel inside it and the input region follows the pill (rest is click-through).
        self.set_resizable(False)
        self.set_decorated(False)  # no CSD shadow/extents: we draw our own rounded panel
        self.set_size_request(1, 1)  # AdwWindow defaults to a 360×200 minimum
        self.add_css_class("ai-chat-window")
        self._apply_css()

        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_ctrl)

        self.panel = self._build_panel()
        notch = self._build_notch()
        self.morph_box = MorphBox(self.panel, notch, self._on_panel_resized)
        self.morph = self.morph_box.bg
        for side in ("top", "bottom", "start", "end"):
            scaled(self.morph_box, f"set_margin_{side}", PAD_EM)
        self.set_content(self.morph_box)

        self._progress = 1.0  # 0 = notch, 1 = panel
        self._anim: Optional[Adw.Animation] = None
        self._apply_anchor()
        self._render(1.0)
        self.notch.set_can_target(False)
        self._sync_avatars()

        style = Adw.StyleManager.get_default()
        style.connect("notify::dark", lambda *_: self._update_avatar("idle"))
        style.connect("notify::accent-color-rgba", lambda *_: self._update_avatar("idle"))
        self._update_avatar("idle")

        gtk_settings = Gtk.Settings.get_default()
        self._metrics_pending = False
        for prop in ("gtk-xft-dpi", "gtk-font-name"):
            gtk_settings.connect(f"notify::{prop}", self._on_metrics_changed)

        self.connect("notify::is-active", self._on_active_changed)
        self.connect("map", lambda *_: GLib.timeout_add(60, self._after_map))
        self.connect("close-request", self._on_close_request)

        if start_collapsed:
            self.collapsed = True
            self.panel.set_can_target(False)
            self.notch.set_can_target(True)
            self._render(0.0)
            self._sync_avatars()

        self._sync_backend_async()
        self._load_engines_async()
        GLib.timeout_add(800, lambda: self._poll_jobs_once(True) and False)
        self._restore_session()
        self.input_view.grab_focus()
        if initial_prompt:
            GLib.idle_add(lambda: self.submit(initial_prompt) and False)

    # ── UI construction ──────────────────────────────────────────────────
    def _build_panel(self) -> Gtk.Widget:
        root_box = scaled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL), "set_spacing", 0.68)
        root_box.add_css_class("ai-panel")
        scaled(root_box, "set_size_request", *PANEL_EM)

        header = scaled(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL), "set_spacing", 0.55)
        root_box.append(header)

        title_row = scaled(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL), "set_spacing", 0.68)
        title_row.set_hexpand(True)
        header.append(title_row)
        self._attach_drag(title_row)

        self.avatar = BlobAvatar(2.6)
        title_row.append(self.avatar)

        title_col = scaled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL), "set_spacing", 0.07)
        title_col.set_valign(Gtk.Align.CENTER)
        title_row.append(title_col)

        self.title_label = Gtk.Label(label=APP_NAME, xalign=0)
        self.title_label.add_css_class("ai-title")
        title_col.append(self.title_label)

        self.status_label = Gtk.Label(label=self._idle_status(), xalign=0)
        self.status_label.add_css_class("caption")
        self.status_label.add_css_class("dim-label")
        title_col.append(self.status_label)

        # Bundled icon: some themes draw edit-clear-all as an ✕, which reads as "close".
        Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(
            str(Path(__file__).resolve().parent / "icons")
        )
        self.clear_btn = Gtk.Button(icon_name="criolle-broom-symbolic")
        self.clear_btn.set_valign(Gtk.Align.CENTER)
        self.clear_btn.add_css_class("circular")
        self.clear_btn.add_css_class("flat")
        self.clear_btn.set_tooltip_text("Clear session — start fresh (or type /clear)")
        self.clear_btn.connect("clicked", self._on_clear_chat)
        header.append(self.clear_btn)

        self.settings_btn = Gtk.ToggleButton(icon_name="emblem-system-symbolic")
        self.settings_btn.set_valign(Gtk.Align.CENTER)
        self.settings_btn.add_css_class("circular")
        self.settings_btn.set_tooltip_text("Settings")
        self.settings_btn.connect("toggled", self._on_toggle_settings)
        header.append(self.settings_btn)

        # Settings drawer
        self.settings_revealer = Gtk.Revealer()
        settings_box = scaled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL), "set_spacing", 0.55)
        settings_box.add_css_class("ai-drawer")
        self.settings_revealer.set_child(settings_box)
        root_box.append(self.settings_revealer)

        engine_row = scaled(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL), "set_spacing", 0.55)
        engine_row.append(Gtk.Label(label="Engine:", xalign=0))
        self.engine_list = Gtk.StringList()
        self.engine_dropdown = Gtk.DropDown(model=self.engine_list)
        self.engine_dropdown.set_tooltip_text("Coding agent that answers (each keeps its own session)")
        self.engine_dropdown.connect("notify::selected", self._on_engine_changed)
        engine_row.append(self.engine_dropdown)
        self.effort_lbl = Gtk.Label(label="Effort:", xalign=0)
        scaled(self.effort_lbl, "set_margin_start", 0.55)
        engine_row.append(self.effort_lbl)
        self.effort_list = Gtk.StringList()
        self.effort_dropdown = Gtk.DropDown(model=self.effort_list)
        self.effort_dropdown.connect("notify::selected", self._on_effort_changed)
        engine_row.append(self.effort_dropdown)
        settings_box.append(engine_row)

        model_row = scaled(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL), "set_spacing", 0.55)
        model_row.append(Gtk.Label(label="Model:", xalign=0))
        self.model_list = Gtk.StringList()
        self.model_dropdown = Gtk.DropDown(model=self.model_list)
        self.model_dropdown.set_hexpand(True)
        self.model_dropdown.set_enable_search(True)
        self.model_dropdown.set_expression(Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"))
        try:
            self.model_dropdown.set_search_match_mode(Gtk.StringFilterMatchMode.SUBSTRING)
        except AttributeError:
            pass
        self.model_dropdown.connect("notify::selected", self._on_model_changed)
        model_row.append(self.model_dropdown)
        settings_box.append(model_row)
        self._refresh_engine_controls()

        pos_row = scaled(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL), "set_spacing", 0.55)
        pos_row.append(Gtk.Label(label="Position:", xalign=0))
        pos_toggle = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        pos_toggle.add_css_class("linked")
        self.position_buttons: Dict[str, Gtk.ToggleButton] = {}
        group: Optional[Gtk.ToggleButton] = None
        for key, label in zip(POSITIONS, POSITION_LABELS):
            btn = Gtk.ToggleButton(label=label)
            if group is not None:
                btn.set_group(group)
            group = group or btn
            btn.set_active(self.state["position"] == key)
            btn.connect("toggled", self._on_position_toggled, key)
            pos_toggle.append(btn)
            self.position_buttons[key] = btn
        pos_row.append(pos_toggle)
        settings_box.append(pos_row)

        display_row = scaled(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL), "set_spacing", 0.55)
        display_row.append(Gtk.Label(label="Display:", xalign=0))
        self.monitor_keys: List[Optional[str]] = []
        self.monitor_model = Gtk.StringList()
        self.monitor_dropdown = Gtk.DropDown(model=self.monitor_model)
        self.monitor_dropdown.set_tooltip_text("Screen where the pill lives")
        self._syncing_monitor = False
        self.monitor_dropdown.connect("notify::selected", self._on_monitor_selected)
        display_row.append(self.monitor_dropdown)
        display_spacer = Gtk.Box()
        display_spacer.set_hexpand(True)
        display_row.append(display_spacer)
        display_row.append(Gtk.Label(label="Animate avatar:", xalign=0))
        self.animate_switch = Gtk.Switch()
        self.animate_switch.set_valign(Gtk.Align.CENTER)
        self.animate_switch.set_active(bool(self.state.get("animate", True)))
        self.animate_switch.set_tooltip_text("Turn off to stop the eye animation completely (no timers, no redraws)")
        self.animate_switch.connect("notify::active", self._on_animate_toggled)
        display_row.append(self.animate_switch)
        settings_box.append(display_row)

        login_row = scaled(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL), "set_spacing", 0.55)
        login_lbl = Gtk.Label(label="Start at login", xalign=0)
        login_lbl.set_hexpand(True)
        login_row.append(login_lbl)
        self.autostart_switch = Gtk.Switch()
        self.autostart_switch.set_valign(Gtk.Align.CENTER)
        self.autostart_switch.set_active(autostart_enabled())
        self.autostart_switch.set_tooltip_text(f"Starts as the notch when you log in ({AUTOSTART_FILE})")
        self.autostart_switch.connect("notify::active", lambda sw, _p: set_autostart(sw.get_active()))
        login_row.append(self.autostart_switch)
        settings_box.append(login_row)

        folder_row = scaled(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL), "set_spacing", 0.55)
        folder_row.append(Gtk.Label(label="Folder:", xalign=0))
        folder_row.append(self._build_folder_entry())
        settings_box.append(folder_row)
        self._update_folder_label()
        self._monitors_pending = False
        Gdk.Display.get_default().get_monitors().connect("items-changed", self._on_monitors_changed)
        self._rebuild_monitor_list()

        jobs_head_row = scaled(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL), "set_spacing", 0.41)
        jobs_head = Gtk.Label(label="Background tasks", xalign=0)
        jobs_head.set_hexpand(True)
        jobs_head.set_tooltip_text("Start one with /bg <task> — read-only, runs next to the chat")
        jobs_head_row.append(jobs_head)
        self.jobs_clear_btn = Gtk.Button(label="Clear finished")
        self.jobs_clear_btn.add_css_class("flat")
        self.jobs_clear_btn.add_css_class("caption")
        self.jobs_clear_btn.connect("clicked", lambda *_: self._delete_jobs(finished=True))
        jobs_head_row.append(self.jobs_clear_btn)
        settings_box.append(jobs_head_row)
        self.jobs_list = scaled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL), "set_spacing", 0.27)
        settings_box.append(self.jobs_list)
        self._render_jobs_list()

        res_row = scaled(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL), "set_spacing", 0.41)
        self.res_info_btn = Gtk.ToggleButton()
        self.res_info_btn.add_css_class("flat")
        self.res_info_btn.set_tooltip_text("Show or hide resource usage")
        res_btn_box = scaled(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL), "set_spacing", 0.35)
        res_btn_box.append(Gtk.Image.new_from_icon_name("dialog-information-symbolic"))
        res_btn_box.append(Gtk.Label(label="Resources", xalign=0))
        self.res_info_btn.set_child(res_btn_box)
        self.res_info_btn.connect("toggled", self._on_toggle_resources)
        res_row.append(self.res_info_btn)
        res_spacer = Gtk.Box()
        res_spacer.set_hexpand(True)
        res_row.append(res_spacer)
        self.res_btn = Gtk.Button(icon_name="view-refresh-symbolic")
        self.res_btn.add_css_class("flat")
        self.res_btn.set_tooltip_text("Measure now (one snapshot, nothing runs in the background)")
        self.res_btn.set_visible(False)
        self.res_btn.connect("clicked", lambda *_: self._measure_resources())
        res_row.append(self.res_btn)
        settings_box.append(res_row)

        self.res_revealer = Gtk.Revealer()
        self.res_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.res_revealer.set_transition_duration(180)
        self.res_revealer.set_reveal_child(False)
        term_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        term_box.add_css_class("ai-terminal")
        self.res_label = Gtk.Label(xalign=0)
        self.res_label.add_css_class("caption")
        self.res_label.add_css_class("monospace")
        self.res_label.set_selectable(True)
        self.res_label.set_wrap(True)
        self.res_label.set_text("Press ↻ to measure")
        term_box.append(self.res_label)
        self.res_revealer.set_child(term_box)
        settings_box.append(self.res_revealer)

        actions_row = scaled(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL), "set_spacing", 0.41)
        clear_btn = Gtk.Button(label="Clear session")
        clear_btn.connect("clicked", self._on_clear_chat)
        actions_row.append(clear_btn)
        self.copy_resume_btn = Gtk.Button(icon_name="edit-copy-symbolic")
        self.copy_resume_btn.set_tooltip_text("Copy the command to resume this session in a terminal")
        self.copy_resume_btn.connect("clicked", self._on_copy_resume)
        actions_row.append(self.copy_resume_btn)
        self.open_terminal_btn = Gtk.Button(label="Resume in terminal")
        self.open_terminal_btn.connect("clicked", self._on_open_terminal)
        actions_row.append(self.open_terminal_btn)
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        actions_row.append(spacer)
        quit_btn = Gtk.Button(label="Quit")
        quit_btn.add_css_class("destructive-action")
        quit_btn.connect("clicked", lambda *_: self.close())
        actions_row.append(quit_btn)
        settings_box.append(actions_row)

        self.export_label = Gtk.Label(xalign=0)
        self.export_label.add_css_class("caption")
        self.export_label.add_css_class("dim-label")
        self.export_label.set_selectable(True)
        self.export_label.set_wrap(True)
        self.export_label.set_visible(False)
        settings_box.append(self.export_label)
        self._update_export_buttons()

        version_label = Gtk.Label(label=f"Criolle Pill v{_app_version()}", xalign=0.5)
        version_label.add_css_class("caption")
        version_label.add_css_class("dim-label")
        settings_box.append(version_label)

        # Chat area
        self.scrolled = Gtk.ScrolledWindow()
        self.scrolled.set_vexpand(True)
        # Never scroll sideways: wide content (tables, long lines) must wrap to the panel width.
        self.scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scrolled.add_css_class("ai-chat-frame")
        root_box.append(self.scrolled)

        self.messages_box = scaled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL), "set_spacing", 0.55)
        for side in ("top", "bottom", "start", "end"):
            scaled(self.messages_box, f"set_margin_{side}", 0.7)
        self.scrolled.set_child(self.messages_box)
        # After a scroll-to-bottom, keep following the content while it's still being
        # laid out (wrapped text/tables grow over a few frames); a user scroll is unaffected.
        self._pin_bottom_until = 0.0
        self.scrolled.get_vadjustment().connect("notify::upper", self._on_chat_upper)

        # Input
        input_box = scaled(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL), "set_spacing", 0.55)
        input_box.add_css_class("ai-input-bar")
        root_box.append(input_box)

        # Multi-line input: Enter sends, Shift+Enter adds a new line.
        self.input_view = Gtk.TextView()
        self.input_view.add_css_class("ai-input")
        self.input_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.input_view.set_accepts_tab(False)
        scaled(self.input_view, "set_top_margin", 0.5)
        scaled(self.input_view, "set_bottom_margin", 0.5)
        self.input_buffer = self.input_view.get_buffer()
        input_keys = Gtk.EventControllerKey()
        input_keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        input_keys.connect("key-pressed", self._on_input_key)
        self.input_view.add_controller(input_keys)
        self.input_view.connect("paste-clipboard", self._on_paste)

        input_scroller = self.input_scroller = Gtk.ScrolledWindow()
        # EXTERNAL: no scrollbar minimum (AUTOMATIC forces ~58px); the view still
        # scrolls to the cursor once the text exceeds the max height.
        input_scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.EXTERNAL)
        input_scroller.set_propagate_natural_height(True)
        # Height is computed by _fit_input_height (GtkTextView's own estimate lags
        # one layout pass behind when lines wrap, which cut off the first line).
        scaled(input_scroller, "set_max_content_height", 9)
        input_scroller.set_min_content_height(em(2.2))
        input_scroller.set_child(self.input_view)

        input_overlay = Gtk.Overlay()
        input_overlay.set_hexpand(True)
        input_overlay.set_valign(Gtk.Align.CENTER)  # single line sits centered next to the button
        input_overlay.set_child(input_scroller)
        self.input_placeholder = Gtk.Label(label=f"Ask {APP_NAME}…  (/bg runs it in the background)", xalign=0)
        self.input_placeholder.add_css_class("dim-label")
        self.input_placeholder.set_can_target(False)
        self.input_placeholder.set_valign(Gtk.Align.CENTER)
        input_overlay.add_overlay(self.input_placeholder)
        self.input_buffer.connect(
            "changed", lambda b: self.input_placeholder.set_visible(b.get_char_count() == 0)
        )
        self.input_buffer.connect("changed", lambda *_: self._fit_input_height())
        self.input_box = input_box
        self.attach_btn = Gtk.Button(icon_name="mail-attachment-symbolic")
        self.attach_btn.add_css_class("flat")
        self.attach_btn.add_css_class("circular")
        self.attach_btn.set_valign(Gtk.Align.END)
        self.attach_btn.set_tooltip_text("Attach files (or paste them / an image with Ctrl+V)")
        self.attach_btn.connect("clicked", self._on_attach_clicked)
        input_box.append(self.attach_btn)
        input_box.append(input_overlay)

        self.send_btn = Gtk.Button(icon_name="go-up-symbolic")
        self.send_btn.add_css_class("circular")
        self.send_btn.add_css_class("suggested-action")
        self.send_btn.set_valign(Gtk.Align.END)
        self.send_btn.set_tooltip_text("Send (Enter) · Shift+Enter for a new line")
        self.send_btn.connect("clicked", self._on_send_clicked)
        input_box.append(self.send_btn)

        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("enter", self._on_drop_enter)
        drop.connect("leave", lambda *_: self.panel.remove_css_class("ai-drop-hover"))
        drop.connect("drop", self._on_files_dropped)
        root_box.add_controller(drop)
        return root_box

    def _build_notch(self) -> Gtk.Widget:
        notch = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        notch.add_css_class("ai-notch")
        notch.set_cursor(Gdk.Cursor.new_from_name("pointer"))
        self.notch = notch

        scaled(notch, "set_spacing", 0.55)
        self.notch_label = Gtk.Label(label=APP_NAME)
        self.notch_label.add_css_class("ai-notch-label")
        self.notch_label.set_valign(Gtk.Align.CENTER)
        self.notch_avatar = BlobAvatar(1.9)  # ≈ 1.5 × the text line height
        notch.append(self.notch_avatar)
        notch.append(self.notch_label)
        self.notch_jobs = Gtk.Label()
        self.notch_jobs.add_css_class("ai-notch-jobs")
        self.notch_jobs.set_valign(Gtk.Align.CENTER)
        self.notch_jobs.set_visible(False)
        notch.append(self.notch_jobs)

        click = Gtk.GestureClick()
        click.connect("released", self._on_notch_clicked)
        notch.add_controller(click)
        self._attach_drag(notch)
        # Dragging a file over the notch opens the panel so it can be dropped.
        drag_over = Gtk.DropControllerMotion()
        drag_over.connect("enter", lambda *_: self.expand())
        notch.add_controller(drag_over)
        return notch

    def _apply_css(self) -> None:
        provider = Gtk.CssProvider()
        provider.load_from_string(CSS) if hasattr(provider, "load_from_string") else provider.load_from_data(CSS.encode())
        display = Gdk.Display.get_default()
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        # Keep the outer layer/window surface transparent even when ~/.config/gtk-4.0/gtk.css
        # (PRIORITY_USER) sets a solid background on `window` / `.background` during theme switches.
        keep_transparent = Gtk.CssProvider()
        t_css = (
            "window.ai-chat-window, window.ai-chat-window.background, window.ai-chat-window.csd "
            "{ background: transparent; background-color: transparent; box-shadow: none; border: none; }"
        )
        keep_transparent.load_from_string(t_css) if hasattr(keep_transparent, "load_from_string") else keep_transparent.load_from_data(t_css.encode())
        Gtk.StyleContext.add_provider_for_display(
            display, keep_transparent, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1
        )

    def _update_avatar(self, _mood: str = "idle") -> bool:
        # The blobs animate on their own; just repaint (e.g. after an accent change).
        self.avatar.queue_draw()
        self.notch_avatar.queue_draw()
        return False

    def _sync_avatars(self) -> None:
        """Only the visible avatar runs, and none if the animation is switched off."""
        enabled = bool(self.state.get("animate", True))
        self.avatar.set_running(enabled and not self.collapsed)
        self.notch_avatar.set_running(enabled and self.collapsed)

    def _on_animate_toggled(self, switch: Gtk.Switch, _pspec: Any) -> None:
        self.state["animate"] = switch.get_active()
        save_window_state(self.state)
        self._sync_avatars()

    # ── Placement / collapse ─────────────────────────────────────────────
    def target_origin(self, ax: int, ay: int, aw: int, ah: int) -> Tuple[int, int]:
        """Top-left (logical px) for the current mode inside the given area."""
        w = max(self.get_width(), 1)
        h = max(self.get_height(), 1)
        mode = self.state["position"]
        if mode == "free" and self.state.get("free_cx") is not None:
            x = int(self.state["free_cx"] - w / 2)
            y = int(self.state["free_top"])
        else:
            x = ax + (aw - w) // 2
            y = ay + EDGE_GAP if mode != "bottom" else ay + ah - h - EDGE_GAP
        if mode == "bottom" or mode == "top":
            return x, y
        # free: keep it on screen
        x = min(max(x, ax), ax + aw - w)
        y = min(max(y, ay), ay + ah - h)
        return x, y

    # ── Monitors ─────────────────────────────────────────────────────────
    def _monitors(self) -> List[Gdk.Monitor]:
        model = Gdk.Display.get_default().get_monitors()
        return [model.get_item(i) for i in range(model.get_n_items())]

    def target_monitor(self) -> Optional[Gdk.Monitor]:
        """Chosen monitor; if it's unplugged, the built-in screen (the choice is kept,
        so the pill goes back when it returns). "Automatic": the one the window is on."""
        monitors = self._monitors()
        wanted = self.state.get("monitor")
        for monitor in monitors:
            if wanted and monitor.get_connector() == wanted:
                return monitor
        if wanted:
            for monitor in monitors:
                if (monitor.get_connector() or "").startswith(("eDP", "LVDS", "DSI")):
                    return monitor
            return monitors[0] if monitors else None
        surface = self.get_surface()
        if surface is not None:
            current = self.get_display().get_monitor_at_surface(surface)
            if current is not None:
                return current
        return monitors[0] if monitors else None

    @staticmethod
    def _monitor_label(monitor: Gdk.Monitor) -> str:
        conn = monitor.get_connector() or "Monitor"
        geo = monitor.get_geometry()
        built_in = conn.startswith(("eDP", "LVDS", "DSI"))
        return f"{conn} · {geo.width}×{geo.height}" + (" (built-in)" if built_in else "")

    def _rebuild_monitor_list(self) -> None:
        self._syncing_monitor = True
        self.monitor_model.splice(0, self.monitor_model.get_n_items(), ["Automatic"])
        self.monitor_keys = [None]
        for monitor in self._monitors():
            self.monitor_model.append(self._monitor_label(monitor))
            self.monitor_keys.append(monitor.get_connector())
        wanted = self.state.get("monitor")
        if wanted and wanted not in self.monitor_keys:
            # Keep showing the choice while it's unplugged.
            self.monitor_model.append(f"{wanted} · disconnected")
            self.monitor_keys.append(wanted)
        self.monitor_dropdown.set_selected(self.monitor_keys.index(wanted) if wanted in self.monitor_keys else 0)
        self._syncing_monitor = False

    def _on_monitors_changed(self, *_: Any) -> None:
        """A screen was plugged/unplugged: re-fit and move to the right one (debounced,
        the compositor reports geometry in several steps)."""
        self._rebuild_monitor_list()
        if self._monitors_pending:
            return
        self._monitors_pending = True

        def apply() -> bool:
            self._monitors_pending = False
            self._rebuild_monitor_list()
            self._fit_to_monitor()
            self._schedule_place()
            return False

        GLib.timeout_add(600, apply)

    def _on_monitor_selected(self, dropdown: Gtk.DropDown, _pspec: Any) -> None:
        if self._syncing_monitor:
            return
        idx = dropdown.get_selected()
        if idx >= len(self.monitor_keys):
            return
        key = self.monitor_keys[idx]
        if key == self.state.get("monitor"):
            return
        self.state["monitor"] = key
        # A free position belongs to the old screen: start at the top-center of the new one.
        self.state["free_cx"] = None
        self.state["free_top"] = None
        save_window_state(self.state)
        self._fit_to_monitor()
        self._schedule_place()

    def _remember_free_position(self) -> None:
        if self.state["position"] != "free":
            return
        pos = self.placement.position(self)
        if pos is None:
            return
        self.state["free_cx"] = pos[0] + self.get_width() / 2
        self.state["free_top"] = pos[1]
        # Dragged onto another screen while a specific one was chosen → follow it.
        if self.state.get("monitor"):
            cx, cy = self.state["free_cx"], pos[1] + self.get_height() / 2
            for monitor in self._monitors():
                g = monitor.get_geometry()
                if g.x <= cx < g.x + g.width and g.y <= cy < g.y + g.height:
                    if monitor.get_connector() != self.state["monitor"]:
                        self.state["monitor"] = monitor.get_connector()
                        self._rebuild_monitor_list()
                    break

    def _schedule_place(self) -> None:
        # Size changes are applied asynchronously; place again once it settles.
        for delay in (16, 120, 300):
            GLib.timeout_add(delay, self._place_once)

    def _place_once(self) -> bool:
        self.placement.place(self)
        return False

    def _on_metrics_changed(self, *_: Any) -> None:
        # Font size or text scaling changed: re-apply every em size (debounced).
        if self._metrics_pending:
            return
        self._metrics_pending = True

        def apply() -> bool:
            self._metrics_pending = False
            rescale_all()
            self._fit_input_height()
            self._fit_to_monitor()
            self.morph_box.queue_resize()
            self._render(self._progress)
            self._schedule_place()
            return False

        GLib.timeout_add(150, apply)

    def _fit_to_monitor(self) -> None:
        """Preferred em size, capped to a share of the chosen monitor (small screens)."""
        monitor = self.target_monitor()
        w, h = em(PANEL_EM[0]), em(PANEL_EM[1])
        if monitor is not None:
            geo = monitor.get_geometry()
            w = min(w, int(geo.width * PANEL_MAX_SCREEN[0]) - 2 * em(PAD_EM))
            h = min(h, int(geo.height * PANEL_MAX_SCREEN[1]) - 2 * em(PAD_EM))
        self.panel.set_size_request(max(w, em(18)), max(h, em(16)))

    def _after_map(self) -> bool:
        self._fit_to_monitor()
        self.placement.on_mapped(self)
        self._schedule_place()
        self._render(self._progress)
        return False

    # ── Morph animation ──────────────────────────────────────────────────
    def _apply_anchor(self) -> None:
        self.morph_box.bottom = self.state["position"] == "bottom"
        self.morph_box.queue_allocate()

    def _sync_input_rect(self, commit: bool = True) -> None:
        if self.morph_box.get_width() > 0:
            x, y, w, h = self.morph_box.morph_rect()
            self.placement.set_input_rect(
                self, int(em(PAD_EM) + x), int(em(PAD_EM) + y), int(w + 1), int(h + 1), commit=commit
            )

    def do_size_allocate(self, width: int, height: int, baseline: int) -> None:
        # GtkWindow resets the Wayland input region to the full window on layout;
        # restore the pill rect right after so transparent areas stay click-through.
        Adw.ApplicationWindow.do_size_allocate(self, width, height, baseline)
        self._sync_input_rect(commit=False)

    def _render(self, value: float) -> None:
        self._progress = value
        self.morph_box.set_progress(value)
        p = _clamp01(value)
        self.panel.set_opacity(_clamp01((p - 0.35) / 0.65))
        self.notch.set_opacity(_clamp01(1 - p / 0.3))
        self._sync_input_rect()

    def _fit_input_height(self) -> None:
        """Size the input to its wrapped text (min 2.2em, max 9em, then it scrolls)."""
        view = self.input_view
        width = view.get_width() - view.get_left_margin() - view.get_right_margin()
        if width <= 0:
            return
        start, end = self.input_buffer.get_bounds()
        text = self.input_buffer.get_text(start, end, False) or " "
        if text.endswith("\n"):
            text += " "  # an empty last line still takes a line
        layout = view.create_pango_layout(text)
        layout.set_width(max(1, width - em(1)) * Pango.SCALE)  # err a little tall; the exact pass trims it
        layout.set_wrap(Pango.WrapMode.WORD_CHAR)
        text_h = layout.get_pixel_size()[1]
        self._apply_input_height(text_h, layout.get_line_count() > 1)
        # Exact pass once GtkTextView has laid the text out (wrapping can differ
        # by a word from the estimate above).
        GLib.timeout_add(30, self._fit_input_height_exact)

    def _fit_input_height_exact(self) -> bool:
        view = self.input_view
        end = self.input_buffer.get_end_iter()
        loc = view.get_iter_location(end)
        start_loc = view.get_iter_location(self.input_buffer.get_start_iter())
        text_h = loc.y + loc.height - start_loc.y
        self._apply_input_height(text_h, loc.y > start_loc.y)
        return False

    def _apply_input_height(self, text_h: int, multi: bool) -> None:
        view = self.input_view
        need = text_h + view.get_top_margin() + view.get_bottom_margin()
        target = max(em(2.2), min(need, em(9)))
        if self.input_scroller.get_min_content_height() != target:
            self.input_scroller.set_min_content_height(target)
        (self.input_box.add_css_class if multi else self.input_box.remove_css_class)("multiline")
        if need <= em(9):
            self.input_scroller.get_vadjustment().set_value(0)  # everything fits: no inner scroll

    def _on_panel_resized(self) -> bool:
        # Panel size changed (fonts, drawers, screen): refresh click region and placement.
        self._fit_input_height()
        self._render(self._progress)
        self._schedule_place()
        return False

    def _animate_to(self, target: float) -> None:
        if self._anim is not None:
            self._anim.pause()
        expanding = target > self._progress
        params = Adw.SpringParams.new(0.82 if expanding else 1.0, 1.0, 380.0)
        anim = Adw.SpringAnimation.new(self, self._progress, target, params, Adw.CallbackAnimationTarget.new(self._render))
        anim.set_epsilon(0.002)
        self._anim = anim
        anim.play()

    def collapse(self) -> None:
        if self.collapsed:
            return
        self.collapsed = True
        self.settings_btn.set_active(False)
        self._sync_avatars()
        self.panel.set_can_target(False)
        self.notch.set_can_target(True)
        self._animate_to(0.0)

    def expand(self) -> None:
        if not self.collapsed:
            return
        self.collapsed = False
        self.morph.remove_css_class("attention")
        self.morph.remove_css_class("error")
        self.notch.set_can_target(False)
        self._sync_avatars()
        self.panel.set_can_target(True)
        self._animate_to(1.0)
        self.present()
        GLib.idle_add(lambda: (self.input_view.grab_focus(), False)[1])

    # ── Tray actions ─────────────────────────────────────────────────────
    def hide_pill(self) -> None:
        self._remember_free_position()
        self.set_visible(False)

    def show_pill(self) -> None:
        self.set_visible(True)
        self.present()

    @staticmethod
    def _plain_notification_text(text: str, limit: int = 160) -> str:
        """Strip Markdown syntax so desktop notifications read cleanly."""
        s = re.sub(r"```[^\n]*\n?", "", text)
        s = re.sub(r"`([^`]+)`", r"\1", s)
        s = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", s)
        s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
        s = re.sub(r"^\s{0,3}(?:#{1,6}|>|-|\*|\d+\.)\s+", "", s, flags=re.M)
        s = re.sub(r"(\*\*|__|\*|_|~~)(.*?)\1", r"\2", s)
        s = " ".join(s.split()).strip()
        return s if len(s) <= limit else s[: limit - 1] + "…"

    def _notify(self, title: str, body: str = "", *, sync: bool = False) -> None:
        """Send a desktop notification via org.freedesktop.Notifications (works on Quickshell/mako/dunst/GNOME)."""
        params = GLib.Variant(
            "(susssasa{sv}i)",
            (APP_NAME, 0, APP_ID, title, body, [], {}, -1),
        )
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            if sync:
                bus.call_sync(
                    "org.freedesktop.Notifications",
                    "/org/freedesktop/Notifications",
                    "org.freedesktop.Notifications",
                    "Notify",
                    params,
                    GLib.VariantType.new("(u)"),
                    Gio.DBusCallFlags.NONE,
                    500,
                    None,
                )
            else:
                bus.call(
                    "org.freedesktop.Notifications",
                    "/org/freedesktop/Notifications",
                    "org.freedesktop.Notifications",
                    "Notify",
                    params,
                    GLib.VariantType.new("(u)"),
                    Gio.DBusCallFlags.NONE,
                    2000,
                    None,
                    None,
                )
            return
        except Exception:
            pass
        app = self.get_application()
        if app is not None:
            note = Gio.Notification.new(title)
            if body:
                note.set_body(body)
            app.send_notification(None, note)

    def restart(self) -> None:
        """Restart backend + window (picks up code/config changes; running answers stop)."""
        self._notify(APP_NAME, "Reiniciando…", sync=True)
        try:
            with urllib.request.urlopen(f"{BASE_URL}/health", timeout=1) as r:
                pid = json.loads(r.read().decode("utf-8")).get("pid")
            if isinstance(pid, int) and pid > 1:
                os.kill(pid, signal.SIGTERM)  # its agents die with it (PDEATHSIG)
        except Exception:
            pass
        args = [sys.executable, str(HERE / "gtk_window.py")]
        if self.collapsed or not self.get_visible():
            args.append("--collapsed")
        os.execv(sys.executable, args)  # the new process starts the backend again

    def toggle(self) -> None:
        if not self.get_visible():
            self.show_pill()
            return
        if self.collapsed:
            self.expand()
        else:
            self.collapse()

    def _on_active_changed(self, *_: Any) -> None:
        if self.is_active() or self.collapsed or self._dragging or self._dialog_open:
            return
        # Small delay: transient focus changes (popovers, drags) must not collapse it.
        self._collapse_pending += 1
        token = self._collapse_pending

        def check() -> bool:
            if token == self._collapse_pending and not self.is_active() and not self._dragging and not self._dialog_open:
                self.collapse()
            return False

        GLib.timeout_add(180, check)

    def _on_notch_clicked(self, *_: Any) -> None:
        if self._drag_moved:
            return
        self.expand()

    def _attach_drag(self, widget: Gtk.Widget) -> None:
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update, widget)
        drag.connect("drag-end", self._on_drag_end)
        widget.add_controller(drag)

    def _on_drag_begin(self, *_: Any) -> None:
        self._drag_moved = False

    def _on_drag_update(self, gesture: Gtk.GestureDrag, dx: float, dy: float, widget: Gtk.Widget) -> None:
        if self.state["position"] != "free":
            return
        if not self._drag_moved and (dx * dx + dy * dy) < DRAG_THRESHOLD ** 2:
            return
        if self.placement.handles_drag_itself:
            self._dragging = True
            self._drag_moved = True
            self.placement.drag_update(self, dx, dy)
            return
        if self._drag_moved:
            return
        self._drag_moved = True
        ok, sx, sy = gesture.get_start_point()
        point = Graphene.Point()
        point.x, point.y = sx, sy
        ok, wpoint = widget.compute_point(self, point)
        surface = self.get_surface()
        if not ok or surface is None:
            return
        surface.begin_move(
            gesture.get_device(),
            gesture.get_current_button() or 1,
            wpoint.x,
            wpoint.y,
            gesture.get_current_event_time(),
        )
        gesture.reset()

    def _on_drag_end(self, *_: Any) -> None:
        if self._dragging:
            self._dragging = False
            self._remember_free_position()
            save_window_state(self.state)

    def _on_position_toggled(self, btn: Gtk.ToggleButton, key: str) -> None:
        if not btn.get_active() or self.state["position"] == key:
            return
        if key == "free":
            pos = self.placement.position(self)
            if pos is not None:
                self.state["free_cx"] = pos[0] + self.get_width() / 2
                self.state["free_top"] = pos[1]
        self.state["position"] = key
        save_window_state(self.state)
        self._apply_anchor()
        self._render(self._progress)
        self._schedule_place()

    def _on_close_request(self, *_: Any) -> bool:
        self._remember_free_position()
        save_window_state(self.state)
        return False

    def _on_key_pressed(self, _ctrl: Any, keyval: int, _keycode: int, _state: Any) -> bool:
        if keyval == Gdk.KEY_Escape:
            self.collapse()
            return True
        return False

    # ── Chat logic ───────────────────────────────────────────────────────
    def _set_status(self, text: str) -> bool:
        self.status_label.set_text(text)
        self.status_label.remove_css_class("error")
        return False

    def _idle_status(self) -> str:
        cwd = self.session_cwd or self.settings.get("cwd") or str(Path.home())
        parts = [self._engine_name(self.engine)]
        model = str(self._engine_cfg().get("model") or "")
        if model:
            parts.append(model.rsplit("/", 1)[-1])
        parts.append(self._short_path(cwd))
        return " · ".join(parts)

    # ── Engines & models ─────────────────────────────────────────────────
    def _engine_name(self, engine_id: str) -> str:
        return str((self.engines_info.get(engine_id) or {}).get("name") or engine_id)

    def _engine_cfg(self) -> Dict[str, Any]:
        return self.settings.setdefault("engines", {}).setdefault(self.engine, {})

    def _refresh_engine_controls(self) -> None:
        """Re-fill the engine / effort / model selectors from engines_info + settings."""
        self._syncing_ui = True
        try:
            self._engine_ids = list(self.engines_info)
            labels = [
                self._engine_name(e) + ("" if self.engines_info[e].get("available", True) else " (not installed)")
                for e in self._engine_ids
            ]
            self.engine_list.splice(0, self.engine_list.get_n_items(), labels)
            if self.engine in self._engine_ids:
                self.engine_dropdown.set_selected(self._engine_ids.index(self.engine))

            info = self.engines_info.get(self.engine) or {}
            cfg = self._engine_cfg()
            efforts = list(info.get("efforts") or [])
            self.effort_list.splice(0, self.effort_list.get_n_items(), efforts)
            for w in (self.effort_lbl, self.effort_dropdown):
                w.set_visible(bool(efforts))
            if efforts:
                effort = cfg.get("effort") or "medium"
                self.effort_dropdown.set_selected(efforts.index(effort) if effort in efforts else 0)

            models = list(info.get("models") or [])
            current = str(cfg.get("model") or "")
            if not models:
                models = [{"id": "", "label": "Default"}]
            if current and current not in [m.get("id") for m in models]:
                models.append({"id": current, "label": current})
            self._model_ids = [str(m.get("id") or "") for m in models]
            self.model_list.splice(0, self.model_list.get_n_items(), [str(m.get("label") or m.get("id")) for m in models])
            self.model_dropdown.set_selected(self._model_ids.index(current) if current in self._model_ids else 0)
        finally:
            self._syncing_ui = False

    def _load_engines_async(self) -> None:
        def worker() -> None:
            ensure_server()
            try:
                with urllib.request.urlopen(f"{BASE_URL}/engines", timeout=90) as r:
                    data = json.loads(r.read().decode("utf-8"))
                GLib.idle_add(self._apply_engines, data.get("engines") or [])
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _apply_engines(self, engines: List[Dict[str, Any]]) -> bool:
        if engines:
            self.engines_info = {e["id"]: e for e in engines if isinstance(e, dict) and e.get("id")}
            if self.engine not in self.engines_info:
                self.engine = DEFAULT_ENGINE if DEFAULT_ENGINE in self.engines_info else next(iter(self.engines_info))
            self._refresh_engine_controls()
            if not self.busy:
                self._set_status(self._idle_status())
        return False

    def _on_engine_changed(self, dropdown: Gtk.DropDown, _pspec: Any) -> None:
        if self._syncing_ui:
            return
        idx = dropdown.get_selected()
        if idx >= len(self._engine_ids) or self._engine_ids[idx] == self.engine:
            return
        if self.busy:  # never switch under a running answer
            self._refresh_engine_controls()
            return
        self._abandon_running()
        self.engine = self._engine_ids[idx]
        self._save_setting("engine", self.engine)
        self._clear_messages()
        self.session_id = None
        self.session_cwd = None
        self.export_label.set_visible(False)
        self._update_export_buttons()
        self._refresh_engine_controls()
        self._set_status(self._idle_status())
        self._restore_session()  # each engine resumes its own last session
        if self.session_id is None:  # nothing to resume: still mark the switch
            self.messages_box.append(self._divider(f"{self._engine_name(self.engine)} · new session"))

    def _on_model_changed(self, dropdown: Gtk.DropDown, _pspec: Any) -> None:
        if self._syncing_ui:
            return
        idx = dropdown.get_selected()
        if idx < len(self._model_ids):
            self._save_setting("model", self._model_ids[idx], engine_scoped=True)
            if not self.busy:
                self._set_status(self._idle_status())

    def _on_toggle_settings(self, btn: Gtk.ToggleButton) -> None:
        self.settings_revealer.set_reveal_child(btn.get_active())
        if btn.get_active() and self.res_revealer.get_reveal_child():
            self._measure_resources()  # one snapshot when both drawers are open

    def _on_toggle_resources(self, btn: Gtk.ToggleButton) -> None:
        active = btn.get_active()
        self.res_revealer.set_reveal_child(active)
        self.res_btn.set_visible(active)
        if active:
            self._measure_resources()

    # ── Resource snapshot (on demand only) ───────────────────────────────
    @staticmethod
    def _proc_stat(pid: int) -> Optional[Tuple[int, int, int]]:
        """(ppid, cpu ticks, rss bytes) from /proc, or None if the process is gone."""
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
                fields = fh.read().rsplit(")", 1)[1].split()
            return int(fields[1]), int(fields[11]) + int(fields[12]), int(fields[21]) * os.sysconf("SC_PAGE_SIZE")
        except (OSError, IndexError, ValueError):
            return None

    @staticmethod
    def _cmdline(pid: int) -> str:
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as fh:
                return fh.read().replace(b"\0", b" ").decode("utf-8", "replace")
        except OSError:
            return ""

    def _measure_resources(self) -> None:
        if getattr(self, "_measuring", False):
            return
        self._measuring = True
        self.res_label.set_text("Measuring…")

        def worker() -> None:
            try:
                text = self._resource_snapshot()
            except Exception as exc:  # noqa: BLE001
                text = f"Couldn't measure: {exc}"
            GLib.idle_add(self._show_resources, text)

        threading.Thread(target=worker, daemon=True).start()

    def _show_resources(self, text: str) -> bool:
        self._measuring = False
        self.res_label.set_text(text)
        return False

    def _resource_snapshot(self) -> str:
        backend_pid = None
        try:
            with urllib.request.urlopen(f"{BASE_URL}/health", timeout=2) as r:
                backend_pid = json.loads(r.read().decode("utf-8")).get("pid")
        except Exception:
            pass
        pids = [int(d) for d in os.listdir("/proc") if d.isdigit()]
        stats = {pid: st for pid in pids if (st := self._proc_stat(pid)) is not None}
        children: Dict[int, List[int]] = {}
        for pid, (ppid, _, _) in stats.items():
            children.setdefault(ppid, []).append(pid)

        def tree(root: int) -> List[int]:
            out, todo = [], [root]
            while todo:
                pid = todo.pop()
                out.append(pid)
                todo.extend(children.get(pid, []))
            return out

        groups: List[Tuple[str, List[int]]] = [("Pill", [os.getpid()])]
        if backend_pid in stats:
            agents = [p for p in tree(backend_pid) if p != backend_pid]
            groups.append(("Backend", [backend_pid]))
            groups.append((f"Agents ({len(agents)} proc)" if agents else "Agents", agents))
        else:
            groups.append(("Backend", []))
        service = [p for p in stats if "opencode serve --service" in self._cmdline(p)]
        if service:
            groups.append(("OpenCode svc", [p for root in service for p in tree(root)]))

        time.sleep(0.2)  # let the drawer animation settle before sampling
        t0 = time.monotonic()
        before = {
            pid: st[1]
            for _, members in groups
            for pid in members
            if (st := self._proc_stat(pid)) is not None
        }
        time.sleep(0.5)  # one short CPU sample, then nothing
        elapsed = time.monotonic() - t0
        hz = os.sysconf("SC_CLK_TCK")
        ncpus = os.cpu_count() or 1
        lines = []
        for name, members in groups:
            rss = cpu = 0.0
            alive = 0
            for pid in members:
                st = self._proc_stat(pid)
                if st is None:
                    continue
                alive += 1
                rss += st[2]
                cpu += (st[1] - before.get(pid, st[1])) / hz / elapsed * 100 / ncpus
            if not members or not alive:
                lines.append(f"{name:<14} {'idle' if name.startswith('Agents') else '—'}")
            else:
                lines.append(f"{name:<14} {rss / 1048576:6.0f} MB  {cpu:5.1f}% CPU")
        lines.append(time.strftime(f"snapshot %H:%M:%S · RSS · CPU % of {ncpus} threads"))
        return "\n".join(lines)

    # ── Export / resume in terminal ──────────────────────────────────────
    def _resume_command(self) -> Optional[str]:
        if not self.session_id:
            return None
        return self._resume_command_for(self.engine, self.session_id, self.session_cwd)

    def _resume_command_for(self, engine: str, session_id: str, cwd: Optional[str]) -> Optional[str]:
        cwd = cwd or self.settings.get("cwd") or str(Path.home())
        template = str((self.engines_info.get(engine) or {}).get("resume") or "")
        if "{id}" not in template:
            return None
        return f"cd {shlex.quote(cwd)} && " + template.replace("{id}", shlex.quote(session_id))

    def _update_export_buttons(self) -> bool:
        has = self.session_id is not None
        for btn in (self.copy_resume_btn, self.open_terminal_btn):
            btn.set_sensitive(has)
        if not has:
            self.open_terminal_btn.set_tooltip_text("Send a message first to start a session")
        else:
            self.open_terminal_btn.set_tooltip_text(f"Session {self.session_id}")
        return False

    def _show_export_note(self, text: str) -> None:
        self.export_label.set_text(text)
        self.export_label.set_visible(True)

    def _on_copy_resume(self, _btn: Gtk.Button) -> None:
        cmd = self._resume_command()
        if not cmd:
            return
        self.get_clipboard().set(cmd)
        self._show_export_note(f"Copied: {cmd}")

    def _on_open_terminal(self, _btn: Gtk.Button) -> None:
        self._open_in_terminal(self._resume_command())

    def _open_in_terminal(self, cmd: Optional[str]) -> None:
        if not cmd:
            return
        shell = os.environ.get("SHELL") or "/bin/bash"
        inner = [shell, "-lc", f"{cmd}; exec {shlex.quote(shell)}"]
        term = os.environ.get("TERMINAL")
        candidates = [term] if term else []
        candidates += ["kitty", "alacritty", "ptyxis", "gnome-terminal", "x-terminal-emulator"]
        for name in candidates:
            path = shutil.which(name) if name else None
            if not path:
                continue
            base = os.path.basename(path)
            if base in ("ptyxis", "gnome-terminal"):
                argv = [path, "--", *inner]
            elif base == "kitty":
                argv = [path, *inner]
            else:
                argv = [path, "-e", *inner]
            try:
                subprocess.Popen(argv, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self._show_export_note(f"Opened in {base}: {cmd}")
                return
            except OSError:
                continue
        self.get_clipboard().set(cmd)
        self._show_export_note(f"No terminal found — command copied: {cmd}")

    def _on_effort_changed(self, dropdown: Gtk.DropDown, _pspec: Any) -> None:
        if self._syncing_ui:
            return
        item = dropdown.get_selected_item()
        if item is not None:
            self._save_setting("effort", item.get_string(), engine_scoped=True)

    def _save_setting(self, key: str, value: Any, engine_scoped: bool = False) -> None:
        if engine_scoped:
            self._engine_cfg()[key] = value
            body = {"for_engine": self.engine, key: value}
        else:
            self.settings[key] = value
            body = {key: value}

        def worker() -> None:
            try:
                req = urllib.request.Request(
                    f"{BASE_URL}/settings",
                    data=json.dumps(body).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                urllib.request.urlopen(req, timeout=2).close()
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _clear_messages(self) -> None:
        child = self.messages_box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.messages_box.remove(child)
            child = nxt

    def _abandon_running(self) -> None:
        """Stop the answer in flight and ignore whatever it still sends."""
        if not self.busy:
            return
        self._stop()
        self._run_gen += 1
        self._request_id = None
        self._set_busy(False)

    def _on_clear_chat(self, _btn: Optional[Gtk.Button]) -> None:
        self._abandon_running()
        self._clear_messages()
        self.session_id = None
        self.session_cwd = None
        pill_config.update("session", {self.engine: {"id": None, "cwd": None}})
        self.export_label.set_visible(False)
        self._update_export_buttons()
        self._set_status(self._idle_status())

    # ── Working directory ────────────────────────────────────────────────
    @staticmethod
    def _short_path(path: str) -> str:
        home = str(Path.home())
        return "~" + path[len(home):] if path == home or path.startswith(home + "/") else path

    # ── Working folder: typed path with completion + picker icon ─────────
    FOLDER_SUGGESTIONS = 8

    def _build_folder_entry(self) -> Gtk.Widget:
        entry = Gtk.Entry()
        entry.set_hexpand(True)
        entry.set_placeholder_text("~/path/to/project")
        entry.set_tooltip_text(
            "Working directory for Claude — type a path (Tab completes, Enter applies) "
            "or pick one with the folder icon. Changing it starts a new session."
        )
        entry.set_icon_from_icon_name(Gtk.EntryIconPosition.SECONDARY, "folder-open-symbolic")
        entry.set_icon_tooltip_text(Gtk.EntryIconPosition.SECONDARY, "Browse…")
        entry.connect("icon-press", lambda *_: self._on_choose_folder())
        entry.connect("activate", self._on_folder_entry_activate)
        entry.connect("changed", self._on_folder_entry_changed)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_folder_entry_key)
        entry.add_controller(keys)
        focus = Gtk.EventControllerFocus()
        focus.connect("leave", lambda *_: GLib.timeout_add(150, self._on_folder_entry_left))
        entry.add_controller(focus)
        self.folder_entry = entry
        self._folder_filling = False

        self.folder_list = Gtk.ListBox()
        self.folder_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.folder_list.connect("row-activated", self._on_folder_suggestion)
        self.folder_popover = Gtk.Popover()
        self.folder_popover.set_has_arrow(False)
        self.folder_popover.set_autohide(False)
        self.folder_popover.set_can_focus(False)
        self.folder_popover.set_position(Gtk.PositionType.BOTTOM)
        self.folder_popover.set_child(self.folder_list)
        self.folder_popover.set_parent(entry)
        return entry

    def _update_folder_label(self) -> None:
        cwd = str(self.settings.get("cwd") or Path.home())
        self._folder_filling = True
        self.folder_entry.set_text(self._short_path(cwd))
        self._folder_filling = False
        self.folder_entry.remove_css_class("error")
        self.folder_popover.popdown()

    @staticmethod
    def _expand_path(text: str) -> Path:
        return Path(os.path.expandvars(os.path.expanduser(text.strip() or "~")))

    def _folder_matches(self, text: str) -> List[str]:
        """Sub-directories completing what's typed: `~/Sw` → `~/Swapps/` …"""
        raw = text.strip()
        if not raw:
            return []
        typed_dir, _, prefix = raw.rpartition("/")
        base = self._expand_path(typed_dir + "/" if typed_dir or raw.startswith("/") else ".")
        if not typed_dir and not raw.startswith("/"):
            return []
        try:
            names = sorted(
                (e.name for e in os.scandir(base) if e.is_dir() and e.name.startswith(prefix)),
                key=str.lower,
            )
        except OSError:
            return []
        if not prefix.startswith("."):
            names = [n for n in names if not n.startswith(".")]
        head = typed_dir + "/" if typed_dir or raw.startswith("/") else ""
        return [f"{head}{n}/" for n in names[: self.FOLDER_SUGGESTIONS]]

    def _on_folder_entry_changed(self, entry: Gtk.Entry) -> None:
        entry.remove_css_class("error")
        if self._folder_filling or not entry.has_focus():
            return
        matches = self._folder_matches(entry.get_text())
        while (row := self.folder_list.get_row_at_index(0)) is not None:
            self.folder_list.remove(row)
        typed = entry.get_text().strip()
        matches = [m for m in matches if m.rstrip("/") != typed.rstrip("/")]
        if not matches:
            self.folder_popover.popdown()
            return
        for m in matches:
            label = Gtk.Label(label=m, xalign=0)
            label.set_ellipsize(1)
            label.set_margin_start(em(0.41))
            label.set_margin_end(em(0.41))
            row = Gtk.ListBoxRow()
            row.set_child(label)
            row.path = m
            self.folder_list.append(row)
        self.folder_popover.set_size_request(entry.get_width(), -1)
        self.folder_popover.popup()

    def _fill_folder_entry(self, text: str) -> None:
        self.folder_entry.set_text(text)
        self.folder_entry.set_position(-1)
        self.folder_entry.grab_focus_without_selecting()

    def _on_folder_suggestion(self, _list: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        self._fill_folder_entry(row.path)  # keeps the popover going one level deeper

    def _on_folder_entry_key(self, _ctl: Gtk.EventControllerKey, keyval: int, _code: int, _state: Gdk.ModifierType) -> bool:
        visible = self.folder_popover.get_visible()
        if keyval == Gdk.KEY_Tab:
            matches = self._folder_matches(self.folder_entry.get_text())
            if matches:
                selected = self.folder_list.get_selected_row()
                common = selected.path if visible and selected else os.path.commonprefix(matches)
                if len(common) > len(self.folder_entry.get_text()):
                    self._fill_folder_entry(common)
            return True
        if keyval in (Gdk.KEY_Down, Gdk.KEY_Up) and visible:
            row = self.folder_list.get_selected_row()
            i = (row.get_index() if row else -1) + (1 if keyval == Gdk.KEY_Down else -1)
            target = self.folder_list.get_row_at_index(max(0, i))
            if target is not None:
                self.folder_list.select_row(target)
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and visible:
            row = self.folder_list.get_selected_row()
            if row is not None:
                self._fill_folder_entry(row.path)
                return True
        if keyval == Gdk.KEY_Escape:
            if visible:
                self.folder_popover.popdown()
            else:
                self._update_folder_label()  # revert what was typed
            return True
        return False

    def _on_folder_entry_activate(self, entry: Gtk.Entry) -> None:
        path = self._expand_path(entry.get_text())
        if not path.is_dir():
            entry.add_css_class("error")
            return
        self.folder_popover.popdown()
        self._apply_folder(str(path.resolve()))

    def _on_folder_entry_left(self) -> bool:
        if not self.folder_entry.has_focus():
            self.folder_popover.popdown()
            # Leaving without Enter: show the folder actually in use again.
            current = self._short_path(str(self.settings.get("cwd") or Path.home()))
            if self.folder_entry.get_text() != current:
                self._update_folder_label()
        return False

    def _on_choose_folder(self, *_: Any) -> None:
        self.folder_popover.popdown()
        dialog = Gtk.FileDialog()
        dialog.set_title("Choose Claude's working folder")
        typed = self._expand_path(self.folder_entry.get_text())
        current = typed if typed.is_dir() else Path(str(self.settings.get("cwd") or Path.home()))
        if current.is_dir():
            dialog.set_initial_folder(Gio.File.new_for_path(str(current)))
        self._begin_dialog()
        # No parent on purpose: GNOME attaches modal dialogs to the parent's top
        # edge (the pill), unparented ones open centred on the screen.
        dialog.select_folder(None, None, self._on_folder_chosen)

    def _on_folder_chosen(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        self._end_dialog()
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:
            folder = None  # cancelled
        self.present()
        path = folder.get_path() if folder is not None else None
        if path:
            self._apply_folder(path)

    def _apply_folder(self, path: str) -> None:
        if path == self.settings.get("cwd"):
            self._update_folder_label()
            return
        self._save_setting("cwd", path)
        self._update_folder_label()
        had_session = self.session_id is not None
        self._on_clear_chat(None)  # sessions are bound to their folder → start fresh
        if had_session:
            self._show_export_note(f"Folder changed to {self._short_path(path)} — new session started.")

    def _sync_backend_async(self) -> None:
        def worker() -> None:
            ensure_server()
            try:
                with urllib.request.urlopen(f"{BASE_URL}/settings", timeout=2) as r:
                    data = json.loads(r.read().decode("utf-8"))
                GLib.idle_add(self._apply_backend_settings, data)
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _apply_backend_settings(self, data: Dict[str, Any]) -> bool:
        if not isinstance(data, dict):
            return False
        if data.get("cwd"):
            self.settings["cwd"] = data["cwd"]
        if isinstance(data.get("engines"), dict):
            for eid, values in data["engines"].items():
                self.settings.setdefault("engines", {}).setdefault(eid, {}).update(values or {})
        self._refresh_engine_controls()
        self._update_folder_label()
        if not self.busy:
            self._set_status(self._idle_status())
        return False

    # ── Drag & drop files ────────────────────────────────────────────────
    def _on_drop_enter(self, *_: Any) -> Gdk.DragAction:
        self.panel.add_css_class("ai-drop-hover")
        return Gdk.DragAction.COPY

    def _file_reference(self, path: str) -> str:
        cwd = self.session_cwd or self.settings.get("cwd") or str(Path.home())
        try:
            rel = os.path.relpath(path, cwd)
            if not rel.startswith(".."):
                path = rel
        except ValueError:
            pass
        return f'@"{path}"' if any(c.isspace() for c in path) else f"@{path}"

    def _on_files_dropped(self, _target: Gtk.DropTarget, value: Any, _x: float, _y: float) -> bool:
        self.panel.remove_css_class("ai-drop-hover")
        try:
            files = value.get_files()
        except Exception:
            return False
        return self._insert_file_refs([f.get_path() for f in files if f.get_path()])

    def _insert_file_refs(self, paths: List[str]) -> bool:
        refs = [self._file_reference(p) for p in paths if p]
        if not refs:
            return False
        cursor = self.input_buffer.get_iter_at_mark(self.input_buffer.get_insert())
        needs_space = not cursor.starts_line() and \
            not self.input_buffer.get_text(self._iter_back(cursor), cursor, False).isspace()
        self.input_buffer.insert_at_cursor((" " if needs_space else "") + " ".join(refs) + " ")
        self.input_view.grab_focus()
        return True

    # ── Our own dialogs (file pickers) ───────────────────────────────────
    def _begin_dialog(self) -> None:
        # The pill is always-on-top; drop that while a picker is open or the
        # picker (a normal window) opens underneath it.
        self._dialog_open = True
        self.placement.set_above(self, False)

    def _end_dialog(self) -> None:
        self._dialog_open = False
        self.placement.set_above(self, True)
        self.present()

    # ── Attach button / paste files & images ─────────────────────────────
    def _on_attach_clicked(self, _btn: Gtk.Button) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Attach files")
        cwd = Path(str(self.session_cwd or self.settings.get("cwd") or Path.home()))
        if cwd.is_dir():
            dialog.set_initial_folder(Gio.File.new_for_path(str(cwd)))
        self._begin_dialog()
        dialog.open_multiple(None, None, self._on_attach_chosen)  # unparented → centred (see folder picker)

    def _on_attach_chosen(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        self._end_dialog()
        try:
            files = dialog.open_multiple_finish(result)
        except GLib.Error:
            return  # cancelled
        paths = [files.get_item(i).get_path() for i in range(files.get_n_items())]
        self._insert_file_refs([p for p in paths if p])

    def _on_paste(self, view: Gtk.TextView) -> None:
        """Ctrl+V: copied files → @path; a copied image → saved and attached; text → normal paste."""
        clipboard = view.get_clipboard()
        formats = clipboard.get_formats()
        if formats.contain_gtype(Gdk.FileList.__gtype__):
            view.stop_emission_by_name("paste-clipboard")
            clipboard.read_value_async(Gdk.FileList.__gtype__, GLib.PRIORITY_DEFAULT, None, self._on_paste_files)
        elif formats.contain_gtype(Gdk.Texture.__gtype__) and not formats.contain_mime_type("text/plain"):
            view.stop_emission_by_name("paste-clipboard")
            clipboard.read_texture_async(None, self._on_paste_image)

    def _on_paste_files(self, clipboard: Gdk.Clipboard, result: Gio.AsyncResult) -> None:
        try:
            files = clipboard.read_value_finish(result).get_files()
        except Exception:
            return
        self._insert_file_refs([f.get_path() for f in files if f.get_path()])

    def _on_paste_image(self, clipboard: Gdk.Clipboard, result: Gio.AsyncResult) -> None:
        try:
            texture = clipboard.read_texture_finish(result)
        except GLib.Error:
            return
        if texture is None:
            return
        attach_dir = pill_config.ATTACH_DIR
        try:
            attach_dir.mkdir(parents=True, exist_ok=True)
            cutoff = time.time() - pill_config.ATTACH_KEEP_DAYS * 86400
            for old in attach_dir.glob("paste-*.png"):  # housekeeping: pasted images are short-lived
                if old.stat().st_mtime < cutoff:
                    old.unlink(missing_ok=True)
        except OSError:
            return
        path = attach_dir / time.strftime("paste-%Y%m%d-%H%M%S.png")
        n = 1
        while path.exists():
            path = attach_dir / time.strftime(f"paste-%Y%m%d-%H%M%S-{n}.png")
            n += 1
        if texture.save_to_png(str(path)):
            self._insert_file_refs([str(path)])

    @staticmethod
    def _iter_back(it: Gtk.TextIter) -> Gtk.TextIter:
        prev = it.copy()
        prev.backward_char()
        return prev

    # ── Bubbles ──────────────────────────────────────────────────────────
    @staticmethod
    def _make_row(widget: Gtk.Widget, align: Gtk.Align) -> Gtk.Box:
        # Vertical on purpose: a horizontal box sizes children width-for-height, which
        # makes wrapped text in a bubble with a table/code block grow wider than the chat.
        row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        widget.set_halign(align)
        row.append(widget)
        return row

    def _add_row(self, row: Gtk.Widget) -> Gtk.Widget:
        self.messages_box.append(row)
        GLib.idle_add(self._scroll_bottom)
        return row

    def _append_user(self, text: str) -> Gtk.Widget:
        view = MessageView("ai-bubble-user")
        view.set_plain(text)
        return self._add_row(self._make_row(view, Gtk.Align.END))

    def _append_assistant(self, text: str) -> Tuple[Gtk.Widget, MessageView]:
        view = MessageView("ai-bubble-assistant")
        view.set_plain(text)
        return self._add_row(self._make_row(view, Gtk.Align.START)), view

    def _scroll_bottom(self) -> bool:
        self._trim_messages()
        adj = self.scrolled.get_vadjustment()
        adj.set_value(adj.get_upper())
        self._pin_bottom_until = time.monotonic() + 0.6
        return False

    def _on_chat_upper(self, adj: Gtk.Adjustment, _pspec: Any) -> None:
        if time.monotonic() < self._pin_bottom_until:
            adj.set_value(adj.get_upper() - adj.get_page_size())

    MAX_ROWS = 160  # widgets kept in the chat; the full conversation lives in the session

    def _trim_messages(self) -> None:
        rows = []
        child = self.messages_box.get_first_child()
        while child is not None:
            rows.append(child)
            child = child.get_next_sibling()
        excess = len(rows) - self.MAX_ROWS
        if excess <= 0:
            return
        for widget in rows[:excess]:
            self.messages_box.remove(widget)
        if not getattr(rows[excess], "_is_trim_marker", False):
            marker = self._divider("older messages hidden — the session keeps them (Resume in terminal)")
            marker._is_trim_marker = True
            self.messages_box.prepend(marker)

    # ── Input ────────────────────────────────────────────────────────────
    def _input_text(self) -> str:
        start, end = self.input_buffer.get_bounds()
        return self.input_buffer.get_text(start, end, False)

    def _on_input_key(self, _ctrl: Any, keyval: int, _keycode: int, state: Gdk.ModifierType) -> bool:
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and not (state & Gdk.ModifierType.SHIFT_MASK):
            # Enter never stops a running answer (only the stop button does); while one
            # runs, only commands like /bg go through and normal text stays in the box.
            text = self._input_text().strip()
            if text and (not self.busy or self._is_command(text)):
                self.input_buffer.set_text("")
                self.submit(text)
            return True
        return False

    def _on_send_clicked(self, _widget: Any) -> None:
        if self.busy:
            self._stop()
            return
        text = self._input_text().strip()
        if text:
            self.input_buffer.set_text("")
            self.submit(text)

    def set_draft(self, text: str) -> None:
        self.input_buffer.set_text(text)
        self.input_buffer.place_cursor(self.input_buffer.get_end_iter())
        self.input_view.grab_focus()
        GLib.timeout_add(60, lambda: self.input_view.scroll_to_mark(
            self.input_buffer.get_insert(), 0.0, False, 0.0, 1.0) and False)

    @staticmethod
    def _is_command(text: str) -> bool:
        return text in ("/clear", "/new", "/bg") or text.startswith("/bg ")

    def submit(self, text: str) -> None:
        """Input box, --prompt and initial prompts all go through here (commands first)."""
        if text in ("/clear", "/new"):
            self._on_clear_chat(None)
            return
        if text == "/bg" or text.startswith("/bg "):
            task = text[3:].strip()
            if task:
                self._start_job(task)
            else:
                self._append_note_row("Usage: /bg <task> — runs read-only in the background.")
            return
        self._send_prompt(text)

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        btn = self.send_btn
        if busy:
            btn.set_icon_name("media-playback-stop-symbolic")
            btn.remove_css_class("suggested-action")
            btn.add_css_class("destructive-action")
            btn.set_tooltip_text("Stop the response")
        else:
            btn.set_icon_name("go-up-symbolic")
            btn.remove_css_class("destructive-action")
            btn.add_css_class("suggested-action")
            btn.set_tooltip_text("Send (Enter) · Shift+Enter for a new line")
        (self.morph.add_css_class if busy else self.morph.remove_css_class)("busy")
        self.engine_dropdown.set_sensitive(not busy)

    def _stop(self) -> None:
        request_id = self._request_id
        if not request_id:
            return
        self._set_status("Stopping…")

        def worker() -> None:
            try:
                req = urllib.request.Request(
                    f"{BASE_URL}/cancel",
                    data=json.dumps({"request_id": request_id}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                urllib.request.urlopen(req, timeout=5).close()
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()

    # ── Sending ──────────────────────────────────────────────────────────
    def _send_prompt(self, text: str) -> bool:
        if self.busy:
            return False
        self._set_busy(True)
        self.morph.remove_css_class("error")
        user_row = self._append_user(text)
        row, view = self._append_assistant("…")
        self._set_status("Thinking…")

        request_id = uuid.uuid4().hex
        self._request_id = request_id
        gen = self._run_gen
        session_id = self.session_id
        # Streaming redraw is coalesced: at most one pending repaint of the bubble.
        flush_state = {"pending": False}

        def flush() -> bool:
            flush_state["pending"] = False
            # Skip once the turn finished: the final markdown must not be overwritten.
            if gen == self._run_gen and self._request_id == request_id:
                view.set_plain("".join(acc))
                self._scroll_bottom()
            return False
        payload = {"agent": self.engine, "message": text, "session_id": session_id, "request_id": request_id}

        acc: List[str] = []

        def worker() -> None:
            outcome: Dict[str, Any] = {"kind": None, "message": "", "text": "", "tools": 0, "denials": [], "duration_ms": None}
            try:
                ensure_server()
                req = urllib.request.Request(
                    f"{BASE_URL}/chat",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                # The backend pings every 20 s while the agent is busy, so 2 min of
                # total silence means it's gone (not just a long command).
                with urllib.request.urlopen(req, timeout=120) as resp:
                    for raw in resp:
                        line = raw.decode("utf-8").strip()
                        if not line:
                            continue
                        ev = json.loads(line)
                        t = ev.get("type")
                        if ev.get("session_id") and t in ("init", "done", "error", "cancelled"):
                            GLib.idle_add(self._set_session, ev["session_id"], ev.get("cwd"), gen)
                        if t == "delta":
                            acc.append(ev.get("text", ""))
                            if not flush_state["pending"]:
                                flush_state["pending"] = True
                                if len(acc) == 1:
                                    GLib.idle_add(self._set_status, "Responding…")
                                GLib.timeout_add(50, flush)
                        elif t == "tool":
                            outcome["tools"] += 1
                            GLib.idle_add(self._set_status, f"{ev.get('label') or 'Working'}…")
                        elif t == "done":
                            # Streamed text keeps what Claude said before/between tool calls.
                            outcome.update(
                                kind="done",
                                text="".join(acc) or ev.get("text") or "",
                                denials=ev.get("denials") or [],
                                duration_ms=ev.get("duration_ms"),
                            )
                        elif t == "error":
                            outcome.update(kind="error", message=ev.get("message") or "Unknown error")
                        elif t == "cancelled":
                            outcome.update(kind="cancelled")
            except urllib.error.URLError as exc:
                outcome.update(
                    kind="error",
                    message=(
                        f"Can't reach the Criolle Pill backend at {BASE_URL} ({exc.reason}).\n"
                        "It is started again on the next message; if this keeps failing, "
                        "the backend log says why."
                    ),
                )
            except Exception as exc:  # noqa: BLE001
                outcome.update(kind="error", message=str(exc) or exc.__class__.__name__)
            if outcome["kind"] is None:
                outcome.update(kind="error", message="The response ended unexpectedly (the backend closed the connection).")
            GLib.idle_add(self._finish_turn, text, user_row, row, view, outcome, "".join(acc), gen)

        threading.Thread(target=worker, daemon=True).start()
        return False

    def _set_session(self, session_id: str, cwd: Optional[str], gen: Optional[int] = None) -> bool:
        if gen is not None and gen != self._run_gen:
            return False  # answer from a conversation that was reset meanwhile
        cwd = cwd or self.session_cwd
        if session_id == self.session_id and cwd == self.session_cwd:
            return False
        self.session_id = session_id
        self.session_cwd = cwd
        pill_config.update("session", {self.engine: {"id": session_id, "cwd": cwd}})
        self._update_export_buttons()
        return False

    def _finish_turn(
        self,
        text: str,
        user_row: Gtk.Widget,
        row: Gtk.Widget,
        view: MessageView,
        outcome: Dict[str, Any],
        partial: str,
        gen: Optional[int] = None,
    ) -> bool:
        if gen is not None and gen != self._run_gen:
            return False  # its bubbles were cleared; busy state was reset already
        self._set_busy(False)
        self._request_id = None
        kind = outcome["kind"]
        if kind == "done":
            final = str(outcome["text"]).strip()
            if final:
                view.set_markdown(final)
            else:
                view.set_plain("(no text response)")
            meta = self._turn_summary(outcome)
            if meta:
                view.add_note(meta)
            if outcome.get("denials"):
                self._add_denials(view, outcome["denials"])
            self._set_status(self._idle_status())
            if self.collapsed:
                self.morph.add_css_class("attention")
            if self.collapsed or not self.is_active():
                preview = self._plain_notification_text(final)
                self._notify("Criolle says:", preview or "Ready for you.")
        elif kind == "cancelled":
            if partial.strip():
                view.set_markdown(partial)
            else:
                view.set_plain("…")
            view.add_note("Stopped")
            self._set_status(self._idle_status())
        else:
            self._show_error(text, user_row, row, view, str(outcome["message"]))
        GLib.timeout_add(80, self._scroll_bottom)  # after the new bubble is laid out
        return False

    @staticmethod
    def _turn_summary(outcome: Dict[str, Any]) -> str:
        parts = []
        ms = outcome.get("duration_ms")
        if isinstance(ms, (int, float)) and ms > 0:
            secs = ms / 1000
            parts.append(f"{secs:.1f} s" if secs < 60 else f"{int(secs // 60)} min {int(secs % 60)} s")
        tools = int(outcome.get("tools") or 0)
        if tools:
            parts.append(f"{tools} tool{'s' if tools != 1 else ''}")
        return " · ".join(parts)

    def _add_denials(self, view: MessageView, denials: List[Dict[str, Any]]) -> None:
        box = scaled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL), "set_spacing", 0.27)
        box.add_css_class("ai-denial")
        title = Gtk.Label(label="Blocked by permissions", xalign=0)
        title.add_css_class("ai-title")
        box.append(title)
        for denial in denials:
            item = MessageView._label()
            item.set_text(f"• {denial.get('label') or denial.get('tool') or 'A tool'}")
            box.append(item)
        hint = MessageView._label()
        hint.set_text(f"{self._engine_name(self.engine)} didn't have permission for this. "
                      "Continue in a terminal to approve it there.")
        hint.add_css_class("caption")
        box.append(hint)
        actions = scaled(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL), "set_spacing", 0.41)
        terminal = Gtk.Button(label="Resume in terminal")
        terminal.connect("clicked", self._on_open_terminal)
        actions.append(terminal)
        box.append(actions)
        view.append(box)

    def _show_error(self, text: str, user_row: Gtk.Widget, row: Gtk.Widget, view: MessageView, message: str) -> None:
        view.clear()
        view.remove_css_class("ai-bubble-assistant")
        view.add_css_class("ai-bubble-error")
        title = Gtk.Label(label="Something went wrong", xalign=0)
        title.add_css_class("ai-title")
        view.append(title)
        body = MessageView._label()
        body.set_text(message)
        view.append(body)
        log_hint = Gtk.Label(label=f"Log: {self._short_path(str(SERVER_LOG))}", xalign=0)
        log_hint.add_css_class("caption")
        log_hint.add_css_class("dim-label")
        log_hint.set_selectable(True)
        view.append(log_hint)
        retry = Gtk.Button()
        retry.set_child(Adw.ButtonContent(icon_name="view-refresh-symbolic", label="Retry"))
        retry.set_halign(Gtk.Align.START)
        retry.connect("clicked", lambda *_: self._retry(text, user_row, row))
        view.append(retry)
        self._set_status("Error — see the message below")
        self.status_label.add_css_class("error")
        self.morph.add_css_class("error")  # red pulse, visible on the notch too

    def _retry(self, text: str, user_row: Gtk.Widget, row: Gtk.Widget) -> None:
        if self.busy:
            return
        for widget in (user_row, row):
            if widget.get_parent() is self.messages_box:
                self.messages_box.remove(widget)
        self._send_prompt(text)

    # ── Background tasks ─────────────────────────────────────────────────
    def _append_note_row(self, text: str) -> None:
        note = self._divider(text)
        note.set_wrap(True)
        self.messages_box.append(note)
        GLib.idle_add(self._scroll_bottom)

    def _post_json(self, path: str, body: Dict[str, Any], timeout: float = 10) -> Tuple[int, Dict[str, Any]]:
        req = urllib.request.Request(
            f"{BASE_URL}{path}", data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read().decode("utf-8"))
            except Exception:
                return exc.code, {}

    def _start_job(self, task: str) -> None:
        engine = self.engine

        def worker() -> None:
            ensure_server()
            try:
                code, data = self._post_json("/jobs", {"engine": engine, "prompt": task})
            except Exception as exc:  # noqa: BLE001
                code, data = 0, {"error": f"Can't reach the backend ({exc})"}
            GLib.idle_add(self._on_job_started, code, data)

        threading.Thread(target=worker, daemon=True).start()

    def _on_job_started(self, code: int, data: Dict[str, Any]) -> bool:
        job = data.get("job")
        if code != 200 or not job:
            self._append_note_row(f"Background task not started: {data.get('error') or code}")
            return False
        self._jobs[job["id"]] = job
        self._append_note_row(f"⧗ Background task started · {job['title']}")
        self._refresh_jobs_ui()
        self._schedule_jobs_poll(2)
        return False

    def _schedule_jobs_poll(self, seconds: int) -> None:
        """Single timer: 2 s while a task runs, 15 s otherwise (catches tasks started
        elsewhere). Rescheduling replaces the pending timer, so loops never pile up."""
        if self._jobs_src:
            GLib.source_remove(self._jobs_src)

        def tick() -> bool:
            self._jobs_src = 0
            self._poll_jobs_once(False)
            return False

        self._jobs_src = GLib.timeout_add_seconds(seconds, tick)

    def _poll_jobs_once(self, initial: bool = False) -> bool:
        if self._jobs_inflight:
            return False
        self._jobs_inflight = True

        def worker() -> None:
            try:
                with urllib.request.urlopen(f"{BASE_URL}/jobs", timeout=5) as r:
                    jobs = json.loads(r.read().decode("utf-8")).get("jobs") or []
            except Exception:
                jobs = None
            GLib.idle_add(self._apply_jobs, jobs, initial)

        threading.Thread(target=worker, daemon=True).start()
        return False  # re-armed by _apply_jobs while something runs

    def _apply_jobs(self, jobs: Optional[List[Dict[str, Any]]], initial: bool) -> bool:
        self._jobs_inflight = False
        if jobs is None:  # backend unreachable: keep a slow watch
            self._schedule_jobs_poll(15)
            return False
        self._jobs = {j["id"]: j for j in jobs if isinstance(j, dict) and j.get("id")}
        for job in jobs:
            if job.get("status") in ("running",) or job["id"] in self._jobs_seen_done:
                continue
            self._jobs_seen_done.add(job["id"])
            if not initial:  # don't re-announce tasks that finished before this window started
                self._announce_job(job)
        self._refresh_jobs_ui()
        self._schedule_jobs_poll(2 if any(j.get("status") == "running" for j in jobs) else 15)
        return False

    def _refresh_jobs_ui(self) -> None:
        running = sum(1 for j in self._jobs.values() if j.get("status") == "running")
        self.notch_jobs.set_label(f"⧗ {running}")
        self.notch_jobs.set_visible(running > 0)
        self.notch_jobs.set_tooltip_text(f"{running} background task(s) running")
        self._render_jobs_list()

    def _render_jobs_list(self) -> None:
        child = self.jobs_list.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.jobs_list.remove(child)
            child = nxt
        jobs = sorted(self._jobs.values(), key=lambda j: j.get("started", 0), reverse=True)[:5]
        if hasattr(self, "jobs_clear_btn"):
            self.jobs_clear_btn.set_visible(any(j.get("status") != "running" for j in self._jobs.values()))
        if not jobs:
            empty = Gtk.Label(label="None yet — type /bg <task>", xalign=0)
            empty.add_css_class("caption")
            empty.add_css_class("dim-label")
            self.jobs_list.append(empty)
            return
        icons = {"running": "content-loading-symbolic", "done": "object-select-symbolic",
                 "error": "dialog-error-symbolic", "cancelled": "process-stop-symbolic",
                 "interrupted": "dialog-warning-symbolic"}
        for job in jobs:
            row = scaled(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL), "set_spacing", 0.41)
            status = str(job.get("status"))
            row.append(Gtk.Image.new_from_icon_name(icons.get(status, "dialog-question-symbolic")))
            label = Gtk.Label(label=job.get("title") or "", xalign=0)
            label.set_hexpand(True)
            label.set_ellipsize(3)  # END
            detail = job.get("activity") if status == "running" else status
            label.set_tooltip_text(f"{self._engine_name(job.get('engine', ''))} · {detail or status}\n{job.get('prompt', '')}")
            row.append(label)
            if status == "running":
                btn = Gtk.Button(icon_name="process-stop-symbolic")
                btn.set_tooltip_text("Stop")
                btn.connect("clicked", lambda _b, jid=job["id"]: self._cancel_job(jid))
            else:
                btn = Gtk.Button(icon_name="go-next-symbolic")
                btn.set_tooltip_text("Show the result in the chat")
                btn.connect("clicked", lambda _b, jid=job["id"]: self.open_job(jid))
            btn.add_css_class("flat")
            row.append(btn)
            delete = Gtk.Button(icon_name="user-trash-symbolic")
            delete.add_css_class("flat")
            delete.set_tooltip_text("Stop and delete" if status == "running" else "Delete")
            delete.connect("clicked", lambda _b, jid=job["id"]: self._delete_jobs([jid]))
            row.append(delete)
            self.jobs_list.append(row)

    def _delete_jobs(self, ids: Optional[List[str]] = None, finished: bool = False) -> None:
        body: Dict[str, Any] = {"finished": True} if finished else {"ids": ids or []}
        # Optimistic: drop them from the list now; the next poll confirms.
        for jid, job in list(self._jobs.items()):
            if (finished and job.get("status") != "running") or (ids and jid in ids):
                self._jobs.pop(jid, None)
        self._refresh_jobs_ui()

        def worker() -> None:
            try:
                self._post_json("/jobs/delete", body)
            except Exception:
                pass
            GLib.idle_add(lambda: self._poll_jobs_once(False) and False)

        threading.Thread(target=worker, daemon=True).start()

    def _cancel_job(self, job_id: str) -> None:
        threading.Thread(target=lambda: self._post_json("/jobs/cancel", {"id": job_id}), daemon=True).start()

    def _announce_job(self, job: Dict[str, Any]) -> None:
        self._show_job_result(job)
        if self.collapsed:
            self.morph.add_css_class("attention")
        ok = job.get("status") == "done"
        title = "Background task finished" if ok else f"Background task {job.get('status')}"
        body = job.get("title") or ""
        first = self._plain_notification_text(job.get("text") or job.get("error") or "", 140)
        if first:
            body = f"{body}\n{first}" if body else first
        self._notify(title, body.strip())

    def open_job(self, job_id: str) -> None:
        job = self._jobs.get(job_id)
        if job is None:
            return
        self.expand()
        self._show_job_result(job)

    def _show_job_result(self, job: Dict[str, Any]) -> None:
        status = str(job.get("status"))
        view = MessageView("ai-bubble-assistant")
        title = Gtk.Label(label=f"⧗ Background · {job.get('title', '')}", xalign=0)
        title.add_css_class("ai-title")
        title.set_wrap(True)
        view.append(title)
        if status == "done":
            view.append_markdown(job.get("text") or "(no text response)")
        else:
            msg = MessageView._label()
            msg.set_text(job.get("error") or job.get("text") or status.capitalize())
            view.append(msg)
        meta = self._turn_summary({"duration_ms": job.get("duration_ms"), "tools": job.get("tools")})
        view.add_note(" · ".join(x for x in (self._engine_name(job.get("engine", "")), status, meta) if x))
        if job.get("session_id"):
            actions = scaled(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL), "set_spacing", 0.41)
            cont = Gtk.Button(label="Continue here")
            cont.set_tooltip_text("Switch the chat to this task's session (read-write from now on)")
            cont.connect("clicked", lambda *_: self._open_session(job["engine"], job["session_id"], job.get("cwd")))
            actions.append(cont)
            term = Gtk.Button(label="Resume in terminal")
            term.connect("clicked", lambda *_: self._open_in_terminal(
                self._resume_command_for(job["engine"], job["session_id"], job.get("cwd"))))
            actions.append(term)
            view.append(actions)
        self.messages_box.append(self._make_row(view, Gtk.Align.START))
        GLib.timeout_add(80, self._scroll_bottom)

    def _open_session(self, engine: str, session_id: str, cwd: Optional[str]) -> None:
        """Make a background task's session the chat's current one."""
        self._abandon_running()
        if engine != self.engine and engine in self.engines_info:
            self.engine = engine
            self._save_setting("engine", engine)
            self._refresh_engine_controls()
        pill_config.update("session", {self.engine: {"id": session_id, "cwd": cwd}})
        self._clear_messages()
        self.session_id = None
        self._restore_session()

    # ── Session restore ──────────────────────────────────────────────────
    def _restore_session(self) -> None:
        stored = pill_config.section("session").get(self.engine) or {}
        session_id = stored.get("id")
        if not session_id:
            return
        self.session_id = session_id
        self.session_cwd = stored.get("cwd")
        self._update_export_buttons()
        self._set_status(self._idle_status())
        engine = self.engine
        query = urllib.parse.urlencode({"engine": engine, "session": session_id, "cwd": self.session_cwd or ""})

        def worker() -> None:
            turns: Any = "unknown"
            ensure_server()
            try:
                with urllib.request.urlopen(f"{BASE_URL}/history?{query}", timeout=40) as r:
                    turns = json.loads(r.read().decode("utf-8")).get("turns")
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    turns = None  # session is gone
            except Exception:
                pass  # backend unreachable: keep the session, just show no history
            if turns == "unknown":
                turns = []
            GLib.idle_add(self._render_history, session_id, turns)

        threading.Thread(target=worker, daemon=True).start()

    @staticmethod
    def _divider(text: str) -> Gtk.Label:
        divider = Gtk.Label(label=f"— {text} —")
        divider.add_css_class("caption")
        divider.add_css_class("dim-label")
        divider.add_css_class("ai-divider")
        return divider

    def _render_history(self, session_id: str, turns: Optional[List[Tuple[str, str]]]) -> bool:
        if session_id != self.session_id:
            return False  # user already started something else (or switched engine)
        if turns is None:
            # Transcript is gone: forget the session instead of resuming a ghost.
            self._on_clear_chat(None)
            return False
        rows: List[Gtk.Widget] = []
        for role, text in turns:
            view = MessageView("ai-bubble-user" if role == "user" else "ai-bubble-assistant")
            if role == "user":
                view.set_plain(text)
            else:
                view.set_markdown(text)
            rows.append(self._make_row(view, Gtk.Align.END if role == "user" else Gtk.Align.START))
        rows.append(self._divider(f"{self._engine_name(self.engine)} · resumed session"))
        for widget in reversed(rows):  # prepend keeps them above anything sent meanwhile
            self.messages_box.prepend(widget)
        GLib.idle_add(self._scroll_bottom)
        return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--agent", default="")
    parser.add_argument("--prompt", default="")
    parser.add_argument("--collapsed", action="store_true", help="start as the notch (autostart)")
    parser.add_argument("--draft", default="", help="put text in the input without sending it")

    # Single instance: running the launcher again toggles panel ↔ notch,
    # or expands it and applies --agent/--prompt when given.
    app = Adw.Application(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
    Gtk.Window.set_default_icon_name(APP_ID)
    holder: Dict[str, Any] = {"win": None, "tray": None}

    def on_command_line(application: Adw.Application, cmdline: Gio.ApplicationCommandLine) -> int:
        args, _ = parser.parse_known_args(cmdline.get_arguments()[1:])
        win = holder["win"]
        if win is None:
            win = AiChatWindow(application, initial_prompt=args.prompt, start_collapsed=args.collapsed)
            win.connect("destroy", lambda *_: holder.update(win=None))
            holder["win"] = win
            win.present()
            start_tray(application, win)
            GLib.idle_add(lambda: (win._notify(APP_NAME, "Hey, I'm Criolle, here to help you!"), False)[1])
            if args.draft:
                GLib.timeout_add(400, lambda: win.set_draft(args.draft) and False)
            if os.environ.get("AI_CHAT_DEBUG"):
                print(f"[ai-chat] backend={BACKEND} placement={win.placement.name}", file=sys.stderr, flush=True)
        else:
            if not win.get_visible() and (args.prompt or args.draft or not args.collapsed):
                win.show_pill()  # hidden from the tray: an explicit launch brings it back
                if not (args.prompt or args.draft):
                    return 0
            if args.prompt:
                win.expand()
                win.submit(args.prompt)
            elif args.draft:
                win.expand()
                win.set_draft(args.draft)
            elif not args.collapsed:  # autostart re-run must not toggle an existing pill
                win.toggle()
        return 0

    def start_tray(application: Adw.Application, win: "AiChatWindow") -> None:
        if holder.get("tray") is not None or os.environ.get("CRIOLLE_PILL_NO_TRAY"):
            return

        def toggle_visible() -> None:
            current = holder["win"]
            if current is None:
                return
            current.hide_pill() if current.get_visible() else current.show_pill()
            tray.refresh_menu()

        def items() -> List[Tuple[int, str, Any]]:
            current = holder["win"]
            visible = current is not None and current.get_visible()
            return [
                (1, f"Hide {APP_NAME}" if visible else f"Show {APP_NAME}", toggle_visible),
                (2, "-", None),
                (3, "Restart", lambda: holder["win"] and holder["win"].restart()),
                (4, "Quit", application.quit),
            ]

        def on_activate() -> None:  # left click
            current = holder["win"]
            if current is not None:
                current.toggle()
                tray.refresh_menu()

        tray = TrayIcon(APP_ID, APP_NAME, f"{APP_ID}-symbolic", str(ICONS_DIR / "tray"), items, on_activate)
        if tray.start():
            holder["tray"] = tray
            win.connect("notify::visible", lambda *_: tray.refresh_menu())

    def on_open_job(_action: Gio.SimpleAction, param: GLib.Variant) -> None:
        win = holder["win"]
        if win is not None:
            win.present()
            win.open_job(param.get_string())

    open_job = Gio.SimpleAction.new("open-job", GLib.VariantType.new("s"))  # notification click
    open_job.connect("activate", on_open_job)
    app.add_action(open_job)
    app.connect("command-line", on_command_line)
    return app.run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
