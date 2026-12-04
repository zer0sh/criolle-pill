"""Antigravity (agy) connectors — kept for the Quickshell frontend; not in the pill's engine list."""

from __future__ import annotations

import json
from typing import Any, Dict, Iterator, List, Optional

from .base import Connector, Event, Running, working_dir


class AgyConnector(Connector):
    id = "agy"
    name = "Antigravity"
    binary = "agy"
    role = "Direct agy agent"
    description = "Direct session with Antigravity CLI"
    resume_template = "agy --conversation {id}"
    settings_keys = ("mode", "effort")
    defaults = {"mode": "auto", "effort": "medium"}

    def stream(self, prompt: str, session_id: Optional[str], settings: Dict[str, Any]) -> Iterator[Event]:
        binary = self.resolved_binary
        if not binary:
            yield from self.missing()
            return
        mode = str(settings.get("mode") or "auto")
        if mode not in ("auto", "plan", "accept-edits"):
            mode = "auto"
        effort = str(settings.get("effort") or "medium")
        if effort not in ("low", "medium", "high"):
            effort = "medium"
        cwd = working_dir(settings)
        cmd = [binary, "-p", prompt, "--output-format", "stream-json", "--mode", mode, "--effort", effort]
        if session_id:
            cmd.extend(["--conversation", session_id])

        yield {"type": "status", "status": "thinking"}
        with Running(cmd, cwd, str(settings.get("request_id") or "")) as run:
            yield from self._read(run, session_id, cwd)

    def _read(self, run: Running, session_id: Optional[str], cwd: str) -> Iterator[Event]:
        proc = run.proc
        conv_id = session_id
        accumulated: List[str] = []
        sent_streaming = False
        finished = False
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
                if su.get("step_type") == "agent_response":
                    delta = su.get("text_delta")
                    if delta:
                        if not sent_streaming:
                            sent_streaming = True
                            yield {"type": "status", "status": "streaming"}
                        accumulated.append(delta)
                        yield {"type": "delta", "text": delta}
            elif ev_type == "result":
                res = ev.get("result") or {}
                conv_id = res.get("conversation_id") or conv_id
                final_text = res.get("response") or "".join(accumulated)
                status = res.get("status", "SUCCESS")
                finished = True
                if status != "SUCCESS" and not final_text:
                    yield {"type": "error", "message": f"agy finished with status {status}", "cwd": cwd}
                else:
                    yield {"type": "done", "text": final_text, "session_id": conv_id, "agent": self.id, "cwd": cwd}
                break

        rc = proc.wait()
        if run.cancelled:
            yield {"type": "cancelled", "session_id": conv_id, "cwd": cwd}
        elif not finished:
            yield {"type": "error", "message": run.stderr_text() or f"agy exited with code {rc}", "cwd": cwd}


class OrchestratorConnector(AgyConnector):
    id = "orchestrator"
    name = "Maestro"
    role = "Main orchestrator"
    description = "Main coordination and general chat session (agy)"
    is_primary = True
