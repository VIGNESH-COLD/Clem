"""Regressions for live acceptance failures, without substituting mock UI acceptance."""

import json
import logging
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from assistant.core.task_engine import Action, perform, plan_task, requested_stdout
from assistant.tools.registry import ToolRegistry


@pytest.mark.parametrize(("prompt", "expected"), [
    ("Run it. Expected output: Sum: 30.", "Sum: 30"),
    ("Run it. Expected output: Sum: 30", "Sum: 30"),
    ('Run it. Expected output: "Done."', "Done."),
    ("Run it. Expected output: First line\nSecond line", "First line\nSecond line"),
])
def test_expected_output_parsing_and_planning(prompt, expected):
    assert requested_stdout(prompt) == expected
    registry = ToolRegistry()

    @registry.tool()
    def run_local_source(path: str) -> str:
        return "unused"

    llm = Mock()
    llm.chat.return_value = {"message": {"content": json.dumps({"actions": [
        {"id": "run", "tool": "run_local_source", "args": {"path": "sample.java"}}
    ]})}}
    plan = plan_task(prompt, llm, registry, lambda: False)
    assert plan.actions[0].expected_stdout == expected


def test_expected_output_real_mismatch_is_failure():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from assistant.config import PROJECT_ROOT, load_config
    from assistant.security.audit import AuditLog
    from assistant.security.policy import Policy
    from assistant.tools.code_executor import register_code_tools

    with TemporaryDirectory(dir=PROJECT_ROOT / "data") as directory:
        root = Path(directory)
        source = root / "sample.py"
        source.write_text("print('Wrong')\n", encoding="utf-8")
        registry = ToolRegistry(policy=Policy(load_config(), roots=[root]),
                                confirm=lambda *_: True, audit=AuditLog(root / "audit.jsonl"))
        register_code_tools(registry)
        record = perform(Action(id="run", tool="run_local_source", args={"path": str(source)},
                                expected_stdout="Sum: 30"), registry, lambda: False)
    assert '"stdout": "Wrong\\n"' in record.result
    assert record.failure is not None
    assert record.failure.category == "incorrect_output"


def test_vision_empty_response_logs_image_metadata_and_payload_without_image_bytes(monkeypatch, caplog):
    from PIL import Image, ImageGrab
    from assistant.tools import desktop

    monkeypatch.setattr(desktop, "sleep", lambda _: None)
    monkeypatch.setattr(ImageGrab, "grab", lambda: Image.new("RGB", (64, 48), "red"))
    response = {"message": {"content": "", "images": ["secret-image-data"]}, "done": True}
    client = SimpleNamespace(chat=Mock(return_value=response))
    registry = ToolRegistry(policy=object(), confirm=lambda *_: True)
    desktop.register_desktop_tools(registry, client, "moondream")

    logger = logging.getLogger("clem")
    logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.INFO, logger="clem"):
            result = registry.execute("describe_screen", {})
    finally:
        logger.removeHandler(caplog.handler)
    assert result == "Error: Vision model returned no description."
    assert registry.last_status.get() == "failure:vision"
    assert client.chat.call_args.kwargs["messages"][0]["images"][0].startswith(b"\xff\xd8")
    assert client.chat.call_args.kwargs["messages"][0]["content"] == "What is visible on this screen?"
    assert "image_size=(64, 48)" in caplog.text
    assert "image_mode=RGB" in caplog.text
    assert "Vision raw response" in caplog.text
    assert "secret-image-data" not in caplog.text


def test_screen_description_short_prompt_and_tamil_translation(monkeypatch):
    from PIL import Image, ImageGrab
    from assistant.config import LLM_MODEL
    from assistant.tools import desktop

    monkeypatch.setattr(desktop, "sleep", lambda _: None)
    monkeypatch.setattr(ImageGrab, "grab", lambda: Image.new("RGB", (32, 32), "red"))
    client = SimpleNamespace(chat=Mock(side_effect=[
        {"message": {"content": "A red square."}},
        {"message": {"content": "சிவப்பு சதுரம்."}},
    ]))
    registry = ToolRegistry(policy=object(), confirm=lambda *_: True)
    desktop.register_desktop_tools(registry, client, "moondream")
    assert registry.execute("describe_screen", {"tamil": True}) == "சிவப்பு சதுரம்."
    assert client.chat.call_args_list[0].kwargs["messages"][0]["content"] == "What is visible on this screen?"
    assert client.chat.call_args_list[1].kwargs["model"] == LLM_MODEL


def test_startup_stage_records_failure_and_duration(caplog):
    from main import startup_stage

    logger = logging.getLogger("clem")
    logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.INFO, logger="clem"):
            with pytest.raises(RuntimeError, match="probe"):
                with startup_stage(logger, "probe"):
                    raise RuntimeError("probe")
    finally:
        logger.removeHandler(caplog.handler)
    assert "Startup stage probe started" in caplog.text
    assert "Startup stage probe failed after" in caplog.text
    assert "RuntimeError: probe" in caplog.text


def test_ollama_startup_error_is_scheduled_for_visible_dialog(monkeypatch):
    from assistant.ui.gui import show_startup_error
    from tkinter import messagebox

    root = SimpleNamespace(after=Mock())
    show = Mock()
    monkeypatch.setattr(messagebox, "showerror", show)
    show_startup_error(root, "Ollama unavailable")
    delay, callback = root.after.call_args.args
    assert delay == 0
    callback()
    show.assert_called_once_with("Clem: local model unavailable", "Ollama unavailable", parent=root)


def test_calculator_shell_denial_logs_full_trace_and_context(tmp_path, monkeypatch, caplog):
    from assistant.config import load_config
    from assistant.security.audit import AuditLog
    from assistant.security.policy import Policy
    from assistant.tools import apps

    registry = ToolRegistry(policy=Policy(load_config()), audit=AuditLog(tmp_path / "audit.jsonl"))
    apps.register_app_tools(registry, registry._policy)
    monkeypatch.setattr(apps.os, "startfile", lambda _: (_ for _ in ()).throw(PermissionError("sandbox denied")), raising=False)
    logger = logging.getLogger("clem")
    logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.INFO, logger="clem"):
            result = registry.execute("calculate_in_calculator", {"expression": "125 * 48"})
    finally:
        logger.removeHandler(caplog.handler)
    assert result == "Error: Permission denied."
    assert "shell:AppsFolder" in caplog.text
    assert "session_id" in caplog.text and "integrity" in caplog.text
    assert "PermissionError: sandbox denied" in caplog.text
