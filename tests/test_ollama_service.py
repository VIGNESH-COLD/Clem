from types import SimpleNamespace

from assistant.core import ollama_service as service


HOST = "http://127.0.0.1:11434"


def test_already_running_reuses_server(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "ollama_ready", lambda _: True)
    def unexpected(*args, **kwargs):
        raise AssertionError("Existing Ollama must not be started again")
    monkeypatch.setattr(service.subprocess, "Popen", unexpected)
    assert service.ensure_ollama(HOST, tmp_path / "ollama.log")


def test_starts_local_server(tmp_path, monkeypatch):
    checks = iter([False, True])
    monkeypatch.setattr(service, "ollama_ready", lambda _: next(checks))
    monkeypatch.setattr(service.shutil, "which", lambda _: "ollama.exe")
    launched = []
    def launch(args, **kwargs):
        assert kwargs["shell"] is False
        assert kwargs["env"]["OLLAMA_HOST"] == HOST
        launched.append(args)
        return SimpleNamespace(poll=lambda: None)
    monkeypatch.setattr(service.subprocess, "Popen", launch)
    assert service.ensure_ollama(HOST, tmp_path / "ollama.log")
    assert launched == [["ollama.exe", "serve"]]


def test_missing_ollama(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "ollama_ready", lambda _: False)
    monkeypatch.setattr(service.shutil, "which", lambda _: None)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    assert not service.ensure_ollama(HOST, tmp_path / "ollama.log")


def test_nonlocal_hosts_not_started(tmp_path):
    assert not service.ensure_ollama("http://example.org:11434", tmp_path / "ollama.log")
