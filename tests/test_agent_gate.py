"""Tests for core.agent_gate: AgntID task flow, denials, fallback, task close.

The AgntID client is mocked except in test_real_proxy_down_uses_fallback.
These tests check OPERO's control flow, not the AgntID wire protocol.
"""
import asyncio
from unittest import mock

import pytest

import agntid
from core import agent_gate


class FakeClient:
    def __init__(self, enter_error=None):
        self.enter_error = enter_error
        self.exited = False

    async def __aenter__(self):
        if self.enter_error:
            raise self.enter_error
        return self

    async def __aexit__(self, *exc):
        self.exited = True
        return False


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("OPERO_LOCAL_RULES", raising=False)
    monkeypatch.delenv("AGNTID_MCP_URL", raising=False)


@pytest.fixture
def local_runner():
    with mock.patch.dict(agent_gate.ROUTED_TOOLS, {
        "web_search": mock.Mock(return_value="search results"),
        "gmail": mock.Mock(return_value="sent"),
    }):
        yield agent_gate.ROUTED_TOOLS


@pytest.fixture
def proxy():
    """Mock a reachable AgntID proxy. Yields the wrapped client's call mock."""
    client = FakeClient()
    wrapped = mock.Mock()
    wrapped.call_tool_async = mock.AsyncMock(return_value={"answer": "ok"})
    close = mock.AsyncMock()
    with mock.patch("agntid.AgntidMCPClient", return_value=client), \
         mock.patch("agntid.create_task", return_value="task-1"), \
         mock.patch("agntid.send_task_open_checked", mock.AsyncMock(return_value=(True, "ok"))), \
         mock.patch("agntid.wrap_client", return_value=wrapped), \
         mock.patch("agntid.task.send_task_close", close):
        yield wrapped.call_tool_async, close, client


def run(coro):
    return asyncio.run(coro)


def test_proxy_down_fallback_runs_read_only_tool(local_runner):
    with mock.patch("agntid.AgntidMCPClient", return_value=FakeClient(ConnectionError("down"))):
        out = run(agent_gate.run_routed("web_search", {"query": "x"}, "find x"))
    assert out.ok and out.source == "fallback"
    local_runner["web_search"].assert_called_once()


def test_proxy_down_fallback_denies_gmail_send(local_runner):
    with mock.patch("agntid.AgntidMCPClient", return_value=FakeClient(ConnectionError("down"))):
        out = run(agent_gate.run_routed("gmail", {"action": "send"}, "email bob"))
    assert not out.ok and out.source == "denied"
    local_runner["gmail"].assert_not_called()


def test_proxy_down_fail_closed_mode_denies_everything(monkeypatch, local_runner):
    monkeypatch.setenv("OPERO_LOCAL_RULES", "off")
    with mock.patch("agntid.AgntidMCPClient", return_value=FakeClient(ConnectionError("down"))):
        out = run(agent_gate.run_routed("web_search", {"query": "x"}, "find x"))
    assert out.source == "denied"
    local_runner["web_search"].assert_not_called()


def test_denial_stops_tool(proxy, local_runner):
    call, close, _ = proxy
    call.return_value = agntid.DenialResult("policy: gmail send not allowed", tool_name="gmail")
    out = run(agent_gate.run_routed("gmail", {"action": "send"}, "email bob"))
    assert out.source == "denied"
    assert "policy" in out.text
    local_runner["gmail"].assert_not_called()
    close.assert_awaited_once_with(mock.ANY, "task-1")


def test_local_rules_do_not_decide_while_proxy_is_up(proxy, local_runner):
    call, _, _ = proxy
    call.return_value = "message sent"
    out = run(agent_gate.run_routed("gmail", {"action": "send"}, "email bob"))
    assert out.ok and out.source == "agntid"
    call.assert_awaited_once()
    local_runner["gmail"].assert_not_called()


def test_task_closed_when_call_raises(proxy):
    call, close, client = proxy
    call.side_effect = RuntimeError("boom")
    out = run(agent_gate.run_routed("web_search", {"query": "x"}, "find x"))
    assert out.source == "error"
    close.assert_awaited_once_with(mock.ANY, "task-1")
    assert client.exited


def test_rejected_task_open_is_denied(proxy):
    call, _, _ = proxy
    with mock.patch("agntid.send_task_open_checked", mock.AsyncMock(return_value=(False, "no intent"))):
        out = run(agent_gate.run_routed("web_search", {"query": "x"}, "find x"))
    assert out.source == "denied"
    call.assert_not_called()


def test_real_proxy_down_uses_fallback(monkeypatch, local_runner):
    # Real SDK, nothing listening on port 9: connection must fail into fallback.
    monkeypatch.setenv("AGNTID_MCP_URL", "http://127.0.0.1:9/mcp")
    out = run(agent_gate.run_routed("gmail", {"action": "send"}, "email bob"))
    assert out.source == "denied"
    out = run(agent_gate.run_routed("web_search", {"query": "x"}, "find x"))
    assert out.source == "fallback"
