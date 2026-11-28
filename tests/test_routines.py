"""Routines: say, task and prompt routines run; the routines tool lists and adds them."""
from core.routines.engine import RoutineEngine
from core.routines import desktop
from core.routines.desktop import OperoRoutineHost
import actions.routines as routines_action

INTERVAL = {"type": "time", "rule": {"type": "interval", "minutes": 30, "start": "00:00", "end": "23:59"}}


class Host:
    def __init__(self):
        self.said, self.tasks, self.prompts = [], [], []

    def ready(self): return True
    def idle_seconds(self): return 0.0
    def say(self, text): self.said.append(text)
    def prompt(self, text): self.prompts.append(text)
    def builtin(self, name, options): return "n/a"
    def start_task(self, text, agent, minutes, deliver): self.tasks.append((text, minutes))
    def log(self, text): pass


def _engine(tmp_path, host=None):
    return RoutineEngine(tmp_path / "routines.json", host or Host(), log=lambda *_a: None, autostart=False)


def test_say_routine_speaks(tmp_path):
    host = Host()
    eng = _engine(tmp_path, host)
    r = eng.add(name="water", kind="say", text="Drink water", trigger=INTERVAL)
    eng.run_now(r["id"])
    assert host.said == ["Drink water"]


def test_task_routine_starts_background_task(tmp_path):
    host = Host()
    eng = _engine(tmp_path, host)
    r = eng.add(name="research", kind="task", text="research solar", trigger=INTERVAL, minutes=10)
    eng.run_now(r["id"])
    assert host.tasks and host.tasks[0][0] == "research solar"


def test_routines_survive_reload(tmp_path):
    eng = _engine(tmp_path)
    eng.add(name="water", kind="say", text="Drink water", trigger=INTERVAL)
    reopened = _engine(tmp_path)
    assert [r["name"] for r in reopened.list()] == ["water"]


def test_opero_host_is_safe_without_idle_or_builtins():
    class UI:
        def __init__(self): self.lines = []
        def write_log(self, s): self.lines.append(s)
    ui = UI()
    host = OperoRoutineHost(ui, background=None)
    assert host.idle_seconds() == 0.0
    host.say("hello")
    assert ui.lines == ["OPERO: hello"]
    assert "not available" in host.builtin("briefing", {})


def test_routines_tool_lists_and_adds(tmp_path, monkeypatch):
    eng = _engine(tmp_path)
    monkeypatch.setattr(desktop, "_engine", eng)
    out = routines_action.routines({"action": "add", "kind": "say", "text": "Stretch",
                                    "every_minutes": 45})
    assert "status=done" in out
    assert "Stretch" in routines_action.routines({"action": "list"})
