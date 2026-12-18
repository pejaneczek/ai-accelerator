"""Offline test helpers: a fake Anthropic client that replays scripted responses."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import pytest

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"


def text(t: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=t)


def tool_use(name: str, input: dict, id: str = "tu_1") -> SimpleNamespace:
    return SimpleNamespace(type="tool_use", name=name, input=input, id=id)


def resp(*content, stop_reason: str = "end_turn") -> SimpleNamespace:
    return SimpleNamespace(content=list(content), stop_reason=stop_reason,
                           usage=SimpleNamespace(input_tokens=10, output_tokens=5))


class ScriptedMessages:
    """`create` returns the next scripted response, or calls a responder(kwargs) function."""

    def __init__(self, script: list | Callable[[dict], Any]):
        self.script = script
        self.calls: list[dict] = []
        self._lock = threading.Lock()

    def create(self, **kwargs):
        with self._lock:
            self.calls.append({**kwargs, "messages": list(kwargs["messages"])})
            if callable(self.script):
                return self.script(kwargs)
            return self.script.pop(0)


class FakeClient:
    def __init__(self, agent_script=None, judge_script=None):
        self.beta = SimpleNamespace(messages=ScriptedMessages(agent_script or []))
        self.messages = ScriptedMessages(judge_script or [])


def judge_response(scores: dict[str, int]) -> SimpleNamespace:
    body = {"criteria": [{"id": k, "rationale": "ok", "score": v} for k, v in scores.items()]}
    return resp(SimpleNamespace(type="thinking", thinking=""), text(json.dumps(body)))


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch, tmp_path):
    """Clear ACCEL_* overrides and send every audit log to a temp file, never into the repo."""
    import os
    for k in list(os.environ):
        if k.startswith("ACCEL_") or k in ("NW_REFUND_API_TOKEN", "REVIEW_API_TOKEN"):
            monkeypatch.delenv(k)
    audit = tmp_path / "audit" / "audit.jsonl"
    for prefix in ("ACCEL_AGENT", "ACCEL_MCP", "ACCEL_EVAL"):
        monkeypatch.setenv(f"{prefix}__AUDIT__PATH", str(audit))
    return audit


@pytest.fixture
def audit_file(isolated_env):
    return isolated_env


@pytest.fixture
def no_accel_env(isolated_env):
    return isolated_env
