import json
import os
import tempfile
import time
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

from assistant.config import PROJECT_ROOT, load_config
from assistant.core.agent import Agent
from assistant.core.task_engine import last_execution, run_task
from assistant.security.audit import AuditLog
from assistant.security.policy import Policy
from assistant.tools import apps, code_executor, desktop, files
from assistant.tools.registry import ToolRegistry


@pytest.fixture
def file_env(tmp_path):
    with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "data") as directory:
        root = Path(directory)
        config = load_config()
        policy = Policy(config, roots=[root])
        policy.folders["desktop"] = root
        policy.folders["downloads"] = root
        policy.folders["pictures"] = root
        approvals = []
        registry = ToolRegistry(
            policy=policy,
            confirm=lambda name, args: bool(approvals and approvals.pop(0)),
            audit=AuditLog(tmp_path / "audit.jsonl"),
        )
        files.register_file_tools(registry, policy, config.file_tools)
        code_executor.register_code_tools(registry)
        yield root, registry, approvals, config, policy


def _build_minimal_pdf(text: str) -> bytes:
    """Create a valid minimal single-page uncompressed PDF containing ASCII text."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream_body = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET\n".encode("ascii")
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n",
        f"4 0 obj\n<< /Length {len(stream_body)} >>\nstream\n".encode("ascii") + stream_body + b"endstream\nendobj\n",
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for offset in offsets:
        out.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


def _plan_reply(*actions):
    return {"message": {"content": json.dumps({"actions": list(actions)})}}


def _action(action_id, tool, args, **extra):
    return {"id": action_id, "tool": tool, "args": args, **extra}


# --- H1: Filesystem Intelligence Tools ---


def test_h1_find_files_extension_only_bfs_and_truncation_notice(file_env, monkeypatch):
    root, registry, _, _, _ = file_env
    nested = root / "sub1" / "sub2"
    nested.mkdir(parents=True)
    (nested / "deep.pdf").write_bytes(b"pdf")
    (root / "top.pdf").write_bytes(b"pdf")
    (root / "ignore.txt").write_text("hi", encoding="utf-8")

    result = registry.execute("find_files", {"extension": "pdf", "folder": str(root)})
    matches = json.loads(result.splitlines()[1])
    assert matches == [str(root / "top.pdf"), str(nested / "deep.pdf")]

    # Both empty raises an error.
    assert registry.execute("find_files", {"query": "  ", "folder": str(root)}).startswith("Error:")

    # Timeout reports honest truncation note after JSON payload line.
    ticks = iter([0.0, 0.1, 100.0, 100.0])
    monkeypatch.setattr(files.time, "monotonic", lambda: next(ticks, 100.0))
    truncated = registry.execute("find_files", {"extension": "pdf", "folder": str(root)})
    assert isinstance(json.loads(truncated.splitlines()[1]), list)
    assert "time limit" in truncated.lower() or "truncated" in truncated.lower()


def test_h1_search_text_in_files_list_details_and_duplicates(file_env):
    root, registry, _, _, _ = file_env
    sub = root / "sub"
    sub.mkdir()
    a = root / "alpha.txt"
    b = sub / "beta.py"
    old_img = root / "old.png"
    new_img = sub / "recent.png"

    a.write_text("first line\nHello Clem assistant\nlast line", encoding="utf-8")
    b.write_text("# Duplicate or Clem helper\nprint('ok')\n", encoding="utf-8")
    (root / "dup1.txt").write_text("identical payload 12345", encoding="utf-8")
    (sub / "dup2.txt").write_text("identical payload 12345", encoding="utf-8")
    (root / "unique.txt").write_text("different payload", encoding="utf-8")
    old_img.write_bytes(b"pngdata")
    new_img.write_bytes(b"pngdata2")
    past = time.time() - (20 * 86400)
    os.utime(old_img, (past, past))

    # Content search
    text_res = registry.execute("search_text_in_files", {"query": "clem", "folder": str(root)})
    assert text_res.startswith("<untrusted_file_content>\n")
    payload = json.loads(text_res.splitlines()[1])
    matched_paths = {item["path"] for item in payload["matches"]}
    assert {str(a), str(b)} <= matched_paths

    # Largest files
    size_res = registry.execute(
        "list_folder_details",
        {"path": str(root), "sort_by": "size", "descending": True, "max_results": 2},
    )
    rows = json.loads(size_res.splitlines()[1])
    assert len(rows) == 2
    assert rows[0]["size"] >= rows[1]["size"]

    # Recent images filter
    recent_res = registry.execute(
        "list_folder_details",
        {"path": str(root), "recursive": True, "extension": "png", "modified_within_days": 7},
    )
    recent_rows = json.loads(recent_res.splitlines()[1])
    assert [row["path"] for row in recent_rows] == [str(new_img)]

    # Content-based SHA-256 duplicates
    dup_res = registry.execute("find_duplicate_files", {"folder": str(root)})
    groups = json.loads(dup_res.splitlines()[1])
    assert any(set(group["files"]) == {str(root / "dup1.txt"), str(sub / "dup2.txt")} for group in groups)


# --- H2: Safe Source Editing & Pre-Existing / Mismatched Java Repair ---


def test_h2_edit_text_file_confirm_validation_and_patch(file_env):
    root, registry, approvals, _, _ = file_env
    target = root / "Sample.java"
    target.write_text("class Sample {\n  int x = 1;\n  int y = 1;\n}\n", encoding="utf-8")

    # Requires confirmation.
    approvals.append(False)
    assert registry.execute("edit_text_file", {"path": str(target), "old_text": "int x = 1;", "new_text": "int x = 2;"}).startswith("Error:")
    assert "int x = 1;" in target.read_text(encoding="utf-8")

    # Rejects missing snippet.
    approvals.append(True)
    assert registry.execute("edit_text_file", {"path": str(target), "old_text": "not present", "new_text": "x"}).startswith("Error:")

    # Rejects ambiguous duplicate snippet.
    approvals.append(True)
    assert registry.execute("edit_text_file", {"path": str(target), "old_text": "= 1;", "new_text": "= 2;"}).startswith("Error:")

    # Applies unique snippet cleanly.
    approvals.append(True)
    res = registry.execute("edit_text_file", {"path": str(target), "old_text": "int x = 1;", "new_text": "int x = 9;"})
    assert res.startswith("Edited file:")
    assert "int x = 9;\n  int y = 1;" in target.read_text(encoding="utf-8")


def test_h2_repair_generated_source_supports_preexisting_python_and_java_filename_mismatch(file_env, monkeypatch):
    root, registry, approvals, _, _ = file_env
    approvals.extend([True, True, True, True])

    # Pre-existing Python syntax error (not created in current TaskPlan)
    proj = root / "PrePy"
    proj.mkdir()
    buggy = proj / "buggy.py"
    buggy.write_text("print(\n", encoding="utf-8")

    llm = Mock()
    llm.chat.side_effect = [
        _plan_reply(_action("run", "run_local_source", {"path": str(buggy)}, expected_stdout="42")),
        _plan_reply(_action("fix", "create_text_file", {"path": str(proj / "ClemRepair" / "buggy.py"), "content": "print(42)\n"})),
    ]
    res = run_task("Fix and run buggy.py", llm, registry, lambda: False)
    assert last_execution.get()["run"].status == "recovered", res
    assert buggy.read_text(encoding="utf-8") == "print(\n"
    assert (proj / "ClemRepair" / "buggy.py").read_text(encoding="utf-8") == "print(42)\n"

    # Java filename/class mismatch (main.java with public class Main) via mocked run_source
    jproj = root / "Mismatch"
    jproj.mkdir()
    lower = jproj / "main.java"
    lower.write_text("public class Main {\n public static void main(String[] a){ System.out.println(7); }\n}\n", encoding="utf-8")

    calls = []

    def fake_run_source(source, **_kwargs):
        source = Path(source)
        calls.append(source.name)
        if source.name == "main.java":
            return "Error: " + json.dumps([{
                "phase": "compile",
                "command": ["javac", str(source)],
                "working_directory": str(source.parent),
                "success": False,
                "exit_code": 1,
                "stdout": "",
                "stderr": f"{source}:1: error: class Main is public, should be declared in a file named Main.java\n",
            }])
        return json.dumps([{
            "phase": "run",
            "command": ["java", "Main"],
            "working_directory": str(source.parent),
            "success": True,
            "exit_code": 0,
            "stdout": "7\n",
            "stderr": "",
        }])

    monkeypatch.setattr(code_executor, "run_source", fake_run_source)
    llm2 = Mock()
    llm2.chat.side_effect = [
        _plan_reply(_action("jrun", "run_local_source", {"path": str(lower)}, expected_stdout="7")),
        _plan_reply(_action(
            "jfix",
            "create_text_file",
            {
                "path": str(jproj / "ClemRepair" / "Main.java"),
                "content": "public class Main {\n public static void main(String[] a){ System.out.println(7); }\n}\n",
            },
        )),
    ]
    jres = run_task("Compile and run Mismatch/main.java", llm2, registry, lambda: False)
    assert last_execution.get()["jrun"].status == "recovered", jres
    assert calls == ["main.java", "Main.java"]


# --- H3: PDF Text Extraction ---


def test_h3_read_pdf_text_and_taint_isolation(tmp_path):
    with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "data") as directory:
        root = Path(directory)
        config = load_config()
        policy = Policy(config, roots=[root])
        policy.folders["desktop"] = root
        registry = ToolRegistry(policy=policy, audit=AuditLog(tmp_path / "audit.jsonl"))
        files.register_file_tools(registry, policy, config.file_tools)

        pdf = root / "sample.pdf"
        pdf.write_bytes(_build_minimal_pdf("Hello from Clem PDF"))

        out = registry.execute("read_pdf_text", {"path": str(pdf)})
        assert out.startswith("<untrusted_file_content>\n")
        assert "Hello from Clem PDF" in out
        assert out.endswith("\n</untrusted_file_content>")

        # Non-PDF refused
        note = root / "plain.txt"
        note.write_text("hi", encoding="utf-8")
        assert registry.execute("read_pdf_text", {"path": str(note)}).startswith("Error:")

        # Read-only PDF summarization does not unlock unrestricted tools afterwards
        seen_tools = []

        class CapturingLLM:
            def chat(self, messages, tools, **_kw):
                seen_tools.append([t["function"]["name"] for t in tools])
                if len(seen_tools) == 1:
                    return {"message": {"tool_calls": [{"function": {"name": "read_pdf_text", "arguments": {"path": str(pdf)}}}]}}
                return {"message": {"content": "Summary complete."}}

        agent = Agent(CapturingLLM(), registry)
        assert agent.reply("Summarize sample.pdf") == "Summary complete."
        assert seen_tools[-1] == []


# --- H4: VS Code Electron Window Detection ---


def test_h4_open_app_vscode_waits_for_electron_handoff(tmp_path, monkeypatch):
    import win32gui

    binary = tmp_path / "Code.exe"
    binary.touch()
    config = load_config()
    config.apps = {"vs code": str(binary)}
    policy = Policy(config)
    registry = ToolRegistry(policy=policy, audit=AuditLog(tmp_path / "audit.jsonl"))
    apps.register_app_tools(registry, policy)

    monkeypatch.setattr(win32gui, "EnumWindows", lambda cb, _: None)
    polls = {"count": 0}

    def iter_procs(*_args, **_kwargs):
        polls["count"] += 1
        # Simulate Electron launcher exiting immediately (poll=0) and child Code.exe appearing at 4.5s
        if polls["count"] >= 4:
            return [SimpleNamespace(info={"name": "Code.exe"})]
        return []

    monkeypatch.setattr(apps.psutil, "process_iter", iter_procs)
    clock = iter([0.0, 0.5, 1.5, 3.5, 4.5, 4.5])
    monkeypatch.setattr("time.monotonic", lambda: next(clock, 4.5))
    monkeypatch.setattr("time.sleep", lambda _: None)

    class HandoffProcess:
        pid = 4323

        def poll(self):
            return 0

    monkeypatch.setattr(apps.subprocess, "Popen", lambda *args, **kwargs: HandoffProcess())
    result = registry.execute("open_app", {"name": "vs code"})
    assert result == "Opened vs code."


# --- H5: Pictures Policy & Screenshot Tool ---


def test_h5_pictures_known_folder_and_capture_desktop_screenshot(tmp_path, monkeypatch):
    config = load_config()
    assert "Pictures" in config.paths.known_folders

    with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "data") as directory:
        root = Path(directory)
        policy = Policy(config, roots=[root])
        policy.folders["pictures"] = root
        policy.folders["desktop"] = root
        approvals = [False, True, True]
        registry = ToolRegistry(
            policy=policy,
            confirm=lambda name, args: bool(approvals and approvals.pop(0)),
            audit=AuditLog(tmp_path / "audit.jsonl"),
        )
        desktop.register_desktop_tools(registry, client=None, model="moondream")
        assert "capture_desktop_screenshot" in {schema["name"] for schema in registry.planning_schemas()}

        import PIL.ImageGrab as ImageGrab
        monkeypatch.setattr(ImageGrab, "grab", lambda: Image.new("RGB", (32, 24), color="navy"))

        snap = root / "screen.png"
        # Confirmation required
        assert registry.execute("capture_desktop_screenshot", {"path": "Pictures/screen.png"}).startswith("Error:")
        assert not snap.exists()

        # Saves verified PNG when approved
        ok = registry.execute("capture_desktop_screenshot", {"path": "Pictures/screen.png"})
        assert ok.startswith("Saved screenshot: ")
        assert Path(ok.removeprefix("Saved screenshot: ")) == snap
        assert snap.is_file() and snap.stat().st_size > 0
        original_bytes = snap.read_bytes()

        # Collision creates a new sibling file without overwriting existing file
        collision = registry.execute("capture_desktop_screenshot", {"path": "Pictures/screen.png"})
        assert collision.startswith("Saved screenshot: ")
        sibling = Path(collision.removeprefix("Saved screenshot: "))
        assert sibling != snap
        assert sibling.parent == snap.parent
        assert sibling.is_file() and sibling.stat().st_size > 0
        assert snap.read_bytes() == original_bytes
