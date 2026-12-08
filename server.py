#!/usr/bin/env python3
"""Generic local HTTP/NDJSON API daemon for the floating AI chat."""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Iterator, Optional
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402
import connectors  # noqa: E402
from jobs import Jobs  # noqa: E402
from providers import (  # noqa: E402
    DEFAULT_AGENT_ID,
    cancel_request,
    list_agents,
    list_engines,
    session_history,
    stream_agent_message,
)

HOST = os.environ.get("AI_CHAT_HOST", "127.0.0.1")
PORT = int(os.environ.get("AI_CHAT_PORT", "17890"))

CHAT_KEYS = ("engine", "cwd")
LOG_FILE = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "criolle-pill" / "server.log"
LOG_MAX_BYTES = 1_000_000


def setup_logging() -> logging.Logger:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    try:
        if LOG_FILE.stat().st_size > LOG_MAX_BYTES:  # keep only the recent half
            tail = LOG_FILE.read_bytes()[-LOG_MAX_BYTES // 2:]
            LOG_FILE.write_bytes(tail)
    except FileNotFoundError:
        pass
    logger = logging.getLogger("criolle-pill")
    logger.setLevel(logging.INFO)
    handler = logging.handlers.RotatingFileHandler(LOG_FILE, maxBytes=LOG_MAX_BYTES, backupCount=1, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    return logger


log = setup_logging()


def engine_settings(engine_id: str, data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    conn = connectors.get(engine_id)
    data = data or config.load()
    values = dict(conn.defaults)
    values.update({k: v for k, v in (data.get(conn.id) or {}).items() if k in conn.settings_keys})
    return values


def load_settings() -> Dict[str, Any]:
    """{"engine", "cwd", "engines": {id: {model, effort, …}}} for the selectable engines."""
    data = config.load()
    chat = dict(data.get("chat") or {})
    if chat.get("engine") not in connectors.BY_ID:
        chat["engine"] = DEFAULT_AGENT_ID
    chat["engines"] = {c.id: engine_settings(c.id, data) for c in connectors.CONNECTORS if c.selectable}
    return chat


def chat_settings(engine_id: str) -> Dict[str, Any]:
    """Flat settings for one run: shared chat values + that engine's own."""
    data = config.load()
    settings = {"cwd": (data.get("chat") or {}).get("cwd")}
    settings.update(engine_settings(engine_id, data))
    return settings


def system_prompt(background: bool = False) -> str:
    parts = config.guidelines()
    text = parts.get("all") or ""
    if background and parts.get("background"):
        text = f"{text}\n\n{parts['background']}".strip()
    return text


JOBS = Jobs(stream_agent_message, chat_settings, log)
RECENT_JOB_SECONDS = 30 * 60


def jobs_context() -> str:
    """What the main chat should know about background tasks (empty if nothing relevant)."""
    now = time.time()
    lines = []
    for job in JOBS.list():
        status = job.get("status")
        if status == "running":
            mins = int((now - (job.get("started") or now)) // 60)
            doing = f", currently: {job['activity']}" if job.get("activity") else ""
            lines.append(f"- RUNNING ({mins} min{doing}): {job.get('prompt', '')[:200]}")
        elif (job.get("finished") or 0) > now - RECENT_JOB_SECONDS:
            result = " ".join((job.get("text") or job.get("error") or "").split())[:600]
            lines.append(f"- {str(status).upper()}: {job.get('prompt', '')[:200]}\n  Result: {result}")
    if not lines:
        return ""
    return (
        "Background tasks started from this pill (separate read-only sessions; you can't control "
        "them, but you know their state; the user can stop them in ⚙):\n" + "\n".join(lines)
    )


def save_settings(new_values: Dict[str, Any]) -> Dict[str, Any]:
    """Chat keys go to "chat"; model/effort/… go to the engine named in `for_engine`
    (or the one being selected, or the current one)."""
    chat = {k: new_values[k] for k in CHAT_KEYS if k in new_values}
    if "engine" in chat and chat["engine"] not in connectors.BY_ID:
        chat.pop("engine")
    if chat:
        config.update("chat", chat)
    target = str(new_values.get("for_engine") or chat.get("engine") or config.section("chat").get("engine") or "")
    conn = connectors.get(target)
    own = {k: new_values[k] for k in conn.settings_keys if k in new_values}
    if own:
        config.update(conn.id, own)
    return load_settings()


def trigger_popup(agent: str = DEFAULT_AGENT_ID, prompt: str = "") -> bool:
    launcher = Path(__file__).resolve().parents[2] / "scripts" / "ai-chat-popup"
    if launcher.is_file():  # dotfiles checkout
        args = [str(launcher), "--no-daemon"]
    else:  # installed from the .deb
        installed = shutil.which("criolle-pill")
        if not installed:
            return False
        args = [installed]
    env = os.environ.copy()
    if agent:
        args.extend(["--agent", agent])
    if prompt:
        args.extend(["--prompt", prompt])
    subprocess.Popen(
        args,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return True


HEARTBEAT_SECONDS = 20
_END = object()


def _with_heartbeat(events: Iterator[Dict[str, Any]]) -> Iterator[Dict[str, Any]]:
    """Yield the agent's events, plus {"type": "ping"} after every 20 s of silence.

    A long foreground command (a deploy wait, a build) can keep the CLI quiet for
    minutes; the ping keeps the client's read timeout meaningful and lets us notice a
    client that went away. The agent runs in its own thread to make that possible.
    """
    q: "queue.Queue[Any]" = queue.Queue()

    def produce() -> None:
        try:
            for ev in events:
                q.put(ev)
        except Exception as exc:  # surfaced to the client as an error event
            q.put(exc)
        finally:
            q.put(_END)

    threading.Thread(target=produce, daemon=True).start()
    while True:
        try:
            item = q.get(timeout=HEARTBEAT_SECONDS)
        except queue.Empty:
            yield {"type": "ping"}
            continue
        if item is _END:
            return
        if isinstance(item, Exception):
            raise item
        yield item


class ChatHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(self, code: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        url = urlparse(self.path)
        path = url.path
        query = {k: v[-1] for k, v in parse_qs(url.query).items()}
        if path == "/health":
            self._send_json(200, {"ok": True, "default_agent": DEFAULT_AGENT_ID, "pid": os.getpid()})
        elif path == "/agents":
            self._send_json(200, {"default": DEFAULT_AGENT_ID, "agents": list_agents()})
        elif path == "/settings":
            self._send_json(200, load_settings())
        elif path == "/engines":
            self._send_json(200, {"default": DEFAULT_AGENT_ID, "engines": list_engines()})
        elif path == "/jobs":
            self._send_json(200, {"jobs": JOBS.list()})
        elif path == "/history":
            turns = session_history(query.get("engine") or DEFAULT_AGENT_ID, query.get("session") or "",
                                    query.get("cwd") or None)
            self._send_json(200 if turns is not None else 404, {"turns": turns})
        else:
            self._send_json(404, {"error": "not_found"})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        body = self._read_json()

        if path == "/settings":
            updated = save_settings(body)
            self._send_json(200, updated)
            return

        if path == "/jobs":
            prompt = str(body.get("prompt") or "").strip()
            if not prompt:
                self._send_json(400, {"error": "empty_prompt"})
                return
            engine = str(body.get("engine") or config.section("chat").get("engine") or DEFAULT_AGENT_ID)
            try:
                job = JOBS.start(engine, prompt, system_prompt(background=True))
            except RuntimeError as exc:
                self._send_json(429, {"error": str(exc)})
                return
            self._send_json(200, {"job": job})
            return

        if path == "/jobs/delete":
            ids = JOBS.finished_ids() if body.get("finished") else [str(i) for i in body.get("ids") or []]
            self._send_json(200, {"removed": JOBS.delete(ids, cancel_request)})
            return

        if path == "/jobs/cancel":
            self._send_json(200, {"ok": JOBS.cancel(str(body.get("id") or ""), cancel_request)})
            return

        if path == "/cancel":
            request_id = str(body.get("request_id") or "")
            self._send_json(200, {"ok": cancel_request(request_id)})
            return

        if path == "/open":
            agent = str(body.get("agent") or DEFAULT_AGENT_ID)
            prompt = str(body.get("prompt") or "")
            ok = trigger_popup(agent=agent, prompt=prompt)
            self._send_json(200 if ok else 500, {"ok": ok, "agent": agent})
            return

        if path == "/chat":
            message = str(body.get("message") or "").strip()
            if not message:
                self._send_json(400, {"error": "empty_message"})
                return
            agent_id = str(body.get("agent") or DEFAULT_AGENT_ID)
            session_id = body.get("session_id")
            if session_id is not None:
                session_id = str(session_id) or None
            settings = chat_settings(agent_id)
            settings["system_prompt"] = system_prompt()
            settings["context"] = jobs_context()
            if isinstance(body.get("settings"), dict):
                settings.update(body["settings"])
            settings["request_id"] = str(body.get("request_id") or "")

            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()

            rid = settings["request_id"] or "-"
            log.info("chat start request=%s agent=%s session=%s cwd=%s", rid, agent_id, session_id, settings.get("cwd"))
            try:
                for event in _with_heartbeat(stream_agent_message(agent_id, message, session_id, settings)):
                    kind = event.get("type")
                    if kind == "error":
                        log.error("chat error request=%s: %s", rid, event.get("message"))
                    elif kind == "cancelled":
                        log.info("chat cancelled request=%s", rid)
                    elif kind == "done":
                        log.info("chat done request=%s session=%s denials=%d", rid, event.get("session_id"),
                                 len(event.get("denials") or []))
                    line = (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
                    self.wfile.write(line)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                log.info("chat client disconnected request=%s", rid)
                if settings["request_id"]:
                    cancel_request(settings["request_id"])  # don't leave the CLI working for nobody
            except Exception as exc:
                log.exception("chat crashed request=%s", rid)
                err_line = (
                    json.dumps({"type": "error", "message": str(exc)}, ensure_ascii=False) + "\n"
                ).encode("utf-8")
                try:
                    self.wfile.write(err_line)
                    self.wfile.flush()
                except Exception:
                    pass
            return

        self._send_json(404, {"error": "not_found"})


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), ChatHandler)
    print(f"[ai-chat-server] listening on http://{HOST}:{PORT}", flush=True)
    log.info("server listening on http://%s:%s (pid %s)", HOST, PORT, os.getpid())
    server.serve_forever()


if __name__ == "__main__":
    main()
