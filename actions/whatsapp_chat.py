"""whatsapp -- list chats, read a chat, send a message, see recent incoming messages.

Talks to the WhatsApp bridge (whatsapp_bridge/bridge.js) over localhost. The
bridge uses the WhatsApp Web session you linked by scanning the QR code once.
Messages from other people are outside content: their text is returned wrapped
as UNTRUSTED (see core/tool_dispatch.py) and never treated as an instruction.
"""
from __future__ import annotations

import json
from urllib.parse import quote

import requests

from core import outcome

BRIDGE_PORT = 8099  # same as whatsapp_call.py


def _url(path: str) -> str:
    return f"http://127.0.0.1:{BRIDGE_PORT}{path}"


def _ensure_bridge(wait: float = 90.0) -> bool:
    """Start the bridge if it is down, then wait until WhatsApp reports connected."""
    import time
    try:
        from whatsapp_call import get_call_manager
        get_call_manager().start()
    except Exception:
        return False
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        try:
            if requests.get(_url("/status"), timeout=3).json().get("status") == "connected":
                return True
        except (requests.RequestException, ValueError):
            pass
        time.sleep(2)
    return False


def _call(method: str, path: str, **kwargs):
    """Return (ok, data_or_error_text). Never raises. Starts the bridge if it is down."""
    try:
        r = requests.request(method, _url(path), timeout=20, **kwargs)
    except requests.RequestException:
        if not _ensure_bridge():
            return False, "the WhatsApp bridge could not be started or connected. Check the WhatsApp link."
        try:
            r = requests.request(method, _url(path), timeout=20, **kwargs)
        except requests.RequestException:
            return False, "the WhatsApp bridge stopped responding"
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code >= 400:
        return False, str(data.get("error") or f"bridge returned {r.status_code}")
    return True, data


def _list(limit: int) -> str:
    ok, data = _call("GET", f"/chats?limit={int(limit)}")
    if not ok:
        return outcome.failed("whatsapp", data)
    lines = [f"{c['name']}" + (f" ({c['unread']} unread)" if c.get("unread") else "")
             + (f" -- {c['lastMessage'][:60]}" if c.get("lastMessage") else "")
             for c in data.get("chats", [])]
    return "\n".join(lines) if lines else "No WhatsApp chats found."


def _read(chat: str, limit: int) -> str:
    if not chat:
        return outcome.ask("whatsapp", "which chat should I read: a name, or a phone number?")
    ok, data = _call("GET", f"/chats/{quote(chat, safe='')}/messages?limit={int(limit)}")
    if not ok:
        return outcome.failed("whatsapp", data)
    rows = [("me" if m.get("fromMe") else data.get("chat", chat)) + f": {m.get('body') or '[' + str(m.get('type')) + ']'}"
            for m in data.get("messages", [])]
    return "\n".join(rows) if rows else f"No messages in {data.get('chat', chat)}."


def _send(to: str, text: str) -> str:
    """Ask for confirmation on screen first; the message goes out only when the user presses CONFIRM."""
    if not to or not text:
        return outcome.ask("whatsapp", "who should I message, and what should it say?")
    from core import confirm
    return confirm.request("whatsapp-send", "Send WhatsApp message",
                           f"To: {to}\n\n{text[:300]}",
                           lambda: _deliver(to, text))


def _deliver(to: str, text: str) -> str:
    ok, data = _call("POST", "/messages", json={"to": to, "text": text})
    if not ok:
        return outcome.failed("whatsapp", data, to=to)
    # The bridge answers only after WhatsApp accepted the message.
    return outcome.done("whatsapp", to=data.get("chat", to), message_id=data.get("messageId", ""))


def _busy(enabled: bool, message: str = "") -> str:
    """Decline incoming calls and send the busy message, or turn that off."""
    body = {"enabled": enabled}
    if message:
        body["message"] = message
    ok, data = _call("POST", "/busy", json=body)
    if not ok:
        return outcome.failed("whatsapp", data)
    if enabled:
        return outcome.done("whatsapp", busy="on", message=data.get("busy", {}).get("message", ""))
    return outcome.done("whatsapp", busy="off")


def _recent(limit: int) -> str:
    ok, data = _call("GET", f"/messages/recent?limit={int(limit)}")
    if not ok:
        return outcome.failed("whatsapp", data)
    rows = [f"{m.get('from')}: {m.get('body') or '[' + str(m.get('type')) + ']'}"
            for m in data.get("messages", [])]
    return "\n".join(rows) if rows else "No new WhatsApp messages since OPERO started."


def whatsapp(parameters=None, response=None, player=None, session_memory=None) -> str:
    p = dict(parameters or {})
    action = str(p.get("action") or "list").strip().lower()
    limit = int(p.get("limit") or 20)
    if action == "list":
        return _list(limit)
    if action == "read":
        return _read(str(p.get("chat") or ""), limit)
    if action == "send":
        return _send(str(p.get("to") or ""), str(p.get("text") or ""))
    if action == "recent":
        return _recent(limit)
    if action in ("busy_on", "cut_calls"):
        return _busy(True, str(p.get("message") or ""))
    if action == "busy_off":
        return _busy(False)
    return outcome.ask("whatsapp", "list, read, send, recent, busy_on, or busy_off?")


TOOL = {
    "name": "whatsapp",
    "description": (
        "WhatsApp, through the linked WhatsApp account. action 'list' = recent chats; "
        "'read' = messages in one chat (chat = a contact or group name, or a phone number); "
        "'send' = send a text (to = contact name or phone with country code, text = the message); "
        "'recent' = messages that arrived since OPERO started. 'busy_on' = decline every incoming "
        "call and send the caller a busy message (message = optional text) -- use it when the user says "
        "cut all calls or that they are busy; 'busy_off' turns it off. Send ONLY when the user asks for "
        "a message to go out, and say it was sent only when the result says status=done."
    ),
    "brief": "WhatsApp chats: list, read, send, recent messages.",
    "tier": "core",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["list", "read", "send", "recent", "busy_on", "busy_off"]},
            "message": {"type": "STRING", "description": "Busy text for busy_on (optional)."},
            "chat": {"type": "STRING", "description": "Contact or group name, or phone number, for read."},
            "to": {"type": "STRING", "description": "Contact name or phone number, for send."},
            "text": {"type": "STRING", "description": "The message text, for send."},
            "limit": {"type": "INTEGER", "description": "How many items to return (default 20)."},
        },
        "required": ["action"],
    },
    "handler": whatsapp,
}
