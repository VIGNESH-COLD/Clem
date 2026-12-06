"""Allowlisted Windows desktop applications; no arbitrary commands or arguments."""

import os
import subprocess
from pathlib import Path

import psutil

from assistant.security.policy import Policy, PolicyError
from assistant.tools.registry import ToolRegistry


def register_app_tools(registry: ToolRegistry, policy: Policy) -> None:
    launched: dict[str, list[tuple[int, float]]] = {}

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

    @registry.tool(app_args=("name",))
    def open_app(name: str) -> str:
        """Open an installed allowlisted application by friendly name. Use list_available_apps to see supported names. No arguments are accepted."""
        name = policy.canonical_app_name(name)
        value = policy.resolve_app(name)
        if value.startswith("shell:AppsFolder\\"):
            os.startfile(value)
        else:
            process = subprocess.Popen([str(executable(name))], shell=False)
            try:
                created = psutil.Process(process.pid).create_time()
                launched.setdefault(name.strip().casefold(), []).append((process.pid, created))
            except psutil.Error:
                pass
        return f"Opened {name.strip().casefold()}."

    @registry.tool(risk="confirm", app_args=("name",))
    def close_app(name: str) -> str:
        """Request normal window close for an allowlisted app launched by Clem. Requires confirmation; never force-kills processes."""
        from pywinauto import Desktop

        key = policy.canonical_app_name(name)
        if key == "explorer":
            raise PolicyError("Closing the Windows shell is not permitted.")
        closed = 0
        for pid, created in launched.get(key, []):
            try:
                process = psutil.Process(pid)
                if process.create_time() != created:
                    continue
                for window in Desktop(backend="win32").windows(process=pid, visible_only=True):
                    window.close()
                    closed += 1
            except (psutil.Error, OSError):
                continue
        return f"Requested close for {closed} window(s). Unsaved-work prompts may remain."

    @registry.tool()
    def list_available_apps() -> str:
        """List applications Clem is configured and permitted to open."""
        return ", ".join(sorted(policy.apps))

    @registry.tool()
    def list_running_apps() -> str:
        """List running allowlisted desktop applications, without process IDs or command lines."""
        import json

        names: set[str] = set()
        for process in psutil.process_iter(["name"]):
            try:
                if process.info["name"]:
                    names.add(process.info["name"].casefold())
            except psutil.Error:
                continue
        matches = [name for name, value in policy.apps.items() if Path(value).name.casefold() in names]
        if "calculator" in policy.apps and "calculatorapp.exe" in names:
            matches.append("calculator")
        return json.dumps(sorted(set(matches)))
