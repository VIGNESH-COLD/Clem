"""Explicit Windows terminal requests. Only fixed command templates reach a shell."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys


_TASK_TEMPLATES = {
    "show python version": {
        "aliases": (
            "show python version",
            "show the python version",
            "check python version",
            "display the python version",
            "display python version",
        ),
        "cmd": ["/c", '"%CLEM_PYTHON%" --version'],
        "cmd_raw_suffix": ' /s /c ""%CLEM_PYTHON%" --version"',
        "powershell": ["-Command", "& $env:CLEM_PYTHON --version; exit $LASTEXITCODE"],
    },
    "show system information": {
        "aliases": (
            "show system information",
            "check my system information",
            "display system information",
        ),
        "cmd": ["/c", "ver"],
        "powershell": [
            "-Command",
            "Get-CimInstance Win32_OperatingSystem -ErrorAction Stop | Select Caption,Version,OSArchitecture | Format-List",
        ],
    },
    "list files": {
        "aliases": (
            "list files",
            "list the files",
            "show files",
            "show the files",
            "list directory",
            "list directory contents",
            "dir",
        ),
        "cmd": ["/c", "dir"],
        "powershell": ["-Command", "Get-ChildItem | Format-Table Name,Length,LastWriteTime"],
    },
    "current directory": {
        "aliases": (
            "current directory",
            "show current directory",
            "show the current directory",
            "print working directory",
            "working directory",
            "pwd",
            "cd",
        ),
        "cmd": ["/c", "cd"],
        "powershell": ["-Command", "(Get-Location).Path"],
    },
}

_TASK_ALIASES = {
    alias: canonical
    for canonical, spec in _TASK_TEMPLATES.items()
    for alias in spec["aliases"]
}


def terminal_request(text):
    match = re.fullmatch(
        r"(?:please )?open (cmd|command prompt|powershell)(?: and (.+?))?[.!?]?",
        text.strip(), re.I)
    if not match:
        return None
    terminal, task = match.groups()
    return {"terminal": "powershell" if terminal.lower() == "powershell" else "cmd",
            "task": (task or "").casefold()}


def register_terminal_tools(registry):
    @registry.tool(explicit_only=True)
    def terminal_action(terminal: str, task: str) -> str:
        """Open CMD or PowerShell and optionally capture an approved diagnostic."""
        system = Path(os.environ["SystemRoot"]) / "System32"
        shells = {"cmd": [str(system / "cmd.exe"), "/d"],
                  "powershell": [str(system / "WindowsPowerShell/v1.0/powershell.exe"), "-NoProfile"]}
        if terminal not in shells:
            return "Error: Unsupported terminal."
        shell = shells[terminal]
        cwd = Path.home()
        if not task:
            process = subprocess.Popen(shell, cwd=cwd, creationflags=subprocess.CREATE_NEW_CONSOLE)
            return f"Started {terminal} (PID {process.pid})."
        canonical = _TASK_ALIASES.get(task.casefold())
        if canonical is None:
            supported = ", ".join(_TASK_TEMPLATES)
            return f"Error: Unsupported terminal command. Supported commands: {supported}."
        spec = _TASK_TEMPLATES[canonical]
        argv = [*shell, *spec[terminal]]
        command_line = (
            subprocess.list2cmdline(shell) + spec["cmd_raw_suffix"]
            if terminal == "cmd" and "cmd_raw_suffix" in spec
            else argv
        )
        try:
            result = subprocess.run(command_line, cwd=cwd, env={**os.environ, "CLEM_PYTHON": sys.executable},
                                    stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                                    creationflags=subprocess.CREATE_NEW_CONSOLE, timeout=30)
        except subprocess.TimeoutExpired:
            return "Error: Terminal command timed out."
        payload = json.dumps({"success": result.returncode == 0, "exit_code": result.returncode,
                              "command": argv, "working_directory": str(cwd),
                              "stdout": result.stdout.strip(), "stderr": result.stderr.strip()})
        return payload if result.returncode == 0 else "Error: " + payload

    @registry.tool(explicit_only=True, risk="confirm")
    def install_python_package(package: str) -> str:
        """Install a named wheel package into Clem's Python environment."""
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,99}", package):
            return "Error: Specify a package name."
        argv = [sys.executable, "-I", "-m", "pip", "--isolated", "install",
                "--no-input", "--only-binary=:all:", "--index-url", "https://pypi.org/simple", package]
        env = {k: v for k, v in os.environ.items() if k.upper() in
               {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "LOCALAPPDATA", "APPDATA"}}
        try:
            result = subprocess.run(argv, cwd=Path(sys.executable).parent, env=env, capture_output=True,
                                    text=True, errors="replace", timeout=120, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            return "Error: Package installation timed out."
        output = json.dumps(dict(success=result.returncode == 0, exit_code=result.returncode,
                                 stdout=result.stdout, stderr=result.stderr))
        return output if result.returncode == 0 else "Error: " + output
