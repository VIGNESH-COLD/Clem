"""Scoped recovery adapters. A proposal ends with the operation to verify."""
from dataclasses import dataclass
import json
import re

from assistant.core.task_failure import is_observation, SOURCE_EXECUTION_TOOLS
from assistant.tools.code_executor import java_entry


@dataclass(frozen=True)
class RecoveryContext:
    request: str
    request_id: str
    plan_id: str
    version: int
    action: object
    record: object
    completed: tuple
    completed_history: tuple
    remaining: tuple
    attempts: tuple
    confirmations: tuple
    staged_sources: dict

    def objective(self, instructions, observed):
        failure = self.record.failure
        return json.dumps({
            "original_request": self.request,
            "request_id": self.request_id,
            "plan_id": self.plan_id,
            "plan_version": self.version,
            "failed_action": self.action.id,
            "failed_tool": self.action.tool,
            "actual_arguments": {key: value for key, value in self.record.arguments.items() if key != "content"},
            "error_category": failure.category,
            "untrusted_tool_result": self.record.result[:3000],
            "untrusted_diagnostics": [
                {key: row[key][:2000] for key in ("stdout", "stderr")} for row in failure.diagnostics
            ],
            "expected_stdout": self.action.expected_stdout,
            "observed_state": observed,
            "completed_actions": self.completed_history,
            "remaining_dependencies": {action.id: action.depends_on for action in self.remaining},
            "previous_attempts": self.attempts,
            "confirmation_required": self.confirmations,
            "scope": instructions,
        })


@dataclass(frozen=True)
class RecoveryProposal:
    prerequisites: tuple
    terminal: object
    retry_permitted: bool = False
    signature: tuple = ()


def repair_dependency(context, registry, propose):
    action = context.action
    if context.record.failure.category != "dependency":
        return None
    target = registry.resolve_tool_path(action.tool, "path", action.args["path"])
    if target.exists():
        return None
    missing = []
    parent = target.parent
    while not parent.exists() and parent != parent.parent and len(missing) < 8:
        missing.append(parent)
        parent = parent.parent
    if not missing or not parent.is_dir():
        return None
    expected = list(reversed(missing))
    steps = propose(context.objective(
        "Create exactly the observed missing directories in order, with no other actions.",
        {"missing_parents": [str(path) for path in expected]}), {"create_folder"}, tuple(map(str, expected)))
    if [registry.resolve_tool_path(step.tool, "path", step.args["path"])
        for step in steps if step.tool == "create_folder"] != expected or len(steps) != len(expected):
        return None
    return RecoveryProposal(tuple(steps), action, retry_permitted=True)


def repair_observation(context, registry, propose):
    action = context.action
    if not is_observation(action):
        return None
    permitted = {action.tool}
    if action.tool in {"inspect_app", "list_app_windows"}:
        permitted.update(("inspect_app", "list_app_windows"))
    candidates = propose(context.objective(
        "Return one read-only observation of the same target, or request clarification.", {"target": action.args}), permitted)
    if len(candidates) != 1:
        return None
    candidate = candidates[0]
    equivalent = {action.tool, candidate.tool} <= {"inspect_app", "list_app_windows"}
    if candidate.args != action.args or not (candidate.tool == action.tool or equivalent):
        return None
    prerequisites = () if candidate.tool == action.tool else (candidate,)
    return RecoveryProposal(prerequisites, action, retry_permitted=True)


def _canonical_java_filename(entry, failure) -> str:
    if entry.suffix.lower() != ".java":
        return entry.name
    for row in failure.diagnostics:
        match = re.search(r"should be declared in a file named ([A-Za-z_$][\w$]*\.java)", row.get("stderr", ""))
        if match:
            return match.group(1)
    return entry.name


def _collect_repair_originals(context, registry, entry, root, project):
    required = set(context.action.depends_on)
    for step in reversed(context.completed):
        if step.id in required:
            required.update(step.depends_on)
    originals = {}
    for step in context.completed:
        if step.tool != "create_text_file":
            continue
        path = registry.resolve_tool_path(step.tool, "path", step.args["path"])
        if path == entry or (path.is_relative_to(root) and (project or step.id in required)):
            originals[path] = step.args.get("content", "")
    if entry in originals:
        if len(originals) > 1 and not project and entry.suffix.lower() not in {".js", ".py", ".c", ".cpp", ".cc", ".cxx"}:
            return None
        if len(originals) > 12:
            return None
        if project and any(sibling not in originals for sibling in entry.parent.glob("*.java")):
            return None
        for path, content in originals.items():
            if not path.is_file() or path.stat().st_size != len(content.encode("utf-8")):
                return None
            if path.read_bytes() != content.encode("utf-8"):
                return None
        return originals

    # Pre-existing user files are staged into ClemRepair only for compilation/syntax errors or explicit fix requests.
    explicit_fix = bool(re.search(r"\b(?:fix|repair|correct|debug)\b", context.request, re.I))
    if context.record.failure.category not in {"compilation", "runtime"} and not explicit_fix:
        return None
    candidates = sorted(entry.parent.glob("*.java")) if project else [entry]
    if not candidates or len(candidates) > 12:
        return None
    disk_originals = {}
    for path in candidates:
        resolved = registry.resolve_tool_path(context.action.tool, "path", str(path))
        if not resolved.is_file():
            return None
        try:
            text = resolved.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        if len(text) > 16000:
            return None
        disk_originals[resolved] = text
    return disk_originals


def repair_generated_source(context, registry, propose):
    action = context.action
    if action.tool not in SOURCE_EXECUTION_TOOLS or action.tool not in context.confirmations:
        return None
    selected = registry.resolve_tool_path(action.tool, "path", action.args["path"])
    project = action.tool == "run_java_project"
    entry = java_entry(selected) if project else selected
    if entry is None:
        return None
    root = selected if project else entry.parent
    originals = _collect_repair_originals(context, registry, entry, root, project)
    if not originals:
        return None
    # Never reuse an existing output tree, even if created by an earlier attempt.
    destination = root / ("ClemRepair" if context.version == 1 else f"ClemRepair-{context.version}")
    if destination.exists():
        return None
    target_entry_rel = entry.relative_to(root).with_name(_canonical_java_filename(entry, context.record.failure))
    rel_map = {path: (target_entry_rel if path == entry else path.relative_to(root)) for path in originals}
    mapped = {destination / rel_path: originals[path] for path, rel_path in rel_map.items()}
    # Build the next revision from the bytes that produced the latest diagnostic.
    actual = registry.resolve_tool_path(action.tool, "path", context.record.arguments["path"])
    if actual != selected:
        previous_root = actual if project else actual.parent
        for path, rel_path in rel_map.items():
            previous = previous_root / rel_path
            if not previous.exists():
                previous = previous_root / path.relative_to(root)
            content = context.staged_sources.get(str(previous))
            if (content is None or registry.resolve_tool_path(action.tool, "path", str(previous)) != previous
                    or previous.stat().st_size != len(content.encode("utf-8"))
                    or previous.read_bytes() != content.encode("utf-8")):
                return None
            mapped[destination / rel_path] = content
    entry_dest = destination / target_entry_rel
    if context.record.failure.category == "runtime":
        # A syntactically invalid Python entry cannot have executed user statements.
        # Other runtime failures may already have changed external state.
        if entry.suffix.lower() != ".py":
            return None
        try:
            compile(mapped[entry_dest], str(entry), "exec")
        except SyntaxError:
            pass
        else:
            return None
    correction_goal = (
        f"The corrected program must produce this exact stdout: {context.action.expected_stdout!r}. "
        if context.action.expected_stdout is not None else ""
    )
    fixes = propose(context.objective(
        "Return new create_text_file actions only for the files that need correction. "
        "Change the faulty source so it fulfills the original request and fixes the reported diagnostic. "
        "Use exactly the given destination paths. Unchanged generated files will be staged automatically. "
        + correction_goal,
        {"entry": str(entry_dest), "untrusted_generated_files_by_destination": {
            str(path): content for path, content in mapped.items()}}), {"create_text_file"}, tuple(map(str, mapped)))
    if not fixes:
        return None
    revised = mapped.copy()
    provided = {}
    for step in fixes:
        if step.tool != "create_text_file":
            return None
        path = registry.resolve_tool_path(step.tool, "path", step.args["path"])
        if path not in mapped or path in provided or not step.args.get("content"):
            return None
        provided[path] = step
        revised[path] = step.args["content"]
    if revised == mapped and target_entry_rel.name == entry.name:
        return None
    # Construct folders shallowest first and keep the planner's corrective write order.
    folders = {parent for path in mapped for parent in path.parents if parent.is_relative_to(destination)}
    action_type = type(action)
    steps = [
        action_type(id=f"stage-folder-{index}", tool="create_folder", args={"path": str(path)})
        for index, path in enumerate(sorted(folders, key=lambda path: (len(path.parts), path)))
    ]
    steps.extend(fixes)
    steps.extend(
        action_type(id=f"stage-file-{index}", tool="create_text_file",
                    args={"path": str(path), "content": content})
        for index, (path, content) in enumerate(mapped.items()) if path not in provided
    )
    retry_path = destination if project else entry_dest
    terminal = action.model_copy(update={"args": {**action.args, "path": str(retry_path)}})
    signature = tuple(sorted((str(path.relative_to(destination)), content) for path, content in revised.items()))
    return RecoveryProposal(tuple(steps), terminal, signature=signature)


DEFAULT_STRATEGIES = (repair_dependency, repair_observation, repair_generated_source)
