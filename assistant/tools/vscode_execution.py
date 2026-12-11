"""Execute an approved source workflow through a dedicated VS Code task terminal."""
import inspect
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from assistant.tools.registry import ToolErrorResult


def clean_electron_env() -> dict[str, str] | None:
    """Strip inherited Electron/VS Code variables so child VS Code processes do not abort as Node."""
    keys = [
        key for key in os.environ
        if key == "ELECTRON_RUN_AS_NODE" or key.startswith(("VSCODE_", "ANTIGRAVITY_VSCODE_", "ATOM_"))
    ]
    if not keys:
        return None
    return {key: value for key, value in os.environ.items() if key not in keys}


def electron_popen_kwargs(popen_fn, *, vs_code: bool = True) -> dict:
    if not vs_code:
        return {}
    clean = clean_electron_env()
    if clean is None:
        return {}
    try:
        params = inspect.signature(popen_fn).parameters
    except (ValueError, TypeError):
        return {}
    if "env" in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return {"env": clean}
    return {}


def run_in_editor(editor, source, cancelled, timeout=100):
    source = Path(source).resolve(strict=True)
    bridge = Path(__file__).resolve().parents[1] / "vscode_bridge"
    with tempfile.TemporaryDirectory() as temp:
        exchange = Path(temp)
        for name in ("main.js", "package.json"):
            shutil.copyfile(bridge / name, exchange / name)
        request = dict(folder=str(source.parent), source=str(source), python=sys.executable,
                       worker=str(bridge / "worker.py"), deadline=int((time.time() + timeout) * 1000))
        (exchange / "request.json").write_text(json.dumps(request), encoding="utf-8")
        if cancelled():
            return "Error: Request cancelled."
        try:
            launcher = subprocess.Popen(
                [str(editor), "--new-window", "--extensionDevelopmentPath=" + temp, str(source.parent)],
                **electron_popen_kwargs(subprocess.Popen),
            )
        except FileNotFoundError:
            return "Error: VS Code executable unavailable."
        except PermissionError:
            return "Error: Permission denied while launching VS Code."
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if cancelled():
                return ToolErrorResult(
                    "Error: Stopped waiting for VS Code. A task already started may still finish.", "uncertain")
            output = exchange / "output"
            if output.is_file():
                return output.read_text(encoding="utf-8")
            status = launcher.poll()
            if status not in (None, 0):
                # Claim an unstarted request before falling back. The extension
                # must unlink the same file before it can dispatch its task.
                try:
                    (exchange / "request.json").unlink()
                except FileNotFoundError:
                    time.sleep(0.2)
                    continue
                if cancelled():
                    return "Error: Request cancelled."
                from assistant.tools.code_executor import run_source
                result = run_source(source, cancelled=cancelled)
                return ToolErrorResult(
                    f"Error: VS Code launcher exited with status 0x{status & 0xffffffff:08X}. Local runner result:\n{result}",
                    "editor_launch", process_result=result,
                )
            time.sleep(0.2)
        return ToolErrorResult(
            "Error: No verified integrated terminal result before timeout. Check workspace trust and the VS Code task terminal.",
            "uncertain",
        )
