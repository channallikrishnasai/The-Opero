"""Background tasks for voice commands: start, check, cancel.

Wraps core/tasks/engine.py (adapted from Mark 57, see THIRD_PARTY_NOTICES.md).
The engine runs tasks in worker threads and saves every round to disk, so a
long "research this" keeps going while the conversation continues and survives
a restart.
"""
from __future__ import annotations

from pathlib import Path

from core.logger import get_logger

log = get_logger(__name__)

_BASE = Path(__file__).resolve().parent.parent


class BackgroundTasks:
    def __init__(self, ui=None):
        self._ui = ui
        self._engine = None

    def _get(self):
        if self._engine is None:
            from core.tasks.engine import TaskEngine
            data = _BASE / "data"
            self._engine = TaskEngine(
                root=data / "tasks",
                reports_dir=data / "reports",
                agents_dirs=[_BASE / "agents"],
                notify=self._notify,
                log=lambda msg: log.info(msg),
            )
        return self._engine

    def _notify(self, event: str, task: dict, text: str) -> None:
        # Shown on the HUD when a task finishes or fails. The voice side can
        # also pick this up later via status().
        if self._ui is not None and event in ("done", "failed", "cancelled"):
            title = task.get("title") or task.get("id")
            self._ui.write_log(f"SYS: Background task {title} {event}: {text[:200]}")

    def start(self, task: str, minutes: float | None = None) -> str:
        if not str(task or "").strip():
            return "status=failed action=start_background_task reason=\"no task given\""
        t = self._get().start(task, minutes=minutes)
        return f"Started background task {t['id']}. I will tell you when it is done."

    def status(self, tid: str | None = None) -> str:
        eng = self._get()
        if tid:
            t = eng.get(tid)
            if not t:
                return f"No background task with id {tid}."
            return f"{tid}: {t.get('status')}. {(t.get('result') or t.get('error') or '')[:500]}"
        tasks = eng.list(limit=10)
        if not tasks:
            return "No background tasks."
        return "\n".join(f"{t['id']}: {t.get('status')} — {t.get('title') or t.get('task', '')[:80]}"
                         for t in tasks)

    def cancel(self, tid: str) -> str:
        ok = self._get().cancel(tid)
        return f"Cancelled {tid}." if ok else f"Could not cancel {tid}; it may already be finished."
