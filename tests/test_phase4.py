import json
from assistant.core.agent import Agent
from assistant.tools.registry import ToolRegistry


def test_project_open_routes_without_model():
    registry = ToolRegistry()

    @registry.tool(explicit_only=True)
    def open_project_folder(path: str) -> str:
        return path

    assert Agent(None, registry).reply("Open my project JavaProjects in VS Code") == "JavaProjects"


def test_window_inventory_routes_without_model():
    registry = ToolRegistry()

    @registry.tool(explicit_only=True)
    def list_app_windows(name: str) -> str:
        return json.dumps([{"app": name}])

    assert json.loads(Agent(None, registry).reply("List windows for Notepad")) == [{"app": "Notepad"}]


def test_terminal_display_alias():
    from assistant.tools.terminal_manager import register_terminal_tools
    registry = ToolRegistry()
    register_terminal_tools(registry)
    result = json.loads(Agent(None, registry).reply("Open CMD and display the Python version."))
    assert result["success"]
    assert result["stdout"].startswith("Python ")
