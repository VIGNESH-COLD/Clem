import pytest

from assistant.config import load_config
from assistant.security.audit import AuditLog
from assistant.security.policy import Policy, PolicyError
from assistant.tools import apps, web
from assistant.tools.registry import ToolRegistry
from assistant.core.agent import Agent


def test_app_allowlist(tmp_path, monkeypatch):
    config = load_config()
    binary = tmp_path / "notepad.exe"
    binary.touch()
    config.apps = {"notepad": str(binary)}
    policy = Policy(config)
    registry = ToolRegistry(policy=policy, audit=AuditLog(tmp_path / "audit.jsonl"))
    apps.register_app_tools(registry, policy)
    launches = []

    class MockProcess:
        pid = 0

    def launch(argv, shell):
        launches.append((argv, shell))
        return MockProcess()

    monkeypatch.setattr(apps.subprocess, "Popen", launch)
    assert registry.execute("open_app", {"name": "cmd.exe"}).startswith("Error:")
    assert registry.execute("open_app", {"name": "notepad"}) == "Opened notepad."
    assert launches == [([str(binary)], False)]

    class UnusedLLM:
        def chat(self, *args, **kwargs):
            raise AssertionError("Exact app commands must not call Ollama")

    assert Agent(UnusedLLM(), registry).reply("Open Notepad.") == "Opened notepad."
    assert len(launches) == 2
    assert registry.match_direct_app("Open cmd.exe") is None
    assert registry.match_direct_app("Open notepad and run commands") is None


def test_explicit_chrome_search_without_confirmation(tmp_path, monkeypatch):
    config = load_config()
    binary = tmp_path / "chrome.exe"
    binary.touch()
    config.apps["chrome"] = str(binary)
    policy = Policy(config)
    registry = ToolRegistry(policy=policy, confirm=lambda *_: pytest.fail("Unexpected approval"), audit=AuditLog(tmp_path / "audit"))
    apps.register_app_tools(registry, policy)
    launches = []
    monkeypatch.setattr(apps.subprocess, "Popen", lambda argv, shell: launches.append(argv))
    Agent(None, registry).reply("open chrome and search leetcode.com")
    assert launches == [[str(binary), "https://leetcode.com"]]


def test_detected_apps_and_aliases(tmp_path):
    config = load_config()
    installed = tmp_path / "example.exe"
    installed.touch()
    config.apps = {}
    config.app_candidates = {"editor": [str(installed)], "missing": [str(tmp_path / "missing.exe")]}
    config.app_aliases = {"my editor": "editor", "unavailable": "missing"}
    policy = Policy(config)
    registry = ToolRegistry(policy=policy, audit=AuditLog(tmp_path / "audit.jsonl"))
    apps.register_app_tools(registry, policy)
    assert policy.apps == {"editor": str(installed)}
    assert registry.match_direct_app("Open my editor") == "editor"
    assert registry.match_direct_app("Open unavailable") is None
    assert registry.execute("list_available_apps", {}) == "editor"


def test_close_last_opened_app_requires_confirmation(tmp_path):
    decisions = iter([False, True, True])
    registry = ToolRegistry(policy=Policy(load_config()), confirm=lambda *_: next(decisions), audit=AuditLog(tmp_path / "audit.jsonl"))
    closed = []

    @registry.tool(app_args=("name",))
    def open_app(name: str) -> str:
        return f"Opened {name}."

    @registry.tool(risk="confirm", app_args=("name",))
    def close_app(name: str) -> str:
        closed.append(name)
        return f"Closed {name}."

    agent = Agent(None, registry)
    assert agent.reply("Close the app.") == "Which app should I close?"
    assert agent.reply("Open Notepad.") == "Opened notepad."
    assert agent.reply("Close the app.").startswith("Error:")
    assert not closed
    assert agent.reply("Close it.") == "Closed notepad."
    assert agent.reply("Close the notepad") == "Closed notepad."
    assert closed == ["notepad", "notepad"]


@pytest.mark.parametrize("url", ["file:///C:/Windows", "http://localhost", "http://127.0.0.1", "http://192.168.1.2", "https://user@example.com", "https://example.com:8080", "javascript:alert(1)"])
def test_unsafe_website(url):
    with pytest.raises(PolicyError):
        web.validate_url(url)


def test_confirmed_website(tmp_path, monkeypatch):
    approvals = iter([False, True])
    registry = ToolRegistry(policy=Policy(load_config()), confirm=lambda *_: next(approvals), audit=AuditLog(tmp_path / "audit.jsonl"))
    web.register_web_tools(registry)
    opened = []
    monkeypatch.setattr(web.webbrowser, "open", lambda url: opened.append(url) or True)
    args = {"url": "https://example.com"}
    assert registry.execute("open_website", args).startswith("Error:")
    assert registry.execute("open_website", args) == "Opened the website."
    assert opened == [args["url"]]


def test_window_resize_verifies_state(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace
    binary = tmp_path / "notepad.exe"
    binary.touch()
    config = load_config()
    config.apps = {"notepad": str(binary)}
    policy = Policy(config)
    registry = ToolRegistry(policy=policy, confirm=lambda *_: True, audit=AuditLog(tmp_path / "audit"))
    state = ["normal"]
    window = SimpleNamespace(handle=123, process_id=lambda: 1, is_visible=lambda: True,
                             minimize=lambda: state.__setitem__(0, "minimized"),
                             maximize=lambda: state.__setitem__(0, "maximized"),
                             restore=lambda: state.__setitem__(0, "normal"),
                             is_minimized=lambda: state[0] == "minimized",
                             is_maximized=lambda: state[0] == "maximized")
    monkeypatch.setitem(sys.modules, "pywinauto", SimpleNamespace(Desktop=lambda **_: SimpleNamespace(windows=lambda: [window])))
    monkeypatch.setattr(apps.psutil, "Process", lambda _: SimpleNamespace(exe=lambda: str(binary)))
    apps.register_app_tools(registry, policy)
    agent = Agent(None, registry)
    assert agent.reply("Maximize Notepad") == "Maximize completed for notepad."
    assert state[0] == "maximized"
    assert agent.reply("Restore Notepad") == "Restore completed for notepad."
    assert state[0] == "normal"
    attempts = []
    def delayed_maximize():
        attempts.append(1)
        if len(attempts) == 2:
            state[0] = 'maximized'
    window.maximize = delayed_maximize
    assert agent.reply('Maximize Notepad') == 'Maximize completed for notepad.'
    assert len(attempts) == 2
    assert agent.reply('Restore Notepad') == 'Restore completed for notepad.'
    registry._confirm = lambda *_: False
    assert agent.reply("Minimize Notepad").startswith("Error:")
    assert state[0] == "normal"
