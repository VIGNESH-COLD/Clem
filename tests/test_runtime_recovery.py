import json
from unittest.mock import Mock

import pytest

from assistant.core.task_engine import last_execution, run_task
from assistant.core.task_failure import classify
from assistant.tools.registry import ToolRegistry


def reply(actions):
    return {"message": {"content": json.dumps({"actions": actions})}}


@pytest.mark.parametrize("error,category", [
    ("Error: permission denied", "permission"),
    ("Error: timed out", "timeout"),
    ("Error: missing prerequisite", "dependency"),
    ("Error: output did not match", "verification"),
    ("Error: request cancelled", "cancellation"),
])
def test_failure_categories(error, category):
    assert classify(Mock(id="step", tool="list_folder"), error).category == category


def test_replan_preserves_completed_action(tmp_path):
    from assistant.security.audit import AuditLog
    registry = ToolRegistry(audit=AuditLog(tmp_path / "audit"))
    created = []
    observations = iter(["Error: timed out", "Visible editor"])

    @registry.tool()
    def create_folder(path: str):
        created.append(path)
        return "Created."

    @registry.tool()
    def inspect_app(name: str):
        return next(observations)

    @registry.tool()
    def list_app_windows(name: str):
        return "Window visible"

    llm = Mock()
    llm.chat.side_effect = [reply([
        dict(id="folder", tool="create_folder", args={"path": "notes"}),
        dict(id="view", tool="inspect_app", args={"name": "editor"}, depends_on=["folder"])
    ]), reply([dict(id="diagnose", tool="list_app_windows", args={"name": "editor"})])]
    result = run_task("Create notes and inspect the editor", llm, registry, lambda: False)
    assert created == ["notes"]
    assert result.endswith("Retry (inspect_app): Visible editor")
    assert last_execution.get()["folder"].status == "completed"
    assert last_execution.get()["view"].status == "recovered"


def test_router_distinguishes_explanation_and_followup(tmp_path):
    from assistant.core.agent import Agent
    from assistant.security.audit import AuditLog
    registry = ToolRegistry(audit=AuditLog(tmp_path / "audit"))
    created = []

    @registry.tool()
    def create_folder(path: str):
        created.append(path)
        return "Created " + path

    llm = Mock()
    llm.chat.side_effect = [
        {"message": {"content": '{"delegate":true}'}},
        {"message": {"content": "A folder groups files."}},
        reply([dict(id="first", tool="create_folder", args={"path":"Drafts"})]),
        {"message": {"content": '{"clarification":"Which file should go in Drafts?"}'}},
    ]
    agent = Agent(llm, registry, route_intent=True)
    assert agent.reply("Explain what creating a folder means") == "A folder groups files."
    assert created == []
    assert agent.reply("I need a directory named Drafts") == "Created Drafts"
    assert agent.reply("Put it there") == "Which file should go in Drafts?"
    payload = json.loads(llm.chat.call_args.args[0][1]["content"])
    assert "Drafts" in payload["previous_request_for_reference_only"]
    assert created == ["Drafts"]


def test_window_verification_failure_blocks_dependent_action():
    from assistant.core.task_engine import validate_plan, execute_task
    registry = ToolRegistry()
    @registry.tool()
    def open_app(name: str):
        return "Launch requested"
    @registry.tool()
    def list_app_windows(name: str):
        return "Error: UI Automation unavailable."
    @registry.tool()
    def inspect_app(name: str):
        raise AssertionError("Dependent action ran")
    raw = reply([
        dict(id="launch", tool="open_app", args={"name":"editor"}),
        dict(id="inspect", tool="inspect_app", args={"name":"editor"}, depends_on=["launch"])
    ])["message"]["content"]
    result = execute_task(validate_plan(raw, registry), registry, lambda: False)
    assert "UI Automation unavailable" in result
    assert last_execution.get()["inspect"].status == "skipped"

def test_browser_read_can_retry_but_navigation_is_not_replayed(tmp_path):
    from assistant.security.audit import AuditLog
    from assistant.tools.registry import ToolErrorResult
    registry = ToolRegistry(audit=AuditLog(tmp_path / "audit"))
    outcomes = iter([ToolErrorResult("Error: Page timed out.", "timeout"), "Page contents",
                     ToolErrorResult("Error: Page timed out.", "timeout")])
    calls = []

    @registry.tool()
    def browse_page(action: str, target: str):
        calls.append(action)
        return next(outcomes)

    read = reply([dict(id="read", tool="browse_page", args={"action":"read", "target":""})])
    search = reply([dict(id="search", tool="browse_page", args={"action":"search", "target":"Java"})])
    llm = Mock()
    llm.chat.side_effect = [read, read, search]
    assert "Page contents" in run_task("Read page", llm, registry, lambda: False)
    assert last_execution.get()["read"].status == "recovered"
    run_task("Search", llm, registry, lambda: False)
    assert calls == ["read", "read", "search"]
    assert last_execution.get()["search"].failure.category == "timeout"
