"""End-to-end through the real ToolDispatcher.execute_tool, with a fake UI.

Covers: a plugin tool runs, an unknown tool says so, and an AgntID denial is
reported as our own message, not wrapped as outside content.
"""
import asyncio
from types import SimpleNamespace as NS

import pytest

from core.tool_dispatch import ToolDispatcher


class FakeUI:
    muted = False
    current_file = None

    def __init__(self):
        self.lines = []

    def set_state(self, s):
        pass

    def write_log(self, s):
        self.lines.append(s)

    def show_content(self, *a):
        pass


@pytest.fixture(scope="module")
def dispatcher():
    return ToolDispatcher(FakeUI())


def _call(dispatcher, name, args, ui=None):
    opero = NS(ui=ui or FakeUI(), speak=lambda *a, **k: None, speak_error=lambda *a, **k: None)
    fc = NS(id="t1", name=name, args=args)
    return asyncio.run(dispatcher.execute_tool(fc, opero)).response


def test_plugin_tool_runs(dispatcher):
    assert "14" in _call(dispatcher, "calculator", {"expression": "2+3*4"})["result"]


def test_unknown_tool_is_reported(dispatcher):
    assert _call(dispatcher, "no_such_tool", {})["result"] == "Unknown tool: no_such_tool"


def test_agntid_denial_is_not_wrapped_as_outside_content(dispatcher, monkeypatch):
    monkeypatch.setenv("AGNTID_MCP_URL", "http://127.0.0.1:9/mcp")  # nothing listens here
    response = _call(dispatcher, "gmail", {"action": "send", "to": "a@b.c", "subject": "s", "body": "b"})
    assert response["source"] == "denied"
    assert "<<<UNTRUSTED" not in response["result"]
    assert "AgntID is unreachable" in response["result"]
