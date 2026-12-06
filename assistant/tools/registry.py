"""Explicitly registered, validated local tools."""

import inspect
import logging
from typing import Any
from typing import Callable, Literal, get_type_hints
from uuid import uuid4

from pydantic import ConfigDict, ValidationError, create_model
from assistant.config import PROJECT_ROOT
from assistant.security.audit import AuditLog
from assistant.security.policy import Policy, PolicyError

Risk = Literal["safe", "confirm", "blocked"]
logger = logging.getLogger("clem")


class ToolRegistry:
    def __init__(self, *, policy: Policy | None = None, confirm: Callable[[str, dict], bool] | None = None, audit: AuditLog | None = None):
        self._tools: dict = {}
        self.configure_security(policy=policy, confirm=confirm, audit=audit)

    def configure_security(self, *, policy: Policy | None, confirm: Callable[[str, dict], bool] | None, audit: AuditLog | None) -> None:
        self._policy = policy
        self._confirm = confirm
        self._audit = audit or AuditLog(PROJECT_ROOT / "data" / "logs" / "audit.jsonl")

    def tool(self, *, risk: Risk = "safe", path_args: tuple[str, ...] = (), app_args: tuple[str, ...] = ()) -> Callable:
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
            self._tools[fn.__name__] = (fn, risk, model, path_args, app_args)
            return fn
        return register

    def get_tool_schemas(self) -> list[dict]:
        return [{"type": "function", "function": {
            "name": name, "description": inspect.getdoc(fn) or "",
            "parameters": model.model_json_schema(),
        }} for name, (fn, risk, model, _, _) in self._tools.items() if risk == "safe" or (risk == "confirm" and self._confirm is not None and self._policy is not None)]

    def match_direct_app(self, text: str) -> str | None:
        """Match only exact, explicit open requests for configured apps."""
        command = text.strip().casefold().rstrip(".")
        if not command.startswith("open ") or self._policy is None or "open_app" not in self._tools:
            return None
        name = self._policy.canonical_app_name(command[5:])
        return name if name in self._policy.apps else None

    def execute(self, name: str, args: dict) -> str:
        """Validate, authorize, confirm and audit every registry call."""
        status = "error"
        confirmed = False
        call_id = uuid4().hex
        is_known = isinstance(name, str) and name in self._tools
        known_name = name if is_known else "unknown"
        audit_args: dict[str, Any] = {}
        try:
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
            if (path_args or app_args or risk == "confirm") and self._policy is None:
                status = "policy_unavailable"
                return "Error: security policy unavailable."
            if self._policy is not None:
                for key in path_args:
                    if arguments[key] is not None:
                        arguments[key] = str(self._policy.resolve_path(arguments[key]))
                for key in app_args:
                    self._policy.resolve_app(arguments[key])
            if risk == "confirm":
                if self._confirm is None or self._confirm(name, arguments) is not True:
                    status = "confirmation_denied"
                    return "Error: action not confirmed."
                confirmed = True
                for key in path_args:
                    if arguments[key] is not None and str(self._policy.resolve_path(arguments[key])) != arguments[key]:
                        raise PolicyError("Path changed during confirmation.")
            # Durable attempt record before any function runs. If it fails, do not execute.
            self._audit.append(tool=known_name, args=audit_args, status="authorized", confirmed=confirmed, call_id=call_id)
            result = str(fn(**arguments))
            status = "success"
            return result
        except PolicyError as error:
            status = "policy_denied"
            return f"Error: {error}"
        except Exception:
            return "Error: tool execution failed."
        finally:
            try:
                self._audit.append(tool=known_name, args=audit_args, status=status, confirmed=confirmed, call_id=call_id)
            except Exception:
                logger.error("Audit write failed for tool: %s", known_name)
            logger.info("Tool call: %s; status: %s", known_name, status)


registry = ToolRegistry()
tool = registry.tool
get_tool_schemas = registry.get_tool_schemas
execute = registry.execute
