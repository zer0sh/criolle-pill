"""Claude Code connector: `claude -p … --output-format stream-json` with token streaming."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from .base import Connector, Event, Running, Turn, describe_tool, working_dir

try:  # the backend runs from ai-agent/chat, where config.py lives
    from config import ATTACH_DIR
except ImportError:  # pragma: no cover
    ATTACH_DIR = Path.home() / ".cache" / "criolle-pill" / "attachments"

PERMISSION_MODES = {"auto": "auto", "accept-edits": "acceptEdits", "acceptEdits": "acceptEdits", "plan": "plan"}
EFFORTS = ("low", "medium", "high", "xhigh", "max")
# Aliases always point at the latest model of each family.
MODELS = [
    {"id": "", "label": "Default"},
    {"id": "fable", "label": "Fable"},
    {"id": "opus", "label": "Opus"},
    {"id": "sonnet", "label": "Sonnet"},
    {"id": "haiku", "label": "Haiku"},
]
AUTH_HINTS = ("not logged in", "/login", "invalid api key", "authentication", "oauth token", "unauthorized")
SESSION_ID_RE = re.compile(r"[0-9a-fA-F-]{8,64}")


def _friendly_error(message: str) -> str:
    low = message.lower()
    if any(h in low for h in AUTH_HINTS):
        return f"{message}\n\nClaude is not signed in — run `claude auth login` in a terminal."
    if "no conversation found" in low:
        return (f"{message}\n\nThis session can't be resumed (its folder may have moved or been deleted). "
                "Clear the session (broom button) and try again.")
    return message


class ClaudeConnector(Connector):
    id = "claude"
    name = "Claude Code"
    binary = "claude"
    role = "Claude Code agent"
    description = "Session with Claude CLI"
    selectable = True
    efforts = EFFORTS
    resume_template = "claude --resume {id}"
    settings_keys = ("model", "effort", "mode")
    # `mode` has no selector any more; it stays configurable in config.json.
    defaults = {"model": "", "effort": "medium", "mode": "auto"}

    def models(self) -> List[Dict[str, str]]:
        return list(MODELS)

    # ── Chat ────────────────────────────────────────────────────────────────
    def stream(self, prompt: str, session_id: Optional[str], settings: Dict[str, Any]) -> Iterator[Event]:
        binary = self.resolved_binary
        if not binary:
            yield from self.missing()
            return
        mode = PERMISSION_MODES.get(str(settings.get("mode") or "auto"), "auto")
        if settings.get("background"):
            mode = "plan"  # background tasks are read-only, enforced by Claude itself
        effort = str(settings.get("effort") or "medium")
        if effort not in EFFORTS:
            effort = "medium"
        cwd = working_dir(settings)
        cmd = [
            binary, "-p", prompt,
            "--output-format", "stream-json", "--verbose", "--include-partial-messages",
            "--permission-mode", mode,
            "--effort", effort,
        ]
        model = str(settings.get("model") or "").strip()
        if model:
            cmd.extend(["--model", model])
        system_prompt = str(settings.get("system_prompt") or "").strip()
        context = str(settings.get("context") or "").strip()
        if context:  # per-message facts (e.g. background tasks); not stored in the transcript
            system_prompt = f"{system_prompt}\n\n{context}".strip()
        if system_prompt:
            cmd.extend(["--append-system-prompt", system_prompt])
        if ATTACH_DIR.is_dir():
            cmd.extend(["--add-dir", str(ATTACH_DIR)])  # pasted images live outside the project
        if session_id:
            cmd.extend(["--resume", session_id])

        yield {"type": "status", "status": "thinking"}
        with Running(cmd, cwd, str(settings.get("request_id") or "")) as run:
            yield from self._read(run, session_id, cwd)

    def _read(self, run: Running, session_id: Optional[str], cwd: str) -> Iterator[Event]:
        proc = run.proc
        sid = session_id
        accumulated: List[str] = []
        streaming = False
        finished = False
        new_message = False  # a new assistant message began (e.g. after a tool call)
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            try:
                ev = json.loads(raw_line)
            except json.JSONDecodeError:
                continue
            ev_type = ev.get("type")
            if ev_type == "system" and ev.get("subtype") == "init":
                sid = ev.get("session_id") or sid
                yield {"type": "init", "session_id": sid, "agent": self.id, "cwd": cwd}
            elif ev_type == "stream_event":
                inner = ev.get("event") or {}
                delta = inner.get("delta") or {}
                if inner.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                    text = delta.get("text") or ""
                    if text:
                        if not streaming:
                            streaming = True
                            yield {"type": "status", "status": "streaming"}
                        if new_message and accumulated and not "".join(accumulated[-2:]).endswith("\n\n"):
                            # Text of a new message after a tool call: keep paragraphs apart
                            # (only when text actually follows, so tool-only turns add no gaps).
                            text = ("\n" if accumulated[-1].endswith("\n") else "\n\n") + text
                        new_message = False
                        accumulated.append(text)
                        yield {"type": "delta", "text": text}
                elif inner.get("type") == "message_start":
                    new_message = True
            elif ev_type == "assistant":
                for block in (ev.get("message") or {}).get("content") or []:
                    if isinstance(block, dict) and block.get("type") == "tool_use":
                        name = str(block.get("name", ""))
                        yield {"type": "tool", "name": name, "label": describe_tool(name, block.get("input") or {})}
            elif ev_type == "result":
                sid = ev.get("session_id") or sid
                final_text = str(ev.get("result") or "") or "".join(accumulated)
                finished = True
                if ev.get("is_error"):
                    yield {"type": "error", "message": _friendly_error(final_text or "claude returned an error"),
                           "session_id": sid, "cwd": cwd}
                else:
                    denials = [
                        {
                            "tool": str(d.get("tool_name", "")),
                            "label": describe_tool(str(d.get("tool_name", "")), d.get("tool_input") or {}),
                        }
                        for d in ev.get("permission_denials") or []
                        if isinstance(d, dict)
                    ]
                    yield {
                        "type": "done", "text": final_text, "session_id": sid, "agent": self.id, "cwd": cwd,
                        "denials": denials, "duration_ms": ev.get("duration_ms"), "num_turns": ev.get("num_turns"),
                    }
                break

        rc = proc.wait()
        if run.cancelled:
            yield {"type": "cancelled", "session_id": sid, "cwd": cwd}
        elif not finished:
            err = run.stderr_text()
            yield {"type": "error", "message": _friendly_error(err or f"claude exited with code {rc}"),
                   "session_id": sid, "cwd": cwd}

    # ── History ─────────────────────────────────────────────────────────────
    def history(self, session_id: str, cwd: Optional[str] = None, limit: int = 60) -> Optional[List[Turn]]:
        """User/assistant text turns of a Claude Code session (None if the transcript is gone)."""
        if not SESSION_ID_RE.fullmatch(session_id or ""):
            return None
        matches = list((Path.home() / ".claude" / "projects").glob(f"*/{session_id}.jsonl"))
        if not matches:
            return None
        turns: List[Turn] = []
        try:
            with open(matches[0], encoding="utf-8") as fh:
                for raw in fh:
                    try:
                        ev = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    kind = ev.get("type")
                    if kind not in ("user", "assistant") or ev.get("isMeta") or ev.get("isSidechain"):
                        continue
                    content = (ev.get("message") or {}).get("content")
                    if kind == "user":
                        if isinstance(content, list):
                            if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
                                continue
                            text = "\n".join(
                                b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"
                            )
                        else:
                            text = str(content or "")
                        text = text.strip()
                        if text and not text.startswith("<"):  # skip command/system wrappers
                            turns.append(("user", text))
                    else:
                        texts = [b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text"]
                        text = "\n\n".join(t for t in texts if t.strip()).strip()
                        if not text:
                            continue
                        if turns and turns[-1][0] == "assistant":
                            turns[-1] = ("assistant", turns[-1][1] + "\n\n" + text)
                        else:
                            turns.append(("assistant", text))
        except OSError:
            return None
        return turns[-limit:]
