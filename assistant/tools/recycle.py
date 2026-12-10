"""Diagnostics and verification for the existing Windows Shell recycle operation."""

import ctypes
import os
import stat
import subprocess
import sys
import json
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from assistant.tools.recycle_diagnostics import mark


@dataclass(frozen=True)
class RecycleResult:
    path: str
    category: str
    recycled: bool
    verified: bool
    hresult: int | None = None
    win32_error: int | None = None
    detail: str = ""


class RecycleFailure(Exception):
    def __init__(self, result: RecycleResult, original: BaseException | None = None):
        self.result = result
        self.original = original
        super().__init__(f"{result.category}: {result.detail} (path: {result.path}; "
                         f"HRESULT: {f'0x{result.hresult:08X}' if result.hresult is not None else 'unknown'}; "
                         f"Win32: {result.win32_error if result.win32_error is not None else 'unknown'})")


def is_reparse(path: Path) -> bool:
    info = path.lstat()
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT) or path.is_symlink()


def check_reparse_tree(path: Path) -> None:
    """Refuse links and junctions anywhere below the item; never traverse one."""
    if is_reparse(path):
        raise RecycleFailure(RecycleResult(str(path), "reparse_point", False, False,
                                           detail="Link or junction requires explicit handling."))
    if path.is_dir():
        pending = [path]
        while pending:
            folder = pending.pop()
            with os.scandir(folder) as entries:
                for entry in entries:
                    child = Path(entry.path)
                    if is_reparse(child):
                        raise RecycleFailure(RecycleResult(str(child), "reparse_point", False, False,
                                                           detail="Link or junction inside folder requires explicit handling."))
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(child)


def classify(error: BaseException, path: Path) -> RecycleFailure:
    # send2trash.win.modern translates COM errors to OSError and stores the
    # HRESULT in winerror. Preserve both it and the original COM cause.
    code = getattr(error, "hresult", None) or getattr(error, "winerror", None)
    if code is None and isinstance(error, OSError):
        code = error.errno
    if code is None and getattr(error, "__cause__", None):
        code = getattr(error.__cause__, "hresult", None)
    hr = code & 0xFFFFFFFF if isinstance(code, int) else None
    low = hr & 0xFFFF if hr is not None else None
    if low in (32, 33):
        category, guidance = "sharing_violation", "Close applications using the item, then retry. No process was terminated."
    elif isinstance(error, FileNotFoundError) or low in (2, 3):
        category, guidance = "missing", "The item no longer exists."
    elif isinstance(error, PermissionError) or low in (5, 0x522):
        category, guidance = "access_denied", "Check the item's permissions. Elevation may be needed only if your account has administrative access."
    elif low in (123, 206):
        category, guidance = "invalid_path", "Check the path and Windows long-path support."
    elif low in (995, 1223):
        category, guidance = "cancelled", "Windows cancelled the operation."
    else:
        category, guidance = "shell_failure", "Check Windows Recycle Bin availability and the Shell error code."
    detail = f"{guidance} Original error: {error!r}"
    return RecycleFailure(RecycleResult(str(path), category, False, False, hr,
                                        low if hr is not None else None, detail), error)


def _bounded_shell_recycle(path: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="clem-shell-") as scratch:
        result_file = Path(scratch) / "result.json"
        try:
            mark("worker_start_before", str(path), backend="send2trash.win.modern", timeout_seconds=15)
            completed = subprocess.run([sys.executable, "-m", "assistant.tools.recycle_worker",
                                        str(path), str(result_file)], stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, timeout=15)
        except subprocess.TimeoutExpired as error:
            mark("worker_timeout", str(path), timeout_seconds=15, worker_reaped=True,
                 shell_operation_state="uncertain")
            raise RecycleFailure(RecycleResult(str(path), "shell_timeout", False, False,
                                               detail="Windows Shell did not respond within 15 seconds. Check Explorer and Desktop access; operation state may be uncertain."), error) from error
        try:
            result = json.loads(result_file.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            raise RecycleFailure(RecycleResult(str(path), "shell_failure", False, False,
                                               detail=f"Shell worker exited {completed.returncode} without a result."))
    mark("worker_completed", str(path), exit_code=completed.returncode, worker_result=result)
    if not result.get("ok"):
        code = result.get("hresult") or result.get("winerror") or result.get("cause_hresult")
        original = OSError(result.get("errno"), result.get("repr") or result.get("message"), str(path), code)
        raise classify(original, path)
    if completed.returncode != 0:
        raise RecycleFailure(RecycleResult(str(path), "shell_failure", False, False,
                                           detail=f"Shell worker exited {completed.returncode}."))


def recycle(path: Path, shell_recycle: Callable[[str], object]) -> RecycleResult:
    mark("recycle_validation_before", str(path))
    if not path.exists() and not path.is_symlink():
        raise RecycleFailure(RecycleResult(str(path), "missing", False, False, detail="Item does not exist."))
    try:
        mark("recycle_metadata_before", str(path))
        check_reparse_tree(path)
        mark("recycle_metadata_after", str(path), attributes=getattr(path.lstat(), "st_file_attributes", None))
        # The supplied operation is send2trash.win.modern on Windows: it sets
        # FOFX_RECYCLEONDELETE and FOFX_ADDUNDORECORD on IFileOperation.
        if os.name == "nt" and shell_recycle.__module__ == "send2trash.win.modern":
            _bounded_shell_recycle(path)
        else:
            mark("send2trash_before", str(path), backend=shell_recycle.__module__)
            shell_recycle(str(path))
            mark("send2trash_after", str(path), return_value=None)
    except RecycleFailure:
        raise
    except OSError as error:
        raise classify(error, path) from error
    for _ in range(5):
        mark("final_verification", str(path), exists=path.exists(), is_symlink=path.is_symlink())
        if not path.exists() and not path.is_symlink():
            return RecycleResult(str(path), "success", True, True,
                                 detail="Windows Shell recycle completed and original path disappeared.")
        time.sleep(0.05)
    raise RecycleFailure(RecycleResult(str(path), "verification_failed", False, False,
                                       detail="Shell returned without removing the original item; check Recycle Bin and retry."))
