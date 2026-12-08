from assistant.tools.terminal_manager import register_terminal_tools, terminal_request
from assistant.tools.registry import ToolRegistry


def test_terminal_routing():
    assert terminal_request("Open Command Prompt.") == {"terminal": "cmd", "task": ""}
    assert terminal_request("Open PowerShell.") == {"terminal": "powershell", "task": ""}


def test_reject_shell_expression():
    registry = ToolRegistry()
    register_terminal_tools(registry)
    args = terminal_request("Open CMD and show python version & del example.txt")
    assert registry.execute("terminal_action", args).startswith("Error:")


def test_capture_python_version():
    import json
    registry = ToolRegistry()
    register_terminal_tools(registry)
    for name in ("CMD", "PowerShell"):
        args = terminal_request(f"Open {name} and show the Python version.")
        result = json.loads(registry.execute("terminal_action", args))
        assert result["success"] and result["stdout"].startswith("Python ")
