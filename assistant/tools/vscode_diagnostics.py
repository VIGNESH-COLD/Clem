"""Bounded, standalone diagnostics for the installed VS Code executable."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

import psutil


def now():
    return datetime.now(timezone.utc).isoformat()


def discover():
    cli = shutil.which("code.cmd")
    candidates = [Path(cli).parents[1] / "Code.exe"] if cli else []
    for key in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
        if os.environ.get(key):
            candidates.append(Path(os.environ[key]) / ("Programs/Microsoft VS Code/Code.exe"
                              if key == "LOCALAPPDATA" else "Microsoft VS Code/Code.exe"))
    return list(dict.fromkeys(p.resolve() for p in candidates if p.is_file()))


def editor_windows(editor):
    import win32gui
    import win32process

    windows = {}

    def visit(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = win32gui.GetWindowText(hwnd)
        if not title:
            return
        try:
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            if Path(psutil.Process(pid).exe()).resolve() == Path(editor).resolve():
                windows[hwnd] = {"handle": hwnd, "pid": pid, "title": title}
        except (OSError, psutil.Error):
            pass

    win32gui.EnumWindows(visit, None)
    return windows


def probe(editor, arguments, seconds=8):
    row = dict(operation="process startup", start=now(), command=[str(editor), *arguments],
               status="failed", pid=None, exit_code=None, stdout="", stderr="", error=None,
               verification=False)
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            before = editor_windows(editor)
            process = subprocess.Popen(row["command"], stdout=out, stderr=err)
            row["pid"] = process.pid
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                if process.poll() not in (None, 0):
                    break
                windows = editor_windows(editor)
                row["windows"] = [window for hwnd, window in windows.items() if hwnd not in before]
                if row["windows"]:
                    break
                time.sleep(.2)
            row["exit_code"] = process.poll()
            if row.get("windows") and row["exit_code"] in (None, 0):
                row["status"] = "succeeded"
                row["verification"] = True
            elif row["exit_code"] is not None:
                row["exit_hex"] = f"0x{row['exit_code'] & 0xffffffff:08X}"
                row["error"] = "Launcher exited before a window was verified"
            else:
                row["status"] = "unverified"
                row["error"] = "Process survived observation; window verification required"
                try:
                    parent = psutil.Process(process.pid)
                    row["parent_pid"] = parent.ppid()
                    row["children"] = [p.pid for p in parent.children(recursive=True)]
                except psutil.Error:
                    pass
            # Leave windows available for manual verification. Terminating the
            # launcher alone can orphan extension hosts holding profile files.
        except (OSError, subprocess.SubprocessError) as error:
            row["error"] = str(error)
        for name, stream in (("stdout", out), ("stderr", err)):
            stream.seek(0)
            row[name] = stream.read(65536).decode("utf-8", errors="replace")
    row["end"] = now()
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("data/logs/vscode-diagnostics.json"))
    args = parser.parse_args()
    editors = discover()
    report = {"installations": [str(p) for p in editors], "probes": []}
    if editors:
        editor = editors[0]
        try:
            import win32api
            info = win32api.GetFileVersionInfo(str(editor), "\\")
            report["version"] = ".".join(str(n) for n in (info["ProductVersionMS"] >> 16,
                info["ProductVersionMS"] & 65535, info["ProductVersionLS"] >> 16,
                info["ProductVersionLS"] & 65535))
        except Exception as error:
            report["version_error"] = str(error)
        root = Path(tempfile.mkdtemp(prefix="clem-vscode-diagnostic-"))
        report["diagnostic_directory"] = str(root)
        try:
            workspace = root / "empty"
            workspace.mkdir()
            variants = [
                ("normal", ["--new-window"]),
                ("extensions disabled", ["--new-window", "--disable-extensions"]),
                ("clean profile", ["--new-window", "--user-data-dir=" + str(root / "profile")]),
                ("clean workspace", ["--new-window", "--user-data-dir=" + str(root / "workspace-profile"),
                                     "--disable-extensions", str(workspace)]),
            ]
            for name, arguments in variants:
                row = probe(editor, arguments)
                row["configuration"] = name
                report["probes"].append(row)
        except Exception as error:
            report["diagnostic_error"] = str(error)
        # Keep diagnostic profiles and logs for inspection. Windows can hold
        # them open after the launcher has exited; cleanup must not lose results.
        report["cleanup"] = "Retained diagnostic profiles; close their VS Code windows before removing them."
    report["first_failing_stage"] = "executable discovery" if not editors else next(
        (r["operation"] for r in report["probes"] if not r["verification"]),
        "diagnostic execution" if "diagnostic_error" in report else None)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
