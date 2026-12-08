import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

import pytest

from assistant.config import PROJECT_ROOT, load_config
from assistant.core.task_engine import last_execution, run_task
from assistant.security.audit import AuditLog
from assistant.security.policy import Policy
from assistant.tools.code_executor import register_code_tools
from assistant.tools.files import register_file_tools
from assistant.tools.registry import ToolRegistry


def action(id, tool, args, **fields):
    return dict(id=id, tool=tool, args=args, **fields)


def reply(*actions):
    return {"message": {"content": json.dumps({"actions": actions})}}


def write(id, path, content, **fields):
    return action(id, "create_text_file", {"path": path, "content": content}, **fields)


@pytest.fixture
def workspace():
    config = load_config()
    with TemporaryDirectory(dir=PROJECT_ROOT / "data") as directory:
        root = Path(directory)
        policy = Policy(config, roots=[root])
        policy.folders["desktop"] = root
        confirm = Mock(return_value=True)
        registry = ToolRegistry(policy=policy, confirm=confirm, audit=AuditLog(root / "audit"))
        register_file_tools(registry, policy, config.file_tools)
        register_code_tools(registry)
        yield registry, confirm, root


@pytest.mark.skipif(not shutil.which("javac"), reason="Java compiler unavailable")
def test_real_multi_file_java_compile_recovery(workspace):
    registry, confirm, root = workspace
    broken = "class Helper { static int answer() { return ; } }"
    main = "class Main { public static void main(String[] args) { System.out.println(Helper.answer()); } }"
    llm = Mock()
    llm.chat.side_effect = [
        reply(action("folder", "create_folder", {"path": "Desktop/App"}),
              write("main", "Desktop/App/Main.java", main, depends_on=["folder"]),
              write("helper", "Desktop/App/Helper.java", broken, depends_on=["folder"]),
              action("run", "run_java_project", {"path": "Desktop/App"},
                     depends_on=["main", "helper"], expected_stdout="42")),
        reply(write("fix", "Desktop/App/ClemRepair/Helper.java", broken.replace("return ;", "return 42;"))),
    ]
    result = run_task("Create and run App. Expected output: 42", llm, registry, lambda: False)
    record = last_execution.get()["run"]
    assert record.status == "recovered", result
    assert record.failure.category == "compilation"
    assert "Helper.java" in record.failure.diagnostics[-1]["stderr"]
    assert (root / "App/Helper.java").read_text() == broken
    assert (root / "App/ClemRepair/Main.java").read_text() == main
    assert json.loads(record.result)[-1]["stdout"].strip() == "42"
    assert [call.args for call in confirm.call_args_list] == [
        ("run_java_project", {"path": str(root / "App")}),
        ("run_java_project", {"path": str(root / "App/ClemRepair")}),
    ]


@pytest.mark.parametrize("allow_repair", [True, False])
def test_real_output_mismatch_and_fresh_confirmation(workspace, allow_repair):
    registry, confirm, root = workspace
    confirm.side_effect = [True, allow_repair]
    llm = Mock()
    llm.chat.side_effect = [
        reply(write("source", "Desktop/calc.py", "print(41)"),
              action("run", "run_local_source", {"path": "Desktop/calc.py"},
                     depends_on=["source"], expected_stdout="42"),
              action("after", "list_folder", {"path": "Desktop"}, depends_on=["run"])),
        reply(write("fix", "Desktop/ClemRepair/calc.py", "print(42)")),
    ]
    run_task("Write and run calc.py. Expected output: 42", llm, registry, lambda: False)
    records = last_execution.get()
    original = records["run"]
    assert original.failure.category == "incorrect_output"
    assert original.failure.diagnostics[-1]["exit_code"] == 0
    assert original.failure.diagnostics[-1]["stdout"].strip() == "41"
    assert original.failure.diagnostics[-1]["stderr"] == ""
    assert (root / "calc.py").read_text() == "print(41)"
    assert confirm.call_count == 2
    if allow_repair:
        assert original.status == "recovered"
        assert json.loads(original.result)[-1]["stdout"].strip() == "42"
        assert records["after"].status == "completed"
    else:
        assert original.status == "failed"
        assert records["recovery:1:retry:run"].failure.category == "permission"
        assert records["after"].status == "skipped"


@pytest.mark.parametrize("mode", ["exhausted", "invalid", "unavailable", "cancelled"])
def test_observation_recovery_stops_safely(tmp_path, mode):
    registry = ToolRegistry(audit=AuditLog(tmp_path / "audit"))
    observed = Mock(side_effect=TimeoutError("read failed"))
    stopped = False

    @registry.tool()
    def inspect_app(name: str):
        return observed(name)

    @registry.tool()
    def list_app_windows(name: str):
        return "[]"

    initial = reply(action("view", "inspect_app", {"name": "editor"}))
    same = reply(action("read", "inspect_app", {"name": "editor"}))
    equivalent = reply(action("alternate", "list_app_windows", {"name": "editor"}))

    def replacement():
        nonlocal stopped
        stopped = True
        return same

    llm = Mock()
    llm.chat.side_effect = {
        "exhausted": [initial, same, equivalent],
        "invalid": [initial, reply(action("fix", "inspect_app", {"name": "editor"}, depends_on=["missing"]))],
        "unavailable": [initial, reply(action("fix", "environment_diagnostics", {}))],
        "cancelled": [initial, Mock()],
    }[mode]
    if mode == "cancelled":
        llm.chat.side_effect = lambda *_: initial if llm.chat.call_count == 1 else replacement()
    result = run_task("Inspect editor", llm, registry, lambda: stopped)
    record = last_execution.get()["view"]
    assert record.failure.category == "timeout"
    assert isinstance(record.failure.exception, TimeoutError)
    assert record.status == "failed"
    if mode == "exhausted":
        assert "limit reached" in result
        assert observed.call_count == 3
        assert record.attempts == 2
    else:
        assert observed.call_count == 1
        assert record.attempts == 1
        assert ("cancelled" if mode == "cancelled" else "plan rejected") in result.lower()


@pytest.mark.parametrize("tool, result, category", [
    ("delete_file", "Error: timed out", "timeout"),
    ("run_editor_source",
     "Error: No verified integrated terminal result before timeout. Check workspace trust and the VS Code task terminal.",
     "uncertain"),
])
def test_no_reexecution_when_side_effects_may_have_occurred(tmp_path, tool, result, category):
    registry = ToolRegistry(audit=AuditLog(tmp_path / "audit"))
    called = Mock(return_value=result)

    def operation(path: str):
        return called(path)

    operation.__name__ = tool
    registry.tool()(operation)
    llm = Mock()
    llm.chat.return_value = reply(action("step", tool, {"path": "previous.txt"}))
    run_task("Run the requested step", llm, registry, lambda: False)
    assert last_execution.get()["step"].failure.category == category
    assert called.call_count == llm.chat.call_count == 1


def test_alias_duplicate_is_rejected_before_writing(workspace):
    registry, _, root = workspace
    llm = Mock()
    llm.chat.return_value = reply(write("first", "Desktop/demo.py", "print(42)"),
                                 write("duplicate", str(root / "demo.py"), "print(42)"))
    assert run_task("Write demo.py", llm, registry, lambda: False).startswith("Error:")
    assert not (root / "demo.py").exists()


def test_no_source_repair_for_existing_user_file(workspace):
    registry, confirm, root = workspace
    script = root / "existing.py"
    script.write_text("print(41)")
    llm = Mock()
    llm.chat.return_value = reply(action("run", "run_local_source", {"path": str(script)}, expected_stdout="42"))
    run_task("Run existing.py. Expected output: 42", llm, registry, lambda: False)
    assert last_execution.get()["run"].failure.category == "incorrect_output"
    assert script.read_text() == "print(41)"
    assert llm.chat.call_count == confirm.call_count == 1


def test_second_repair_reverifies_output_and_preserves_first_repair(workspace):
    registry, confirm, root = workspace
    llm = Mock()
    llm.chat.side_effect = [
        reply(write("source", "Desktop/calc.py", "print(41)"),
              action("run", "run_local_source", {"path": "Desktop/calc.py"},
                     depends_on=["source"], expected_stdout="42")),
        reply(write("first-fix", "Desktop/ClemRepair/calc.py", "print(40)")),
        reply(write("second-fix", "Desktop/ClemRepair-2/calc.py", "print(42)")),
    ]
    result = run_task("Create and run calc.py. Expected output: 42", llm, registry, lambda: False)
    records = last_execution.get()
    assert records["run"].status == "recovered", result
    assert records["run"].attempts == 2
    assert records["recovery:1:retry:run"].failure.diagnostics[-1]["stdout"].strip() == "40"
    assert (root / "ClemRepair/calc.py").read_text() == "print(40)"
    assert (root / "ClemRepair-2/calc.py").read_text() == "print(42)"
    assert confirm.call_count == 3
    context = json.loads(llm.chat.call_args.args[0][1]["content"])
    assert context["actual_arguments"]["path"] == str(root / "ClemRepair/calc.py")
    assert context["previous_attempts"] == [["run", "incorrect_output"]]
    assert context["completed_actions"] == [["source", "create_text_file", "completed"]]
    assert context["plan_version"] == 2


def test_distinct_later_mutation_of_same_target_is_allowed(workspace):
    registry, _, root = workspace
    llm = Mock()
    llm.chat.return_value = reply(
        write("source", "Desktop/first.txt", "sample"),
        action("move", "move_file", {"source": "Desktop/first.txt", "destination": "Desktop/second.txt"},
               depends_on=["source"]),
        write("recreate", "Desktop/first.txt", "replacement", depends_on=["move"]),
    )
    result = run_task("Move first.txt and create a replacement", llm, registry, lambda: False)
    assert last_execution.get()["recreate"].status == "completed", result
    assert (root / "first.txt").read_text() == "replacement"
    assert (root / "second.txt").read_text() == "sample"


@pytest.mark.skipif(not shutil.which("node"), reason="Node runtime unavailable")
def test_real_multi_file_javascript_output_recovery(workspace):
    registry, confirm, root = workspace
    entry = "console.log(require('./helper.js').answer)"
    helper = "exports.answer = 41"
    llm = Mock()
    llm.chat.side_effect = [
        reply(action("folder", "create_folder", {"path": "Desktop/App"}),
              write("helper", "Desktop/App/helper.js", helper, depends_on=["folder"]),
              write("entry", "Desktop/App/main.js", entry, depends_on=["folder", "helper"]),
              action("run", "run_local_source", {"path": "Desktop/App/main.js"},
                     depends_on=["entry"], expected_stdout="42")),
        reply(write("fix", "Desktop/App/ClemRepair/helper.js", "exports.answer = 42")),
    ]
    result = run_task("Create and run the JavaScript project. Expected output: 42",
                      llm, registry, lambda: False)
    record = last_execution.get()["run"]
    assert record.status == "recovered", result
    assert record.failure.diagnostics[-1]["stdout"].strip() == "41"
    assert json.loads(record.result)[-1]["stdout"].strip() == "42"
    assert (root / "App/helper.js").read_text() == helper
    assert (root / "App/ClemRepair/main.js").read_text() == entry
    assert confirm.call_count == 2


def test_agent_cancellation_reports_completed_steps(workspace):
    from assistant.core.agent import Agent

    registry, _, root = workspace
    stopped = False
    llm = Mock()

    def respond(*_):
        nonlocal stopped
        if llm.chat.call_count == 1:
            return reply(action("first", "create_folder", {"path": "Desktop/First"}),
                         write("blocked", "Desktop/Missing/note.txt", "note", depends_on=["first"]))
        stopped = True
        return reply(action("repair", "create_folder", {"path": "Desktop/Missing"}))

    llm.chat.side_effect = respond
    agent = Agent(llm, registry)
    result = agent.reply("Task: Create First and save a note under Missing.", cancelled=lambda: stopped)
    assert "Created folder:" in result
    assert result.endswith("Request cancelled.")
    assert agent.last_task_state["first"].status == "completed"
    assert agent.last_request_execution.cancelled
    assert (root / "First").is_dir()
    assert not (root / "Missing").exists()
