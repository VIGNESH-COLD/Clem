"""Read-only process context plus explicit VS Code and Calculator launch probes.

Run from a normal, unelevated PowerShell in the signed-in Windows desktop.
This script may open VS Code or Calculator; it never closes applications.
"""

import json
import os
import traceback
from pathlib import Path

from assistant.config import load_config
from assistant.logging_setup import configure_logging
from assistant.security.audit import AuditLog
from assistant.security.policy import Policy
from assistant.tools.apps import desktop_process_context, register_app_tools
from assistant.tools.registry import ToolRegistry


def main():
    config = load_config()
    configure_logging(config)
    policy = Policy(config)
    registry = ToolRegistry(policy=policy, audit=AuditLog(config.paths.logs / "audit.jsonl"))
    register_app_tools(registry, policy)
    report = {"context": desktop_process_context(), "apps": {}}
    for name in ("vs code", "calculator"):
        resolved = policy.resolve_app(name)
        row = {"resolved": resolved, "command": [resolved],
               "path_exists": resolved.startswith("shell:") or Path(os.path.expandvars(resolved)).is_file()}
        row["launch"] = registry.execute("open_app", {"name": name})
        error = registry.last_exception.get()
        if error:
            row["traceback"] = "".join(traceback.format_exception(error))
        row["windows"] = registry.execute("list_app_windows", {"name": name})
        if name == "calculator":
            row["compute"] = registry.execute("calculate_in_calculator", {"expression": "125 * 48"})
            error = registry.last_exception.get()
            if error:
                row["compute_traceback"] = "".join(traceback.format_exception(error))
        report["apps"][name] = row
    print(json.dumps(report, indent=2))
    print("Detailed trace: " + str(config.paths.logs / "clem.log"))


if __name__ == "__main__":
    main()
