#!/usr/bin/env python3
"""Lightweight CLI client for the generic ai-chat API (auto-starts daemon)."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE_URL = os.environ.get("AI_CHAT_URL", "http://127.0.0.1:17890")
SERVER_PATH = Path(__file__).resolve().parent / "server.py"


def ensure_server(timeout: float = 4.0) -> None:
    try:
        with urllib.request.urlopen(f"{BASE_URL}/health", timeout=0.6) as resp:
            if resp.status == 200:
                return
    except Exception:
        pass

    log_file = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "criolle-pill" / "server.log"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with open(log_file, "ab") as out:  # crashes before logging is set up land here too
        subprocess.Popen(
            [sys.executable, str(SERVER_PATH)],
            stdout=out,
            stderr=out,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{BASE_URL}/health", timeout=0.4) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.1)


def main() -> int:
    parser = argparse.ArgumentParser(description="AI Chat API CLI client")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("agents")
    sub.add_parser("settings")

    p_set = sub.add_parser("set-settings")
    p_set.add_argument("--json", required=True)

    p_send = sub.add_parser("send")
    p_send.add_argument("--agent", default="orchestrator")
    p_send.add_argument("--session-id", default="")
    p_send.add_argument("--message", required=True)

    args = parser.parse_args()
    ensure_server()

    if args.cmd == "agents":
        with urllib.request.urlopen(f"{BASE_URL}/agents", timeout=3) as resp:
            sys.stdout.write(resp.read().decode("utf-8") + "\n")
        return 0

    if args.cmd == "settings":
        with urllib.request.urlopen(f"{BASE_URL}/settings", timeout=3) as resp:
            sys.stdout.write(resp.read().decode("utf-8") + "\n")
        return 0

    if args.cmd == "set-settings":
        req = urllib.request.Request(
            f"{BASE_URL}/settings",
            data=args.json.encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=3) as resp:
            sys.stdout.write(resp.read().decode("utf-8") + "\n")
        return 0

    if args.cmd == "send":
        payload = {
            "agent": args.agent,
            "message": args.message,
            "session_id": args.session_id or None,
        }
        req = urllib.request.Request(
            f"{BASE_URL}/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=300) as resp:
                for raw_line in resp:
                    line = raw_line.decode("utf-8").strip()
                    if line and line != '{"type": "ping"}':  # backend keepalive, not for consumers
                        print(line, flush=True)
        except urllib.error.URLError as exc:
            print(json.dumps({"type": "error", "message": str(exc)}), flush=True)
            return 1
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
