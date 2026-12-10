from types import SimpleNamespace

from PIL import Image

from assistant.core.agent import Agent
from assistant.security.audit import AuditLog
from assistant.tools.desktop import register_desktop_tools
from assistant.tools.registry import ToolRegistry


def test_screen_description_is_local_and_explicit(tmp_path, monkeypatch):
    from assistant.tools import desktop
    from PIL import ImageGrab

    monkeypatch.setattr(desktop, "sleep", lambda _: None)
    monkeypatch.setattr(ImageGrab, "grab", lambda: Image.new("RGB", (100, 100)))
    requests = []

    def chat(**kwargs):
        requests.append(kwargs)
        assert not kwargs["tools"]
        assert kwargs["messages"][0]["images"][0].startswith(b"\xff\xd8")
        return {"message": {"content": "Notepad is visible."}}

    registry = ToolRegistry(policy=object(), confirm=lambda *_: True, audit=AuditLog(tmp_path / "audit"))
    register_desktop_tools(registry, SimpleNamespace(chat=chat), "moondream")
    agent = Agent(None, registry)
    assert registry.get_tool_schemas() == []
    assert agent.reply("Describe my screen") == "Notepad is visible."
    assert len(requests) == 1 and len(agent.messages) == 1
    assert agent.reply("Ask my screen: Which application is visible?") == "Notepad is visible."
    assert "Which application is visible?" in requests[-1]["messages"][0]["content"]
    assert requests[-1]["tools"] == []


def test_explicit_tools_cannot_be_invoked_by_the_model(tmp_path):
    calls = []
    registry = ToolRegistry(audit=AuditLog(tmp_path / "audit"))

    @registry.tool(explicit_only=True)
    def append_notepad(text: str) -> str:
        calls.append(text)
        return "Inserted."

    class Model:
        def chat(self, messages, tools):
            assert not tools
            if messages[-1]["role"] == "user":
                return {"message": {"tool_calls": [{"function": {
                    "name": "append_notepad", "arguments": {"text": "unexpected"}
                }}]}}
            return {"message": {"content": "Done."}}

    agent = Agent(Model(), registry)
    agent.reply("Hello")
    assert calls == []
    assert agent.reply("Type Hello in Notepad") == "Inserted."
    assert calls == ["Hello"]


def test_notepad_input_protects_existing_text(tmp_path, monkeypatch):
    import sys
    from assistant.config import load_config
    from assistant.security.policy import Policy
    from assistant.tools import apps

    binary = tmp_path / "notepad.exe"
    binary.touch()
    config = load_config()
    config.apps = {"notepad": str(binary)}
    policy = Policy(config)
    registry = ToolRegistry(policy=policy, confirm=lambda *_: True, audit=AuditLog(tmp_path / "audit"))
    value = [""]
    editor = SimpleNamespace(
        is_visible=lambda: True, is_enabled=lambda: True, is_editable=lambda: True,
        get_value=lambda: value[0],
        iface_value=SimpleNamespace(SetValue=lambda text: value.__setitem__(0, text)),
    )
    window = SimpleNamespace(process_id=lambda: 1, descendants=lambda **kwargs: [editor])
    monkeypatch.setitem(sys.modules, "pywinauto", SimpleNamespace(
        Desktop=lambda **kwargs: SimpleNamespace(windows=lambda: [window])
    ))
    monkeypatch.setattr(apps.psutil, "Process", lambda pid: SimpleNamespace(exe=lambda: str(binary)))
    apps.register_app_tools(registry, policy)
    agent = Agent(None, registry)
    assert agent.reply("Type First line in Notepad") == "Inserted the text in Notepad."
    assert agent.reply("Type Second line in Notepad").startswith("Error:")
    assert value == ["First line"]

def test_visual_input_requires_approval_and_is_hidden_from_planners(tmp_path):
    from assistant.config import load_config
    from assistant.security.policy import Policy
    from assistant.tools.apps import register_app_tools
    policy = Policy(load_config(), roots=[tmp_path])
    registry = ToolRegistry(policy=policy, confirm=lambda *_: False, audit=AuditLog(tmp_path / "audit"))
    register_app_tools(registry, policy)
    args = dict(name="notepad", hwnd=1, pid=1, bounds=[0, 0, 100, 100], operation="key", value="enter")
    assert registry.execute("apply_window_input", args) == "Error: action not confirmed."
    assert "apply_window_input" not in [tool["name"] for tool in registry.planning_schemas()]
    assert registry.is_explicit_only("apply_window_input")
