import json
from unittest.mock import Mock
from assistant.core.source_project import create_project
from assistant.tools.browser_controller import register_browser_tools
from assistant.tools.registry import ToolRegistry


def test_project_failure_stops_later_steps():
    llm = Mock()
    llm.chat.return_value = {"message":{"content":json.dumps({"actions":[
        {"id":"folder","tool":"create_folder","args":{"path":"Demo"}},
        {"id":"file","tool":"create_text_file","args":{"path":"Demo/main.py","content":"print(1)"},"depends_on":["folder"]},
        {"id":"run","tool":"run_local_source","args":{"path":"Demo/main.py"},"depends_on":["file"]}
    ]})}}
    registry = Mock()
    registry.planning_schemas.return_value = []
    registry.execute.side_effect = ["Created folder", "Error: already exists"]
    result = create_project("create Python project in VS Code and run it", llm, registry, lambda:False)
    assert result == "Created folder\nError: already exists"
    assert registry.execute.call_count == 2


def test_model_cannot_select_browser_interactions():
    registry = ToolRegistry()
    register_browser_tools(registry)
    assert registry.is_explicit_only("interact_with_page")
    assert registry.execute("interact_with_page", {"action":"submit","target":"Buy"}).startswith("Error:")


def test_runtime_failure(tmp_path):
    from assistant.tools.code_executor import run_source
    source = tmp_path / "failure.py"
    source.write_text("import sys\nprint('oops',file=sys.stderr)\nsys.exit(3)")
    result = run_source(source)
    assert result.startswith("Error:")
    row = json.loads(result.removeprefix("Error: "))[0]
    assert row["exit_code"] == 3 and row["stderr"].strip() == "oops"

def test_browser_search_and_navigation(monkeypatch):
    import sys
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    engine = MagicMock()
    page = engine.chromium.launch.return_value.new_page.return_value
    page.is_closed.return_value = False
    page.url = "https://www.google.com/search?q=Spring+Boot"
    page.title.return_value = "Spring Boot"
    manager = MagicMock()
    manager.start.return_value = engine
    monkeypatch.setitem(sys.modules, "playwright.sync_api", SimpleNamespace(sync_playwright=lambda:manager))
    registry = ToolRegistry()
    register_browser_tools(registry)
    result = registry.execute("browse_page", {"action":"search","target":"Spring Boot"})
    assert json.loads(result)["title"] == "Spring Boot"
    page.goto.assert_called_once_with(page.url, wait_until="domcontentloaded")
    page.goto.return_value.ok = False
    assert registry.execute("browse_page", {"action":"visit","target":"https://example.org"}).startswith("Error:")


def test_terminal_timeout(monkeypatch):
    import subprocess
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("cmd", 30)
    from assistant.tools.terminal_manager import register_terminal_tools
    monkeypatch.setattr(subprocess, "run", timeout)
    registry = ToolRegistry()
    register_terminal_tools(registry)
    assert "timed out" in registry.execute("terminal_action", {"terminal":"cmd","task":"show python version"})
