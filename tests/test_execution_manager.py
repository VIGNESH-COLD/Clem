import os
import subprocess
import sys

import pytest

from assistant.tools.execution_manager import run_bounded


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object required")
def test_bounded_timeout(tmp_path):
    with pytest.raises(subprocess.TimeoutExpired):
        run_bounded([sys.executable, "-c", "import time; time.sleep(30)"],
                    cwd=tmp_path, env=os.environ, timeout=0.5)


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object required")
def test_child_cleanup(tmp_path):
    import psutil
    marker = tmp_path / "child.pid"
    script = ("import subprocess,sys,time,pathlib; "
              "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); "
              "pathlib.Path(sys.argv[1]).write_text(str(child.pid)); time.sleep(30)")
    with pytest.raises(subprocess.TimeoutExpired):
        run_bounded([sys.executable, "-c", script, str(marker)],
                    cwd=tmp_path, env=os.environ, timeout=2)
    pid = int(marker.read_text())
    assert not psutil.pid_exists(pid)


def test_diagnostics_missing(monkeypatch):
    from assistant.tools import diagnostics
    from types import SimpleNamespace
    monkeypatch.setattr(diagnostics.shutil, "which", lambda _: None)
    monkeypatch.setattr(diagnostics.socket, "getaddrinfo", lambda *args: [])
    report = diagnostics.environment_report(SimpleNamespace(apps={}))
    assert report["tools"]["gcc"]["installed"] is False
    assert report["tools"]["python"]["installed"] is True

@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object required")
def test_cancel_running_process(tmp_path):
    from concurrent.futures import CancelledError
    marker = tmp_path / "started"
    with pytest.raises(CancelledError):
        run_bounded([sys.executable, "-c",
                     "import pathlib,sys,time; pathlib.Path(sys.argv[1]).touch(); time.sleep(30)", str(marker)],
                    cwd=tmp_path, env=os.environ, timeout=10, cancelled=marker.exists)
    assert marker.is_file()
