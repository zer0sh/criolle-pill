"""Shared pieces for every engine connector.

A connector turns one CLI (claude, opencode, …) into the event stream the
window understands:

    {"type": "init",   "session_id", "agent", "cwd"}
    {"type": "status", "status": "thinking" | "streaming"}
    {"type": "delta",  "text"}
    {"type": "tool",   "name", "label"}
    {"type": "done",   "text", "session_id", "agent", "cwd", "denials", "duration_ms"}
    {"type": "error",  "message", "session_id"?, "cwd"?}
    {"type": "cancelled", "session_id", "cwd"}
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import threading
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

Event = Dict[str, Any]
Turn = Tuple[str, str]  # ("user" | "assistant", text)


# ── Running requests (for /cancel) ───────────────────────────────────────────
_RUNNING: Dict[str, subprocess.Popen] = {}
_CANCELLED: set = set()
# Connectors that don't spawn a CLI (e.g. the Ollama HTTP one) register a callback
# here so /cancel can interrupt them too.
_CANCEL_CALLBACKS: Dict[str, Callable[[], None]] = {}
_LOCK = threading.Lock()
STDERR_TAIL = 8_000  # bytes of a CLI's stderr kept for error messages


def register_cancel_callback(request_id: str, callback: Callable[[], None]) -> None:
    """Let `callback` abort a request that has no subprocess to terminate."""
    if not request_id:
        return
    with _LOCK:
        _CANCEL_CALLBACKS[request_id] = callback


def unregister_cancel_callback(request_id: str) -> None:
    if not request_id:
        return
    with _LOCK:
        _CANCEL_CALLBACKS.pop(request_id, None)


def cancel_request(request_id: str) -> bool:
    """Stop the work behind a running /chat request (CLI process or HTTP stream)."""
    with _LOCK:
        proc = _RUNNING.get(request_id)
        callback = _CANCEL_CALLBACKS.pop(request_id, None)
        if proc is None and callback is None:
            return False
        if proc is not None:
            _CANCELLED.add(request_id)
    if callback is not None:
        try:
            callback()
        except Exception:  # noqa: BLE001 - cancellation must never raise
            pass
    if proc is None:
        return True
    proc.terminate()
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        proc.kill()
    return True


def _die_with_parent() -> None:
    """Linux: SIGTERM the CLI if the backend dies, so no orphaned process keeps running."""
    try:
        import ctypes

        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, 15)  # PR_SET_PDEATHSIG, SIGTERM
    except Exception:
        pass


class Running:
    """Context manager: start a CLI, register it for /cancel, always clean up."""

    def __init__(self, cmd: List[str], cwd: str, request_id: str, env: Optional[Dict[str, str]] = None) -> None:
        self.request_id = request_id
        self.proc = subprocess.Popen(
            cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1, preexec_fn=_die_with_parent, env=env,
        )
        if request_id:
            with _LOCK:
                _RUNNING[request_id] = self.proc
        # Drain stderr while the CLI runs: reading it only at the end deadlocks once
        # it writes more than the pipe buffer (~64 KB). Keep just the tail.
        self._stderr_tail: List[str] = []
        self._stderr_thread = threading.Thread(target=self._drain_stderr, daemon=True)
        self._stderr_thread.start()

    def _drain_stderr(self) -> None:
        assert self.proc.stderr is not None
        size = 0
        for line in self.proc.stderr:
            self._stderr_tail.append(line)
            size += len(line)
            while size > STDERR_TAIL and len(self._stderr_tail) > 1:
                size -= len(self._stderr_tail.pop(0))

    def __enter__(self) -> "Running":
        return self

    def __exit__(self, *exc: Any) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()  # client went away: don't leave the CLI running
        with _LOCK:
            _RUNNING.pop(self.request_id, None)
            _CANCELLED.discard(self.request_id)

    @property
    def cancelled(self) -> bool:
        with _LOCK:
            return self.request_id in _CANCELLED

    def stderr_text(self) -> str:
        self._stderr_thread.join(timeout=2)
        return "".join(self._stderr_tail).strip()


# ── Helpers ──────────────────────────────────────────────────────────────────
def resolve_binary(name: str, extra_dirs: Tuple[str, ...] = ()) -> Optional[str]:
    found = shutil.which(name)
    if found:
        return found
    home = os.path.expanduser("~")
    for d in (os.path.join(home, ".local", "bin"), *extra_dirs):
        candidate = os.path.join(os.path.expanduser(d), name)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def working_dir(settings: Dict[str, Any]) -> str:
    cwd = os.path.expanduser(str(settings.get("cwd") or "~"))
    return cwd if os.path.isdir(cwd) else os.path.expanduser("~")


def describe_tool(name: str, args: Dict[str, Any]) -> str:
    """Short, human status line for a tool call (e.g. 'Reading config.py').

    Understands both Claude Code (Read/file_path) and OpenCode (read/filePath) shapes.
    """
    def base(path: Any) -> str:
        return os.path.basename(str(path).rstrip("/")) or str(path)

    def short(text: Any, n: int = 48) -> str:
        text = " ".join(str(text).split())
        return text if len(text) <= n else text[: n - 1] + "…"

    key = name.lower().replace("_", "")
    path = args.get("file_path") or args.get("filePath") or args.get("path")
    if key in ("read", "readfile") and path:
        return f"Reading {base(path)}"
    if key in ("edit", "multiedit", "patch", "applypatch", "editfile") and path:
        return f"Editing {base(path)}"
    if key in ("write", "writefile") and path:
        return f"Writing {base(path)}"
    if key in ("list", "ls", "listdir") and path:
        return f"Listing {base(path)}"
    if key in ("bash", "shell", "runcommand"):
        return f"Running {short(args.get('description') or args.get('command') or 'a command')}"
    if key in ("grep", "glob") and args.get("pattern"):
        return f"Searching {short(args['pattern'], 36)}"
    if key in ("webfetch", "websearch"):
        return f"Browsing {short(args.get('url') or args.get('query') or 'the web', 40)}"
    if key in ("task", "agent"):
        return f"Delegating: {short(args.get('description') or 'subtask', 40)}"
    if key in ("todowrite", "todoread"):
        return "Planning"
    return f"Using {name}"


# ── Connector interface ──────────────────────────────────────────────────────
class Connector:
    id: str = ""
    name: str = ""           # shown in the engine selector
    binary: str = ""
    extra_dirs: Tuple[str, ...] = ()
    description: str = ""
    role: str = ""
    is_primary: bool = False
    selectable: bool = False  # offered in the window's engine selector
    efforts: Tuple[str, ...] = ()  # empty → no effort selector
    resume_template: str = ""      # e.g. "claude --resume {id}" (run inside the session's cwd)
    settings_keys: Tuple[str, ...] = ("model",)
    defaults: Dict[str, Any] = {}

    @property
    def resolved_binary(self) -> Optional[str]:
        return resolve_binary(self.binary, self.extra_dirs)

    def resume_command_template(self) -> str:
        """resume_template, with the binary's full path when it isn't on the login PATH
        (e.g. ~/.opencode/bin is only added by .zshrc, which `zsh -lc` doesn't read)."""
        template = self.resume_template
        if not template or shutil.which(self.binary):
            return template
        resolved = self.resolved_binary
        if resolved and template.startswith(self.binary + " "):
            return shlex.quote(resolved) + template[len(self.binary):]
        return template

    def models(self) -> List[Dict[str, str]]:
        """[{"id": "", "label": "Default"}, …] — "" means the CLI's own default."""
        return [{"id": "", "label": "Default"}]

    def history(self, session_id: str, cwd: Optional[str] = None, limit: int = 60) -> Optional[List[Turn]]:
        """Past turns of a session, or None if it can't be found."""
        return None

    def stream(self, prompt: str, session_id: Optional[str], settings: Dict[str, Any]) -> Iterator[Event]:
        raise NotImplementedError

    def missing(self) -> Iterator[Event]:
        yield {"type": "error", "message": f"{self.name} ({self.binary}) is not installed on this system."}

    def to_dict(self, with_models: bool = False) -> Dict[str, Any]:
        info: Dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "role": self.role,
            "binary": self.binary,
            "available": self.resolved_binary is not None,
            "is_primary": self.is_primary,
            "description": self.description,
            "selectable": self.selectable,
            "efforts": list(self.efforts),
            "resume": self.resume_command_template(),
            "defaults": dict(self.defaults),
        }
        if with_models:
            info["models"] = self.models() if info["available"] else []
        return info
