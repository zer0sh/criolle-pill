"""Ollama connector: local models over the Ollama HTTP API, with tool calling.

Unlike the CLI connectors, Ollama is a plain LLM server: it has no built-in
filesystem or shell, so this connector owns the agent loop and runs a small,
bounded set of tools locally (read/list/write/edit/run).

Ollama streams newline-delimited JSON from `POST /api/chat`:

    {"message": {"role": "assistant", "content": "Hello"}, "done": false}
    {"message": {"role": "assistant", "tool_calls": [...]}, "done": false}
    {"message": {"role": "assistant", "content": ""}, "done": true}

Conversation state lives in a JSON file per session (Ollama keeps none), which
also feeds `history()` when the pill restores a session.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from .base import (
    Connector,
    Event,
    Turn,
    describe_tool,
    register_cancel_callback,
    unregister_cancel_callback,
    working_dir,
)

MODELS_TTL = 60          # seconds to cache the installed-model list
ALIVE_TTL = 10           # seconds to cache the "is the server up" probe
READ_TIMEOUT = 600       # seconds: first token can wait for a big model to load
MAX_TOOL_ROUNDS = 12     # bound on the agent loop
MAX_TOOL_OUTPUT = 20_000  # chars returned to the model per tool call
MAX_FILE_BYTES = 200_000  # refuse to dump bigger files into the context
MAX_LIST_ENTRIES = 400
MAX_STORED_MESSAGES = 200
MAX_HISTORY_MESSAGES = 60
DEFAULT_CMD_TIMEOUT = 120.0
MAX_CMD_TIMEOUT = 600.0
SESSION_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,128}")
CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "criolle-pill"
SESSIONS_DIR = CACHE_DIR / "ollama-sessions"

TOOL_SPECS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a UTF-8 text file. Returns the file with 1-based line numbers in the header.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute path or path relative to the working directory."},
                    "start_line": {"type": "integer", "description": "First line to read (1-based). Optional."},
                    "end_line": {"type": "integer", "description": "Last line to read (inclusive). Optional."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List a directory, marking subdirectories with a trailing slash.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Directory path; defaults to the working directory."}},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or overwrite a text file (parent directories are created).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute path or path relative to the working directory."},
                    "content": {"type": "string", "description": "Full file content."},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Replace one exact occurrence of old_string with new_string in a file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute path or path relative to the working directory."},
                    "old_string": {"type": "string", "description": "Exact text to replace (must appear once)."},
                    "new_string": {"type": "string", "description": "Replacement text."},
                },
                "required": ["path", "old_string", "new_string"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "Run a shell command in the working directory and return its output.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Shell command to run."},
                    "timeout": {"type": "number", "description": "Seconds before killing it (default 120, max 600)."},
                },
                "required": ["command"],
            },
        },
    },
]

# Tools that change state are disabled in background tasks (read-only, like the CLI agents).
WRITE_TOOLS = ("write_file", "edit_file", "run_command")


class _Cancelled(Exception):
    pass


class _Down(Exception):
    pass


class _HTTPError(Exception):
    def __init__(self, code: int, body: str) -> None:
        super().__init__(f"HTTP {code}: {body[:300]}")
        self.code = code
        self.body = body


def _cap(text: str) -> str:
    text = str(text or "")
    if len(text) <= MAX_TOOL_OUTPUT:
        return text
    return text[:MAX_TOOL_OUTPUT] + f"\n… truncated ({len(text) - MAX_TOOL_OUTPUT} chars omitted)"


def _unsupported_tools(body: str) -> bool:
    low = body.lower()
    return "tool" in low and ("not support" in low or "doesn't support" in low or "unsupported" in low)


def _host() -> str:
    host = (os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434").strip()
    if not re.match(r"^https?://", host):
        host = "http://" + host
    # OLLAMA_HOST is often configured as 0.0.0.0:11434 (listen address).
    return host.replace("//0.0.0.0", "//127.0.0.1")


class OllamaConnector(Connector):
    id = "ollama"
    name = "Ollama"
    binary = "ollama"
    extra_dirs = ("/usr/local/bin", "/opt/homebrew/bin")
    role = "Local Ollama model"
    description = "Local models with tools (read, write, run)"
    selectable = True
    settings_keys = ("model",)
    defaults = {"model": ""}

    def __init__(self) -> None:
        self._models: List[Dict[str, str]] = []
        self._models_at = 0.0
        self._models_lock = threading.Lock()
        self._alive = False
        self._alive_at = 0.0
        self._last_model = ""

    # ── Availability ────────────────────────────────────────────────────────
    @property
    def resolved_binary(self) -> Optional[str]:
        found = super().resolved_binary
        if found:
            return found
        return "http" if self._server_alive() else None

    def _server_alive(self) -> bool:
        now = time.monotonic()
        if now - self._alive_at < ALIVE_TTL:
            return self._alive
        try:
            self._get_json("/api/tags", timeout=0.8)
            self._alive = True
        except Exception:  # noqa: BLE001
            self._alive = False
        self._alive_at = now
        return self._alive

    def missing(self) -> Iterator[Event]:
        yield {
            "type": "error",
            "message": "Ollama is not reachable. Start it with `ollama serve` "
                       "(or set OLLAMA_HOST if it runs elsewhere).",
        }

    # ── HTTP ────────────────────────────────────────────────────────────────
    @staticmethod
    def _url(path: str) -> str:
        return _host().rstrip("/") + path

    def _get_json(self, path: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 10.0) -> Dict[str, Any]:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = urllib.request.Request(self._url(path), data=data, headers=headers,
                                     method="POST" if data is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            raise _HTTPError(exc.code, exc.read().decode("utf-8", "replace")) from None
        except urllib.error.URLError as exc:
            raise _Down(str(getattr(exc, "reason", exc))) from None
        try:
            parsed = json.loads(raw)
        except ValueError:
            raise _Down(f"unexpected response from Ollama: {raw[:200]}") from None
        return parsed if isinstance(parsed, dict) else {}

    def _iter_chunks(self, payload: Dict[str, Any], cancel: threading.Event,
                     holder: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self._url("/api/chat"), data=data,
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            resp = urllib.request.urlopen(req, timeout=READ_TIMEOUT)
        except urllib.error.HTTPError as exc:
            raise _HTTPError(exc.code, exc.read().decode("utf-8", "replace")) from None
        except urllib.error.URLError as exc:
            raise _Down(str(getattr(exc, "reason", exc))) from None
        holder["resp"] = resp
        try:
            for raw in resp:
                if cancel.is_set():
                    raise _Cancelled
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    chunk = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(chunk, dict):
                    yield chunk
        except _Cancelled:
            raise
        except (ValueError, OSError) as exc:  # response closed by the cancel callback
            if cancel.is_set():
                raise _Cancelled from None
            raise _Down(str(exc)) from None
        finally:
            holder["resp"] = None

    # ── Models ──────────────────────────────────────────────────────────────
    def _model_names(self) -> List[str]:
        try:
            data = self._get_json("/api/tags", timeout=3.0)
        except (_Down, _HTTPError):
            return []
        names = []
        for item in data.get("models") or []:
            if isinstance(item, dict) and item.get("name"):
                names.append(str(item["name"]))
        return names

    def models(self) -> List[Dict[str, str]]:
        with self._models_lock:
            if self._models and time.monotonic() - self._models_at < MODELS_TTL:
                return list(self._models)
        names = self._model_names()
        default = names[0] if names else ""
        found: List[Dict[str, str]] = [{"id": "", "label": f"Default ({default})" if default else "Default"}]
        found += [{"id": name, "label": name} for name in names]
        if names:
            with self._models_lock:
                self._models, self._models_at = found, time.monotonic()
        return found

    # ── Chat ────────────────────────────────────────────────────────────────
    def stream(self, prompt: str, session_id: Optional[str], settings: Dict[str, Any]) -> Iterator[Event]:
        model = str(settings.get("model") or "").strip()
        if not model:
            names = self._model_names()
            model = names[0] if names else ""
        if not model:
            yield {"type": "error", "message": "No Ollama model is installed. "
                   "Pull one first, e.g. `ollama pull llama3.2:3b`."}
            return
        self._last_model = model
        cwd = working_dir(settings)
        background = bool(settings.get("background"))
        sid = session_id or f"ollama-{uuid.uuid4().hex[:16]}"
        request_id = str(settings.get("request_id") or "")

        messages: List[Dict[str, Any]] = self._load_messages(sid)
        messages.append({"role": "user", "content": prompt})
        system = self._system_prompt(settings)
        started = time.monotonic()
        denials: List[Dict[str, str]] = []
        final_text = ""
        streaming = False
        use_tools = True
        holder: Dict[str, Any] = {"resp": None}
        cancel = threading.Event()

        def _cancel() -> None:
            cancel.set()
            resp = holder.get("resp")
            if resp is not None:
                try:
                    resp.close()
                except Exception:  # noqa: BLE001
                    pass

        register_cancel_callback(request_id, _cancel)
        yield {"type": "init", "session_id": sid, "agent": self.id, "cwd": cwd}
        yield {"type": "status", "status": "thinking"}
        try:
            text = ""
            for _round in range(MAX_TOOL_ROUNDS):
                if cancel.is_set():
                    raise _Cancelled
                payload: Dict[str, Any] = {
                    "model": model,
                    "messages": self._for_request(messages, system),
                    "stream": True,
                }
                if use_tools:
                    payload["tools"] = TOOL_SPECS
                text_parts: List[str] = []
                calls: List[Dict[str, Any]] = []
                try:
                    for chunk in self._iter_chunks(payload, cancel, holder):
                        msg = chunk.get("message") or {}
                        piece = str(msg.get("content") or "")
                        if piece:
                            if not streaming:
                                streaming = True
                                yield {"type": "status", "status": "streaming"}
                            text_parts.append(piece)
                            yield {"type": "delta", "text": piece}
                        if msg.get("tool_calls"):
                            calls.extend(msg["tool_calls"])
                        if chunk.get("done"):
                            break
                except _HTTPError as exc:
                    if use_tools and _unsupported_tools(exc.body):
                        use_tools = False  # model without tool support: answer as plain chat
                        continue
                    raise
                except _Cancelled:
                    if text_parts:
                        messages.append({"role": "assistant", "content": "".join(text_parts)})
                    self._save_messages(sid, messages, cwd)
                    yield {"type": "cancelled", "session_id": sid, "cwd": cwd}
                    return

                text = "".join(text_parts)
                assistant: Dict[str, Any] = {"role": "assistant", "content": text}
                if calls:
                    assistant["tool_calls"] = calls
                messages.append(assistant)

                if not calls:
                    final_text = text
                    break

                for call in calls:
                    fn = call.get("function") if isinstance(call, dict) else None
                    fn = fn if isinstance(fn, dict) else {}
                    name = str(fn.get("name") or "")
                    args = fn.get("arguments") or {}
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except ValueError:
                            args = {}
                    if not isinstance(args, dict):
                        args = {}
                    label = describe_tool(name, args)
                    yield {"type": "tool", "name": name, "label": label}
                    result, denied = self._run_tool(name, args, cwd, background, cancel)
                    if denied:
                        denials.append({"tool": name, "label": label})
                    if cancel.is_set():
                        raise _Cancelled
                    messages.append({"role": "tool", "content": result, "tool_name": name})
                if cancel.is_set():
                    raise _Cancelled
            else:
                final_text = text or "Reached the tool-call limit without a final answer."

            self._save_messages(sid, messages, cwd)
            yield {
                "type": "done", "text": final_text, "session_id": sid, "agent": self.id, "cwd": cwd,
                "denials": denials, "duration_ms": int((time.monotonic() - started) * 1000),
            }
        except _Cancelled:
            self._save_messages(sid, messages, cwd)
            yield {"type": "cancelled", "session_id": sid, "cwd": cwd}
        except _Down as exc:
            yield {"type": "error", "message": f"Could not reach Ollama at {_host()}: {exc}",
                   "session_id": sid, "cwd": cwd}
        except _HTTPError as exc:
            body = " ".join(exc.body.split())[:400]
            if exc.code == 404:
                message = f"Model `{model}` is not installed. Run `ollama pull {model}`."
            else:
                message = f"Ollama returned HTTP {exc.code}: {body}"
            yield {"type": "error", "message": message, "session_id": sid, "cwd": cwd}
        finally:
            unregister_cancel_callback(request_id)

    @staticmethod
    def _system_prompt(settings: Dict[str, Any]) -> str:
        parts = [str(settings.get("system_prompt") or "").strip(),
                 str(settings.get("context") or "").strip()]
        return "\n\n".join(part for part in parts if part)

    @staticmethod
    def _for_request(messages: List[Dict[str, Any]], system: str) -> List[Dict[str, Any]]:
        trimmed = messages[-MAX_HISTORY_MESSAGES:]
        while trimmed and trimmed[0].get("role") == "tool":
            trimmed.pop(0)  # never start with an orphaned tool result
        if system:
            return [{"role": "system", "content": system}, *trimmed]
        return trimmed

    # ── Tools ───────────────────────────────────────────────────────────────
    @staticmethod
    def _path(raw: Any, cwd: str) -> str:
        text = str(raw or "").strip()
        if not text:
            raise ValueError("path is required")
        text = os.path.expanduser(text)
        if not os.path.isabs(text):
            text = os.path.join(cwd, text)
        return os.path.abspath(text)

    def _run_tool(self, name: str, args: Dict[str, Any], cwd: str, background: bool,
                  cancel: threading.Event) -> Tuple[str, bool]:
        if name in WRITE_TOOLS and background:
            return ("Refused: this is a read-only background task. Describe the change "
                    "as a proposal instead of applying it."), True
        try:
            if name == "read_file":
                return self._tool_read(args, cwd), False
            if name == "list_dir":
                return self._tool_list(args, cwd), False
            if name == "write_file":
                return self._tool_write(args, cwd), False
            if name == "edit_file":
                return self._tool_edit(args, cwd), False
            if name == "run_command":
                return self._tool_run(args, cwd, cancel), False
            return f"Error: unknown tool `{name}`.", False
        except Exception as exc:  # noqa: BLE001 - report tool errors to the model
            return f"Error: {type(exc).__name__}: {exc}", False

    def _tool_read(self, args: Dict[str, Any], cwd: str) -> str:
        path = self._path(args.get("path"), cwd)
        if not os.path.isfile(path):
            return f"Error: not a file: {path}"
        size = os.path.getsize(path)
        if size > MAX_FILE_BYTES:
            return (f"Error: {path} is {size} bytes (limit {MAX_FILE_BYTES}). "
                    "Read it in chunks with start_line/end_line.")
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
        total = len(lines)
        try:
            start = max(1, int(args.get("start_line") or 1))
            end = min(total, int(args.get("end_line") or total))
        except (TypeError, ValueError):
            start, end = 1, total
        if end < start:
            return f"Error: end_line ({end}) is before start_line ({start})."
        body = "".join(lines[start - 1:end])
        return _cap(f"{path} (lines {start}-{end} of {total})\n{body}")

    def _tool_list(self, args: Dict[str, Any], cwd: str) -> str:
        path = self._path(args.get("path") or ".", cwd)
        if not os.path.isdir(path):
            return f"Error: not a directory: {path}"
        entries: List[str] = []
        with os.scandir(path) as it:
            for entry in sorted(it, key=lambda e: e.name):
                if entry.is_dir():
                    entries.append(entry.name + "/")
                else:
                    try:
                        entries.append(f"{entry.name} ({entry.stat().st_size})")
                    except OSError:
                        entries.append(entry.name)
                if len(entries) >= MAX_LIST_ENTRIES:
                    entries.append("…")
                    break
        return _cap(f"{path}:\n" + "\n".join(entries) if entries else f"{path}: (empty)")

    def _tool_write(self, args: Dict[str, Any], cwd: str) -> str:
        path = self._path(args.get("path"), cwd)
        content = str(args.get("content") or "")
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
        return f"Wrote {len(content.encode('utf-8'))} bytes to {path}"

    def _tool_edit(self, args: Dict[str, Any], cwd: str) -> str:
        path = self._path(args.get("path"), cwd)
        old = str(args.get("old_string") or "")
        new = str(args.get("new_string") or "")
        if not old:
            return "Error: old_string is required."
        if not os.path.isfile(path):
            return f"Error: not a file: {path}"
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        count = text.count(old)
        if count == 0:
            return "Error: old_string was not found; read the file again."
        if count > 1:
            return f"Error: old_string appears {count} times; add more context so it is unique."
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text.replace(old, new, 1))
        return f"Edited {path} (1 replacement)."

    def _tool_run(self, args: Dict[str, Any], cwd: str, cancel: threading.Event) -> str:
        command = str(args.get("command") or "").strip()
        if not command:
            return "Error: command is required."
        try:
            timeout = float(args.get("timeout") or DEFAULT_CMD_TIMEOUT)
        except (TypeError, ValueError):
            timeout = DEFAULT_CMD_TIMEOUT
        timeout = max(1.0, min(timeout, MAX_CMD_TIMEOUT))
        proc = subprocess.Popen(
            command, shell=True, cwd=cwd, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True,
        )
        deadline = time.monotonic() + timeout
        while True:
            if cancel.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                return "Command cancelled."
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                proc.kill()
                out, err = proc.communicate()
                return _cap(f"Error: timed out after {timeout:.0f}s.\nstdout:\n{out}\nstderr:\n{err}")
            try:
                out, err = proc.communicate(timeout=min(0.5, remaining))
                break
            except subprocess.TimeoutExpired:
                continue
        return _cap(
            f"exit code: {proc.returncode}\n"
            f"--- stdout ---\n{out}\n"
            f"--- stderr ---\n{err}"
        )

    # ── Session persistence / history ───────────────────────────────────────
    @staticmethod
    def _session_file(session_id: str) -> Path:
        return SESSIONS_DIR / f"{session_id}.json"

    def _load_messages(self, session_id: str) -> List[Dict[str, Any]]:
        data = self._read_session(session_id)
        if not data:
            return []
        messages = data.get("messages")
        return [m for m in messages if isinstance(m, dict)] if isinstance(messages, list) else []

    def _read_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        session_id = str(session_id or "")
        if not SESSION_ID_RE.fullmatch(session_id):
            return None
        try:
            with open(self._session_file(session_id), encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def _save_messages(self, session_id: str, messages: List[Dict[str, Any]], cwd: str) -> None:
        if not SESSION_ID_RE.fullmatch(str(session_id or "")):
            return
        try:
            SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
            tmp = SESSIONS_DIR / f".{session_id}.tmp"
            data = {
                "session_id": session_id,
                "cwd": cwd,
                "updated": time.time(),
                "messages": messages[-MAX_STORED_MESSAGES:],
            }
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self._session_file(session_id))
        except OSError:
            pass

    def history(self, session_id: str, cwd: Optional[str] = None, limit: int = 60) -> Optional[List[Turn]]:
        data = self._read_session(session_id)
        if data is None:
            return None
        turns: List[Turn] = []
        for msg in data.get("messages") or []:
            if not isinstance(msg, dict):
                continue
            role = msg.get("role")
            text = str(msg.get("content") or "").strip()
            if not text:
                continue
            if role == "user":
                turns.append(("user", text))
            elif role == "assistant":
                if turns and turns[-1][0] == "assistant":
                    turns[-1] = ("assistant", turns[-1][1] + "\n\n" + text)
                else:
                    turns.append(("assistant", text))
        return turns[-limit:]
