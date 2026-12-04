"""Thin facade over the engine connectors (see connectors/, one file per CLI)."""

from __future__ import annotations

from typing import Any, Dict, Iterator, List, Optional

import connectors
from connectors import cancel_request  # noqa: F401  (re-exported for server.py)

DEFAULT_AGENT_ID = connectors.DEFAULT_ID


def list_agents() -> List[Dict[str, Any]]:
    return [c.to_dict() for c in connectors.CONNECTORS]


def list_engines() -> List[Dict[str, Any]]:
    """Engines offered in the window's selector, with their models."""
    return [c.to_dict(with_models=True) for c in connectors.CONNECTORS if c.selectable]


def stream_agent_message(
    agent_id: str,
    prompt: str,
    session_id: Optional[str] = None,
    settings: Optional[Dict[str, Any]] = None,
) -> Iterator[Dict[str, Any]]:
    yield from connectors.get(agent_id).stream(prompt, session_id, settings or {})


def session_history(agent_id: str, session_id: str, cwd: Optional[str] = None) -> Optional[List[List[str]]]:
    turns = connectors.get(agent_id).history(session_id, cwd)
    return None if turns is None else [list(t) for t in turns]
