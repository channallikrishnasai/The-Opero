"""The background-task voice tools: start, status and cancel go through BackgroundTasks."""
import core.tool_dispatch as td
from core.background import BackgroundTasks
from core.tasks.engine import TaskEngine


def _bg(tmp_path):
    bg = BackgroundTasks(ui=None)
    bg._engine = TaskEngine(tmp_path / "tasks", tmp_path / "reports", [],
                            ask_fn=lambda *a: {"text": "done", "calls": []},
                            autostart=False, log=lambda *_a: None)
    return bg


def test_declarations_are_registered():
    names = {t["name"] for t in td.TOOL_DECLARATIONS}
    assert {"start_background_task", "background_task_status", "cancel_background_task"} <= names


def test_start_status_cancel(tmp_path):
    bg = _bg(tmp_path)
    msg = bg.start("research solar panels", minutes=5)
    tid = msg.split()[3].rstrip(".")
    assert tid.startswith("t")
    assert "queued" in bg.status(tid) or "scheduled" in bg.status(tid)
    assert tid in bg.status()
    assert "Cancelled" in bg.cancel(tid)


def test_start_rejects_empty_task(tmp_path):
    assert "status=failed" in _bg(tmp_path).start("   ")
