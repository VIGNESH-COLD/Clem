"""Translate registry and process outcomes into recovery decisions."""
from dataclasses import dataclass
import json

from assistant.security.policy import PolicyError
from assistant.tools.files import MissingParentError


@dataclass(frozen=True)
class TaskFailure:
    category: str
    source: str
    action_id: str
    message: str
    recoverable: bool
    exception: Exception | None = None
    diagnostics: tuple[dict, ...] = ()


OBSERVATIONS = frozenset({
    "inspect_app", "list_app_windows", "list_running_apps", "list_available_apps",
    "list_installed_apps", "list_launched_apps", "monitor_app", "inspect_vscode_terminal",
    "list_folder", "list_folder_details", "find_files", "search_text_in_files",
    "find_duplicate_files", "read_text_file", "read_pdf_text", "environment_diagnostics",
})
SOURCE_EXECUTION_TOOLS = frozenset({"run_local_source", "run_java_project", "run_editor_source"})


def is_observation(action):
    return action.tool in OBSERVATIONS or (
        action.tool == "browse_page" and action.args.get("action") == "read"
    )


def process_rows(result):
    try:
        payload = getattr(result, "process_result", None) or result
        payload = payload.removeprefix("Error: ")
        if not payload.lstrip().startswith("[") and "\nError: [" in payload:
            payload = "[" + payload.split("\nError: [", 1)[1]
        rows = json.loads(payload)
        if isinstance(rows, list) and rows and all(
            isinstance(row, dict) and type(row.get("exit_code")) is int
            and isinstance(row.get("stdout"), str) and isinstance(row.get("stderr"), str)
            for row in rows
        ):
            return tuple(rows)
    except ValueError:
        pass
    return ()


def classify(action, message, exception=None, *, status=None, category=None, result=None):
    rows = process_rows(result if result is not None else message) if action.tool in SOURCE_EXECUTION_TOOLS else ()
    statuses = {
        "blocked": "security", "policy_denied": "security", "policy_unavailable": "security",
        "confirmation_denied": "permission", "invalid_arguments": "validation",
        "unknown_tool": "missing_resource", "cancelled": "cancellation",
    }
    category = category or statuses.get(status)
    if category is None and isinstance(status, str) and status.startswith("failure:"):
        category = status.removeprefix("failure:")
    if (category is None or category == "editor_launch") and rows and rows[-1]["exit_code"]:
        category = {"compile": "compilation", "run": "runtime"}.get(rows[-1].get("phase"), "process")
    if category is None:
        if isinstance(exception, MissingParentError):
            category = "dependency"
        elif isinstance(exception, PolicyError):
            category = "security"
        elif isinstance(exception, PermissionError):
            category = "permission"
        elif isinstance(exception, FileNotFoundError):
            category = "missing_resource"
        elif isinstance(exception, TimeoutError):
            category = "timeout"
        elif isinstance(exception, ConnectionError):
            category = "network"
        else:
            # Compatibility for legacy tools that still return only a string.
            category = {
                "error: permission denied": "permission",
                "error: timed out": "timeout",
                "error: missing prerequisite": "dependency",
                "error: output did not match": "verification",
                "error: request cancelled": "cancellation",
                "error: stopped waiting for vs code. a task already started may still finish.": "uncertain",
                "error: no verified integrated terminal result before timeout. check workspace trust and the vs code task terminal.": "uncertain",
                "error: process timed out.": "timeout",
            }.get(message.casefold().rstrip(".").strip(), "execution")
            if action.tool == "run_editor_source" and category == "execution":
                category = "uncertain"
    recoverable = (
        isinstance(exception, MissingParentError) and category == "dependency"
        or is_observation(action) and category in {"timeout", "missing_resource", "network", "execution", "application_state"}
        or action.tool in SOURCE_EXECUTION_TOOLS and category in {"compilation", "incorrect_output", "runtime"}
    )
    return TaskFailure(category, action.tool, action.id, message, recoverable, exception, rows)
