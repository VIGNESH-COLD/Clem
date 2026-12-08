import json
import tempfile
from pathlib import Path
from unittest.mock import Mock
import pytest

from assistant.config import PROJECT_ROOT, load_config
from assistant.core.agent import Agent
from assistant.core.llm import OllamaLLM
from assistant.security.audit import AuditLog
from assistant.security.policy import Policy
from assistant.tools.files import register_file_tools
from assistant.tools.code_executor import register_code_tools
from assistant.tools.registry import ToolRegistry


@pytest.fixture
def workspace():
    with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "data") as directory:
        yield Path(directory)


def test_structured_planner_uses_tool_argument_schemas_and_repairs_args(workspace, tmp_path):
    config = load_config()
    policy = Policy(config, roots=[workspace])
    policy.folders["desktop"] = workspace
    registry = ToolRegistry(policy=policy, audit=AuditLog(tmp_path / "audit.jsonl"))
    register_file_tools(registry, policy, config.file_tools)

    @registry.tool()
    def run_local_source(path: str):
        pytest.fail("This request does not run source code.")

    llm = OllamaLLM(config.llm)
    llm.client = Mock()
    actions = [
        {"id": "folder", "tool": "create_folder", "args": {"path": "Desktop/Study"}},
        {"id": "note", "tool": "create_text_file", "depends_on": ["folder"],
         "args": {"path": "Desktop/Study/note.txt", "content": "Revision"}},
    ]

    def chat(**kwargs):
        variants = kwargs["format"]["properties"]["actions"]["items"]["anyOf"]
        action_schemas = {variant["properties"]["tool"]["const"]: variant["properties"]
                          for variant in variants}
        assert action_schemas["create_folder"]["args"]["required"] == ["path"]
        assert action_schemas["create_text_file"]["args"]["properties"]["content"]["type"] == "string"
        assert "expected_stdout" not in action_schemas["create_folder"]
        assert "expected_stdout" not in action_schemas["create_text_file"]
        assert "expected_stdout" in action_schemas["run_local_source"]
        assert not (workspace / "Study").exists()
        if llm.client.chat.call_count == 1:
            invalid_note = {**actions[1], "args": {"name": "note.txt"}}
            return {"message": {"content": json.dumps({"actions": [actions[0], invalid_note]})}}
        assert "required fields and types" in kwargs["messages"][-1]["content"]
        return {"message": {"content": json.dumps({"actions": actions})}}

    llm.client.chat.side_effect = chat
    result = Agent(llm, registry, route_intent=True).reply(
        "Make a folder called Study on my Desktop and put note.txt inside it containing exactly Revision.")
    assert "Error:" not in result
    assert (workspace / "Study/note.txt").read_bytes() == b"Revision"
    assert llm.client.chat.call_count == 2


def test_filesystem_and_program_workflow(tmp_path, workspace):
    config = load_config()
    policy = Policy(config, roots=[workspace])
    policy.folders["desktop"] = workspace
    registry = ToolRegistry(policy=policy, confirm=lambda *_: True,
                            audit=AuditLog(tmp_path / "audit.jsonl"))
    register_file_tools(registry, policy, config.file_tools)
    register_code_tools(registry)
    llm = Mock()
    llm.chat.side_effect = [
        {"message": {"content": "{}"}},
        {"message": {"content": json.dumps({"actions": [
            {"id": "dir", "tool": "create_folder", "args": {"path": "Desktop/Practice"}},
            {"id": "file", "tool": "create_text_file", "args": {"path": "Desktop/Practice/demo.py", "content": "print(6 * 7)"}, "depends_on": ["dir"]},
            {"id": "copy", "tool": "copy_file", "args": {"source": "Desktop/Practice/demo.py", "destination": "Desktop/Practice/copy.py"}, "depends_on": ["file"]},
            {"id": "execute", "tool": "run_local_source", "args": {"path": "Desktop/Practice/copy.py"}, "depends_on": ["copy"], "expected_stdout": "42"},
            {"id": "inspect", "tool": "list_folder", "args": {"path": "Desktop/Practice"}, "depends_on": ["execute"]}
        ]})}}
    ]
    result = Agent(llm, registry).reply("Task: Make a practice folder, save a Python multiplication program, copy it, run the copy and list the folder.")
    assert "Error:" not in result
    assert "42" in result
    assert (workspace / "Practice/copy.py").read_text() == "print(6 * 7)"
    assert llm.chat.call_count == 2


def test_ambiguous_task_does_not_execute(tmp_path):
    registry = ToolRegistry(audit=AuditLog(tmp_path / "audit"))
    llm = Mock()
    llm.chat.return_value = {"message": {"content": '{"clarification":"Which folder?"}'}}
    assert Agent(llm, registry).reply("Task: Inspect my project folder") == "Which folder?"


def test_nested_repair_preserves_order_and_reports_real_calls(workspace):
    config = load_config()
    policy = Policy(config, roots=[workspace])
    policy.folders["desktop"] = workspace
    registry = ToolRegistry(policy=policy, audit=AuditLog(workspace / "audit"))
    register_file_tools(registry, policy, config.file_tools)
    write = {"id": "write", "tool": "create_text_file",
             "args": {"path": "Desktop/College/CN/notes.txt", "content": "Routing"}}
    parents = [
        {"id": "outer", "tool": "create_folder", "args": {"path": "Desktop/College"}},
        {"id": "inner", "tool": "create_folder", "args": {"path": "Desktop/College/CN"},
         "depends_on": ["outer"]},
    ]
    llm = Mock()
    llm.chat.side_effect = [{"message": {"content": json.dumps({"actions": steps})}}
                            for steps in ([write], parents)]
    agent = Agent(llm, registry, route_intent=True)
    agent.reply("Save my routing notes under College/CN.")
    assert (workspace / "College/CN/notes.txt").read_text() == "Routing"
    assert agent.previous_targets == {"path": "Desktop/College/CN/notes.txt"}
    assert agent.last_task_state["write"].status == "recovered"
    assert [(call.name, call.status) for call in agent.last_request_execution.calls] == [
        ("create_text_file", "failed"), ("create_folder", "completed"),
        ("create_folder", "completed"), ("create_text_file", "completed")]
    agent.clear_chat()
    assert agent.last_request_execution is None
    assert not agent.previous_targets


def test_duplicate_mutation_rejected_before_writes(workspace):
    config = load_config()
    policy = Policy(config, roots=[workspace])
    policy.folders["desktop"] = workspace
    registry = ToolRegistry(policy=policy, audit=AuditLog(workspace / "audit"))
    register_file_tools(registry, policy, config.file_tools)
    llm = Mock()
    actions = [{"id": key, "tool": "create_folder", "args": {"path": "Desktop/Study"}}
               for key in ("first", "duplicate")]
    llm.chat.return_value = {"message": {"content": json.dumps({"actions": actions})}}
    assert Agent(llm, registry).reply("Task: Create Study").startswith("Error:")
    assert not (workspace / "Study").exists()


def test_compile_repair_keeps_original_and_reconfirms(workspace):
    config = load_config()
    policy = Policy(config, roots=[workspace])
    policy.folders["desktop"] = workspace
    approvals = []
    def approve(name, args):
        approvals.append(Path(args["path"]))
        return True
    registry = ToolRegistry(policy=policy, confirm=approve, audit=AuditLog(workspace / "audit"))
    register_file_tools(registry, policy, config.file_tools)
    register_code_tools(registry)
    broken = "class Demo { syntax error }"
    fixed = 'class Demo { public static void main(String[] a) { System.out.println(7); } }'
    path = "Desktop/Demo.java"
    steps = [{"id": "write", "tool": "create_text_file", "args": {"path": path, "content": broken}},
             {"id": "run", "tool": "run_local_source", "args": {"path": path}, "depends_on": ["write"],
              "expected_stdout": "7"}]
    replacement = [{"id": "correct", "tool": "create_text_file",
                    "args": {"path": "Desktop/ClemRepair/Demo.java", "content": fixed}}]
    llm = Mock()
    llm.chat.side_effect = [{"message": {"content": json.dumps({"actions": actions})}}
                            for actions in (steps, replacement)]
    agent = Agent(llm, registry)
    agent.reply("Task: Write and run a Java program that prints 7.")
    assert agent.last_task_state["run"].status == "recovered"
    assert json.loads(agent.last_task_state["run"].result)[-1]["stdout"].strip() == "7"
    assert approvals == [workspace / "Demo.java", workspace / "ClemRepair/Demo.java"]
    assert approvals[0].read_text() == broken


@pytest.mark.parametrize("repair_path, succeeds", [
    ("Desktop/Notes", True), ("Desktop/Unrequested", False)
])
def test_missing_parent_recovery(workspace, tmp_path, repair_path, succeeds):
    config = load_config()
    policy = Policy(config, roots=[workspace])
    policy.folders["desktop"] = workspace
    registry = ToolRegistry(policy=policy, audit=AuditLog(tmp_path / "audit"))
    register_file_tools(registry, policy, config.file_tools)
    llm = Mock()
    plans = [
        [{"id": "write", "tool": "create_text_file",
          "args": {"path": "Desktop/Notes/list.txt", "content": "Timetable"}}],
        [{"id": "parent", "tool": "create_folder", "args": {"path": repair_path}}],
    ]
    llm.chat.side_effect = [{"message": {"content": json.dumps({"actions": actions})}} for actions in plans]
    agent = Agent(llm, registry, route_intent=True)
    agent.reply("Please save my timetable in a new Notes folder.")
    assert not (workspace / "Unrequested").exists()
    assert (workspace / "Notes/list.txt").exists() == succeeds
    if succeeds:
        assert (workspace / "Notes/list.txt").read_text() == "Timetable"
    assert agent.last_task_state["write"].status == ("recovered" if succeeds else "failed")


def test_invalid_dependency_prevents_all_effects(tmp_path):
    registry = ToolRegistry(audit=AuditLog(tmp_path / "audit"))
    calls = []

    @registry.tool()
    def create_folder(path: str):
        calls.append(path)
        return "Created."

    llm = Mock()
    llm.chat.return_value = {"message": {"content": json.dumps({"actions": [
        {"id": "first", "tool": "create_folder", "args": {"path": "College"}},
        {"id": "second", "tool": "create_folder", "args": {"path": "Notes"}, "depends_on": ["missing"]}
    ]})}}
    assert Agent(llm, registry).reply("Task: Create College and Notes folders").startswith("Error:")
    assert calls == []
