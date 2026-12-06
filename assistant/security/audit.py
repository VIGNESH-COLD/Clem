"""Append-only local audit records; never persist arbitrary argument values."""

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock


class AuditLog:
    def __init__(self, path: Path):
        self.path = path
        self._lock = Lock()

    def append(self, *, tool: str, args: dict, status: str, confirmed: bool, call_id: str) -> None:
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "call_id": call_id,
            "tool": tool,
            "args": {key: "[redacted]" for key in args},
            "result_summary": status,
            "confirmed": confirmed,
        }
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as file:
                file.write(json.dumps(entry, ensure_ascii=True) + "\n")
                file.flush()
                os.fsync(file.fileno())
