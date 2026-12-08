from unittest.mock import Mock

from assistant.core.agent import Agent
from assistant.tools.code_executor import run_source
from assistant.tools.registry import ToolRegistry
import pytest
import json


@pytest.mark.parametrize("request_text", [
    "Create and run the Calculator Java project in VS Code.\n\nExpected output: Sum: 30.",
    "Create a Java project named Calculator on my Desktop, open it in VS Code, write a program to add 10 and 20, compile it and run it.",
])
def test_pasted_calculator_request(tmp_path, request_text):
    registry = ToolRegistry()
    @registry.tool()
    def create_folder(path: str):
        return "ok"
    @registry.tool()
    def create_text_file(path: str, content: str):
        return "ok"
    @registry.tool(explicit_only=True)
    def open_project_folder(path: str):
        return "ok"
    @registry.tool(explicit_only=True)
    def run_local_source(path: str):
        return "ok"
    @registry.tool(explicit_only=True)
    def run_editor_source(path: str):
        return "ok"
    registry.execute = Mock(wraps=registry.execute)
    llm = Mock()
    llm.chat.return_value = {"message": {"content": json.dumps({"actions": [
        {"id": "folder", "tool": "create_folder", "args": {"path": "Desktop/Calculator"}},
        {"id": "file", "tool": "create_text_file", "args": {"path": "Desktop/Calculator/Main.java", "content": 'class Main { public static void main(String[] args) { System.out.println("Sum: " + (10+20)); } }'}, "depends_on": ["folder"]},
        {"id": "editor", "tool": "open_project_folder", "args": {"path": "Desktop/Calculator"}, "depends_on": ["file"]},
        {"id": "run", "tool": "run_editor_source", "args": {"path": "Desktop/Calculator/Main.java"}, "depends_on": ["editor"]}
    ]})}}
    agent = Agent(llm, registry)
    reply = agent.reply(request_text)
    assert not reply.startswith("Error:")
    calls = [call.args for call in registry.execute.call_args_list]
    assert [name for name, _ in calls] == [
        "create_folder", "create_text_file", "open_project_folder", "run_editor_source"]
    assert calls[-1][1]["path"] == "Desktop/Calculator/Main.java"
    source = tmp_path / "Main.java"
    source.write_text(calls[1][1]["content"], encoding="utf-8")
    rows = json.loads(run_source(source))
    assert [row["exit_code"] for row in rows] == [0, 0]
    assert rows[-1]["stdout"].strip() == "Sum: 30"
