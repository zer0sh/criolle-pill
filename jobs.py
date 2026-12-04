"""Background tasks: one-shot, read-only agent runs that don't block the chat.

Each job is a separate session of an engine (claude --permission-mode plan,
opencode --agent plan). The list survives backend restarts in
~/.cache/criolle-pill/jobs.json (running ones come back as "interrupted").
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional

JOBS_FILE = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "criolle-pill" / "jobs.json"
MAX_RUNNING = 3
KEEP = 20
TEXT_LIMIT = 40_000

StreamFn = Callable[[str, str, Optional[str], Dict[str, Any]], Iterator[Dict[str, Any]]]


class Jobs:
    def __init__(self, stream: StreamFn, settings_for: Callable[[str], Dict[str, Any]], log: Any) -> None:
        self._stream = stream
        self._settings_for = settings_for
        self._log = log
        self._lock = threading.Lock()
        self._items: Dict[str, Dict[str, Any]] = {}
        self._load()

    # ── persistence ──────────────────────────────────────────────────────
    def _load(self) -> None:
        try:
            data = json.loads(JOBS_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for job in data if isinstance(data, list) else []:
            if isinstance(job, dict) and job.get("id"):
                if job.get("status") == "running":
                    job["status"] = "interrupted"  # the backend died under it
                self._items[job["id"]] = job

    def _save(self) -> None:
        jobs = sorted(self._items.values(), key=lambda j: j.get("started", 0))[-KEEP:]
        self._items = {j["id"]: j for j in jobs}
        try:
            JOBS_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = JOBS_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(jobs, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, JOBS_FILE)
        except OSError:
            pass

    # ── API ──────────────────────────────────────────────────────────────
    def list(self) -> List[Dict[str, Any]]:
        with self._lock:
            return sorted((dict(j) for j in self._items.values()), key=lambda j: j.get("started", 0), reverse=True)

    def start(self, engine: str, prompt: str, system_prompt: str) -> Dict[str, Any]:
        with self._lock:
            running = sum(1 for j in self._items.values() if j.get("status") == "running")
            if running >= MAX_RUNNING:
                raise RuntimeError(f"Already {running} background tasks running (max {MAX_RUNNING}).")
            title = " ".join(prompt.split())
            job = {
                "id": uuid.uuid4().hex[:12], "engine": engine, "prompt": prompt,
                "title": title if len(title) <= 60 else title[:59] + "…",
                "status": "running", "started": time.time(), "finished": None,
                "session_id": None, "cwd": None, "text": "", "error": "", "tools": 0, "duration_ms": None,
            }
            self._items[job["id"]] = job
            self._save()
        settings = self._settings_for(engine)
        settings.update(background=True, system_prompt=system_prompt, request_id=f"job-{job['id']}")
        threading.Thread(target=self._run, args=(job["id"], prompt, settings), daemon=True).start()
        self._log.info("job start id=%s engine=%s", job["id"], engine)
        return dict(job)

    def cancel(self, job_id: str, cancel_request: Callable[[str], bool]) -> bool:
        return cancel_request(f"job-{job_id}")

    def delete(self, ids: List[str], cancel_request: Callable[[str], bool]) -> int:
        """Forget tasks (a running one is stopped first). Returns how many were removed."""
        removed = 0
        for job_id in ids:
            with self._lock:
                job = self._items.get(job_id)
            if job is None:
                continue
            if job.get("status") == "running":
                cancel_request(f"job-{job_id}")
            with self._lock:
                if self._items.pop(job_id, None) is not None:
                    removed += 1
        if removed:
            with self._lock:
                self._save()
        return removed

    def finished_ids(self) -> List[str]:
        with self._lock:
            return [j["id"] for j in self._items.values() if j.get("status") != "running"]

    # ── worker ───────────────────────────────────────────────────────────
    def _update(self, job_id: str, **values: Any) -> None:
        with self._lock:
            if job_id in self._items:
                self._items[job_id].update(values)

    def _run(self, job_id: str, prompt: str, settings: Dict[str, Any]) -> None:
        engine = self._items[job_id]["engine"]
        acc: List[str] = []
        tools = 0
        final: Dict[str, Any] = {"status": "error", "error": "The task ended unexpectedly."}
        started = time.monotonic()
        try:
            for ev in self._stream(engine, prompt, None, settings):
                kind = ev.get("type")
                if ev.get("session_id"):
                    self._update(job_id, session_id=ev["session_id"], cwd=ev.get("cwd"))
                if kind == "delta":
                    acc.append(ev.get("text") or "")
                elif kind == "tool":
                    tools += 1
                    self._update(job_id, tools=tools, activity=ev.get("label") or "")
                elif kind == "done":
                    final = {"status": "done", "text": "".join(acc) or ev.get("text") or "",
                             "duration_ms": ev.get("duration_ms")}
                elif kind == "error":
                    final = {"status": "error", "error": ev.get("message") or "Unknown error"}
                elif kind == "cancelled":
                    final = {"status": "cancelled", "text": "".join(acc)}
        except Exception as exc:  # noqa: BLE001
            self._log.exception("job crashed id=%s", job_id)
            final = {"status": "error", "error": str(exc)}
        final.setdefault("duration_ms", int((time.monotonic() - started) * 1000))
        if len(final.get("text") or "") > TEXT_LIMIT:
            final["text"] = final["text"][:TEXT_LIMIT] + "\n\n… (truncated — resume the session for the rest)"
        with self._lock:
            if job_id in self._items:  # may have been deleted meanwhile
                self._items[job_id].update(final, finished=time.time(), tools=tools, activity="")
                self._save()
        self._log.info("job %s id=%s", final["status"], job_id)
