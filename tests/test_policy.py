import json
import tempfile
from pathlib import Path

import pytest

from assistant.config import PROJECT_ROOT, load_config
from assistant.security.audit import AuditLog
from assistant.security.confirm import TextConfirmation
from assistant.security.policy import Policy, PolicyError
from assistant.tools.registry import ToolRegistry


@pytest.fixture
def local_base():
    # The sandbox's default temp directory is inside denied AppData.
    with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "data") as directory:
        yield Path(directory)


@pytest.fixture
def policy(local_base):
    root = local_base / "allowed"
    root.mkdir()
    return Policy(load_config(), roots=[root])


def test_path_rules(policy, local_base):
    root = policy.roots[0]
    assert policy.resolve_path(root / "note.txt") == root / "note.txt"
    for path in [root / ".." / ".." / "Windows" / "System32", local_base / "outside.txt", root / ".ssh" / "id_rsa", root / "secret.env", root / "private.PEM", root / "AppData" / "Chrome", r"\\server\share\file", str(root / "file.txt") + ":stream"]:
        with pytest.raises(PolicyError):
            policy.resolve_path(path)


def test_symlink_escape(policy, local_base):
    outside = local_base / "outside"
    outside.mkdir()
    link = policy.roots[0] / "link"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"Directory links unavailable: {error}")
    with pytest.raises(PolicyError):
        policy.resolve_path(link / "secret.txt")


def test_resolved_escape(policy, local_base, monkeypatch):
    original = Path.resolve
    link = policy.roots[0] / "link" / "secret.txt"
    outside = local_base / "outside" / "secret.txt"
    monkeypatch.setattr(Path, "resolve", lambda self, *args, **kwargs: outside if self == link else original(self, *args, **kwargs))
    with pytest.raises(PolicyError):
        policy.resolve_path(link)


def test_app_allowlist(policy):
    assert policy.resolve_app("Notepad") == "notepad.exe"
    with pytest.raises(PolicyError):
        policy.resolve_app("powershell.exe")


@pytest.mark.parametrize("answer,expected", [("yes", True), ("YES", True), ("no", False), (None, False), ("maybe", False)])
def test_confirmation(answer, expected):
    assert TextConfirmation(10, reader=lambda timeout: answer)("test", {}) is expected


def test_late_confirmation(monkeypatch):
    import assistant.security.confirm as confirmation

    timestamps = iter([0, 11])
    monkeypatch.setattr(confirmation.time, "monotonic", lambda: next(timestamps))
    assert not TextConfirmation(10, reader=lambda timeout: "yes")("test", {})


def test_app_checked_by_registry(policy, tmp_path):
    calls = []
    registry = ToolRegistry(policy=policy, audit=AuditLog(tmp_path / "audit.jsonl"))

    @registry.tool(app_args=("name",))
    def mock_app(name: str) -> str:
        calls.append(name)
        return "done"

    assert registry.execute("mock_app", {"name": "notepad"}) == "done"
    assert registry.execute("mock_app", {"name": "powershell"}).startswith("Error:")
    assert calls == ["notepad"]


def test_registry_authorization_and_audit(policy, tmp_path):
    audit_path = tmp_path / "audit.jsonl"
    answers = iter([False, True])
    registry = ToolRegistry(policy=policy, confirm=lambda name, args: next(answers), audit=AuditLog(audit_path))
    calls = []

    @registry.tool(risk="confirm", path_args=("path",))
    def pretend_action(path: str) -> str:
        """Record a mock action without modifying files."""
        calls.append(path)
        return "done"

    @registry.tool(risk="blocked")
    def blocked() -> str:
        raise AssertionError("must never run")

    path = str(policy.roots[0] / "private-name.txt")
    assert registry.execute("pretend_action", {"path": str(tmp_path / "outside")}).startswith("Error:")
    assert registry.execute("pretend_action", {"path": path}).startswith("Error:")
    assert not calls
    assert registry.execute("pretend_action", {"path": path}) == "done"
    assert calls == [path]
    assert registry.execute("blocked", {}).startswith("Error:")
    assert registry.execute("unknown_tool", {}).startswith("Error:")
    records = [json.loads(line) for line in audit_path.read_text().splitlines()]
    assert [r["result_summary"] for r in records] == ["policy_denied", "confirmation_denied", "authorized", "success", "blocked", "unknown_tool"]
    assert records[3]["confirmed"] is True
    assert records[3]["args"] == {"path": "[redacted]"}
    assert path not in audit_path.read_text()


def test_audit_failure_prevents_execution(policy, tmp_path):
    calls = []
    registry = ToolRegistry(policy=policy, audit=AuditLog(tmp_path))

    @registry.tool()
    def safe_action() -> str:
        calls.append(True)
        return "done"

    assert registry.execute("safe_action", {}).startswith("Error:")
    assert not calls
