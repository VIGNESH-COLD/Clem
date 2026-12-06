"""Explicitly registered, validated local tools."""

import inspect
import logging
from typing import Callable, Literal, get_type_hints

from pydantic import ConfigDict, ValidationError, create_model

Risk = Literal["safe", "confirm", "blocked"]
logger = logging.getLogger("clem")


class ToolRegistry:
    def __init__(self):
        self._tools: dict = {}

    def tool(self, *, risk: Risk = "safe") -> Callable:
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
            self._tools[fn.__name__] = (fn, risk, model)
            return fn
        return register

    def get_tool_schemas(self) -> list[dict]:
        return [{"type": "function", "function": {
            "name": name, "description": inspect.getdoc(fn) or "",
            "parameters": model.model_json_schema(),
        }} for name, (fn, risk, model) in self._tools.items() if risk == "safe"]

    def execute(self, name: str, args: dict) -> str:
        """Fail closed for non-safe tools until Phase 2 policy is implemented."""
        status = "error"
        try:
            if name not in self._tools:
                return "Error: unknown tool."
            fn, risk, model = self._tools[name]
            if risk != "safe":
                return "Error: tool not permitted in Phase 1."
            try:
                validated = model.model_validate(args)
            except ValidationError:
                return "Error: invalid tool arguments. Check the tool schema."
            result = str(fn(**{key: getattr(validated, key) for key in type(validated).model_fields}))
            status = "success"
            return result
        except Exception:
            return "Error: tool execution failed."
        finally:
            logger.info("Tool call: %s; status: %s", name if name in self._tools else "unknown", status)


registry = ToolRegistry()
tool = registry.tool
get_tool_schemas = registry.get_tool_schemas
execute = registry.execute
