from unittest.mock import Mock

from assistant.core.agent import Agent
from assistant.tools.code_executor import run_source
from assistant.tools.registry import ToolRegistry
import pytest
import json


@pytest.mark.parametrize("request_text", [
    "Create and run the Calculator Java project in VS Code.\n\nExpected output: Sum: 30.",
    "Create a Java project named Calculator on my Desktop, open it in VS Code, write a program to add 10 and 20, compile it and run it.",
])
def test_pasted_calculator_request(tmp_path, request_text):
    registry = ToolRegistry()
    @registry.tool()
    def create_folder(path: str):
        return "ok"
    @registry.tool()
    def create_text_file(path: str, content: str):
        return "ok"
    @registry.tool(explicit_only=True)
    def open_project_folder(path: str):
        return "ok"
    @registry.tool(explicit_only=True)
    def run_local_source(path: str):
        return "ok"
    @registry.tool(explicit_only=True)
    def run_editor_source(path: str):
        return "ok"
    registry.execute = Mock(wraps=registry.execute)
    llm = Mock()
    llm.chat.return_value = {"message": {"content": json.dumps({"actions": [
        {"id": "folder", "tool": "create_folder", "args": {"path": "Desktop/Calculator"}},
        {"id": "file", "tool": "create_text_file", "args": {"path": "Desktop/Calculator/Main.java", "content": 'class Main { public static void main(String[] args) { System.out.println("Sum: " + (10+20)); } }'}, "depends_on": ["folder"]},
        {"id": "editor", "tool": "open_project_folder", "args": {"path": "Desktop/Calculator"}, "depends_on": ["file"]},
        {"id": "run", "tool": "run_editor_source", "args": {"path": "Desktop/Calculator/Main.java"}, "depends_on": ["editor"]}
    ]})}}
    agent = Agent(llm, registry)
    reply = agent.reply(request_text)
    assert not reply.startswith("Error:")
    calls = [call.args for call in registry.execute.call_args_list]
    assert [name for name, _ in calls] == [
        "create_folder", "create_text_file", "open_project_folder", "run_editor_source"]
    assert calls[-1][1]["path"] == "Desktop/Calculator/Main.java"
    source = tmp_path / "Main.java"
    source.write_text(calls[1][1]["content"], encoding="utf-8")
    rows = json.loads(run_source(source))
    assert [row["exit_code"] for row in rows] == [0, 0]
    assert rows[-1]["stdout"].strip() == "Sum: 30"


def _make_calculator_controls(display_ref, invoked):
    button_ids = [
        "clearButton",
        *(f"num{d}Button" for d in range(10)),
        "decimalSeparatorButton",
        "plusButton",
        "minusButton",
        "multiplyButton",
        "divideButton",
        "negateButton",
        "percentButton",
        "equalButton",
    ]
    controls = []
    for aid in button_ids:
        def _make_btn(button_id):
            return type("Btn", (), {
                "element_info": type("Info", (), {"automation_id": button_id})(),
                "invoke": lambda self, b=button_id: invoked.append(b),
            })()
        controls.append(_make_btn(aid))
    controls.append(type("Display", (), {
        "element_info": type("Info", (), {"automation_id": "CalculatorResults"})(),
        "window_text": lambda self: display_ref[0],
    })())
    return controls


def test_calculator_uia_compute_opens_restores_and_reads_result(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace
    from assistant.config import load_config
    from assistant.security.audit import AuditLog
    from assistant.security.policy import Policy
    from assistant.tools import apps

    config = load_config()
    policy = Policy(config)
    registry = ToolRegistry(policy=policy, audit=AuditLog(tmp_path / "audit.jsonl"))

    invoked = []
    display_ref = ["Display is 6,000"]
    restored = []
    minimized_state = [True]
    win_controls = _make_calculator_controls(display_ref, invoked)

    calc_window = SimpleNamespace(
        handle=101,
        process_id=lambda: 500,
        is_visible=lambda: True,
        is_minimized=lambda: minimized_state[0],
        restore=lambda: (restored.append(True), minimized_state.__setitem__(0, False)),
        descendants=lambda: [] if minimized_state[0] else win_controls,
    )
    started = []
    calc_exe = tmp_path / "WindowsApps" / "Microsoft.WindowsCalculator_1.0_x64__8wekyb3d8bbwe" / "CalculatorApp.exe"
    calc_exe.parent.mkdir(parents=True)
    calc_exe.touch()

    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.setattr(apps.os, "startfile", lambda target: started.append(target), raising=False)
    monkeypatch.setattr(apps.psutil, "Process", lambda pid: SimpleNamespace(exe=lambda: str(calc_exe)))
    monkeypatch.setattr(apps.psutil, "process_iter", lambda *a, **kw: [SimpleNamespace(info={"name": "CalculatorApp.exe"})])
    # First call (before open_app): no windows; subsequent calls: minimized Calculator window.
    window_lists = iter([[], [calc_window]])
    monkeypatch.setitem(sys.modules, "pywinauto", SimpleNamespace(
        Desktop=lambda **kw: SimpleNamespace(windows=lambda: next(window_lists, [calc_window]))
    ))

    apps.register_app_tools(registry, policy)

    class FailLLM:
        def chat(self, *args, **kwargs):
            raise AssertionError("Calculator request must not invoke LLM")

    agent = Agent(FailLLM(), registry, route_intent=True)
    reply = agent.reply("Open Calculator and calculate 125 * 48.")
    assert reply == "Calculated 125 * 48 in Calculator: 6,000"
    assert len(started) == 1 and started[0].startswith("shell:AppsFolder\\")
    assert restored == [True]
    assert invoked == [
        "clearButton",
        "num1Button", "num2Button", "num5Button",
        "multiplyButton",
        "num4Button", "num8Button",
        "equalButton",
    ]


@pytest.mark.parametrize("prompt,expected_buttons", [
    ("Calculate -5 + 12.5 in Calculator", [
        "clearButton", "num5Button", "negateButton", "plusButton",
        "num1Button", "num2Button", "decimalSeparatorButton", "num5Button", "equalButton",
    ]),
    ("Use Calculator to compute 50 percent", [
        "clearButton", "num5Button", "num0Button", "percentButton", "equalButton",
    ]),
    ("Open Windows Calculator and compute 10 times 3 =", [
        "clearButton", "num1Button", "num0Button", "multiplyButton", "num3Button", "equalButton",
    ]),
])
def test_calculator_agent_phrasings_and_negative_cases(tmp_path, monkeypatch, prompt, expected_buttons):
    import sys
    from types import SimpleNamespace
    from assistant.config import load_config
    from assistant.security.audit import AuditLog
    from assistant.security.policy import Policy
    from assistant.tools import apps

    config = load_config()
    policy = Policy(config)
    registry = ToolRegistry(policy=policy, audit=AuditLog(tmp_path / "audit.jsonl"))

    invoked = []
    display_ref = ["Display is 42"]
    win_controls = _make_calculator_controls(display_ref, invoked)
    calc_window = SimpleNamespace(
        handle=202,
        process_id=lambda: 501,
        is_visible=lambda: True,
        is_minimized=lambda: False,
        restore=lambda: None,
        descendants=lambda: win_controls,
    )
    calc_exe = tmp_path / "WindowsApps" / "Microsoft.WindowsCalculator_1.0_x64__8wekyb3d8bbwe" / "CalculatorApp.exe"
    calc_exe.parent.mkdir(parents=True)
    calc_exe.touch()

    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.setattr(apps.psutil, "Process", lambda pid: SimpleNamespace(exe=lambda: str(calc_exe)))
    monkeypatch.setitem(sys.modules, "pywinauto", SimpleNamespace(
        Desktop=lambda **kw: SimpleNamespace(windows=lambda: [calc_window])
    ))
    apps.register_app_tools(registry, policy)

    agent = Agent(None, registry, route_intent=True)
    assert agent.reply(prompt).endswith(": 42")
    assert invoked == expected_buttons

    # Negative: non-arithmetic expressions and parentheses rejected safely
    assert registry.execute("calculate_in_calculator", {"expression": "125 & whoami"}).startswith("Error:")
    assert registry.execute("calculate_in_calculator", {"expression": "(10 + 20) * 3"}).startswith("Error:")
    assert registry.execute("calculate_in_calculator", {"expression": "10 +"}).startswith("Error:")

    # Negative: divide-by-zero display surfaces as Error
    display_ref[0] = "Display is Cannot divide by zero"
    assert registry.execute("calculate_in_calculator", {"expression": "1 / 0"}).startswith("Error:")

    # Negative: removing calculator from policy allowlist blocks calculation
    policy.apps.pop("calculator", None)
    assert registry.execute("calculate_in_calculator", {"expression": "1 + 1"}).startswith("Error:")


def test_app_windows_filters_dwm_cloaked_uwp_window(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace
    from assistant.config import load_config
    from assistant.security.audit import AuditLog
    from assistant.security.policy import Policy
    from assistant.tools import apps

    config = load_config()
    policy = Policy(config)
    registry = ToolRegistry(policy=policy, audit=AuditLog(tmp_path / "audit.jsonl"))

    calc_exe = tmp_path / "WindowsApps" / "Microsoft.WindowsCalculator_1.0_x64__8wekyb3d8bbwe" / "CalculatorApp.exe"
    calc_exe.parent.mkdir(parents=True)
    calc_exe.touch()
    host_exe = tmp_path / "ApplicationFrameHost.exe"
    host_exe.touch()

    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    # hwnd 10 is cloaked CoreWindow (pid 100); hwnd 20 is real ApplicationFrameWindow (pid 200 -> child pid 100)
    monkeypatch.setattr(apps, "_is_cloaked", lambda hwnd: hwnd == 10)
    monkeypatch.setattr(apps.psutil, "Process", lambda pid: SimpleNamespace(exe=lambda: str(calc_exe if pid == 100 else host_exe)))

    fake_win32gui = SimpleNamespace(
        EnumWindows=lambda cb, _: (cb(10, None), cb(20, None)),
        IsWindowVisible=lambda hwnd: True,
        IsIconic=lambda hwnd: False,
        GetWindowPlacement=lambda hwnd: (0, 1, None, None, None),
        GetForegroundWindow=lambda: 20,
        EnumChildWindows=lambda hwnd, cb, _: cb(21, None) if hwnd == 20 else None,
    )
    fake_win32process = SimpleNamespace(
        GetWindowThreadProcessId=lambda hwnd: (1, {10: 100, 20: 200, 21: 100}[hwnd]),
    )
    monkeypatch.setitem(sys.modules, "win32gui", fake_win32gui)
    monkeypatch.setitem(sys.modules, "win32process", fake_win32process)
    monkeypatch.setitem(sys.modules, "pywinauto", SimpleNamespace(
        Desktop=lambda **kw: SimpleNamespace(window=lambda **wkw: None, windows=lambda: [])
    ))

    apps.register_app_tools(registry, policy)
    rows = json.loads(registry.execute("list_app_windows", {"name": "calculator"}))
    assert len(rows) == 1
    assert rows[0]["pid"] == 100
