from threading import Event

from assistant.config import load_config
from assistant.core.agent import Agent
from assistant.security.audit import AuditLog
from assistant.security.policy import Policy
from assistant.tools.registry import ToolRegistry


def setup(tmp_path, confirm=lambda *_: True):
    registry = ToolRegistry(policy=Policy(load_config()), confirm=confirm,
                            audit=AuditLog(tmp_path / "audit"))
    calls = []

    @registry.tool(app_args=("name",))
    def open_app(name: str):
        calls.append(("open", name))
        return "Opened."

    @registry.tool(risk="confirm", explicit_only=True)
    def append_notepad(text: str):
        calls.append(("type", text))
        return "Inserted."

    return Agent(None, registry), calls


def test_explicit_steps(tmp_path):
    agent, calls = setup(tmp_path)
    assert agent.reply("Steps: open notepad; type Hello in notepad") == "Opened.\nInserted."
    assert calls == [("open", "notepad"), ("type", "Hello")]


def test_natural_steps(tmp_path):
    agent, calls = setup(tmp_path)
    assert agent.reply("Open notepad, then type Hello in notepad") == "Opened.\nInserted."
    assert calls == [("open", "notepad"), ("type", "Hello")]


def test_unknown_natural_step_never_starts(tmp_path):
    agent, calls = setup(tmp_path)
    assert "Unsupported" in agent.reply("Open notepad, then run an arbitrary command")
    assert not calls


def test_invalid_plan_does_not_start(tmp_path):
    agent, calls = setup(tmp_path)
    assert "Unsupported" in agent.reply("Steps: open notepad; execute command")
    assert not calls


def test_cancel_during_confirmation_prevents_action(tmp_path):
    stop = Event()
    def confirm(*_):
        stop.set()
        return True
    agent, calls = setup(tmp_path, confirm)
    assert agent.reply("Steps: open notepad; type Hello in notepad; open calculator", cancelled=stop.is_set) == "Request cancelled."
    assert calls == [("open", "notepad")]


def test_denied_confirmation_stops_plan(tmp_path):
    agent, calls = setup(tmp_path, lambda *_: False)
    assert "not confirmed" in agent.reply("Steps: open notepad; type Hello in notepad; open calculator")
    assert calls == [("open", "notepad")]


def test_natural_notepad_composition(tmp_path):
    import json
    agent, calls = setup(tmp_path)

    class Planner:
        def chat(self, *_):
            return {"message": {"content": json.dumps([
                {"tool": "open_app", "args": {"name": "notepad"}},
                {"tool": "append_notepad", "args": {"text": "Study Java today"}},
            ])}}

    agent.llm = Planner()
    assert agent.reply("Open Notepad and write a study timetable") == "1. Opened.\n2. Inserted."
    assert calls == [("open", "notepad"), ("type", "Study Java today")]
