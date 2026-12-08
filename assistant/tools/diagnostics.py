"""Read-only environment inventory."""
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys


def desktop_access():
    """Measure the calling process's Windows desktop visibility."""
    import win32api
    import win32gui
    import win32service
    import win32ts
    from pywinauto import Desktop

    current = win32ts.ProcessIdToSessionId(os.getpid())
    desktop = win32service.GetThreadDesktop(win32api.GetCurrentThreadId())
    report = dict(session=current, active_console=win32ts.WTSGetActiveConsoleSessionId(),
                  desktop=win32service.GetUserObjectInformation(desktop, 2))
    windows = []
    win32gui.EnumWindows(lambda hwnd, _: windows.append(hwnd) if win32gui.IsWindowVisible(hwnd) else None, None)
    report["visible_native_windows"] = len(windows)
    report["accessible_windows"] = len(Desktop(backend="uia").windows())
    return report


def environment_report(policy):
    rows = {}
    for name in ("python", "java", "javac", "node", "gcc", "g++", "npm"):
        executable = sys.executable if name == "python" else shutil.which(name + ".exe")
        if name in {"java", "javac"} and executable and "javapath" in Path(executable).parts:
            candidates = sorted((Path(os.environ["ProgramFiles"]) / "Java").glob("jdk-*/bin/" + name + ".exe"), reverse=True)
            if candidates:
                executable = str(candidates[0])
        argv = [executable, "--version"]
        if name == "npm":
            node = shutil.which("node.exe")
            cli = Path(node).parent / "node_modules/npm/bin/npm-cli.js" if node else None
            executable = str(cli) if cli and cli.is_file() else None
            argv = [node, executable, "--version"]
        row = {"installed": bool(executable), "path": executable, "version": None, "error": None}
        if executable:
            try:
                result = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=8)
                if result.returncode == 0:
                    row["version"] = (result.stdout or result.stderr).strip()[:500]
                else:
                    row["error"] = f"Exit code {result.returncode}"
            except (OSError, subprocess.SubprocessError) as error:
                row["error"] = type(error).__name__
        rows[name] = row
    dependencies = {}
    requirements = Path(__file__).resolve().parents[2] / "requirements.txt"
    for line in requirements.read_text(encoding="utf-8").splitlines():
        name = line.split(">")[0].strip()
        if not name or name.startswith("#"):
            continue
        try:
            dependencies[name] = {"installed": True, "version": importlib.metadata.version(name)}
        except importlib.metadata.PackageNotFoundError:
            dependencies[name] = {"installed": False, "version": None}
    apps = {name: {"path": os.path.expandvars(value),
                   "installed": value.startswith("shell:") or Path(os.path.expandvars(value)).is_file()
                   or bool(shutil.which(value))}
            for name, value in policy.apps.items()}
    try:
        socket.getaddrinfo("pypi.org", 443)
        dns = {"resolved": True}
    except OSError as error:
        dns = {"resolved": False, "error": str(error)}
    try:
        desktop = desktop_access()
    except Exception as error:
        desktop = {"error": str(error)}
    return {"desktop": desktop, "tools": rows, "applications": apps, "dependencies": dependencies, "pypi_dns": dns}


def register_diagnostics(registry, policy):
    @registry.tool(explicit_only=True)
    def environment_diagnostics() -> str:
        """Report local tool and dependency availability."""
        return json.dumps(environment_report(policy), indent=2)
