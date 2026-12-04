"""Plain one-shot CLIs (no streaming, no sessions) — e.g. Codex."""

from __future__ import annotations

from typing import Any, Dict, Iterator, List, Optional

from .base import Connector, Event, Running, working_dir


class GenericConnector(Connector):
    run_args: List[str] = []

    def stream(self, prompt: str, session_id: Optional[str], settings: Dict[str, Any]) -> Iterator[Event]:
        binary = self.resolved_binary
        if not binary:
            yield from self.missing()
            return
        cwd = working_dir(settings)
        yield {"type": "status", "status": "thinking"}
        with Running([binary, *self.run_args, prompt], cwd, str(settings.get("request_id") or "")) as run:
            assert run.proc.stdout is not None
            text = run.proc.stdout.read().strip()
            rc = run.proc.wait()
            if run.cancelled:
                yield {"type": "cancelled", "session_id": session_id, "cwd": cwd}
                return
            if rc != 0:
                yield {"type": "error", "message": run.stderr_text() or f"{self.binary} exited with code {rc}"}
                return
        yield {"type": "status", "status": "streaming"}
        yield {"type": "delta", "text": text}
        yield {"type": "done", "text": text, "session_id": session_id, "agent": self.id, "cwd": cwd}


class CodexConnector(GenericConnector):
    id = "codex"
    name = "Codex"
    binary = "codex"
    role = "Codex agent"
    description = "Session with OpenAI Codex CLI"
    run_args = ["exec"]
