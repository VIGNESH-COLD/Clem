"""Harmless Phase 1 demonstration tools."""

from datetime import datetime

from assistant.tools.registry import tool


@tool(risk="safe")
def get_time() -> str:
    """Return the current local date and time, including timezone."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


@tool(risk="safe")
def echo(text: str) -> str:
    """Return the supplied text unchanged."""
    return text
