from pathlib import Path
import pytest
from assistant.tools import vscode_execution as bridge


@pytest.mark.parametrize("result", ["verified output", "Error: compiler failed"])
def test_dedicated_task_result(tmp_path, monkeypatch, result):
    source = tmp_path / "Main.java"
    source.touch()
    def launch(argv):
        exchange = Path(argv[2].split("=", 1)[1])
        assert argv[-1] == str(tmp_path)
        assert (exchange / "request.json").is_file()
        (exchange / "output").write_text(result, encoding="utf-8")
    monkeypatch.setattr(bridge.subprocess, "Popen", launch)
    assert bridge.run_in_editor("Code.exe", source, lambda: False) == result


def test_no_result_fails(tmp_path, monkeypatch):
    source = tmp_path / "Main.java"
    source.touch()
    monkeypatch.setattr(bridge.subprocess, "Popen", lambda args: None)
    assert bridge.run_in_editor("Code.exe", source, lambda: False, timeout=0).startswith("Error:")

def test_launcher_crash_reports_windows_status(tmp_path, monkeypatch):
    from unittest.mock import Mock
    source = tmp_path / "Main.java"
    source.touch()
    launcher = Mock()
    launcher.poll.return_value = -2147483645
    runner = Mock(return_value="30")
    monkeypatch.setattr("assistant.tools.code_executor.run_source", runner)
    monkeypatch.setattr(bridge.subprocess, "Popen", lambda args: launcher)
    cancelled = Mock(return_value=False)
    result = bridge.run_in_editor("Code.exe", source, cancelled)
    assert result.category == "editor_launch" and result.process_result == "30"
    assert "0x80000003" in result
    assert result.endswith("30")
    runner.assert_called_once_with(source, cancelled=cancelled)
