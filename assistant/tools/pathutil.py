"""Helpers for safe, non-overwriting file path allocation."""

from datetime import datetime
from pathlib import Path

from assistant.security.policy import PolicyError


def unique_path(target: Path) -> Path:
    """Return target if unused, else allocate a timestamped sibling path without overwriting."""
    if not target.exists():
        return target
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    for index in range(100):
        extra = "" if index == 0 else f"_{index}"
        candidate = target.parent / f"{target.stem}_{stamp}{extra}{target.suffix}"
        if not candidate.exists():
            return candidate
    raise PolicyError(f"Could not allocate a unique filename in {target.parent}.")
