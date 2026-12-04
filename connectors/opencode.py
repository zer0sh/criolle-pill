"""OpenCode connector: `opencode run --format json` (one JSON event per line).

Events seen with opencode 2.x:
    step_start / step_finish        {"sessionID", "part": {...}}
    text                            {"part": {"text": "<whole text part>"}}
    tool_use                        {"part": {"tool": "read", "state": {"status", "input", "error"?}}}
    error                           {"error": {"type", "message"}}
Text arrives per part (not per token), so the bubble fills in chunks.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from typing import Any, Dict, Iterator, List, Optional

from .base import Connector, Event, Running, Turn, describe_tool, working_dir

MODELS_TTL = 300  # seconds to cache `opencode models`
SESSION_ID_RE = re.compile(r"ses_[A-Za-z0-9]{8,64}")
AUTH_HINTS = ("api key", "unauthorized", "authentication", "no credentials", "not logged in")
OFFLINE_HINTS = ("econnrefused", "unable to connect", "connection refused")


def configured_default_model() -> str:
    """The `model` set in OpenCode's global config (what "Default" means), if any."""
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    for name in ("opencode.json", "opencode.jsonc", "config.json"):
        try:
            text = open(os.path.join(base, "opencode", name), encoding="utf-8").read()
        except OSError:
            continue
        text = re.sub(r"^\s*//.*$", "", text, flags=re.M)  # jsonc line comments
        try:
            model = json.loads(text).get("model")
        except (ValueError, AttributeError):
            continue
        if model:
            return str(model)
    return ""


class OpenCodeConnector(Connector):
    id = "opencode"
    name = "OpenCode"
    binary = "opencode"
    extra_dirs = ("~/.opencode/bin",)
    role = "OpenCode agent"
    description = "Session with OpenCode CLI"
    selectable = True
    resume_template = "opencode -s {id}"
    settings_keys = ("model",)
    defaults = {"model": ""}

    def __init__(self) -> None:
        self._models: List[Dict[str, str]] = []
        self._models_at = 0.0
        self._models_lock = threading.Lock()
        self._last_model = ""

    # ── Models ──────────────────────────────────────────────────────────────
    def models(self) -> List[Dict[str, str]]:
        with self._models_lock:
            if self._models and time.monotonic() - self._models_at < MODELS_TTL:
                return list(self._models)
            binary = self.resolved_binary
            default = configured_default_model()
            found: List[Dict[str, str]] = [{"id": "", "label": f"Default ({default})" if default else "Default"}]
            if binary:
                try:
                    out = subprocess.run(
                        [binary, "models"], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL
                    ).stdout
                    found += [{"id": m, "label": m} for m in (ln.strip() for ln in out.splitlines()) if "/" in m]
                except (OSError, subprocess.SubprocessError):
                    pass
            if len(found) > 1:
                self._models, self._models_at = found, time.monotonic()
            return found

    # ── Chat ────────────────────────────────────────────────────────────────
    def stream(self, prompt: str, session_id: Optional[str], settings: Dict[str, Any]) -> Iterator[Event]:
        binary = self.resolved_binary
        if not binary:
            yield {"type": "error", "message": "OpenCode is not installed — run "
                   "`curl -fsSL https://opencode.ai/v2/install | bash` in a terminal."}
            return
        cwd = working_dir(settings)
        # --auto mirrors Claude's "auto" mode: approve what isn't explicitly denied.
        cmd = [binary, "run", "--format", "json", "--auto"]
        if settings.get("background"):
            cmd.extend(["--agent", "plan"])  # OpenCode's built-in read-only agent
        model = str(settings.get("model") or "").strip()
        self._last_model = model
        if model:
            cmd.extend(["--model", model])
        if session_id:
            cmd.extend(["--session", session_id])
        system_prompt = str(settings.get("system_prompt") or "").strip()
        if system_prompt and not session_id:
            # No system-prompt flag: give the guidelines once, at the start of the session.
            prompt = f"<guidelines>\n{system_prompt}\n</guidelines>\n\n{prompt}"
        context = str(settings.get("context") or "").strip()
        if context:  # no per-call system prompt here: prepend it (stripped again in history())
            prompt = f"<context>\n{context}\n</context>\n\n{prompt}"
        cmd.extend(["--", prompt])

        yield {"type": "status", "status": "thinking"}
        started = time.monotonic()
        with Running(cmd, cwd, str(settings.get("request_id") or "")) as run:
            yield from self._read(run, session_id, cwd, started)

    def _read(self, run: Running, session_id: Optional[str], cwd: str, started: float) -> Iterator[Event]:
        proc = run.proc
        sid = session_id
        announced = False
        streaming = False
        accumulated: List[str] = []
        denials: List[Dict[str, str]] = []
        error: Optional[str] = None
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            try:
                ev = json.loads(raw_line)
            except json.JSONDecodeError:
                continue
            if not isinstance(ev, dict):
                continue
            sid = ev.get("sessionID") or sid
            if sid and not announced:
                announced = True
                yield {"type": "init", "session_id": sid, "agent": self.id, "cwd": cwd}
            kind = ev.get("type")
            part = ev.get("part") or {}
            if kind == "text":
                text = str(part.get("text") or "")
                if not text.strip():
                    continue
                if not streaming:
                    streaming = True
                    yield {"type": "status", "status": "streaming"}
                if accumulated:
                    accumulated.append("\n\n")
                    yield {"type": "delta", "text": "\n\n"}
                accumulated.append(text)
                yield {"type": "delta", "text": text}
            elif kind == "tool_use":
                name = str(part.get("tool") or "")
                state = part.get("state") or {}
                label = describe_tool(name, state.get("input") or {})
                yield {"type": "tool", "name": name, "label": label}
                err = str(state.get("error") or "")
                if state.get("status") == "error" and re.search(r"permission|denied|rejected", err, re.I):
                    denials.append({"tool": name, "label": label})
            elif kind == "error":
                info = ev.get("error") or {}
                error = str(info.get("message") or info.get("type") or "opencode returned an error")

        rc = proc.wait()
        if run.cancelled:
            yield {"type": "cancelled", "session_id": sid, "cwd": cwd}
            return
        if error or (rc != 0 and not accumulated):
            message = error or run.stderr_text() or f"opencode exited with code {rc}"
            low = message.lower()
            if any(h in low for h in AUTH_HINTS):
                message += "\n\nThis model's provider is not connected — run `opencode auth login` in a terminal."
            elif any(h in low for h in OFFLINE_HINTS):
                model = str(self._last_model or configured_default_model() or "the model")
                hint = " Is Ollama running (`ollama serve`)?" if model.startswith("ollama/") else ""
                message += f"\n\nThe server behind {model} isn't reachable.{hint} Or pick another model in ⚙."
            yield {"type": "error", "message": message, "session_id": sid, "cwd": cwd}
            return
        yield {
            "type": "done", "text": "".join(accumulated), "session_id": sid, "agent": self.id, "cwd": cwd,
            "denials": denials, "duration_ms": int((time.monotonic() - started) * 1000),
        }

    # ── History ─────────────────────────────────────────────────────────────
    def history(self, session_id: str, cwd: Optional[str] = None, limit: int = 60) -> Optional[List[Turn]]:
        binary = self.resolved_binary
        if not binary or not SESSION_ID_RE.fullmatch(session_id or ""):
            return None
        try:
            out = subprocess.run(
                [binary, "session", "export", session_id], capture_output=True, text=True, timeout=30,
                cwd=working_dir({"cwd": cwd}), stdin=subprocess.DEVNULL,
            )
            data = json.loads(out.stdout) if out.returncode == 0 else None
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict):
            return None
        turns: List[Turn] = []
        for msg in data.get("messages") or []:
            if not isinstance(msg, dict):
                continue
            if msg.get("type") == "user":
                text = str(msg.get("text") or "").strip()
                for tag in ("context", "guidelines"):  # injected by stream()
                    if text.startswith(f"<{tag}>") and f"</{tag}>" in text:
                        text = text.split(f"</{tag}>", 1)[1].strip()
                if text:
                    turns.append(("user", text))
            elif msg.get("type") == "assistant":
                texts = [str(b.get("text") or "") for b in msg.get("content") or []
                         if isinstance(b, dict) and b.get("type") == "text"]
                text = "\n\n".join(t for t in texts if t.strip()).strip()
                if not text:
                    continue
                if turns and turns[-1][0] == "assistant":
                    turns[-1] = ("assistant", turns[-1][1] + "\n\n" + text)
                else:
                    turns.append(("assistant", text))
        return turns[-limit:]
