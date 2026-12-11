import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from assistant.tools.terminal_manager import register_terminal_tools, terminal_request
from assistant.tools.registry import ToolRegistry


def _shells():
    system = Path(os.environ["SystemRoot"]) / "System32"
    return {
        "cmd": [str(system / "cmd.exe"), "/d"],
        "powershell": [str(system / "WindowsPowerShell/v1.0/powershell.exe"), "-NoProfile"],
    }


def _mock_run(monkeypatch):
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0, stdout="ok\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    return calls


def test_terminal_routing():
    assert terminal_request("Open Command Prompt.") == {"terminal": "cmd", "task": ""}
    assert terminal_request("Open PowerShell.") == {"terminal": "powershell", "task": ""}


def test_reject_shell_expression():
    registry = ToolRegistry()
    register_terminal_tools(registry)
    args = terminal_request("Open CMD and show python version & del example.txt")
    assert registry.execute("terminal_action", args).startswith("Error:")


def test_capture_python_version():
    registry = ToolRegistry()
    register_terminal_tools(registry)
    for name in ("CMD", "PowerShell"):
        args = terminal_request(f"Open {name} and show the Python version.")
        result = json.loads(registry.execute("terminal_action", args))
        assert result["success"] and result["stdout"].startswith("Python ")


@pytest.mark.parametrize(
    ("terminal", "task", "expected_suffix"),
    [
        ("cmd", "show python version", ["/c", '"%CLEM_PYTHON%" --version']),
        ("powershell", "show python version", ["-Command", "& $env:CLEM_PYTHON --version; exit $LASTEXITCODE"]),
        ("cmd", "show system information", ["/c", "ver"]),
        (
            "powershell",
            "show system information",
            [
                "-Command",
                "Get-CimInstance Win32_OperatingSystem -ErrorAction Stop | Select Caption,Version,OSArchitecture | Format-List",
            ],
        ),
        ("cmd", "list files", ["/c", "dir"]),
        ("powershell", "list files", ["-Command", "Get-ChildItem | Format-Table Name,Length,LastWriteTime"]),
        ("cmd", "current directory", ["/c", "cd"]),
        ("powershell", "current directory", ["-Command", "(Get-Location).Path"]),
    ],
)
def test_all_templates_build_expected_argv(monkeypatch, terminal, task, expected_suffix):
    calls = _mock_run(monkeypatch)
    registry = ToolRegistry()
    register_terminal_tools(registry)
    shell = _shells()[terminal]
    expected_argv = [*shell, *expected_suffix]

    payload = json.loads(registry.execute("terminal_action", {"terminal": terminal, "task": task}))

    assert payload["success"] is True
    assert payload["command"] == expected_argv
    assert payload["working_directory"] == str(Path.home())
    assert len(calls) == 1
    called_cmd, kwargs = calls[0]
    if terminal == "cmd" and task == "show python version":
        assert called_cmd == subprocess.list2cmdline(shell) + ' /s /c ""%CLEM_PYTHON%" --version"'
    else:
        assert called_cmd == expected_argv
    assert kwargs["cwd"] == Path.home()
    assert kwargs["timeout"] == 30


@pytest.mark.parametrize(
    ("alias", "expected_cmd_suffix", "expected_ps_suffix"),
    [
        ("show the python version", ["/c", '"%CLEM_PYTHON%" --version'], ["-Command", "& $env:CLEM_PYTHON --version; exit $LASTEXITCODE"]),
        ("check python version", ["/c", '"%CLEM_PYTHON%" --version'], ["-Command", "& $env:CLEM_PYTHON --version; exit $LASTEXITCODE"]),
        ("display the python version", ["/c", '"%CLEM_PYTHON%" --version'], ["-Command", "& $env:CLEM_PYTHON --version; exit $LASTEXITCODE"]),
        ("display python version", ["/c", '"%CLEM_PYTHON%" --version'], ["-Command", "& $env:CLEM_PYTHON --version; exit $LASTEXITCODE"]),
        ("check my system information", ["/c", "ver"], ["-Command", "Get-CimInstance Win32_OperatingSystem -ErrorAction Stop | Select Caption,Version,OSArchitecture | Format-List"]),
        ("display system information", ["/c", "ver"], ["-Command", "Get-CimInstance Win32_OperatingSystem -ErrorAction Stop | Select Caption,Version,OSArchitecture | Format-List"]),
        ("list the files", ["/c", "dir"], ["-Command", "Get-ChildItem | Format-Table Name,Length,LastWriteTime"]),
        ("show files", ["/c", "dir"], ["-Command", "Get-ChildItem | Format-Table Name,Length,LastWriteTime"]),
        ("show the files", ["/c", "dir"], ["-Command", "Get-ChildItem | Format-Table Name,Length,LastWriteTime"]),
        ("list directory", ["/c", "dir"], ["-Command", "Get-ChildItem | Format-Table Name,Length,LastWriteTime"]),
        ("list directory contents", ["/c", "dir"], ["-Command", "Get-ChildItem | Format-Table Name,Length,LastWriteTime"]),
        ("dir", ["/c", "dir"], ["-Command", "Get-ChildItem | Format-Table Name,Length,LastWriteTime"]),
        ("show current directory", ["/c", "cd"], ["-Command", "(Get-Location).Path"]),
        ("show the current directory", ["/c", "cd"], ["-Command", "(Get-Location).Path"]),
        ("print working directory", ["/c", "cd"], ["-Command", "(Get-Location).Path"]),
        ("working directory", ["/c", "cd"], ["-Command", "(Get-Location).Path"]),
        ("pwd", ["/c", "cd"], ["-Command", "(Get-Location).Path"]),
        ("cd", ["/c", "cd"], ["-Command", "(Get-Location).Path"]),
    ],
)
def test_task_aliases_resolve_to_templates(monkeypatch, alias, expected_cmd_suffix, expected_ps_suffix):
    calls = _mock_run(monkeypatch)
    registry = ToolRegistry()
    register_terminal_tools(registry)
    shells = _shells()

    cmd_payload = json.loads(registry.execute("terminal_action", {"terminal": "cmd", "task": alias}))
    ps_payload = json.loads(registry.execute("terminal_action", {"terminal": "powershell", "task": alias}))

    assert cmd_payload["command"] == [*shells["cmd"], *expected_cmd_suffix]
    assert ps_payload["command"] == [*shells["powershell"], *expected_ps_suffix]
    assert len(calls) == 2
    assert all(kw["cwd"] == Path.home() and kw["timeout"] == 30 for _, kw in calls)


@pytest.mark.parametrize("unknown_task", ["git status", "pip list", "unknown command"])
def test_unknown_task_lists_supported_commands(monkeypatch, unknown_task):
    calls = _mock_run(monkeypatch)
    registry = ToolRegistry()
    register_terminal_tools(registry)

    output = registry.execute("terminal_action", {"terminal": "cmd", "task": unknown_task})

    assert output.startswith("Error: Unsupported terminal command")
    for canonical in ("show python version", "show system information", "list files", "current directory"):
        assert canonical in output
    assert calls == []


@pytest.mark.parametrize(
    "malicious_task",
    [
        "list files & whoami",
        "current directory; calc.exe",
        "dir | findstr secret",
        "show files $(whoami)",
        "pwd `whoami`",
    ],
)
@pytest.mark.parametrize("terminal", ["cmd", "powershell"])
def test_metacharacters_never_reach_subprocess(monkeypatch, terminal, malicious_task):
    calls = _mock_run(monkeypatch)
    registry = ToolRegistry()
    register_terminal_tools(registry)

    direct_output = registry.execute("terminal_action", {"terminal": terminal, "task": malicious_task})
    routed_args = terminal_request(f"Open {terminal} and {malicious_task}")
    routed_output = registry.execute("terminal_action", routed_args)

    assert direct_output.startswith("Error: Unsupported terminal command")
    assert routed_output.startswith("Error: Unsupported terminal command")
    assert calls == []
