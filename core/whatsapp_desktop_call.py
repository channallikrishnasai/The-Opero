"""Decline incoming calls in the WhatsApp desktop app (Windows UI Automation).

WhatsApp Web never receives a call that rings on the phone or the desktop app, so the
bridge cannot see them. This watcher reads the desktop app's window through Windows
UI Automation (the same interface screen readers use) and presses Decline when an
incoming call is showing.

It acts only when all of these hold:
  - busy mode is on (the bridge's /busy flag),
  - a WhatsApp window is open,
  - that window shows a Decline button AND text that says a call is coming in.
The busy reply itself is sent by the bridge, from the call-log entry WhatsApp writes
once the call has ended (see whatsapp_bridge/bridge.js, checkMissedCalls).
"""
from __future__ import annotations

import re
import sys
import threading
import time

from core.logger import get_logger

log = get_logger(__name__)

DECLINE_RE = re.compile(r"^(decline|reject|rechazar|recusar|ablehnen)$", re.IGNORECASE)
INCOMING_RE = re.compile(r"incoming|ringing|calling you|is calling", re.IGNORECASE)
BRIDGE_URL = "http://127.0.0.1:8099"
BROWSER_WORDS = ("chrome", "edge", "firefox", "opera", "brave", "safari")


def _window_text(el) -> str:
    try:
        return (el.window_text() or "").strip()
    except Exception:
        return ""


def find_incoming_call_decline(desktop) -> tuple | None:
    """Return (window, decline_button) when a WhatsApp window shows an incoming call, else None.

    `desktop` is a pywinauto Desktop(backend="uia") or a stand-in with the same .windows() method.
    """
    for win in desktop.windows():
        title = _window_text(win).lower()
        if "whatsapp" not in title or any(b in title for b in BROWSER_WORDS):
            continue    # the desktop app only; WhatsApp Web in a browser is handled by the bridge
        try:
            buttons = win.descendants(control_type="Button")
        except Exception:
            continue
        decline = next((b for b in buttons if DECLINE_RE.match(_window_text(b))), None)
        if decline is None:
            continue
        try:
            texts = [_window_text(t) for t in win.descendants(control_type="Text")]
        except Exception:
            texts = []
        if any(INCOMING_RE.search(t) for t in texts):
            return win, decline
    return None


def press(button) -> None:
    """Press a UI Automation button: invoke it, or click it if invoking is not supported."""
    try:
        button.invoke()
    except Exception:
        button.click_input()


def _busy_on() -> bool:
    try:
        import requests
        return bool(requests.get(f"{BRIDGE_URL}/busy", timeout=2).json().get("busy", {}).get("enabled"))
    except Exception:
        return False


class DesktopCallWatch:
    """Polls the WhatsApp desktop app once a second while busy mode is on."""

    def __init__(self, interval: float = 1.0, is_busy=_busy_on):
        self._interval = interval
        self._is_busy = is_busy
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def check_once(self, desktop=None) -> bool:
        """One pass. True when a call was declined."""
        if not self._is_busy():
            return False
        if desktop is None:
            from pywinauto import Desktop
            desktop = Desktop(backend="uia")
        hit = find_incoming_call_decline(desktop)
        if hit is None:
            return False
        _win, button = hit
        press(button)
        log.info("[WhatsApp] Busy mode declined an incoming call in the desktop app.")
        return True

    def _loop(self) -> None:
        try:
            import comtypes
            comtypes.CoInitialize()
        except Exception:
            pass
        while not self._stop.is_set():
            try:
                if self.check_once():
                    self._stop.wait(3)   # give the app a moment to close the call screen
                    continue
            except Exception as e:
                log.debug("[WhatsApp] desktop call check: %s", e)
            self._stop.wait(self._interval)

    def start(self) -> None:
        if sys.platform != "win32" or self._thread is not None:
            return
        try:
            import pywinauto  # noqa: F401
        except ImportError:
            log.warning("[WhatsApp] pywinauto is not installed: desktop call decline is off.")
            return
        self._thread = threading.Thread(target=self._loop, daemon=True, name="wa-desktop-call")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
