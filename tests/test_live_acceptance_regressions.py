import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from assistant.config import PROJECT_ROOT, load_config
from assistant.core.agent import Agent
from assistant.security.audit import AuditLog
from assistant.security.policy import Policy
from assistant.tools import files
from assistant.tools.desktop import register_desktop_tools
from assistant.tools.registry import ToolRegistry


@pytest.fixture
def live_workspace(tmp_path):
    with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "data") as directory:
        root = Path(directory)
        config = load_config()
        policy = Policy(config, roots=[root])
        policy.folders["desktop"] = root
        approvals = []
        registry = ToolRegistry(
            policy=policy,
            confirm=lambda name, args: bool(approvals and approvals.pop(0)),
            audit=AuditLog(tmp_path / "audit.jsonl"),
        )
        files.register_file_tools(registry, policy, config.file_tools)
        yield root, registry, approvals, config


class FailIfCalledLLM:
    def chat(self, *args, **kwargs):
        raise AssertionError("Explicit deterministic request must not call LLM/planner")


def test_screen_description_routes_before_task_planner(tmp_path, monkeypatch):
    from assistant.tools import desktop
    from PIL import ImageGrab

    monkeypatch.setattr(desktop, "sleep", lambda _: None)
    monkeypatch.setattr(ImageGrab, "grab", lambda: Image.new("RGB", (100, 100)))
    vision_calls = []

    def vision_chat(**kwargs):
        vision_calls.append(kwargs)
        return {"message": {"content": "Calculator is visible."}}

    registry = ToolRegistry(policy=object(), confirm=lambda *_: True, audit=AuditLog(tmp_path / "audit.jsonl"))
    register_desktop_tools(registry, SimpleNamespace(chat=vision_chat), "moondream")
    agent = Agent(FailIfCalledLLM(), registry, route_intent=True)

    assert agent.reply("Describe my screen") == "Calculator is visible."
    assert agent.reply("What is on my screen?") == "Calculator is visible."
    assert len(vision_calls) == 2


def test_explicit_create_text_file_with_full_path_and_exact_content(live_workspace):
    root, registry, _, _ = live_workspace
    target = root / "ClemProbe" / "note.txt"
    target.parent.mkdir()
    agent = Agent(FailIfCalledLLM(), registry, route_intent=True)

    result = agent.reply(f"Create a text file at {target} containing exactly Live Clem test")
    assert result.startswith("Created file:"), result
    assert target.read_text(encoding="utf-8") == "Live Clem test"


def test_explicit_delete_and_recycle_folder_with_full_path(live_workspace, monkeypatch):
    root, registry, approvals, _ = live_workspace
    recycled = []
    monkeypatch.setattr(files, "send2trash", lambda path: (recycled.append(path), Path(path).rmdir()))
    agent = Agent(FailIfCalledLLM(), registry, route_intent=True)

    probe1 = root / "ClemProbe1"
    probe1.mkdir()
    approvals.append(True)
    result1 = agent.reply(f"Delete folder {probe1}")
    assert result1 == "Sent the folder to the Recycle Bin."
    assert not probe1.exists()

    probe2 = root / "ClemProbe2"
    probe2.mkdir()
    approvals.append(True)
    result2 = agent.reply(f"Recycle folder {probe2}")
    assert result2 == "Sent the folder to the Recycle Bin."
    assert not probe2.exists()
    assert recycled == [str(probe1), str(probe2)]


def test_targeted_memory_recall_ranks_matches_and_never_substitutes_unrelated(tmp_path):
    from assistant.core.memory import Memory, register_memory_tools

    memory = Memory(tmp_path / "memory.sqlite3")
    registry = ToolRegistry(audit=AuditLog(tmp_path / "audit.jsonl"))
    register_memory_tools(registry, memory)
    agent = Agent(FailIfCalledLLM(), registry, memory=memory, route_intent=True)

    agent.reply("Remember that my earlier test phrase is amber fox")
    agent.reply("Remember that my Clem live test phrase is cobalt penguin")

    reply = agent.reply("Recall my Clem live test phrase")
    assert "cobalt penguin" in reply
    assert "amber fox" not in reply

    miss = agent.reply("Recall my passport number")
    assert "amber fox" not in miss
    assert "cobalt penguin" not in miss
    assert "No matching" in miss


def test_list_windows_and_notepad_input_use_win32_when_uia_enumeration_is_empty(tmp_path, monkeypatch):
    import sys
    import win32gui
    import win32process
    from assistant.tools import apps

    binary = tmp_path / "notepad.exe"
    binary.touch()
    config = load_config()
    config.apps = {"notepad": str(binary)}
    policy = Policy(config)
    registry = ToolRegistry(policy=policy, confirm=lambda *_: True, audit=AuditLog(tmp_path / "audit.jsonl"))

    value = [""]
    editor = SimpleNamespace(
        is_visible=lambda: True,
        is_enabled=lambda: True,
        is_editable=lambda: True,
        get_value=lambda: value[0],
        iface_value=SimpleNamespace(SetValue=lambda text: value.__setitem__(0, text)),
    )
    uia_wrapper = SimpleNamespace(
        descendants=lambda **kwargs: [editor],
        capture_as_image=lambda: Image.new("RGB", (10, 10)),
    )
    monkeypatch.setitem(
        sys.modules,
        "pywinauto",
        SimpleNamespace(
            Desktop=lambda **_: SimpleNamespace(
                windows=lambda: [],
                window=lambda handle=None: SimpleNamespace(wrapper_object=lambda: uia_wrapper),
            )
        ),
    )

    monkeypatch.setattr(win32gui, "EnumWindows", lambda cb, _: cb(999, None))
    monkeypatch.setattr(win32gui, "EnumChildWindows", lambda hwnd, cb, _: cb(1000, None))
    monkeypatch.setattr(win32gui, "IsWindowVisible", lambda hwnd: hwnd == 999)
    monkeypatch.setattr(win32gui, "IsIconic", lambda hwnd: False)
    monkeypatch.setattr(win32gui, "GetWindowPlacement", lambda hwnd: (0, 1, (0, 0), (0, 0), (0, 0, 100, 100)))
    monkeypatch.setattr(win32gui, "GetForegroundWindow", lambda: 999)
    monkeypatch.setattr(
        win32process,
        "GetWindowThreadProcessId",
        lambda hwnd: (1, 101) if hwnd == 999 else (1, 202),
    )
    monkeypatch.setattr(
        apps.psutil,
        "Process",
        lambda pid: SimpleNamespace(
            exe=lambda: r"C:\Windows\System32\ApplicationFrameHost.exe" if pid == 101 else str(binary)
        ),
    )

    apps.register_app_tools(registry, policy)
    agent = Agent(FailIfCalledLLM(), registry, route_intent=True)

    windows = json.loads(agent.reply("List windows for Notepad"))
    assert len(windows) == 1
    assert windows[0]["visible"] is True
    assert windows[0]["pid"] == 202

    assert agent.reply("Type Hello from Clem live test in Notepad") == "Inserted the text in Notepad."
    assert value == ["Hello from Clem live test"]
    value[0] = ""
    editor.iface_value.SetValue = lambda _: None
    assert "Could not verify the text insertion" in agent.reply("Type Unverified in Notepad")


def test_open_app_verifies_launch_and_reports_crash_or_missing_window(tmp_path, monkeypatch, caplog):
    import win32gui
    import logging
    from assistant.tools import apps

    binary = tmp_path / "Code.exe"
    binary.touch()
    config = load_config()
    config.apps = {"vs code": str(binary)}
    policy = Policy(config)
    registry = ToolRegistry(policy=policy, audit=AuditLog(tmp_path / "audit.jsonl"))
    apps.register_app_tools(registry, policy)

    monkeypatch.setattr(win32gui, "EnumWindows", lambda cb, _: None)
    monkeypatch.setattr(apps.psutil, "process_iter", lambda *args, **kwargs: [])

    class CrashedProcess:
        pid = 4321

        def poll(self):
            return 0x80000003

    monkeypatch.setattr(apps.subprocess, "Popen", lambda *args, **kwargs: CrashedProcess())
    logger = logging.getLogger("clem")
    logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.INFO, logger="clem"):
            result = registry.execute("open_app", {"name": "vs code"})
    finally:
        logger.removeHandler(caplog.handler)
    assert result.startswith("Error:")
    assert "0x80000003" in result
    assert repr(str(binary)) in caplog.text
    assert "session_id" in caplog.text and "integrity" in caplog.text
    assert "App launch exited" in caplog.text


def test_open_app_reports_silent_exit_without_window_or_process(tmp_path, monkeypatch):
    import win32gui
    from assistant.tools import apps

    binary = tmp_path / "Code.exe"
    binary.touch()
    config = load_config()
    config.apps = {"vs code": str(binary)}
    policy = Policy(config)
    registry = ToolRegistry(policy=policy, audit=AuditLog(tmp_path / "audit.jsonl"))
    apps.register_app_tools(registry, policy)

    monkeypatch.setattr(win32gui, "EnumWindows", lambda cb, _: None)
    monkeypatch.setattr(apps.psutil, "process_iter", lambda *args, **kwargs: [])
    clock = iter([0.0, 0.0, 5.0])
    monkeypatch.setattr("time.monotonic", lambda: next(clock, 5.0))
    monkeypatch.setattr("time.sleep", lambda _: None)

    class SilentExitProcess:
        pid = 4322

        def poll(self):
            return 0

    monkeypatch.setattr(apps.subprocess, "Popen", lambda *args, **kwargs: SilentExitProcess())
    result = registry.execute("open_app", {"name": "vs code"})
    assert result.startswith("Error:")


def test_java_project_plan_rejects_parent_run_without_source_and_accepts_repaired_plan(live_workspace):
    from unittest.mock import Mock
    from assistant.tools.code_executor import register_code_tools

    root, registry, approvals, _ = live_workspace
    register_code_tools(registry)
    confirm_calls = []
    registry._confirm = lambda name, args: (confirm_calls.append((name, args)), True)[1]

    invalid_plan = {
        "actions": [
            {"id": "run", "tool": "run_java_project", "args": {"path": str(root)}},
        ]
    }
    valid_plan = {
        "actions": [
            {"id": "folder", "tool": "create_folder", "args": {"path": str(root / "ClemLiveCalculator")}},
            {
                "id": "main",
                "tool": "create_text_file",
                "depends_on": ["folder"],
                "args": {
                    "path": str(root / "ClemLiveCalculator" / "Main.java"),
                    "content": "public class Main { public static void main(String[] args) { System.out.println(\"Sum: 30\"); } }",
                },
            },
            {
                "id": "run",
                "tool": "run_java_project",
                "depends_on": ["main"],
                "args": {"path": str(root / "ClemLiveCalculator")},
                "expected_stdout": "Sum: 30",
            },
        ]
    }

    llm = Mock()
    llm.chat.side_effect = [
        {"message": {"content": json.dumps(invalid_plan)}},
        {"message": {"content": json.dumps(valid_plan)}},
    ]
    agent = Agent(llm, registry, route_intent=True)
    result = agent.reply(f"Create and run a Java project named ClemLiveCalculator in {root}")

    assert "Error:" not in result, result
    assert (root / "ClemLiveCalculator" / "Main.java").is_file()
    assert len(confirm_calls) == 1
    assert Path(confirm_calls[0][1]["path"]) == (root / "ClemLiveCalculator")
    assert "Sum: 30" in result


def test_multistep_create_still_routes_to_task_planner(live_workspace):
    from unittest.mock import Mock

    root, registry, _, _ = live_workspace
    plan = {
        "actions": [
            {"id": "dir", "tool": "create_folder", "args": {"path": "Desktop/Study"}},
            {
                "id": "note",
                "tool": "create_text_file",
                "depends_on": ["dir"],
                "args": {"path": "Desktop/Study/note.txt", "content": "Revision"},
            },
        ]
    }
    llm = Mock()
    llm.chat.return_value = {"message": {"content": json.dumps(plan)}}
    agent = Agent(llm, registry, route_intent=True)

    result = agent.reply("Make a folder called Study on my Desktop and put a file named note.txt inside it containing exactly Revision.")
    assert "Error:" not in result
    assert (root / "Study" / "note.txt").read_text(encoding="utf-8") == "Revision"
    assert llm.chat.call_count == 1


def test_focus_reports_uipi_access_denied_explicitly(tmp_path, monkeypatch):
    import sys
    import pywintypes
    import win32gui
    import win32process
    from assistant.tools import apps

    binary = tmp_path / "notepad.exe"
    binary.touch()
    config = load_config()
    config.apps = {"notepad": str(binary)}
    policy = Policy(config)
    registry = ToolRegistry(policy=policy, confirm=lambda *_: True, audit=AuditLog(tmp_path / "audit.jsonl"))

    monkeypatch.setitem(
        sys.modules,
        "pywinauto",
        SimpleNamespace(Desktop=lambda **_: SimpleNamespace(windows=lambda: [], window=lambda handle=None: None)),
    )
    monkeypatch.setattr(win32gui, "EnumWindows", lambda cb, _: cb(888, None))
    monkeypatch.setattr(win32gui, "IsWindowVisible", lambda hwnd: hwnd == 888)
    monkeypatch.setattr(win32gui, "IsIconic", lambda hwnd: False)
    monkeypatch.setattr(win32gui, "GetForegroundWindow", lambda: 0)
    monkeypatch.setattr(win32process, "GetWindowThreadProcessId", lambda hwnd: (1, 555))
    monkeypatch.setattr(apps.psutil, "Process", lambda pid: SimpleNamespace(exe=lambda: str(binary)))

    def deny_focus(hwnd):
        raise pywintypes.error(5, "SetForegroundWindow", "Access is denied.")

    monkeypatch.setattr(win32gui, "SetForegroundWindow", deny_focus)
    apps.register_app_tools(registry, policy)
    result = Agent(FailIfCalledLLM(), registry, route_intent=True).reply("Focus Notepad")
    assert "UIPI" in result or "denied access" in result.lower()




