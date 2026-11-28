# Adapted from "Mark 57" by FatihMakes, licensed under CC BY-NC 4.0
# (https://creativecommons.org/licenses/by-nc/4.0/). Used with the owner's permission.
# Non-commercial use only. Modified for OPERO. See THIRD_PARTY_NOTICES.md.
"""core/routines/desktop.py: routines for OPERO, as the dispatcher runs them.

OPERO's version has no built-in routines (no briefing or news watch yet). Time
routines, say-reminders, and background-task routines work. Routines are stored in
data/routines.json.

Host limits, stated plainly:
  - idle triggers never fire (idle_seconds() is 0, so the user is never "quiet")
  - 'prompt' routines are logged to the HUD, not spoken, because the dispatcher
    has no live voice session to hand an instruction to
"""
from __future__ import annotations

import threading
from pathlib import Path

from core.logger import get_logger

log = get_logger(__name__)

_BASE = Path(__file__).resolve().parent.parent.parent
_lock = threading.Lock()
_engine = None


def routines_path() -> Path:
    return _BASE / "data" / "routines.json"


class OperoRoutineHost:
    """What the routine engine needs from OPERO. See the module docstring for limits."""

    def __init__(self, ui, background):
        self._ui = ui
        self._background = background

    def ready(self) -> bool:
        return True

    def idle_seconds(self) -> float:
        return 0.0  # no idle detection yet, so idle triggers do not fire

    def say(self, text: str) -> None:
        self._ui.write_log(f"OPERO: {text}")

    def prompt(self, text: str) -> None:
        self._ui.write_log(f"SYS: routine instruction (not spoken yet): {text}")

    def builtin(self, name: str, options: dict) -> str:
        return f"Built-in routine '{name}' is not available in OPERO yet."

    def start_task(self, text: str, agent: str, minutes, deliver: str) -> None:
        self._background.start(text, minutes=minutes)

    def log(self, text: str) -> None:
        log.info(text)


def attach(host, log_fn=print):
    """Start the routine engine once per process. Returns it."""
    global _engine
    with _lock:
        if _engine is None:
            from core.routines.engine import RoutineEngine
            _engine = RoutineEngine(routines_path(), host, log=log_fn, autostart=False)
            _engine.start()
        else:
            _engine.host = host
        return _engine


def engine():
    return _engine
