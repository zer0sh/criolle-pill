"""Criolle Pill configuration: one JSON file shared by the backend and the window.

~/.config/criolle-pill/config.json
{
  "chat":     {"engine": "claude", "cwd": "/home/me"},
  "claude":   {"model": "", "effort": "medium", "mode": "auto"},
  "opencode": {"model": ""},
  "ollama": {"model": ""},
  "agy": {"model": "", "effort": "medium", "mode": "auto"},
  "window":   {"position": "top", "monitor": null, "animate": true, ...},
  "session":  {"claude": {"id": "…", "cwd": "…"}, "opencode": {"id": "ses_…", "cwd": "…"},
               "ollama": {"id": "…", "cwd": "…"}}
}

One section per engine (named after its connector id); the session section
keeps the last session of each engine so switching back resumes it.

Both processes write different sections, so every update is a locked
read-modify-write followed by an atomic rename.
"""

from __future__ import annotations

import copy
import fcntl
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "criolle-pill"
CONFIG_FILE = CONFIG_DIR / "config.json"
LOCK_FILE = CONFIG_DIR / ".lock"
LEGACY_DIR = Path.home() / ".config" / "ai-chat"
# Pasted images are saved here (both engines are allowed to read it).
ATTACH_DIR = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "criolle-pill" / "attachments"
ATTACH_KEEP_DAYS = 7
GUIDELINES_FILE = CONFIG_DIR / "guidelines.md"

DEFAULT_GUIDELINES = """\
# Criolle Pill guidelines

<!-- Edit freely; changes apply from the next message.
     "## All" is sent with every conversation, "## Background" only to /bg tasks. -->

## All
- You are Criolle Pill, a small desktop assistant opened from a floating pill. The panel is narrow:
  keep answers short, lead with the answer, avoid long preambles and big tables.
- Answer in the user's language.
- When the request is a clear action, do it instead of explaining how.
- Formatting — the pill renders only this Markdown subset:
  headings, **bold**, *italic*, `inline code`, fenced code blocks (with a language),
  flat bullet lists, `---` rules, [links](https://…) and simple tables.
  No HTML, images, nested lists, footnotes, LaTeX or mermaid: they show up as raw text.
- Tables: only when comparing several items across the same fields; at most 4 columns,
  short cells (numbers, names, a few words), units in the cells (`45 MB`, `2.8%`).
  Put explanations in bullets after the table, not inside it. One or two items → bullets.
- Prefer a short code block for commands the user may copy.
- Long waits (deploys, CI runs, builds): each message here is a one-shot CLI run, and
  anything left running in the background is killed when your answer ends, so you will
  never get its notification. Wait in the foreground instead, in chunks under 10 minutes
  (re-run the wait/poll command until it finishes), all within the same answer. Report
  progress in one line between chunks. Never end an answer with "I'll let you know".

## Background
- You run unattended in the background, in parallel with the main chat and possibly other
  background tasks working in the same folder.
- Read-only: never edit, create or delete files; never run commands that change state
  (git commit/checkout/reset/push, package installs, service restarts, writes to databases).
- If the task would need changes, describe them as a proposal instead of applying them.
- Finish with a short report: a one-line answer first, then the key findings as bullets
  with file:line references where relevant.
"""  # settings.json + window.json (pre-unification)

DEFAULTS: Dict[str, Dict[str, Any]] = {
    "chat": {"engine": "claude", "cwd": str(Path.home())},
    "claude": {"model": "", "effort": "medium", "mode": "auto"},
    "opencode": {"model": ""},
    "ollama": {"model": ""},
    "agy": {"model": "", "effort": "medium", "mode": "auto"},
    "window": {
        "position": "top",
        "free_cx": None,
        "free_top": None,
        "monitor": None,
        "animate": True,
    },
    "session": {},
}


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except ValueError:
        if path == CONFIG_FILE and text.strip():
            # Hand-edit gone wrong: keep it for recovery before defaults take over.
            backup = path.with_name(f"config.json.broken-{int(time.time())}")
            try:
                os.replace(path, backup)
            except OSError:
                pass
        return {}


def _upgrade(data: Dict[str, Any]) -> bool:
    """Move pre-engine layouts in place: claude.cwd → chat.cwd, flat session → per engine."""
    changed = False
    claude = data.get("claude") if isinstance(data.get("claude"), dict) else {}
    if not isinstance(data.get("chat"), dict):
        data["chat"] = {"engine": "claude"}
        if claude.get("cwd"):
            data["chat"]["cwd"] = claude["cwd"]
        changed = True
    if "cwd" in claude:
        claude.pop("cwd")
        changed = True
    session = data.get("session")
    if isinstance(session, dict) and ("id" in session or "cwd" in session):
        old = {"id": session.get("id"), "cwd": session.get("cwd")}
        data["session"] = {"claude": old} if old["id"] else {}
        changed = True
    return changed


def _merge_defaults(data: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    merged = copy.deepcopy(DEFAULTS)
    for section, values in data.items():
        if isinstance(values, dict):
            merged.setdefault(section, {}).update(values)
    return merged


def _migrate_legacy() -> Dict[str, Any]:
    data: Dict[str, Any] = {}
    legacy_claude = _read_json(LEGACY_DIR / "settings.json")
    if legacy_claude:
        data["claude"] = {k: legacy_claude[k] for k in ("mode", "effort", "cwd") if k in legacy_claude}
    legacy_window = _read_json(LEGACY_DIR / "window.json")
    if legacy_window:
        data["window"] = {k: legacy_window[k] for k in DEFAULTS["window"] if k in legacy_window}
    return data


def _write(data: Dict[str, Any]) -> None:
    tmp = CONFIG_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, CONFIG_FILE)


class _Locked:
    def __enter__(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        self._fh = open(LOCK_FILE, "w")
        fcntl.flock(self._fh, fcntl.LOCK_EX)

    def __exit__(self, *exc: Any) -> None:
        fcntl.flock(self._fh, fcntl.LOCK_UN)
        self._fh.close()


def load() -> Dict[str, Dict[str, Any]]:
    """Whole config with defaults filled in (migrates older layouts once)."""
    if not CONFIG_FILE.is_file():
        with _Locked():
            if not CONFIG_FILE.is_file():
                legacy = _migrate_legacy()
                _upgrade(legacy)
                _write(_merge_defaults(legacy))
    data = _read_json(CONFIG_FILE)
    if _upgrade(copy.deepcopy(data)):
        with _Locked():
            data = _read_json(CONFIG_FILE)
            if _upgrade(data):
                _write(_merge_defaults(data))
    return _merge_defaults(data)


def guidelines() -> Dict[str, str]:
    """{"all": …, "background": …} from guidelines.md (created with defaults on first use)."""
    try:
        if not GUIDELINES_FILE.is_file():
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            GUIDELINES_FILE.write_text(DEFAULT_GUIDELINES, encoding="utf-8")
        text = GUIDELINES_FILE.read_text(encoding="utf-8")
    except OSError:
        text = DEFAULT_GUIDELINES
    parts: Dict[str, List[str]] = {"all": [], "background": []}
    current = None
    for line in text.splitlines():
        heading = line.strip().lower()
        if heading.startswith("## "):
            name = heading[3:].strip()
            current = name if name in parts else None
            continue
        if current and not line.strip().startswith("<!--"):
            parts[current].append(line)
    return {k: "\n".join(v).strip() for k, v in parts.items()}


def section(name: str) -> Dict[str, Any]:
    return dict(load().get(name, {}))


def update(name: str, values: Dict[str, Any]) -> Dict[str, Any]:
    """Merge `values` into one section and return that section."""
    load()  # ensure the file exists / is migrated
    with _Locked():
        data = _merge_defaults(_read_json(CONFIG_FILE))
        data.setdefault(name, {}).update(values)
        _write(data)
        return dict(data[name])
