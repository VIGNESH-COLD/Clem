import inspect
import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from assistant.config import PROJECT_ROOT, load_config
from assistant.core.task_engine import last_execution, run_task, validate_plan
from assistant.core.task_failure import classify
from assistant.security.audit import AuditLog
from assistant.security.policy import Policy
from assistant.tools import apps, code_executor, files, vscode_execution
from assistant.tools.registry import ToolRegistry


def _plan_reply(*actions):
    return {"message": {"content": json.dumps({"actions": list(actions)})}}


def _action(action_id, tool, args, **extra):
    return {"id": action_id, "tool": tool, "args": args, **extra}


def test_b1_vscode_launch_strips_inherited_electron_env(tmp_path, monkeypatch):
    monkeypatch.setenv("ELECTRON_RUN_AS_NODE", "1")
    monkeypatch.setenv("VSCODE_IPC_HOOK", r"\\.\pipe\fake-ipc")
    monkeypatch.setenv("ANTIGRAVITY_VSCODE_HOST", "1")

    binary = tmp_path / "Code.exe"
    binary.touch()
    config = load_config()
    config.apps = {"vs code": str(binary)}
    policy = Policy(config)
    registry = ToolRegistry(policy=policy, audit=AuditLog(tmp_path / "audit.jsonl"))
    apps.register_app_tools(registry, policy)

    seen_envs = []

    class FakeProc:
        pid = 0

        def poll(self):
            return 0

    def fake_popen(argv, shell=False, env=None):
        seen_envs.append((argv, env))
        return FakeProc()

    monkeypatch.setattr(apps.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(apps.psutil, "process_iter", lambda *a, **kw: [SimpleNamespace(info={"name": "Code.exe"})])

    assert registry.execute("open_app", {"name": "vs code"}) == "Opened vs code."
    assert len(seen_envs) == 1
    env_passed = seen_envs[0][1]
    assert env_passed is not None
    assert "ELECTRON_RUN_AS_NODE" not in env_passed
    assert "VSCODE_IPC_HOOK" not in env_passed
    assert "ANTIGRAVITY_VSCODE_HOST" not in env_passed


def test_b1_run_editor_source_compile_failure_is_recoverable():
    compile_json = json.dumps([{
        "phase": "compile",
        "command": ["javac", "Main.java"],
        "working_directory": "C:/temp",
        "success": False,
        "exit_code": 1,
        "stdout": "",
        "stderr": "Main.java:3: error: ';' expected\n",
    }])
    msg = f"Error: VS Code launcher exited with status 0x00000009. Local runner result:\nError: {compile_json}"
    failure = classify(SimpleNamespace(id="run1", tool="run_editor_source"), msg, status="failure:editor_launch", result=msg)
    assert failure.category == "compilation"
    assert failure.recoverable is True


def test_b2_find_files_handles_wildcard_glob_and_multi_extensions(tmp_path):
    with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "data") as directory:
        root = Path(directory)
        config = load_config()
        policy = Policy(config, roots=[root])
        registry = ToolRegistry(policy=policy, audit=AuditLog(tmp_path / "audit.jsonl"))
        files.register_file_tools(registry, policy, config.file_tools)

        (root / "report.pdf").write_bytes(b"pdf")
        (root / "pic1.png").write_bytes(b"png")
        (root / "pic2.jpg").write_bytes(b"jpg")
        (root / "note.txt").write_text("hi", encoding="utf-8")

        # Planner passing query="*.pdf" and extension="pdf" still matches report.pdf
        res_glob = registry.execute("find_files", {"query": "*.pdf", "folder": str(root), "extension": "pdf"})
        assert json.loads(res_glob.splitlines()[1]) == [str(root / "report.pdf")]

        # Comma-separated extensions match all specified image extensions
        res_multi = registry.execute(
            "list_folder_details",
            {"path": str(root), "extension": "jpg, jpeg, png", "sort_by": "name"},
        )
        names = [row["name"] for row in json.loads(res_multi.splitlines()[1])]
        assert names == ["pic1.png", "pic2.jpg"]

        # Category alias "image" also matches images cleanly
        res_alias = registry.execute("find_files", {"query": "", "folder": str(root), "extension": "images"})
        assert set(json.loads(res_alias.splitlines()[1])) == {str(root / "pic1.png"), str(root / "pic2.jpg")}


def test_b3_recovery_skips_named_java_restriction(tmp_path):
    with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "data") as directory:
        root = Path(directory)
        config = load_config()
        policy = Policy(config, roots=[root])
        policy.folders["desktop"] = root
        registry = ToolRegistry(policy=policy, confirm=lambda *_: True, audit=AuditLog(tmp_path / "audit.jsonl"))
        files.register_file_tools(registry, policy, config.file_tools)
        code_executor.register_code_tools(registry)

        raw = json.dumps({
            "actions": [
                {"id": "1", "tool": "create_folder", "args": {"path": "Desktop/DeepA"}, "depends_on": []},
                {"id": "2", "tool": "create_folder", "args": {"path": "Desktop/DeepA/DeepB"}, "depends_on": ["1"]},
            ]
        })
        # Should NOT fail validation on named_java when recovery=True
        plan = validate_plan(
            raw,
            registry,
            request='Create a Java project named NestedApp inside Desktop/DeepA/DeepB that prints "Nested OK".',
            recovery=True,
        )
        assert len(plan.actions) == 2


def test_b4_read_then_write_synthesizes_content_from_dependency_output(tmp_path):
    with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "data") as directory:
        root = Path(directory)
        config = load_config()
        policy = Policy(config, roots=[root])
        policy.folders["desktop"] = root
        registry = ToolRegistry(policy=policy, confirm=lambda *_: True, audit=AuditLog(tmp_path / "audit.jsonl"))
        files.register_file_tools(registry, policy, config.file_tools)

        src = root / "brief.txt"
        src.write_text("Project Aurora-9 budget is $42,500 due March 15, 2027.", encoding="utf-8")
        out_path = root / "summary.txt"

        llm = Mock()
        llm.chat.side_effect = [
            _plan_reply(
                _action("read", "read_text_file", {"path": str(src)}),
                _action(
                    "write",
                    "create_text_file",
                    {"path": str(out_path), "content": "placeholder summary"},
                    depends_on=["read"],
                ),
            ),
            {"message": {"content": "Aurora-9 has a $42,500 budget due March 15, 2027."}},
        ]

        res = run_task(f"Read {src} and save a summary to {out_path}.", llm, registry, lambda: False)
        assert "Created file:" in res
        written = out_path.read_text(encoding="utf-8")
        assert "Aurora-9" in written and "$42,500" in written
