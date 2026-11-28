"""Hooks that connect new features to the live voice session in main.py.

main.py runs its own tool path (OperaLive._execute_tool) rather than
core/tool_dispatch.py, so the pieces below are wired in there:

  - background tasks: start / status / cancel (core/background.py)
  - routines: the scheduler starts once, here (core/routines/desktop.py)
  - AgntID: tools in ROUTED_TOOLS run through the AgntID proxy, but only when
    OPERO_AGNTID=1 is set. Off by default, so the live assistant keeps its
    normal tools while the proxy is not connected.
  - untrusted content: results from outside sources are wrapped before the model reads them.
"""
from __future__ import annotations

import asyncio
import os

from core.logger import get_logger
from core.background import BackgroundTasks
from core.routed_tools import ROUTED_TOOLS
from core.tool_dispatch import TOOL_DECLARATIONS, wrap_for_model

log = get_logger(__name__)

BACKGROUND_NAMES = ("start_background_task", "background_task_status", "cancel_background_task")

# Declarations main.py must add to what it sends the model.
LIVE_DECLARATIONS = [d for d in TOOL_DECLARATIONS if d["name"] in BACKGROUND_NAMES]


class LiveHooks:
    def __init__(self, ui):
        self.ui = ui
        self.background = BackgroundTasks(ui=ui)
        self.agntid = os.environ.get("OPERO_AGNTID", "").strip() == "1"
        try:
            from core.routines.desktop import OperoRoutineHost, attach
            attach(OperoRoutineHost(ui, self.background), log_fn=lambda m: log.info(m))
        except Exception as e:
            log.warning("[Routines] not started: %s", e)
        try:
            from core.whatsapp_desktop_call import DesktopCallWatch
            self.desktop_call_watch = DesktopCallWatch()
            self.desktop_call_watch.start()
        except Exception as e:
            log.warning("[WhatsApp] desktop call watch not started: %s", e)
        self.gmail_watch = None
        try:
            from actions import gmail
            if gmail.TOKEN_FILE.is_file():  # only once Gmail is connected through OAuth
                from core.gmail_inbox import ImportantWatch
                self.gmail_watch = ImportantWatch(
                    service_factory=gmail._service,
                    notify=lambda text: ui.write_log(f"SYS: {text}"),
                )
                self.gmail_watch.start()
        except Exception as e:
            log.warning("[Gmail] important-mail watch not started: %s", e)

    def _background_call(self, name: str, args: dict) -> str:
        if name == "start_background_task":
            mins = args.get("minutes")
            return self.background.start(args.get("task", ""), minutes=float(mins) if mins else None)
        if name == "background_task_status":
            return self.background.status(args.get("task_id") or None)
        return self.background.cancel(args.get("task_id", ""))

    async def try_run(self, fc, args: dict):
        """A FunctionResponse if this hook handles the tool, otherwise None."""
        from google.genai import types

        name = fc.name
        if name in BACKGROUND_NAMES:
            text = await asyncio.to_thread(self._background_call, name, args)
        elif self.agntid and name in ROUTED_TOOLS:
            from core.agent_gate import run_routed
            outcome = await run_routed(name, args, f"Run {name}")
            if not outcome.ok or outcome.source == "denied":
                self.ui.write_log(f"SYS: {outcome.text}")
            text = wrap_for_model(name, outcome.text) if outcome.ok else outcome.text
        else:
            return None
        return types.FunctionResponse(id=fc.id, name=name, response={"result": text})
