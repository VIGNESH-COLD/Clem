"""Compatibility entry point for the shared task planner."""
from assistant.core.task_engine import run_task


def create_project(text, llm, registry, cancelled):
    return run_task(text, llm, registry, cancelled)
