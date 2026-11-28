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


def test_send_reports_done_only_when_bridge_accepts():
    with mock.patch.object(wc.requests, "request", return_value=Resp(200, {"ok": True, "chat": "Ravi", "messageId": "m1"})):
        out = wc.whatsapp({"action": "send", "to": "Ravi", "text": "hi"})
    assert out.startswith("status=done action=whatsapp")


def test_send_reports_failed_when_bridge_rejects():
    with mock.patch.object(wc.requests, "request", return_value=Resp(404, {"error": 'No chat matches "x"'})):
        out = wc.whatsapp({"action": "send", "to": "x", "text": "hi"})
    assert out.startswith("status=failed action=whatsapp")


def test_bridge_down_is_a_plain_failure():
    with mock.patch.object(wc.requests, "request", side_effect=requests.ConnectionError("no")):
        out = wc.whatsapp({"action": "list"})
    assert "not running" in out and out.startswith("status=failed")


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
