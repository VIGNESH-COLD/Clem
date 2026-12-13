from unittest.mock import Mock

import pytest

from assistant.config import load_config
from assistant.core.llm import OllamaLLM, diagnostic
from assistant.core.task_engine import run_task, last_execution
from assistant.tools.registry import ToolRegistry


def test_connection_failure_never_delegates():
    model = Mock()
    model.chat.side_effect = ConnectionError("unavailable")
    result = run_task("Create a file", model, ToolRegistry(), lambda: False, routing=True)
    assert result.startswith("Error:")
    assert isinstance(last_execution.get()["planning"].failure.exception, ConnectionError)


def test_connection_retry_is_bounded(monkeypatch):
    model = OllamaLLM(load_config().llm)
    model.client = Mock()
    model.client.list.return_value.models = [Mock(model=model.settings.model)]
    operation = Mock(side_effect=ConnectionError("secret must not be logged"))
    start = Mock(return_value=True)
    monkeypatch.setattr("assistant.core.llm.ensure_ollama", start)
    with pytest.raises(ConnectionError) as caught:
        model._request(operation)
    assert operation.call_count == 2
    assert start.call_count == 1
    assert caught.value.__cause__ is operation.side_effect
    assert "secret" not in diagnostic(caught.value)


def test_stream_connects_before_returning(monkeypatch):
    model = OllamaLLM(load_config().llm)
    model.client = Mock()
    model.client.list.return_value.models = [Mock(model=model.settings.model)]
    monkeypatch.setattr("assistant.core.llm.ensure_ollama", lambda *_: True)

    def failed_stream():
        raise ConnectionError("offline")
        yield

    operation = Mock(side_effect=[failed_stream(), iter([{"message": {"content": "ready"}}])])
    assert list(model._request(operation, stream=True))[0]["message"]["content"] == "ready"
    assert operation.call_count == 2


def test_uninstalled_model_stops_retry(monkeypatch):
    model = OllamaLLM(load_config().llm)
    model.client = Mock()
    model.client.list.return_value.models = []
    monkeypatch.setattr("assistant.core.llm.ensure_ollama", lambda *_: True)
    operation = Mock(side_effect=ConnectionError("offline"))
    with pytest.raises(RuntimeError, match="HTTP=404"):
        model._request(operation)
    assert operation.call_count == 1


def test_diagnostics_distinguish_timeouts_and_refusal():
    import httpx
    assert "connection refused" in diagnostic(ConnectionRefusedError(10061, "private"))
    assert "connection timeout" in diagnostic(httpx.ConnectTimeout("private"))
    assert "inference read timeout" in diagnostic(httpx.ReadTimeout("private"))
