"""Tests for the ported task engine (core/tasks): one tool round, then a report.

The model is replaced by a scripted function, so no network or API key is used.
"""
from core.tasks.engine import TaskEngine


class FakeTools:
    def __init__(self):
        self.calls = []

    def declarations(self):
        return []

    def execute(self, name, args):
        self.calls.append((name, args))
        return "tool-result"


def _run_task(eng, tid):
    # The dispatcher normally seeds these flags before starting a worker thread.
    eng._flags[tid] = {"cancel": False, "finish": False, "halt": False}
    eng._run(tid)


def _engine(tmp_path, script):
    replies = iter(script)
    tools = FakeTools()
    eng = TaskEngine(tmp_path / "tasks", tmp_path / "reports", [],
                     tools_factory=lambda task, profile: tools,
                     ask_fn=lambda system, turns, decls: next(replies),
                     autostart=False, log=lambda *_a: None)
    return eng, tools


def test_task_runs_tool_round_then_finishes(tmp_path):
    script = [
        {"text": "", "calls": [{"id": "c1", "name": "lookup", "args": {"q": "x"}, "sig": ""}]},
        {"text": "Final report: 42", "calls": []},
    ]
    eng, tools = _engine(tmp_path, script)
    task = eng.start("find the answer", agent="general", rounds=5)
    _run_task(eng, task["id"])
    done = eng.get(task["id"])
    assert done["status"] == "done"
    assert tools.calls == [("lookup", {"q": "x"})]


def test_task_survives_reload_from_disk(tmp_path):
    script = [{"text": "Final report: ok", "calls": []}]
    eng, _ = _engine(tmp_path, script)
    task = eng.start("quick job", agent="general", rounds=3)
    _run_task(eng, task["id"])
    reopened = TaskEngine(tmp_path / "tasks", tmp_path / "reports", [],
                          ask_fn=None, autostart=False, log=lambda *_a: None)
    assert reopened.get(task["id"])["status"] == "done"
