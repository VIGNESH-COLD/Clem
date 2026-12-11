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


def test_settings_policy_and_direct_match(tmp_path):
    policy = Policy(load_config())
    expected_uri = r"shell:AppsFolder\windows.immersivecontrolpanel_cw5n1h2txyewy!microsoft.windows.immersivecontrolpanel"
    assert policy.canonical_app_name("settings") == "settings"
    assert policy.canonical_app_name("Windows Settings") == "settings"
    assert policy.resolve_app("settings") == expected_uri
    assert policy.resolve_app("Windows Settings") == expected_uri

    registry = ToolRegistry(policy=policy, audit=AuditLog(tmp_path / "audit.jsonl"))
    apps.register_app_tools(registry, policy)
    assert registry.match_direct_app("open Windows Settings") == "settings"
    assert registry.match_direct_app("open settings") == "settings"
    assert registry.match_direct_app("open nonexistent app") is None
    with pytest.raises(PolicyError):
        policy.resolve_app("nonexistent app")


def _setup_mocked_settings_env(tmp_path, monkeypatch, *, proc_map, child_map=None, visible_hwnds=None):
    import sys
    from types import SimpleNamespace
    import win32con
    import win32gui
    import win32process

    monkeypatch.setenv("SystemRoot", str(tmp_path))
    expected_exe = tmp_path / "ImmersiveControlPanel" / "SystemSettings.exe"
    expected_exe.parent.mkdir(parents=True, exist_ok=True)
    expected_exe.touch()

    rogue_exe = tmp_path / "OtherDir" / "SystemSettings.exe"
    rogue_exe.parent.mkdir(parents=True, exist_ok=True)
    rogue_exe.touch()

    visible = set(visible_hwnds if visible_hwnds is not None else ())
    child_map = child_map or {}
    state = {"focused": False, "minimized": False, "maximized": False, "closed": []}

    uia_button = SimpleNamespace(
        element_info=SimpleNamespace(control_type="Button"),
        is_visible=lambda: True,
        window_text=lambda: "System",
    )
    uia_wrapper = SimpleNamespace(descendants=lambda **_: [uia_button], capture_as_image=lambda: None)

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
    monkeypatch.setattr(
        win32gui,
        "EnumWindows",
        lambda cb, _: [cb(hwnd, None) for hwnd in sorted(visible)],
    )
    monkeypatch.setattr(
        win32gui,
        "EnumChildWindows",
        lambda hwnd, cb, _: [cb(child, None) for child in child_map.get(hwnd, ())],
    )
    monkeypatch.setattr(win32gui, "IsWindowVisible", lambda hwnd: hwnd in visible)
    monkeypatch.setattr(win32gui, "IsIconic", lambda hwnd: state["minimized"])
    monkeypatch.setattr(
        win32gui,
        "GetWindowPlacement",
        lambda hwnd: (0, win32con.SW_SHOWMAXIMIZED if state["maximized"] else win32con.SW_SHOWNORMAL, (0, 0), (0, 0), (0, 0, 100, 100)),
    )
    monkeypatch.setattr(win32gui, "GetForegroundWindow", lambda: next(iter(visible), 0) if state["focused"] else 0)

    def show_window(hwnd, cmd):
        if cmd == win32con.SW_MINIMIZE:
            state["minimized"] = True
            state["maximized"] = False
        elif cmd == win32con.SW_MAXIMIZE:
            state["maximized"] = True
            state["minimized"] = False
        elif cmd == win32con.SW_RESTORE:
            state["minimized"] = False
            state["maximized"] = False

    def set_foreground(hwnd):
        state["focused"] = True

    def post_message(hwnd, msg, wparam, lparam):
        if msg == win32con.WM_CLOSE:
            state["closed"].append(hwnd)
            visible.discard(hwnd)
        return True

    monkeypatch.setattr(win32gui, "ShowWindow", show_window)
    monkeypatch.setattr(win32gui, "SetForegroundWindow", set_foreground)
    monkeypatch.setattr(win32gui, "PostMessage", post_message)

    all_hwnd_pids = {**proc_map}
    monkeypatch.setattr(
        win32process,
        "GetWindowThreadProcessId",
        lambda hwnd: (1, all_hwnd_pids[hwnd][0]),
    )
    pid_to_exe = {pid: exe for pid, exe in all_hwnd_pids.values()}
    monkeypatch.setattr(
        apps.psutil,
        "Process",
        lambda pid: SimpleNamespace(exe=lambda: pid_to_exe[pid]),
    )

    return expected_exe, rogue_exe, state


def test_settings_open_app_full_path_matching(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    config = load_config()
    policy = Policy(config)
    started = []
    monkeypatch.setattr(apps.os, "startfile", lambda uri: started.append(uri))

    # 1. Direct SystemSettings.exe window (case-insensitive full path)
    expected_exe, rogue_exe, _ = _setup_mocked_settings_env(
        tmp_path,
        monkeypatch,
        proc_map={100: (501, str(tmp_path / "ImmersiveControlPanel" / "SystemSettings.exe").upper())},
        visible_hwnds=[100],
    )
    monkeypatch.setattr(apps.psutil, "process_iter", lambda *a, **kw: [])
    registry = ToolRegistry(policy=policy, audit=AuditLog(tmp_path / "audit1.jsonl"))
    apps.register_app_tools(registry, policy)
    assert registry.execute("open_app", {"name": "settings"}) == "Opened settings."
    assert started == [policy.resolve_app("settings")]

    # 2. ApplicationFrameHost.exe-hosted child window
    _setup_mocked_settings_env(
        tmp_path,
        monkeypatch,
        proc_map={
            200: (600, r"C:\Windows\System32\ApplicationFrameHost.exe"),
            201: (601, str(expected_exe)),
        },
        child_map={200: [201]},
        visible_hwnds=[200],
    )
    registry = ToolRegistry(policy=policy, audit=AuditLog(tmp_path / "audit2.jsonl"))
    apps.register_app_tools(registry, policy)
    assert registry.execute("open_app", {"name": "Windows Settings"}) == "Opened settings."

    # 3. _has_running_process and list_running_apps via full exe path
    _setup_mocked_settings_env(tmp_path, monkeypatch, proc_map={}, visible_hwnds=[])
    monkeypatch.setattr(
        apps.psutil,
        "process_iter",
        lambda *a, **kw: [SimpleNamespace(info={"name": "SystemSettings.exe", "exe": str(expected_exe).lower()})],
    )
    registry = ToolRegistry(policy=policy, audit=AuditLog(tmp_path / "audit3.jsonl"))
    apps.register_app_tools(registry, policy)
    assert registry.execute("open_app", {"name": "settings"}) == "Opened settings."
    assert "settings" in json.loads(registry.execute("list_running_apps", {}))

    # 4. SystemSettings.exe in another directory must NOT match (direct, hosted, or process_iter)
    _setup_mocked_settings_env(
        tmp_path,
        monkeypatch,
        proc_map={
            300: (700, str(rogue_exe)),
            301: (701, r"C:\Windows\System32\ApplicationFrameHost.exe"),
            302: (702, str(rogue_exe)),
        },
        child_map={301: [302]},
        visible_hwnds=[300, 301],
    )
    monkeypatch.setattr(
        apps.psutil,
        "process_iter",
        lambda *a, **kw: [SimpleNamespace(info={"name": "SystemSettings.exe", "exe": str(rogue_exe)})],
    )
    clock = iter([0.0, 0.0, 5.0])
    monkeypatch.setattr("time.monotonic", lambda: next(clock, 5.0))
    monkeypatch.setattr("time.sleep", lambda _: None)
    registry = ToolRegistry(policy=policy, audit=AuditLog(tmp_path / "audit4.jsonl"))
    apps.register_app_tools(registry, policy)
    assert registry.execute("open_app", {"name": "settings"}) == "Error: settings did not open a visible window or running process."
    assert "settings" not in json.loads(registry.execute("list_running_apps", {}))


def test_settings_controls_and_negative_checks(tmp_path, monkeypatch):
    config = load_config()
    policy = Policy(config)
    monkeypatch.setattr(apps.os, "startfile", lambda uri: None)
    monkeypatch.setattr(apps.psutil, "process_iter", lambda *a, **kw: [])

    expected_exe, _, state = _setup_mocked_settings_env(
        tmp_path,
        monkeypatch,
        proc_map={
            200: (600, r"C:\Windows\System32\ApplicationFrameHost.exe"),
            201: (601, str(tmp_path / "ImmersiveControlPanel" / "SystemSettings.exe")),
        },
        child_map={200: [201]},
        visible_hwnds=[200],
    )
    assert expected_exe.is_file()

    registry = ToolRegistry(policy=policy, confirm=lambda *_: True, audit=AuditLog(tmp_path / "audit.jsonl"))
    apps.register_app_tools(registry, policy)

    # Unknown app names rejected
    assert registry.execute("open_app", {"name": "unknown_tool_app"}).startswith("Error:")
    assert registry.execute("focus_app", {"name": "unknown_tool_app"}).startswith("Error:")

    # apply_window_input blocked for settings and alias
    for target in ("settings", "Windows Settings"):
        result = registry.execute(
            "apply_window_input",
            {"name": target, "hwnd": 200, "pid": 601, "bounds": [0, 0, 100, 100], "operation": "click", "x": 10, "y": 10},
        )
        assert result == "Error: Windows Settings cannot be modified or controlled."

    # focus_app, resize_app, inspect_app, and close_app remain allowed
    assert registry.execute("open_app", {"name": "settings"}) == "Opened settings."
    assert registry.execute("focus_app", {"name": "settings"}) == "Switched to settings."
    assert state["focused"] is True
    assert registry.execute("resize_app", {"name": "settings", "action": "maximize"}) == "Maximize completed for settings."
    assert state["maximized"] is True
    assert "Button: System" in registry.execute("inspect_app", {"name": "settings"})
    assert registry.execute("close_app", {"name": "settings"}) == "Closed the settings window(s)."
    assert state["closed"] == [200]


def test_visual_check_open_state_and_content(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace
    from PIL import Image
    import win32gui
    import win32process

    notepad_exe = tmp_path / "notepad.exe"
    notepad_exe.touch()
    config = load_config()
    config.apps = {
        "notepad": str(notepad_exe),
        "calculator": r"shell:AppsFolder\Microsoft.WindowsCalculator_8wekyb3d8bbwe!App",
    }
    policy = Policy(config)

    calc_exe = tmp_path / "WindowsApps" / "Microsoft.WindowsCalculator_1.0_x64__8wekyb3d8bbwe" / "CalculatorApp.exe"
    calc_exe.parent.mkdir(parents=True, exist_ok=True)
    calc_exe.touch()
    monkeypatch.setenv("ProgramFiles", str(tmp_path))

    focused = {"hwnd": 11}
    captures = []
    uia_wrapper = SimpleNamespace(
        descendants=lambda **_: [],
        capture_as_image=lambda: (captures.append(1), Image.new("RGB", (20, 20)))[1],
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
    monkeypatch.setattr(win32gui, "EnumWindows", lambda cb, _: (cb(11, None), cb(12, None)))
    monkeypatch.setattr(win32gui, "IsWindowVisible", lambda hwnd: hwnd in {11, 12})
    monkeypatch.setattr(win32gui, "IsIconic", lambda hwnd: False)
    monkeypatch.setattr(win32gui, "GetForegroundWindow", lambda: focused["hwnd"])
    monkeypatch.setattr(win32process, "GetWindowThreadProcessId", lambda hwnd: (1, 1001 if hwnd == 11 else 1002))
    monkeypatch.setattr(
        apps.psutil,
        "Process",
        lambda pid: SimpleNamespace(exe=lambda: str(notepad_exe) if pid == 1001 else str(calc_exe)),
    )

    # Open-state shortcut works even when vision_client is None
    registry_no_vision = ToolRegistry(policy=policy, audit=AuditLog(tmp_path / "audit_nv.jsonl"))
    apps.register_app_tools(registry_no_vision, policy, vision_client=None)
    assert registry_no_vision.execute("visual_check", {"name": "notepad", "expected": "Notepad is visibly open."}) == "MATCH"
    focused["hwnd"] = 12
    assert registry_no_vision.execute("visual_check", {"name": "calculator", "expected": "Calculator is visibly open."}) == "MATCH"
    assert not captures

    # Content checks still require vision_client when None
    assert registry_no_vision.execute("visual_check", {"name": "notepad", "expected": "Notepad is visible with text in its document area."}) == "Error: Local vision model unavailable."
    assert registry_no_vision.execute("visual_check", {"name": "notepad", "expected": "Notepad's File menu is visibly open."}) == "Error: Local vision model unavailable."

    # Open-state does not call vision_client even when vision_client is configured; content check does
    vision_calls = []

    class MockVision:
        def chat(self, **kwargs):
            vision_calls.append(kwargs["messages"][0]["content"])
            return {"message": {"content": "MATCH"}}

    registry_vision = ToolRegistry(policy=policy, audit=AuditLog(tmp_path / "audit_v.jsonl"))
    apps.register_app_tools(registry_vision, policy, vision_client=MockVision(), vision_model="moondream")

    focused["hwnd"] = 11
    assert registry_vision.execute("visual_check", {"name": "notepad", "expected": "Notepad is visibly open."}) == "MATCH"
    assert vision_calls == []
    assert captures == []

    # Not foregrounded still fails even for open-state check
    focused["hwnd"] = 999
    clock = iter([0.0, 0.0, 5.0])
    monkeypatch.setattr("time.monotonic", lambda: next(clock, 5.0))
    monkeypatch.setattr("time.sleep", lambda _: None)
    assert registry_vision.execute("visual_check", {"name": "notepad", "expected": "Notepad is visibly open."}) == "Error: The target window is not uniquely foregrounded."

    # Content expectations call capture_as_image + vision_client
    focused["hwnd"] = 11
    assert registry_vision.execute("visual_check", {"name": "notepad", "expected": "Notepad is visible with text in its document area."}) == "MATCH"
    assert registry_vision.execute("visual_check", {"name": "notepad", "expected": "Notepad's File menu is visibly open."}) == "MATCH"
    assert len(captures) == 2
    assert len(vision_calls) == 2
