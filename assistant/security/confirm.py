"""Trusted text-mode confirmation with a hard timeout on Windows."""

import json
import sys
import time
from typing import Callable


def read_timed_line(timeout: float) -> str | None:
    """Read from the Windows console without leaving blocked input threads."""
    if not sys.stdin.isatty():
        return None
    try:
        import msvcrt
    except ImportError:
        return None
    deadline = time.monotonic() + timeout
    chars: list[str] = []
    while time.monotonic() < deadline:
        if not msvcrt.kbhit():
            time.sleep(0.025)
            continue
        char = msvcrt.getwch()
        if char in ("\r", "\n"):
            print()
            return "".join(chars)
        if char in ("\x03", "\x1b", "\x1a"):
            break
        if char in ("\x00", "\xe0"):
            msvcrt.getwch()
        elif char == "\b":
            if chars:
                chars.pop()
                print("\b \b", end="", flush=True)
        elif char.isprintable() and len(chars) < 16:
            chars.append(char)
            print(char, end="", flush=True)
    print("\nConfirmation cancelled or timed out.")
    return None


class TextConfirmation:
    def __init__(self, timeout: float, reader: Callable[[float], str | None] = read_timed_line):
        self.timeout = timeout
        self.reader = reader

    def __call__(self, name: str, arguments: dict) -> bool:
        description = json.dumps(arguments, ensure_ascii=True, default=str)
        print(f"Confirm {name} {description}? Type yes/no within {self.timeout:g}s: ", end="", flush=True)
        start = time.monotonic()
        try:
            answer = self.reader(self.timeout)
        except (EOFError, KeyboardInterrupt):
            return False
        return time.monotonic() - start < self.timeout and isinstance(answer, str) and answer.strip().casefold() == "yes"
