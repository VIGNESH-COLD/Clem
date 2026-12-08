"""Explicit Windows terminal requests. Only fixed command templates reach a shell."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys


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
        if task in {"show the python version", "show python version", "check python version", "display the python version", "display python version"}:
            argv = ([*shell, "/c", '"%CLEM_PYTHON%" --version'] if terminal == "cmd"
                    else [*shell, "-Command", "& $env:CLEM_PYTHON --version; exit $LASTEXITCODE"])
        elif task in {"check my system information", "show system information", "display system information"}:
            argv = ([*shell, "/c", "ver"] if terminal == "cmd" else
                    [*shell, "-Command", "Get-CimInstance Win32_OperatingSystem -ErrorAction Stop | Select Caption,Version,OSArchitecture | Format-List"])
        else:
            return "Error: Unsupported terminal command."
        try:
            command_line = argv
            if terminal == "cmd" and task.endswith("python version"):
                command_line = subprocess.list2cmdline(shell) + ' /s /c ""%CLEM_PYTHON%" --version"'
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
