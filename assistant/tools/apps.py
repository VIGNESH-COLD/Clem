"""Allowlisted Windows desktop applications; no arbitrary commands or arguments."""

import os
import logging
import re
import subprocess
from pathlib import Path

import psutil

from assistant.security.policy import Policy, PolicyError
from assistant.tools.registry import ToolErrorResult, ToolRegistry
from assistant.tools.vscode_execution import electron_popen_kwargs

_APP_PACKAGES = {"notepad": "Microsoft.WindowsNotepad", "calculator": "Microsoft.WindowsCalculator"}
logger = logging.getLogger("clem")


def desktop_process_context() -> dict:
    """Report session and token integrity without changing the process token."""
    context = {"pid": os.getpid(), "session_id": None, "integrity": "unavailable"}
    try:
        import win32api
        import win32con
        import win32security
        import win32ts
        context["session_id"] = win32ts.ProcessIdToSessionId(os.getpid())
        token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
        sid = win32security.GetTokenInformation(token, win32security.TokenIntegrityLevel)[0]
        context["integrity"] = win32security.ConvertSidToStringSid(sid)
    except Exception as error:
        context["integrity_error"] = repr(error)
    return context
_CALC_OP_BUTTONS = {
    "+": "plusButton",
    "-": "minusButton",
    "*": "multiplyButton",
    "/": "divideButton",
}
_CALC_TOKEN_RE = re.compile(r"\s*([+-]?(?:\d+(?:\.\d+)?|\.\d+)%?|[+\-*/()])\s*")


def _is_cloaked(hwnd: int) -> bool:
    """Return True when DWM marks a top-level UWP window (e.g. phantom CoreWindow) as cloaked."""
    try:
        import ctypes
        cloaked = ctypes.c_int()
        result = ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        return result == 0 and bool(cloaked.value)
    except Exception:
        return False


def _calculator_button_sequence(expression: str) -> list[str]:
    """Parse an arithmetic expression strictly into Windows Calculator UIA button AutomationIds."""
    if not isinstance(expression, str) or not expression.strip() or len(expression) > 200:
        raise PolicyError("Provide a short arithmetic expression.")
    text = expression.strip()
    text = text.replace("×", "*").replace("÷", "/").replace("−", "-").replace("–", "-").replace("＝", "=")
    text = re.sub(r"\bmultiplied\s+by\b", " * ", text, flags=re.I)
    text = re.sub(r"\bdivided\s+by\b", " / ", text, flags=re.I)
    text = re.sub(r"\btimes\b", " * ", text, flags=re.I)
    text = re.sub(r"\bover\b", " / ", text, flags=re.I)
    text = re.sub(r"\bplus\b", " + ", text, flags=re.I)
    text = re.sub(r"\bminus\b", " - ", text, flags=re.I)
    text = re.sub(r"\s*\bpercent\b", "%", text, flags=re.I)
    text = re.sub(r"(?<=\d)\s*[xX]\s*(?=[+-]?(?:\d|\.))", " * ", text)
    text = re.sub(r"\s*=\s*$", "", text).strip()
    if not text:
        raise PolicyError("Provide an arithmetic expression to calculate.")
    if "(" in text or ")" in text:
        raise PolicyError("Parentheses are not supported in Standard Calculator mode.")

    tokens: list[str] = []
    pos = 0
    while pos < len(text):
        match = _CALC_TOKEN_RE.match(text, pos)
        if not match or match.start() != pos:
            raise PolicyError("Unsupported calculator expression. Use numbers and +, -, *, /, %.")
        token = match.group(1)
        # Re-split signed token as binary operator + operand when preceded by an operand.
        if len(token) > 1 and token[0] in "+-" and tokens and tokens[-1] not in _CALC_OP_BUTTONS:
            tokens.append(token[0])
            token = token[1:]
        tokens.append(token)
        pos = match.end()

    if not tokens or len(tokens) % 2 == 0:
        raise PolicyError("Incomplete arithmetic expression.")

    buttons = ["clearButton"]
    for idx, token in enumerate(tokens):
        if idx % 2 == 1:
            if token not in _CALC_OP_BUTTONS:
                raise PolicyError("Unsupported calculator expression. Use numbers and +, -, *, /, %.")
            buttons.append(_CALC_OP_BUTTONS[token])
            continue
        if token in _CALC_OP_BUTTONS:
            raise PolicyError("Unsupported calculator expression. Use numbers and +, -, *, /, %.")
        negative = token.startswith("-")
        body = token[1:] if token[0] in "+-" else token
        percent = body.endswith("%")
        if percent:
            body = body[:-1]
        if not body or body == "." or body.count(".") > 1:
            raise PolicyError("Unsupported calculator expression. Use numbers and +, -, *, /, %.")
        if body.startswith("."):
            buttons.append("num0Button")
        for ch in body:
            if ch == ".":
                buttons.append("decimalSeparatorButton")
            elif ch.isdigit():
                buttons.append(f"num{ch}Button")
            else:
                raise PolicyError("Unsupported calculator expression. Use numbers and +, -, *, /, %.")
        if negative:
            buttons.append("negateButton")
        if percent:
            buttons.append("percentButton")
    buttons.append("equalButton")
    return buttons


def _normalize_exe_path(path: Path | str) -> str:
    try:
        resolved = Path(path).resolve()
    except OSError:
        resolved = Path(os.path.abspath(os.fspath(path)))
    return os.path.normcase(str(resolved)).casefold()


def _settings_executable() -> Path:
    return Path(os.environ["SystemRoot"]) / "ImmersiveControlPanel" / "SystemSettings.exe"


def _is_open_state_expectation(name: str, expected: str, policy: Policy) -> bool:
    canonical = policy.canonical_app_name(name)
    names = {re.escape(canonical), re.escape(name.strip().casefold())}
    pattern = rf"(?:the\s+)?(?:{'|'.join(sorted(names))})(?:\s+(?:app|application|window))?\s+is\s+visibly\s+open[.!]?"
    return bool(re.fullmatch(pattern, expected.strip().casefold()))


def register_app_tools(registry: ToolRegistry, policy: Policy, vision_client=None, vision_model: str = 'moondream') -> None:
    launched: dict[str, list[tuple[int, float]]] = {}
    launch_handles = {}

    def executable(name: str) -> Path:
        value = policy.resolve_app(name)
        path = Path(os.path.expandvars(value))
        if not path.is_absolute():
            if path.name != value or path.suffix.casefold() != ".exe":
                raise PolicyError("Invalid configured application.")
            windows = Path(os.environ["SystemRoot"])
            path = windows / path if value.casefold() == "explorer.exe" else windows / "System32" / path
        if path.suffix.casefold() != ".exe" or not path.is_file():
            raise PolicyError("Configured application is not installed.")
        return path

    def _expected_executable(key: str) -> Path | None:
        if key == "settings":
            return _settings_executable()
        value = policy.resolve_app(key)
        return None if value.startswith("shell:") else executable(key)

    def _matches_pid(pid: int, expected: Path | None, package: str | None, package_root: Path) -> bool:
        try:
            image = Path(psutil.Process(pid).exe())
        except (psutil.Error, OSError):
            return False
        relative = image.relative_to(package_root) if image.is_relative_to(package_root) else None
        packaged = bool(
            package and relative and relative.parts
            and relative.parts[0].startswith(package + "_")
            and relative.parts[0].endswith("__8wekyb3d8bbwe")
        )
        return (expected is not None and _normalize_exe_path(image) == _normalize_exe_path(expected)) or packaged

    def _matched_window_pid(
        hwnd: int,
        pid: int,
        expected: Path | None,
        package: str | None,
        package_root: Path,
        win32gui,
        win32process,
    ) -> int | None:
        if _matches_pid(pid, expected, package, package_root):
            return pid
        try:
            image_name = Path(psutil.Process(pid).exe()).name.casefold()
        except (psutil.Error, OSError):
            image_name = ""
        if image_name != "applicationframehost.exe":
            return None
        children: list[int] = []
        win32gui.EnumChildWindows(hwnd, lambda child, _: children.append(child) or True, None)
        for child in children:
            _, child_pid = win32process.GetWindowThreadProcessId(child)
            if child_pid != pid and _matches_pid(child_pid, expected, package, package_root):
                return child_pid
        return None

    class _NativeWindow:
        def __init__(self, hwnd: int, pid: int):
            self.handle = hwnd
            self._pid = pid

        def process_id(self) -> int:
            return self._pid

        def is_visible(self) -> bool:
            import win32gui
            return bool(win32gui.IsWindowVisible(self.handle))

        def is_minimized(self) -> bool:
            import win32gui
            return bool(win32gui.IsIconic(self.handle))

        def is_maximized(self) -> bool:
            import win32con
            import win32gui
            return win32gui.GetWindowPlacement(self.handle)[1] == win32con.SW_SHOWMAXIMIZED

        def has_focus(self) -> bool:
            import win32gui
            return win32gui.GetForegroundWindow() == self.handle

        def _show(self, command: int) -> None:
            import pywintypes
            import win32gui
            try:
                win32gui.ShowWindow(self.handle, command)
            except pywintypes.error as error:
                if getattr(error, "winerror", None) == 5:
                    raise PolicyError("Windows denied access to the target window (check elevation/UIPI).") from None
                raise

        def set_focus(self) -> None:
            import pywintypes
            import win32con
            import win32gui
            if self.is_minimized():
                self._show(win32con.SW_RESTORE)
            try:
                win32gui.SetForegroundWindow(self.handle)
            except pywintypes.error as error:
                if getattr(error, "winerror", None) == 5:
                    raise PolicyError("Windows denied access to focus the target window (check elevation/UIPI).") from None

        def minimize(self) -> None:
            import win32con
            self._show(win32con.SW_MINIMIZE)

        def maximize(self) -> None:
            import win32con
            self._show(win32con.SW_MAXIMIZE)

        def restore(self) -> None:
            import win32con
            self._show(win32con.SW_RESTORE)

        def _uia(self):
            from pywinauto import Desktop
            return Desktop(backend="uia").window(handle=self.handle).wrapper_object()

        def descendants(self, **kwargs):
            return self._uia().descendants(**kwargs)

        def capture_as_image(self):
            return self._uia().capture_as_image()

    def app_windows(name: str):
        import pywintypes
        import win32gui
        import win32process
        from pywinauto import Desktop

        key = policy.canonical_app_name(name)
        expected = _expected_executable(key)
        package = _APP_PACKAGES.get(key)
        package_root = Path(os.environ["ProgramFiles"]) / "WindowsApps"

        desktop = Desktop(backend="uia")
        if hasattr(desktop, "window"):
            matched = []
            handles: list[int] = []
            try:
                win32gui.EnumWindows(lambda hwnd, _: handles.append(hwnd) or True, None)
            except pywintypes.error:
                handles = []
            for hwnd in handles:
                try:
                    if not win32gui.IsWindowVisible(hwnd) or _is_cloaked(hwnd):
                        continue
                    _, pid = win32process.GetWindowThreadProcessId(hwnd)
                    matched_pid = _matched_window_pid(hwnd, pid, expected, package, package_root, win32gui, win32process)
                    if matched_pid is not None:
                        matched.append(_NativeWindow(hwnd, matched_pid))
                except (psutil.Error, OSError, pywintypes.error):
                    continue
            if matched:
                yield from matched
                return

        for window in desktop.windows():
            try:
                handle = getattr(window, "handle", None)
                if handle is not None and _is_cloaked(handle):
                    continue
                pid = window.process_id()
                if _matches_pid(pid, expected, package, package_root):
                    yield window
            except (psutil.Error, OSError):
                continue

    @registry.tool(explicit_only=True, risk="confirm", app_args=("name",))
    def apply_window_input(name: str, hwnd: int, pid: int, bounds: list[int], operation: str,
                           value: str = "", x: int = 0, y: int = 0) -> str:
        """Apply one approved input to the same visible allowlisted window shown in the screenshot."""
        import pyautogui as gui
        import win32gui

        if policy.canonical_app_name(name) == "settings":
            raise PolicyError("Windows Settings cannot be modified or controlled.")
        window = next((item for item in app_windows(name) if item.handle == hwnd
                       and item.process_id() == pid and item.is_visible()), None)
        if window is None:
            raise PolicyError("The observed application window is unavailable.")
        window.set_focus()
        if registry.cancellation.get()() or win32gui.GetForegroundWindow() != hwnd:
            raise PolicyError("The observed window could not be focused.")
        if list(win32gui.GetWindowRect(hwnd)) != bounds:
            raise PolicyError("The observed window moved or resized.")
        if operation == "click" and gui.onScreen(x, y):
            target = win32gui.WindowFromPoint((x, y))
            if not target or win32gui.GetAncestor(target, 2) != hwnd:
                raise PolicyError("Click is outside the observed window.")
            gui.click(x, y)
        elif operation == "type" and 0 < len(value) <= 1000 and value.isascii() and value.isprintable():
            gui.write(value)
        elif operation == "key" and value in {"enter", "tab", "esc", "backspace", "down", "up"}:
            gui.press(value)
        else:
            raise PolicyError("Unsupported desktop input.")
        return "Input dispatched to the observed window."

    def verified_window_action(name, action, check):
        """Retry only the same reversible operation on the same verified window."""
        from time import sleep
        windows = [window for window in app_windows(name) if window.is_visible()]
        if len(windows) != 1:
            raise PolicyError('Open exactly one window of that app and try again.')
        window = windows[0]
        identity = (getattr(window, 'handle', None), window.process_id())
        for attempt in range(2):
            if registry.cancellation.get()():
                raise PolicyError('Request cancelled.')
            if attempt:
                current = [item for item in app_windows(name) if item.is_visible()]
                if len(current) != 1 or identity[0] is None or (current[0].handle, current[0].process_id()) != identity:
                    raise PolicyError('Target window changed; stopped.')
                window = current[0]
            action(window)
            if check(window):
                return True
            sleep(0.15)
        return False

    @registry.tool(app_args=('name',), explicit_only=True)
    def visual_check(name: str, expected: str) -> str:
        """Assess a visible Notepad or Calculator window locally; no desktop input."""
        if policy.canonical_app_name(name) not in {'notepad', 'calculator'} or len(expected) > 500:
            raise PolicyError('Visual verification supports Notepad and Calculator only.')
        open_only = _is_open_state_expectation(name, expected, policy)
        if not open_only and vision_client is None:
            raise PolicyError('Local vision model unavailable.')
        from time import monotonic, sleep
        deadline = monotonic() + 3
        while True:
            if registry.cancellation.get()():
                raise PolicyError('Request cancelled.')
            windows = [window for window in app_windows(name) if window.is_visible() and not window.is_minimized()]
            if len(windows) == 1 and windows[0].has_focus():
                break
            if monotonic() >= deadline:
                raise PolicyError('The target window is not uniquely foregrounded.')
            sleep(0.15)
        if registry.cancellation.get()():
            raise PolicyError('Request cancelled.')
        if open_only:
            return 'MATCH'
        from assistant.tools.desktop import verify_visible_image
        image = windows[0].capture_as_image()
        if image is None or registry.cancellation.get()():
            raise PolicyError('Visual check unavailable or cancelled.')
        return verify_visible_image(vision_client, vision_model, image, expected)

    def _has_running_process(name: str) -> bool:
        key = policy.canonical_app_name(name)
        if key == "settings":
            expected_path = _normalize_exe_path(_settings_executable())
            for proc in psutil.process_iter(["exe"]):
                try:
                    exe = proc.info.get("exe") if "exe" in proc.info else (proc.exe() if hasattr(proc, "exe") else None)
                    if exe and _normalize_exe_path(exe) == expected_path:
                        return True
                except (psutil.Error, OSError):
                    continue
            return False
        value = policy.resolve_app(key)
        target_name = "calculatorapp.exe" if key == "calculator" else Path(os.path.expandvars(value)).name.casefold()
        for proc in psutil.process_iter(["name"]):
            try:
                if (proc.info.get("name") or "").casefold() == target_name:
                    return True
            except psutil.Error:
                continue
        return False

    @registry.tool(app_args=("name",))
    def open_app(name: str) -> str:
        """Open an installed allowlisted application by friendly name. Use list_available_apps to see supported names. No arguments are accepted."""
        from time import monotonic, sleep

        name = policy.canonical_app_name(name)
        if any(tracked_processes(name)):
            windows = list(app_windows(name))
            if windows:
                windows[0].set_focus()
                if windows[0].has_focus():
                    return f"Switched to {name}."
                return "Error: Could not focus the running application."
        value = policy.resolve_app(name)
        logger.info("App launch name=%s resolved=%r command=%r context=%r", name, value,
                    [value] if value.startswith("shell:AppsFolder\\") else [str(executable(name))],
                    desktop_process_context())
        if value.startswith("shell:AppsFolder\\"):
            os.startfile(value)
            launched.setdefault(name, [])
            deadline = monotonic() + 3.0
            while monotonic() < deadline:
                if registry.cancellation.get()():
                    return "Error: Request cancelled."
                if any(w.is_visible() for w in app_windows(name)) or _has_running_process(name):
                    return f"Opened {name.strip().casefold()}."
                sleep(0.05)
            return f"Error: {name} did not open a visible window or running process."

        process = subprocess.Popen(
            [str(executable(name))],
            shell=False,
            **electron_popen_kwargs(subprocess.Popen, vs_code=(name == "vs code")),
        )
        if getattr(process, "pid", 0) <= 0 and not hasattr(process, "poll"):
            launched.setdefault(name, [])
            return f"Opened {name.strip().casefold()}."

        launches = launched.setdefault(name, [])
        try:
            created = psutil.Process(process.pid).create_time()
            launches.append((process.pid, created))
            launch_handles[(process.pid, created)] = process
        except psutil.Error:
            pass

        wait_seconds = 8.0 if name == "vs code" else 3.0
        max_polls = int(wait_seconds / 0.05) + 1
        deadline = monotonic() + wait_seconds
        polls = 0
        while True:
            if registry.cancellation.get()():
                return "Error: Request cancelled."
            polls += 1
            exit_code = process.poll() if hasattr(process, "poll") else None
            if exit_code not in (None, 0):
                logger.error("App launch exited name=%s status=0x%08X context=%r", name,
                             exit_code & 0xffffffff, desktop_process_context(), stack_info=True)
                return f"Error: {name} exited with status 0x{exit_code & 0xffffffff:08X}."
            if any(w.is_visible() for w in app_windows(name)):
                return f"Opened {name.strip().casefold()}."
            now = monotonic()
            if exit_code is None and (now >= deadline or polls >= max_polls):
                return f"Opened {name.strip().casefold()}."
            if exit_code == 0 and _has_running_process(name):
                return f"Opened {name.strip().casefold()}."
            if now >= deadline or polls >= max_polls:
                return f"Error: {name} exited without opening a visible window or running process."
            sleep(0.05)

    def tracked_processes(name):
        for pid, created in tuple(launched.get(policy.canonical_app_name(name), ())):
            if pid <= 0:
                continue
            try:
                process = psutil.Process(pid)
                if process.create_time() == created:
                    yield process
            except psutil.NoSuchProcess:
                continue

    @registry.tool(explicit_only=True, app_args=("name",))
    def monitor_app(name: str) -> str:
        """Report current status of processes Clem launched."""
        import json
        rows = []
        for pid, created in launched.get(policy.canonical_app_name(name), ()):
            handle = launch_handles.get((pid, created))
            exit_code = handle.poll() if handle is not None and hasattr(handle, "poll") else None
            row = {"pid": pid, "exit_code": exit_code, "status": "exited" if exit_code is not None else "unknown"}
            if exit_code is None and pid > 0:
                try:
                    process = psutil.Process(pid)
                    if process.create_time() == created:
                        row["status"] = process.status()
                        row["children"] = [child.pid for child in process.children(recursive=True)]
                    else:
                        row["status"] = "exited"
                except psutil.NoSuchProcess:
                    row["status"] = "exited"
                except psutil.AccessDenied:
                    row["status"] = "access denied"
            rows.append(row)
        return json.dumps(rows)

    @registry.tool(explicit_only=True)
    def list_launched_apps() -> str:
        """Report launch records for this session."""
        import json
        return json.dumps({name: json.loads(monitor_app(name)) for name in launched})

    @registry.tool(explicit_only=True, app_args=("name",))
    def list_app_windows(name: str) -> str:
        """Read window state for one configured app."""
        import json
        return json.dumps([{"pid": window.process_id(), "visible": window.is_visible(),
                            "minimized": window.is_minimized(), "maximized": window.is_maximized(),
                            "focused": window.has_focus()} for window in app_windows(name)])

    @registry.tool(explicit_only=True, risk="confirm", app_args=("name",))
    def terminate_app(name: str) -> str:
        """Terminate only matching processes launched in this session."""
        processes = list(tracked_processes(name))
        if not processes:
            return "Error: No tracked process is running."
        for process in processes:
            process.terminate()
        stopped, running = psutil.wait_procs(processes, timeout=5)
        if running:
            return "Error: Some processes are still running."
        return f"Terminated {len(stopped)} process(es)."

    @registry.tool(explicit_only=True)
    def open_chrome_target(target: str) -> str:
        """Open an explicitly requested address or Google search in Chrome."""
        import re
        from urllib.parse import urlencode
        from assistant.tools.web import validate_url

        value = target.strip()
        if value.lower().startswith(("https://", "http://")):
            url = value
        elif re.fullmatch(r"(?:[\w-]+\.)+[a-zA-Z]{2,}(?:/\S*)?\.?", value):
            url = "https://" + value.rstrip(".")
        else:
            url = "https://www.google.com/search?" + urlencode({"q": value})
        validate_url(url)
        subprocess.Popen([str(executable("chrome")), url], shell=False)
        return "Requested Chrome to open " + url

    @registry.tool(path_args=("path",), desktop_args=("path",))
    def open_source_in_editor(path: str) -> str:
        """Open an existing supported source or plain text file in VS Code. Does not run it."""
        target = policy.resolve_path(path)
        if not target.is_file() or target.suffix.casefold() not in {".txt", ".md", ".java", ".py", ".c", ".cpp", ".h", ".js", ".html", ".css"}:
            raise PolicyError("Open an existing supported source or text file.")
        process = subprocess.Popen(
            [str(executable("vs code")), str(target)],
            shell=False,
            **electron_popen_kwargs(subprocess.Popen),
        )
        if process.poll() not in (None, 0):
            raise PolicyError("VS Code refused the launch request.")
        return f"Requested VS Code to open: {target}"

    @registry.tool(explicit_only=True, risk="confirm", path_args=("path",), desktop_args=("path",))
    def run_editor_source(path: str) -> str:
        """Compile and run the selected source in a dedicated VS Code task terminal."""
        from assistant.tools.vscode_execution import run_in_editor
        return run_in_editor(executable("vs code"), path, registry.cancellation.get())

    @registry.tool(explicit_only=True, path_args=("path",), desktop_args=("path",))
    def open_project_folder(path: str) -> str:
        """Open a verified project folder in VS Code."""
        target = policy.resolve_path(path)
        if not target.is_dir():
            raise PolicyError("Project folder does not exist.")
        process = subprocess.Popen(
            [str(executable("vs code")), "--reuse-window", str(target)],
            **electron_popen_kwargs(subprocess.Popen),
        )
        if process.poll() not in (None, 0):
            raise PolicyError("VS Code refused the launch request.")
        return f"Requested VS Code to open: {target}"

    @registry.tool(explicit_only=True)
    def inspect_vscode_terminal() -> str:
        """Check whether a visible VS Code terminal is exposed by Windows UI Automation."""
        windows = [window for window in app_windows("vs code") if window.is_visible()]
        if len(windows) != 1:
            return "Error: Open exactly one VS Code window."
        for item in windows[0].descendants():
            if registry.cancellation.get()():
                return "Error: Request cancelled."
            if item.is_visible() and item.window_text().strip().casefold() in {"terminal", "integrated terminal"}:
                return "A visible terminal-labelled control was detected in VS Code. This does not verify shell readiness."
        return "Error: No visible terminal-labelled control was found."

    @registry.tool(explicit_only=True)
    def append_notepad(text: str) -> str:
        """Insert user-provided text into a single blank Notepad document."""
        if not text or len(text) > 4000:
            raise PolicyError("Provide between 1 and 4000 characters.")
        from time import monotonic, sleep
        editors = []
        deadline = monotonic() + 3
        while not editors:
            if registry.cancellation.get()():
                raise PolicyError("Request cancelled.")
            for window in app_windows("notepad"):
                for editor in window.descendants(control_type="Edit"):
                    if editor.is_visible() and editor.is_enabled() and editor.is_editable():
                        editors.append(editor)
            if editors or monotonic() >= deadline:
                break
            sleep(0.15)
        if len(editors) != 1:
            raise PolicyError("Open a single blank Notepad window and try again.")
        editor = editors[0]
        if editor.get_value():
            raise PolicyError("Open a blank Notepad document first to protect existing text.")
        # Use the app's edit control directly, without sending global keystrokes.
        if registry.cancellation.get()():
            raise PolicyError("Request cancelled.")
        editor.iface_value.SetValue(text)
        if editor.get_value().replace("\r\n", "\n") != text.replace("\r\n", "\n"):
            raise PolicyError("Could not verify the text insertion. Check Notepad.")
        return "Inserted the text in Notepad."

    @registry.tool()
    def calculate_in_calculator(expression: str) -> str:
        """Open Windows Calculator if needed and compute an arithmetic expression using its UI buttons, returning the displayed result."""
        from time import monotonic, sleep

        policy.resolve_app("calculator")
        button_ids = _calculator_button_sequence(expression)
        windows = [window for window in app_windows("calculator") if window.is_visible()]
        if not windows:
            opened = open_app("calculator")
            if opened.startswith("Error:"):
                return opened
            windows = [window for window in app_windows("calculator") if window.is_visible()]
        if len(windows) != 1:
            raise PolicyError("Open exactly one Calculator window and try again.")
        window = windows[0]
        if window.is_minimized():
            window.restore()

        controls: dict[str, object] = {}
        deadline = monotonic() + 3.0
        required_ids = set(button_ids) | {"CalculatorResults"}
        while True:
            if registry.cancellation.get()():
                raise PolicyError("Request cancelled.")
            controls = {}
            for item in window.descendants():
                aid = getattr(getattr(item, "element_info", None), "automation_id", "")
                if aid:
                    controls[aid] = item
            if required_ids <= controls.keys() or monotonic() >= deadline:
                break
            sleep(0.1)

        missing = sorted(required_ids - controls.keys())
        if missing:
            return "Error: Calculator controls were unavailable."

        for button_id in button_ids:
            if registry.cancellation.get()():
                raise PolicyError("Request cancelled.")
            controls[button_id].invoke()

        sleep(0.05)
        raw_display = controls["CalculatorResults"].window_text().strip()
        answer = re.sub(r"^display\s+is\s+", "", raw_display, flags=re.I).strip()
        if not answer:
            return "Error: Calculator display could not be read."
        lowered = answer.casefold()
        if any(marker in lowered for marker in ("cannot divide", "invalid input", "overflow", "result is undefined")):
            return f"Error: Calculator reported {answer}."
        return f"Calculated {expression.strip()} in Calculator: {answer}"

    @registry.tool(risk="confirm", app_args=("name",), explicit_only=True)
    def focus_app(name: str) -> str:
        """Bring a single verified window of an allowlisted application to the foreground."""
        if not verified_window_action(name, lambda w: w.set_focus(), lambda w: w.has_focus()):
            raise PolicyError("Windows did not activate the requested window.")
        return f"Switched to {policy.canonical_app_name(name)}."

    @registry.tool(app_args=("name",), explicit_only=True)
    def inspect_app(name: str) -> str:
        """List visible interface controls in one verified allowlisted application without interacting."""
        windows = [window for window in app_windows(name) if window.is_visible()]
        if len(windows) != 1:
            raise PolicyError("Open exactly one window of that app first.")
        controls = []
        for item in windows[0].descendants():
            if registry.cancellation.get()():
                raise PolicyError("Request cancelled.")
            if item.element_info.control_type not in {"Button", "MenuItem", "CheckBox", "RadioButton", "TabItem"}:
                continue
            if item.is_visible():
                label = item.window_text().strip()[:120]
                if label:
                    controls.append(f"{item.element_info.control_type}: {label}")
            if len(controls) >= 30:
                break
        return "Visible controls (read-only):\n" + ("\n".join(controls) or "No named controls found.")

    @registry.tool(risk="confirm", explicit_only=True)
    def open_notepad_menu(menu: str) -> str:
        """Open the File, Edit or View menu of a single Notepad window."""
        menu = menu.title()
        if menu not in {"File", "Edit", "View"}:
            raise PolicyError("Supported Notepad menus are File, Edit and View.")
        windows = list(app_windows("notepad"))
        if len(windows) != 1:
            raise PolicyError("Open exactly one Notepad window first.")
        controls = [item for item in windows[0].descendants(control_type="MenuItem")
                    if item.window_text() == menu and item.is_visible() and item.is_enabled()]
        if len(controls) != 1:
            raise PolicyError("The requested menu is unavailable.")
        controls[0].invoke()
        return f"Opened the Notepad {menu} menu."

    @registry.tool(risk="confirm", app_args=("name",), explicit_only=True)
    def resize_app(name: str, action: str) -> str:
        """Minimize, maximize or restore one verified allowlisted window."""
        if action not in {"minimize", "maximize", "restore"}:
            raise PolicyError("Unsupported window action.")
        if action == "minimize":
            verified = verified_window_action(name, lambda w: w.minimize(), lambda w: w.is_minimized())
        elif action == "maximize":
            verified = verified_window_action(name, lambda w: w.maximize(), lambda w: w.is_maximized())
        else:
            verified = verified_window_action(name, lambda w: w.restore(), lambda w: not w.is_minimized() and not w.is_maximized())
        if not verified:
            raise PolicyError("Windows did not verify the requested window state.")
        return f"{action.title()} completed for {policy.canonical_app_name(name)}."

    @registry.tool(risk="confirm", app_args=("name",))
    def close_app(name: str) -> str:
        """Request normal window close for an allowlisted app launched by Clem. Requires confirmation; never force-kills processes."""
        import pywintypes
        import win32con
        import win32gui
        import win32process

        key = policy.canonical_app_name(name)
        if key == "explorer":
            raise PolicyError("Closing the Windows shell is not permitted.")
        if key not in launched:
            raise PolicyError("Clem has no launch record for that app in this session.")
        pids = set()
        for pid, created in launched.get(key, []):
            try:
                process = psutil.Process(pid)
                if process.create_time() != created:
                    continue
                pids.add(pid)
            except (psutil.Error, OSError):
                continue
        # Browsers and packaged apps may hand the launch to another process.
        expected = _expected_executable(key)
        package = _APP_PACKAGES.get(key)
        package_root = Path(os.environ["ProgramFiles"]) / "WindowsApps"
        windows = []
        handles = []
        win32gui.EnumWindows(lambda hwnd, _: handles.append(hwnd) or True, None)
        for hwnd in handles:
            try:
                if not win32gui.IsWindowVisible(hwnd) or _is_cloaked(hwnd):
                    continue
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                if pid in pids or _matched_window_pid(hwnd, pid, expected, package, package_root, win32gui, win32process) is not None:
                    windows.append((hwnd, pid))
            except (psutil.Error, OSError, pywintypes.error):
                continue
        if not windows:
            return f"No open {key} window found."
        from time import monotonic, sleep

        def still_open(hwnd: int, pid: int) -> bool:
            try:
                return bool(win32gui.IsWindowVisible(hwnd) and win32process.GetWindowThreadProcessId(hwnd)[1] == pid)
            except pywintypes.error:
                return False

        for hwnd, pid in windows:
            if registry.cancellation.get()():
                raise PolicyError("Request cancelled.")
            if still_open(hwnd, pid):
                try:
                    win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
                except pywintypes.error:
                    if still_open(hwnd, pid):
                        raise PolicyError("Windows refused the window close request.") from None
        deadline = monotonic() + 2
        while any(still_open(hwnd, pid) for hwnd, pid in windows):
            if monotonic() >= deadline:
                return f"Close requested for {key}. Check the app for a save prompt."
            sleep(0.05)
        return f"Closed the {key} window(s)."

    @registry.tool(explicit_only=True)
    def list_installed_apps() -> str:
        """List Windows Start menu application entries for the current user."""
        powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        command = ("[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); "
                   "$ErrorActionPreference = 'Stop'; Get-StartApps | Sort-Object Name -Unique | "
                   "Select-Object -ExpandProperty Name")
        try:
            result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", command],
                                    capture_output=True, encoding="utf-8", timeout=30, check=True,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            raise PolicyError("Windows could not provide the Start menu application list.") from None
        names = [name for name in result.stdout.splitlines() if name.strip()]
        return f"Windows Start menu ({len(names)} entries):\n" + "\n".join(names)

    @registry.tool(explicit_only=True)
    def open_start_app(name: str) -> str:
        """Launch an exact Windows Start menu entry selected by the user."""
        import json

        powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        command = ("$ErrorActionPreference='Stop'; "
                   "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); "
                   "$app=Get-StartApps | Where-Object { $_.Name -eq $env:CLEM_START_NAME } | "
                   "Sort-Object Name -Unique | Select-Object -First 1; "
                   "if ($app) { $app.AppID | ConvertTo-Json -Compress }")
        try:
            result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", command],
                                    env={**os.environ, "CLEM_START_NAME": name}, capture_output=True,
                                    encoding="utf-8", timeout=30, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
            if not result.stdout.strip():
                return ToolErrorResult(f"Error: No Windows Start menu entry named {name} was found.", "missing_resource")
            app_id = json.loads(result.stdout)
            explorer = Path(os.environ["SystemRoot"]) / "explorer.exe"
            subprocess.Popen([str(explorer), "shell:AppsFolder" + chr(92) + app_id])
        except (OSError, subprocess.SubprocessError, ValueError, TypeError):
            raise PolicyError("Windows could not launch the requested Start menu entry.") from None
        return f"Requested launch of {name}."

    @registry.tool()
    def list_available_apps() -> str:
        """List applications Clem is configured and permitted to open."""
        return ", ".join(sorted(policy.apps))

    @registry.tool()
    def list_running_apps() -> str:
        """List running allowlisted desktop applications, without process IDs or command lines."""
        import json

        names: set[str] = set()
        exes: set[str] = set()
        attrs = ["name", "exe"] if "settings" in policy.apps else ["name"]
        for process in psutil.process_iter(attrs):
            try:
                if process.info.get("name"):
                    names.add(process.info["name"].casefold())
                exe = process.info.get("exe") if "exe" in process.info else (process.exe() if hasattr(process, "exe") else None)
                if exe:
                    exes.add(_normalize_exe_path(exe))
            except (psutil.Error, OSError):
                continue
        matches = [name for name, value in policy.apps.items()
                   if not value.startswith("shell:") and Path(value).name.casefold() in names]
        if "calculator" in policy.apps and "calculatorapp.exe" in names:
            matches.append("calculator")
        if "settings" in policy.apps and _normalize_exe_path(_settings_executable()) in exes:
            matches.append("settings")
        return json.dumps(sorted(set(matches)))
