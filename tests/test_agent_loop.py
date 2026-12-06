from assistant.core.agent import Agent
from assistant.tools.registry import ToolRegistry
from assistant.security.audit import AuditLog


class FakeLLM:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.requests = []

    def chat(self, messages, tools, *, stream=False):
        self.requests.append(list(messages))
        return {"message": next(self.responses)}


def call(name, args=None):
    return {"content": "", "tool_calls": [{"function": {"name": name, "arguments": args or {}}}]}


def test_loop_recovers_from_exception(tmp_path):
    registry = ToolRegistry(audit=AuditLog(tmp_path / "audit.jsonl"))

    @registry.tool()
    def fail() -> str:
        """Fail for testing."""
        raise RuntimeError("private error")

    @registry.tool()
    def echo(text: str) -> str:
        """Echo text."""
        return text

    llm = FakeLLM([call("fail"), call("echo", {"text": "hello"}), {"content": "Hello!"}])
    assert Agent(llm, registry).reply("Say hello") == "Hello!"
    assert llm.requests[1][-1]["content"] == "Error: tool execution failed."
    assert llm.requests[2][-1]["content"] == "hello"


def test_loop_limit(tmp_path):
    llm = FakeLLM([call("missing")] * 6)
    assert "limit" in Agent(llm, ToolRegistry(audit=AuditLog(tmp_path / "audit.jsonl"))).reply("test")
    assert len(llm.requests) == 6


def test_time_tool(tmp_path, monkeypatch):
    from datetime import datetime
    from assistant.tools import examples
    from assistant.tools.registry import registry
    monkeypatch.setattr(registry, "_audit", AuditLog(tmp_path / "audit.jsonl"))

    llm = FakeLLM([call("get_time"), {"content": "Time retrieved."}])
    assert Agent(llm, registry).reply("What time is it?") == "Time retrieved."
    result = datetime.fromisoformat(llm.requests[1][-1]["content"])
    assert abs((datetime.now().astimezone() - result).total_seconds()) < 5
