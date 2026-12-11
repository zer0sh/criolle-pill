"""Antigravity (agy) connector: `agy -p … --output-format stream-json`."""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from .base import Connector, Event, Running, Turn, describe_tool, working_dir

try:
    from config import ATTACH_DIR
except ImportError:  # pragma: no cover
    ATTACH_DIR = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "criolle-pill" / "attachments"

SESSIONS_DIR = ATTACH_DIR.parent / "agy-sessions"
MODELS_TTL = 300  # seconds to cache `agy models`
MAX_STORED_TURNS = 120
EFFORTS = ("none", "low", "medium", "high", "xhigh", "max")
PERMISSION_MODES = ("auto", "plan", "accept-edits")
SESSION_ID_RE = re.compile(r"[0-9a-fA-F-]{8,64}")
MODEL_LINE_RE = re.compile(r"^([a-z0-9][a-z0-9._-]+)(?:\t+|\s{2,})(.+)$")
AUTH_HINTS = ("not logged in", "not signed in", "unauthorized", "authentication", "agy login", "invalid token")


def _friendly_error(message: str) -> str:
    low = message.lower()
    if any(h in low for h in AUTH_HINTS):
        return f"{message}\n\nAntigravity is not signed in — run `agy login` in a terminal."
    if "not found" in low and "conversation" in low:
        return (
            f"{message}\n\nThis session can't be resumed. "
            "Clear the session (broom button) and try again."
        )
    return message


def _normalize_tool(name: str, params: Dict[str, Any]) -> tuple[str, Dict[str, Any]]:
    """Map agy tool names and parameter keys onto describe_tool()'s shapes."""
    args: Dict[str, Any] = dict(params)
    if "CommandLine" in args and "command" not in args:
        args["command"] = args["CommandLine"]
    for key in ("TargetFile", "AbsolutePath", "DirectoryPath", "SearchPath", "Path"):
        if key in args and "path" not in args:
            args["path"] = args[key]
            break
    for key in ("Query", "Pattern"):
        if key in args and "pattern" not in args:
            args["pattern"] = args[key]
            break
    if "Url" in args and "url" not in args:
        args["url"] = args["Url"]

    aliases = {
        "view_file": "read_file",
        "replace_file_content": "edit_file",
        "multi_replace_file_content": "edit_file",
        "sed_file": "edit_file",
        "write_to_file": "write_file",
        "find_by_name": "glob",
        "grep_search": "grep",
        "invoke_subagent": "agent",
    }
    return aliases.get(name, name), args


class AgyConnector(Connector):
    id = "agy"
    name = "Antigravity"
    binary = "agy"
    role = "Direct agy agent"
    description = "Direct session with Antigravity CLI"
    selectable = True
    efforts = EFFORTS
    resume_template = "agy --conversation {id}"
    settings_keys = ("model", "effort", "mode")
    defaults = {"model": "", "effort": "medium", "mode": "auto"}

    def __init__(self) -> None:
        self._models: List[Dict[str, str]] = []
        self._models_at = 0.0
        self._models_lock = threading.Lock()

    # ── Models ──────────────────────────────────────────────────────────────
    def models(self) -> List[Dict[str, str]]:
        with self._models_lock:
            if self._models and time.monotonic() - self._models_at < MODELS_TTL:
                return list(self._models)
            binary = self.resolved_binary
            found: List[Dict[str, str]] = [{"id": "", "label": "Default"}]
            if binary:
                try:
                    out = subprocess.run(
                        [binary, "models"],
                        capture_output=True,
                        text=True,
                        timeout=30,
                        stdin=subprocess.DEVNULL,
                    ).stdout
                    for raw in out.splitlines():
                        # `agy models` prints spinner frames with `\r` before the table.
                        line = raw.rsplit("\r", 1)[-1].strip()
                        match = MODEL_LINE_RE.match(line)
                        if match:
                            found.append({"id": match.group(1), "label": match.group(2).strip()})
                except (OSError, subprocess.SubprocessError):
                    pass
            if len(found) > 1:
                self._models, self._models_at = found, time.monotonic()
            return found

    # ── Chat ────────────────────────────────────────────────────────────────
    def stream(self, prompt: str, session_id: Optional[str], settings: Dict[str, Any]) -> Iterator[Event]:
        binary = self.resolved_binary
        if not binary:
            yield from self.missing()
            return

        mode = str(settings.get("mode") or "auto")
        if mode not in PERMISSION_MODES:
            mode = "auto"
        background = bool(settings.get("background"))
        if background:
            mode = "plan"

        effort = str(settings.get("effort") or "medium")
        if effort not in EFFORTS:
            effort = "medium"

        cwd = working_dir(settings)
        raw_prompt = prompt
        system_prompt = str(settings.get("system_prompt") or "").strip()
        if system_prompt and not session_id:
            prompt = f"<guidelines>\n{system_prompt}\n</guidelines>\n\n{prompt}"
        context = str(settings.get("context") or "").strip()
        if context:
            prompt = f"<context>\n{context}\n</context>\n\n{prompt}"

        cmd = [binary, "-p", prompt, "--output-format", "stream-json", "--mode", mode, "--effort", effort]
        model = str(settings.get("model") or "").strip()
        if model:
            cmd.extend(["--model", model])
        if ATTACH_DIR.is_dir():
            cmd.extend(["--add-dir", str(ATTACH_DIR)])
        if session_id:
            cmd.extend(["--conversation", session_id])

        yield {"type": "status", "status": "thinking"}
        with Running(cmd, cwd, str(settings.get("request_id") or "")) as run:
            yield from self._read(run, session_id, cwd, raw_prompt, background)

    def _read(
        self,
        run: Running,
        session_id: Optional[str],
        cwd: str,
        raw_prompt: str,
        background: bool,
    ) -> Iterator[Event]:
        proc = run.proc
        conv_id = session_id
        accumulated: List[str] = []
        sent_streaming = False
        finished = False
        new_message = False
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = raw_line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            ev_type = ev.get("event")
            if ev_type == "init":
                conv_id = ev.get("conversation_id") or conv_id
                yield {"type": "init", "session_id": conv_id, "agent": self.id, "cwd": cwd}
            elif ev_type == "step_update":
                su = ev.get("step_update") or {}
                step_type = su.get("step_type")
                if step_type == "agent_response":
                    delta = su.get("text_delta")
                    if delta:
                        if not sent_streaming:
                            sent_streaming = True
                            yield {"type": "status", "status": "streaming"}
                        if new_message and accumulated and not "".join(accumulated[-2:]).endswith("\n\n"):
                            delta = ("\n" if accumulated[-1].endswith("\n") else "\n\n") + delta
                        new_message = False
                        accumulated.append(delta)
                        yield {"type": "delta", "text": delta}
                elif step_type == "tool" and su.get("state") == "ACTIVE":
                    new_message = True
                    tool_info = su.get("tool_info") or {}
                    tool_name = str(su.get("tool_name") or tool_info.get("name") or "")
                    params = tool_info.get("parameters")
                    norm_name, norm_args = _normalize_tool(tool_name, params if isinstance(params, dict) else {})
                    yield {"type": "tool", "name": tool_name, "label": describe_tool(norm_name, norm_args)}
            elif ev_type == "result":
                res = ev.get("result") or {}
                conv_id = res.get("conversation_id") or conv_id
                final_text = str(res.get("response") or "") or "".join(accumulated)
                status = res.get("status", "SUCCESS")
                finished = True
                if status != "SUCCESS" and not final_text:
                    yield {
                        "type": "error",
                        "message": _friendly_error(f"agy finished with status {status}"),
                        "session_id": conv_id,
                        "cwd": cwd,
                    }
                else:
                    if not background and conv_id:
                        self._append_turn(conv_id, raw_prompt, final_text, cwd)
                    dur_s = res.get("duration_seconds")
                    duration_ms = int(dur_s * 1000) if isinstance(dur_s, (int, float)) else None
                    yield {
                        "type": "done",
                        "text": final_text,
                        "session_id": conv_id,
                        "agent": self.id,
                        "cwd": cwd,
                        "duration_ms": duration_ms,
                        "num_turns": res.get("num_turns"),
                    }
                break

        rc = proc.wait()
        if run.cancelled:
            yield {"type": "cancelled", "session_id": conv_id, "cwd": cwd}
        elif not finished:
            err = run.stderr_text()
            yield {
                "type": "error",
                "message": _friendly_error(err or f"agy exited with code {rc}"),
                "session_id": conv_id,
                "cwd": cwd,
            }

    # ── History ─────────────────────────────────────────────────────────────
    def _session_file(self, session_id: str) -> Path:
        return SESSIONS_DIR / f"{session_id}.json"

    def _append_turn(self, session_id: str, user_text: str, assistant_text: str, cwd: str) -> None:
        if not SESSION_ID_RE.fullmatch(session_id or ""):
            return
        turns: List[List[str]] = []
        path = self._session_file(session_id)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("turns"), list):
                turns = [list(t) for t in data["turns"] if isinstance(t, list) and len(t) == 2]
        except (OSError, ValueError):
            pass
        if user_text.strip():
            turns.append(["user", user_text])
        if assistant_text.strip():
            turns.append(["assistant", assistant_text])
        try:
            SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
            tmp = SESSIONS_DIR / f".{session_id}.tmp"
            payload = {
                "session_id": session_id,
                "cwd": cwd,
                "updated": time.time(),
                "turns": turns[-MAX_STORED_TURNS:],
            }
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            pass

    def history(self, session_id: str, cwd: Optional[str] = None, limit: int = 60) -> Optional[List[Turn]]:
        if not SESSION_ID_RE.fullmatch(session_id or ""):
            return None
        path = self._session_file(session_id)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        raw_turns = data.get("turns") if isinstance(data, dict) else None
        if not isinstance(raw_turns, list):
            return []
        turns: List[Turn] = [
            (str(t[0]), str(t[1]))
            for t in raw_turns
            if isinstance(t, list) and len(t) == 2 and t[0] in ("user", "assistant")
        ]
        return turns[-limit:]


class OrchestratorConnector(AgyConnector):
    id = "orchestrator"
    name = "Maestro"
    role = "Main orchestrator"
    description = "Main coordination and general chat session (agy)"
    is_primary = True
    selectable = False
