"""Bounded child process for potentially blocking Windows Shell calls."""

import json
import sys
from pathlib import Path

from send2trash import send2trash
from assistant.tools.recycle_diagnostics import mark


def main() -> int:
    path = sys.argv[1]
    mark("worker_started", path, backend=send2trash.__module__)
    try:
        mark("send2trash_before", path, backend=send2trash.__module__)
        operation_result = send2trash(path)
        mark("send2trash_after", path, return_value=repr(operation_result))
    except BaseException as error:
        cause = error.__cause__
        mark("send2trash_exception", path, exception_type=type(error).__name__,
             exception=repr(error), errno=getattr(error, "errno", None),
             winerror=getattr(error, "winerror", None), hresult=getattr(error, "hresult", None),
             cause=repr(cause), cause_hresult=getattr(cause, "hresult", None))
        Path(sys.argv[2]).write_text(json.dumps({"ok": False, "type": type(error).__name__, "message": str(error),
                          "repr": repr(error), "winerror": getattr(error, "winerror", None),
                          "errno": getattr(error, "errno", None),
                          "hresult": getattr(error, "hresult", None),
                          "cause": repr(cause) if cause else None,
                          "cause_hresult": getattr(cause, "hresult", None)}), encoding="utf-8")
        return 1
    Path(sys.argv[2]).write_text(json.dumps({"ok": True}), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
