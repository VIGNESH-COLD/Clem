import json
import tempfile
from pathlib import Path

import pytest

from assistant.config import PROJECT_ROOT, load_config
from assistant.security.audit import AuditLog
from assistant.security.policy import Policy
from assistant.tools import files
from assistant.tools.registry import ToolRegistry
from assistant.core.agent import Agent


@pytest.fixture
def setup_files(tmp_path):
    with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "data") as directory:
        root = Path(directory)
        config = load_config()
        policy = Policy(config, roots=[root])
        approvals = []
        registry = ToolRegistry(policy=policy, confirm=lambda name, args: bool(approvals and approvals.pop(0)), audit=AuditLog(tmp_path / "audit.jsonl"))
        files.register_file_tools(registry, policy, config.file_tools)
        yield root, registry, approvals


def test_find_and_read(setup_files):
    root, registry, _ = setup_files
    (root / "resume.pdf").write_bytes(b"pdf")
    (root / ".hidden-resume.pdf").write_bytes(b"hidden")
    (root / "resume.txt").write_text("Hello world", encoding="utf-8")
    (root / "secret.env").write_text("private", encoding="utf-8")
    result = registry.execute("find_files", {"query": "resume", "folder": str(root), "extension": "pdf"})
    assert json.loads(result.splitlines()[1]) == [str(root / "resume.pdf")]
    assert "private" not in registry.execute("read_text_file", {"path": str(root / "secret.env")})
    assert registry.execute("read_text_file", {"path": str(root / "resume.txt"), "max_chars": 5}) == "<untrusted_file_content>\nHello\n</untrusted_file_content>"
    assert "secret.env" not in registry.execute("list_folder", {"path": str(root)})


def test_result_cap(setup_files):
    root, registry, _ = setup_files
    for i in range(25):
        (root / f"note{i}.txt").touch()
    assert len(json.loads(registry.execute("find_files", {"query": "note"}).splitlines()[1])) == 20


def test_create_and_copy_without_overwrite(setup_files):
    root, registry, approvals = setup_files
    registry._policy.folders["desktop"] = root
    agent = Agent(None, registry)
    assert agent.reply("Create a folder named Projects on my desktop").startswith("Created folder:")
    args = {"path": "Desktop/Projects/Main.java", "content": "class Main {}\n"}
    assert registry.execute("create_text_file", args).startswith("Created file:")
    assert registry.execute("create_text_file", {**args, "content": "overwrite"}).startswith("Error:")
    assert (root / "Projects/Main.java").read_text() == "class Main {}\n"
    assert registry.execute("copy_file", {"source": args["path"], "destination": "Desktop/Projects/Copy.java"}).startswith("Copied file:")
    assert (root / "Projects/Copy.java").read_bytes() == (root / "Projects/Main.java").read_bytes()
    assert registry.execute("create_text_file", {"path": "Desktop/Projects/run.exe", "content": "x"}).startswith("Error:")
    assert registry.execute("create_folder", {"path": "Desktop/../escape"}).startswith("Error:")
    assert not approvals


def test_open_only_safe_files(setup_files, monkeypatch):
    root, registry, approvals = setup_files
    opened = []
    monkeypatch.setattr(files.os, "startfile", opened.append)
    safe = root / "resume.pdf"
    unsafe = root / "shortcut.lnk"
    safe.touch()
    unsafe.touch()
    approvals.extend([False, True, True, True])
    assert registry.execute("open_file", {"path": str(safe)}).startswith("Error:")
    assert registry.execute("open_file", {"path": str(unsafe)}).startswith("Error:")
    assert registry.execute("open_file", {"path": str(safe)}) == "Opened the requested item."
    assert registry.execute("open_file", {"path": str(root)}) == "Opened the requested item."
    assert opened == [str(safe), str(root)]


def test_find_and_open_uses_real_result(setup_files, monkeypatch):
    root, registry, approvals = setup_files
    registry._policy.folders["downloads"] = root
    pdf = root / "Vignesh_T_Resume.pdf"
    pdf.touch()
    opened = []
    monkeypatch.setattr(files.os, "startfile", opened.append)

    class NoLLM:
        def chat(self, *args, **kwargs):
            raise AssertionError("Exact search and open should not call Ollama")

    agent = Agent(NoLLM(), registry)
    query = "find vignesh t resume.pdf in downloads and open it"
    assert agent.reply(query) == "Opened the requested item."
    assert opened == [str(pdf)]
    exact = root / "vignesh t resume.pdf"
    exact.touch()
    assert agent.reply(query) == "Opened the requested item."
    assert opened[-1] == str(exact)
    assert "No matching file" in agent.reply("find missing.pdf in downloads and open it")


def test_direct_folder_open(setup_files, monkeypatch):
    root, registry, approvals = setup_files
    registry._policy.folders["downloads"] = root
    opened = []
    monkeypatch.setattr(files.os, "startfile", opened.append)

    class NoLLM:
        def chat(self, *args, **kwargs):
            raise AssertionError("Known folder opening must use the actual tool")

    agent = Agent(NoLLM(), registry)
    assert agent.reply("Open my Downloads folder.") == "Opened Downloads."
    assert agent.reply("Open the downloads folder") == "Opened Downloads."
    assert opened == [str(root), str(root)]
    assert not approvals


def test_default_desktop_and_direct_open(setup_files, monkeypatch):
    root, registry, approvals = setup_files
    registry._policy.folders["desktop"] = root
    assert registry.execute("create_text_file", {"path": "note.txt", "content": "hello"}).startswith("Created file:")
    assert (root / "note.txt").read_text() == "hello"
    opened = []
    monkeypatch.setattr(files.os, "startfile", opened.append)
    assert Agent(None, registry).reply("Open note.txt") == "Opened the requested item."
    assert opened == [str(root / "note.txt")]
    assert not approvals


def test_confirmed_move_and_recycle(setup_files, monkeypatch):
    root, registry, approvals = setup_files
    source, destination = root / "source.txt", root / "destination.txt"
    source.write_text("sample")
    approvals.extend([False, True, True, False, True])
    args = {"source": str(source), "destination": str(destination)}
    assert registry.execute("move_file", args).startswith("Error:")
    assert source.exists()
    destination.write_text("existing")
    assert registry.execute("move_file", args).startswith("Error:")
    assert destination.read_text() == "existing"
    # A different destination proves the operation without overwriting anything.
    target = root / "new.txt"
    assert registry.execute("move_file", {"source": str(source), "destination": str(target)}) == "Moved the file."
    assert not source.exists() and target.read_text() == "sample"
    recycled = []
    monkeypatch.setattr(files, "send2trash", lambda path: (recycled.append(path), Path(path).unlink()))
    assert registry.execute("delete_file", {"path": str(target)}).startswith("Error:")
    assert recycled == []
    assert registry.execute("delete_file", {"path": str(target)}) == "Sent the file to the Recycle Bin."
    assert recycled == [str(target)]


def test_folder_recycle_requires_confirmation_and_protects_root(setup_files, monkeypatch):
    root, registry, approvals = setup_files
    registry._policy.folders["desktop"] = root
    folder = root / "thambi"
    folder.mkdir()
    (folder / "note.txt").write_text("hello")
    recycled = []
    def recycle(path):
        recycled.append(path)
        import shutil
        shutil.rmtree(path)
    monkeypatch.setattr(files, "send2trash", recycle)
    agent = Agent(None, registry)
    assert agent.reply("delete the folder thambi") == "Error: action not confirmed."
    assert folder.is_dir() and not recycled
    approvals.extend([True, True])
    assert registry.execute("delete_folder", {"path": str(root)}).startswith("Error:")
    assert folder.is_dir() and not recycled
    assert agent.reply("delete the folder thambi") == "Sent the folder to the Recycle Bin."
    assert recycled == [str(folder)] and not folder.exists()


def test_folder_commands_use_explorer_and_folder_recycle_before_model(setup_files, monkeypatch):
    root, registry, approvals = setup_files
    registry._policy.folders["desktop"] = root
    folder = root / "thambi"
    folder.mkdir()
    opened = []
    recycled = []
    monkeypatch.setattr(files.os, "startfile", opened.append)
    monkeypatch.setattr(files, "send2trash", lambda path: (recycled.append(path), folder.rmdir()))
    class NoModel:
        def chat(self, *args, **kwargs):
            raise AssertionError("A simple folder command must not reach the model")
    agent = Agent(NoModel(), registry, route_intent=True)
    assert agent.reply("open folder thambi") == "Opened the requested item."
    assert opened == [str(folder)]
    approvals.append(True)
    assert agent.reply("delete thambi") == "Sent the folder to the Recycle Bin."
    assert recycled == [str(folder)]
    folder.mkdir()
    approvals.append(True)
    assert agent.reply("delete folder thambi") == "Sent the folder to the Recycle Bin."
    assert recycled == [str(folder), str(folder)]
