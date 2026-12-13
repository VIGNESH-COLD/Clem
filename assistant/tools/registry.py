"""Explicitly registered, validated local tools."""

import inspect
from dataclasses import dataclass, field
import logging
from contextvars import ContextVar
from typing import Any
from typing import Callable, Literal, get_type_hints
from uuid import uuid4

from pydantic import ConfigDict, ValidationError, create_model
from assistant.config import PROJECT_ROOT
from assistant.security.audit import AuditLog
from assistant.security.policy import Policy, PolicyError

Risk = Literal["safe", "confirm", "blocked"]
logger = logging.getLogger("clem")


class MissingParentError(FileNotFoundError):
    """A file operation stopped before writing because its parent is missing."""


class ToolErrorResult(str):
    """An error with a typed category and the existing display representation."""

    def __new__(cls, message: str, category: str, exception: Exception | None = None,
                *, process_result: str | None = None):
        value = super().__new__(cls, message)
        value.process_result = process_result
        value.category = category
        value.exception = exception
        return value


@dataclass
class ToolCall:
    name: str
    status: str = "running"
    result: str = ""
    detail: str = ""


@dataclass
class RequestExecution:
    request: str
    id: str = field(default_factory=lambda: uuid4().hex)
    calls: list[ToolCall] = field(default_factory=list)
    cancelled: bool = False
    targets: dict[str, str] = field(default_factory=dict)


class ToolRegistry:
    def __init__(self, *, policy: Policy | None = None, confirm: Callable[[str, dict], bool] | None = None, audit: AuditLog | None = None):
        self._tools: dict = {}
        self._explicit_only: set[str] = set()
        self._desktop_args: dict[str, tuple[str, ...]] = {}
        self.last_opened_app: str | None = None
        self.cancellation = ContextVar('tool_cancellation', default=lambda: False)
        self.last_exception = ContextVar("tool_exception", default=None)
        self.last_status = ContextVar("tool_status", default=None)
        self.last_arguments = ContextVar("tool_arguments", default=None)
        self.last_operation_result = ContextVar("tool_operation_result", default=None)
        self.execution = ContextVar("request_execution", default=None)
        self.progress = ContextVar("request_progress", default=None)
        self.configure_security(policy=policy, confirm=confirm, audit=audit)

    def configure_security(self, *, policy: Policy | None, confirm: Callable[[str, dict], bool] | None, audit: AuditLog | None) -> None:
        self._policy = policy
        self._confirm = confirm
        self._audit = audit or AuditLog(PROJECT_ROOT / "data" / "logs" / "audit.jsonl")

    def tool(self, *, risk: Risk = "safe", path_args: tuple[str, ...] = (), app_args: tuple[str, ...] = (), explicit_only: bool = False, desktop_args: tuple[str, ...] = ()) -> Callable:
        if risk not in ("safe", "confirm", "blocked"):
            raise ValueError("Invalid tool risk")

        def register(fn: Callable) -> Callable:
            if fn.__name__ in self._tools:
                raise ValueError("Duplicate tool name")
            hints = get_type_hints(fn)
            fields = {}
            for name, param in inspect.signature(fn).parameters.items():
                if name not in hints or param.kind not in (param.POSITIONAL_OR_KEYWORD, param.KEYWORD_ONLY):
                    raise TypeError("Tools require typed keyword-compatible parameters")
                default = ... if param.default is inspect.Parameter.empty else param.default
                fields[name] = (hints[name], default)
            model = create_model(fn.__name__ + "Args", __config__=ConfigDict(extra="forbid", strict=True), **fields)
            if not set(path_args + app_args) <= fields.keys() or set(path_args) & set(app_args):
                raise ValueError("Policy argument names must match distinct tool parameters")
            if not set(desktop_args) <= set(path_args):
                raise ValueError("Desktop defaults require policy-checked path arguments")
            self._desktop_args[fn.__name__] = desktop_args
            self._tools[fn.__name__] = (fn, risk, model, path_args, app_args)
            if explicit_only:
                self._explicit_only.add(fn.__name__)
            return fn
        return register

    def get_tool_schemas(self) -> list[dict]:
        return [{"type": "function", "function": {
            "name": name, "description": inspect.getdoc(fn) or "",
            "parameters": model.model_json_schema(),
        }} for name, (fn, risk, model, _, _) in self._tools.items() if name not in self._explicit_only and (risk == "safe" or (risk == "confirm" and self._confirm is not None and self._policy is not None))]

    def is_explicit_only(self, name: str) -> bool:
        return name in self._explicit_only

    def has_tool(self, name: str) -> bool:
        return name in self._tools

    @property
    def can_confirm(self) -> bool:
        return self._confirm is not None and self._policy is not None

    def planning_schemas(self) -> list[dict]:
        """Expose only supported local primitives to the task planner."""
        permitted = {
            "create_folder", "create_text_file", "edit_text_file", "copy_file", "move_file",
            "delete_file", "list_folder", "list_folder_details", "find_files",
            "search_text_in_files", "find_duplicate_files", "read_text_file", "read_pdf_text",
            "open_app", "list_running_apps", "list_available_apps",
            "open_source_in_editor", "open_project_folder", "list_app_windows",
            "inspect_app", "focus_app", "resize_app", "append_notepad", "calculate_in_calculator", "capture_desktop_screenshot",
            "environment_diagnostics", "terminal_action", "run_local_source",
            "run_java_project", "run_editor_source", "open_google_search",
            "browser_screenshot", "browse_page", "web_search", "fetch_page",
            "visual_check", "interact_with_page",
            "open_file", "monitor_app", "list_installed_apps", "list_launched_apps",
            "close_app", "inspect_vscode_terminal",
        }
        return [
            {"name": name, "description": inspect.getdoc(fn) or "",
             "parameters": model.model_json_schema(), "confirmation": risk == "confirm",
             "path_args": path_args, "app_args": app_args}
            for name, (fn, risk, model, path_args, app_args) in self._tools.items()
            if name in permitted and risk != "blocked"
            and (risk != "confirm" or self._confirm is not None)
        ]

    def validate_planned_arguments(self, name: str, args: dict) -> None:
        if name not in {schema["name"] for schema in self.planning_schemas()}:
            raise ValueError("Tool unavailable for planning.")
        _, risk, model, path_args, app_args = self._tools[name]
        validated = model.model_validate(args)
        if name == "browse_page" and validated.action not in {"visit", "search", "read"}:
            raise ValueError("Planned browser operations support visit, search, and read.")
        if name == "interact_with_page" and validated.action != "fill":
            raise ValueError("Planned form interaction supports verified field fills.")
        if (path_args or app_args or risk == "confirm") and self._policy is None:
            raise ValueError("Security policy unavailable.")
        if self._policy is not None:
            for key in path_args:
                value = getattr(validated, key)
                if value is not None:
                    default = "desktop" if key in self._desktop_args[name] else None
                    self._policy.resolve_path(value, default_folder=default,
                                              reject_reparse=name in {"delete_file", "delete_folder"})
            for key in app_args:
                self._policy.resolve_app(getattr(validated, key))

    def resolve_tool_path(self, name: str, key: str, value: str):
        if self._policy is None or key not in self._tools[name][3]:
            raise PolicyError("Tool path is not policy-checked.")
        default = "desktop" if key in self._desktop_args[name] else None
        return self._policy.resolve_path(value, default_folder=default,
                                         reject_reparse=name in {"delete_file", "delete_folder"})

    def available_app_names(self) -> set[str]:
        return set(self._policy.apps) if self._policy is not None else set()

    def match_direct_app(self, text: str) -> str | None:
        """Match only exact, explicit open requests for configured apps."""
        command = text.strip().casefold().rstrip(".")
        if not command.startswith("open ") or self._policy is None or "open_app" not in self._tools:
            return None
        name = self._policy.canonical_app_name(command[5:])
        return name if name in self._policy.apps else None

    def execute(self, name: str, args: dict, *, force_confirm: bool = False) -> str:
        execution = self.execution.get()
        if execution is None:
            return self._execute(name, args, force_confirm=force_confirm)
        call = ToolCall(name if isinstance(name, str) and name in self._tools else "unknown")
        execution.calls.append(call)
        progress = self.progress.get()
        if progress:
            progress(f"Running {call.name}")
        call.result = self._execute(name, args, force_confirm=force_confirm)
        call.detail = self.last_status.get() or ""
        call.status = "completed" if call.detail == "success" else "failed"
        if call.status == "completed" and call.name in self._tools:
            _, _, _, path_args, app_args = self._tools[call.name]
            for key in (*path_args, *app_args):
                value = args.get(key)
                if isinstance(value, str):
                    execution.targets["path" if key in path_args else "application"] = value
        if progress:
            progress(f"{call.name} {call.status}")
        return call.result

    def _execute(self, name: str, args: dict, *, force_confirm: bool = False) -> str:
        """Validate, authorize, confirm and audit every registry call."""
        status = "error"
        self.last_exception.set(None)
        self.last_arguments.set(None)
        self.last_operation_result.set(None)
        confirmed = False
        call_id = uuid4().hex
        is_known = isinstance(name, str) and name in self._tools
        known_name = name if is_known else "unknown"
        audit_args: dict[str, Any] = {}
        try:
            if self.cancellation.get()():
                status = "cancelled"
                return "Error: request cancelled."
            if not is_known:
                status = "unknown_tool"
                return "Error: unknown tool."
            fn, risk, model, path_args, app_args = self._tools[name]
            if isinstance(args, dict):
                audit_args = {key: args[key] for key in model.model_fields if key in args}
            if risk == "blocked":
                status = "blocked"
                return "Error: tool blocked by security policy."
            try:
                validated = model.model_validate(args)
            except ValidationError:
                status = "invalid_arguments"
                return "Error: invalid tool arguments. Check the tool schema."
            arguments = {key: getattr(validated, key) for key in type(validated).model_fields}
            needs_confirm = risk == "confirm" or force_confirm
            if (path_args or app_args or needs_confirm) and self._policy is None:
                status = "policy_unavailable"
                return "Error: security policy unavailable."
            if self._policy is not None:
                for key in path_args:
                    if arguments[key] is not None:
                        if name in {"delete_file", "delete_folder"}:
                            from assistant.tools.recycle_diagnostics import mark
                            mark("registry_path_validation_before", arguments[key], argument=key)
                        if key in self._desktop_args[name]:
                            arguments[key] = str(self._policy.resolve_path(arguments[key], default_folder="desktop",
                                reject_reparse=name in {"delete_file", "delete_folder"}))
                        else:
                            arguments[key] = str(self._policy.resolve_path(arguments[key],
                                reject_reparse=name in {"delete_file", "delete_folder"}))
                        if name in {"delete_file", "delete_folder"}:
                            mark("registry_path_validation_after", arguments[key], argument=key)
                for key in app_args:
                    self._policy.resolve_app(arguments[key])
            self.last_arguments.set(arguments.copy())
            if needs_confirm:
                if self._confirm is None or self._confirm(name, arguments) is not True:
                    status = "confirmation_denied"
                    return "Error: action not confirmed."
                confirmed = True
                for key in path_args:
                    if arguments[key] is not None and str(self._policy.resolve_path(arguments[key],
                            reject_reparse=name in {"delete_file", "delete_folder"})) != arguments[key]:
                        raise PolicyError("Path changed during confirmation.")
            # Durable attempt record before any function runs. If it fails, do not execute.
            if self.cancellation.get()():
                status = "cancelled"
                return "Error: request cancelled."
            self._audit.append(tool=known_name, args=audit_args, status="authorized", confirmed=confirmed, call_id=call_id)
            if self.cancellation.get()():
                status = "cancelled"
                return "Error: request cancelled."
            outcome = fn(**arguments)
            result = str(outcome)
            if name == "open_app" and not result.startswith("Error:") and self._policy:
                self.last_opened_app = self._policy.canonical_app_name(arguments["name"])
            status = "error" if result.startswith("Error:") else "success"
            if isinstance(outcome, ToolErrorResult):
                status = "failure:" + outcome.category
                self.last_exception.set(outcome.exception)
                return outcome
            return result
        except PolicyError as error:
            self.last_exception.set(error)
            status = "policy_denied"
            return f"Error: {error}"
        except Exception as error:
            self.last_exception.set(error)
            if known_name in {"open_app", "calculate_in_calculator"}:
                from assistant.tools.apps import desktop_process_context
                logger.exception("Tool %s failed (call %s, context=%r)", known_name, call_id,
                                 desktop_process_context())
            else:
                logger.error("Tool %s raised %s (call %s)", known_name, type(error).__name__, call_id)
            if isinstance(error, MissingParentError):
                status = "failure:dependency"
                return f"Error: Missing parent folder: {error}."
            if isinstance(error, ConnectionError):
                status = "failure:network"
                return ToolErrorResult(f"Error: {error}", "network", error)
            if isinstance(error, PermissionError):
                return "Error: Permission denied."
            if isinstance(error, FileNotFoundError):
                return "Error: Required file or executable unavailable."
            if isinstance(error, TimeoutError):
                return "Error: Tool timed out."
            return "Error: tool execution failed."
        finally:
            self.last_status.set(status)
            try:
                self._audit.append(tool=known_name, args=audit_args, status=status, confirmed=confirmed, call_id=call_id)
            except Exception:
                logger.error("Audit write failed for tool: %s", known_name)
            logger.info("Tool call: %s; status: %s", known_name, status)


registry = ToolRegistry()
tool = registry.tool
get_tool_schemas = registry.get_tool_schemas
execute = registry.execute
