import pytest
"""The whatsapp tool talks to the bridge; sends report done only when the bridge accepted them."""
from unittest import mock

import requests

from actions import whatsapp_chat as wc


class Resp:
    def __init__(self, status, data):
        self.status_code = status
        self._data = data

    def json(self):
        return self._data


@pytest.fixture
def confirm_screen():
    """Bind the on-screen confirmation with a fake screen, and unbind it afterwards."""
    from core import confirm
    shown = []
    confirm.bind(lambda title, detail: shown.append((title, detail)), lambda: None)
    yield shown
    confirm._show_cb = None
    confirm._hide_cb = None
    confirm._pending = None


def test_send_waits_for_confirmation_then_reports_done(confirm_screen):
    from core import confirm
    with mock.patch.object(wc.requests, "request", return_value=Resp(200, {"ok": True, "chat": "Maa", "messageId": "m1"})) as req:
        out = wc.whatsapp({"action": "send", "to": "Maa", "text": "hi"})
        assert "CONFIRMATION_PENDING" in out
        assert confirm_screen and confirm_screen[0][0] == "Send WhatsApp message"
        req.assert_not_called()  # nothing is sent before the user confirms
        result = confirm._pending.run()  # what the CONFIRM button runs
    assert req.call_count == 1
    assert result.startswith("status=done action=whatsapp")


def test_send_is_refused_when_no_confirmation_screen_is_connected():
    with mock.patch.object(wc.requests, "request") as req:
        out = wc.whatsapp({"action": "send", "to": "Maa", "text": "hi"})
    req.assert_not_called()
    assert "cannot confirm" in out


def test_send_reports_failed_when_bridge_rejects(confirm_screen):
    from core import confirm
    with mock.patch.object(wc.requests, "request", return_value=Resp(404, {"error": 'No chat named "x"'})):
        wc.whatsapp({"action": "send", "to": "x", "text": "hi"})
        result = confirm._pending.run()
    assert result.startswith("status=failed action=whatsapp")


def test_bridge_down_is_a_plain_failure():
    with mock.patch.object(wc.requests, "request", side_effect=requests.ConnectionError("no")),          mock.patch.object(wc, "_ensure_bridge", return_value=False):
        out = wc.whatsapp({"action": "list"})
    assert "could not be started" in out and out.startswith("status=failed")


def test_bridge_down_is_started_and_the_call_retried():
    ok = Resp(200, {"chats": []})
    with mock.patch.object(wc.requests, "request", side_effect=[requests.ConnectionError("no"), ok]) as req,          mock.patch.object(wc, "_ensure_bridge", return_value=True) as ensure:
        out = wc.whatsapp({"action": "list"})
    ensure.assert_called_once()
    assert req.call_count == 2
    assert "No WhatsApp chats" in out


def test_read_lists_messages():
    data = {"chat": "Ravi", "messages": [{"fromMe": True, "body": "ok"}, {"fromMe": False, "body": "see you"}]}
    with mock.patch.object(wc.requests, "request", return_value=Resp(200, data)):
        out = wc.whatsapp({"action": "read", "chat": "Ravi"})
    assert "me: ok" in out and "Ravi: see you" in out


def test_send_without_text_asks_instead_of_sending():
    with mock.patch.object(wc.requests, "request") as req:
        out = wc.whatsapp({"action": "send", "to": "Ravi"})
    req.assert_not_called()
    assert "status=ask" in out


def test_whatsapp_results_are_untrusted_when_returned_to_model():
    from core.tool_dispatch import UNTRUSTED_TOOLS
    assert "whatsapp" in UNTRUSTED_TOOLS
