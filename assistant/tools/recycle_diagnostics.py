"""Opt-in, flushed stage log for Windows recycle investigations."""

import ctypes
import getpass
import json
import os
import threading
import time


def mark(stage: str, path: str, **fields: object) -> None:
    destination = os.environ.get("CLEM_RECYCLE_DIAGNOSTICS")
    if not destination:
        return
    session = ctypes.c_ulong()
    session_ok = bool(ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session))) if os.name == "nt" else False
    record = {"time": time.time(), "stage": stage, "path": path, "pid": os.getpid(),
              "thread_id": threading.get_native_id(), "user": getpass.getuser(),
              "session_id": session.value if session_ok else None, **fields}
    # One write and fsync ensures the final marker survives a hanging Shell call.
    with open(destination, "a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
