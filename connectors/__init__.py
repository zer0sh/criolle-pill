"""Engine connectors — one file per CLI. Add a new engine by writing a Connector
subclass in its own module and listing it in CONNECTORS."""

from __future__ import annotations

from typing import Dict, List

from .agy import AgyConnector, OrchestratorConnector
from .base import Connector, cancel_request
from .claude import ClaudeConnector
from .generic import CodexConnector
from .ollama import OllamaConnector
from .opencode import OpenCodeConnector

CONNECTORS: List[Connector] = [
    ClaudeConnector(),
    OpenCodeConnector(),
    OllamaConnector(),
    OrchestratorConnector(),
    AgyConnector(),
    CodexConnector(),
]
BY_ID: Dict[str, Connector] = {c.id: c for c in CONNECTORS}
DEFAULT_ID = "claude"


def get(engine_id: str) -> Connector:
    return BY_ID.get(engine_id) or BY_ID[DEFAULT_ID]


__all__ = ["BY_ID", "CONNECTORS", "Connector", "DEFAULT_ID", "cancel_request", "get"]
