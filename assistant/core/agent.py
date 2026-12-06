"""Bounded text-only tool calling loop."""

from typing import Protocol, Any

from assistant.core.prompts import SYSTEM_PROMPT
from assistant.tools.registry import ToolRegistry


class ChatClient(Protocol):
    def chat(self, messages: list[dict], tools: list[dict], *, stream: bool = False) -> Any: ...


class Agent:
    def __init__(self, llm: ChatClient, registry: ToolRegistry, max_iterations: int = 6):
        if not 1 <= max_iterations <= 6:
            raise ValueError("Iterations must be between 1 and 6")
        self.llm = llm
        self.registry = registry
        self.max_iterations = max_iterations
        self.messages = [{"role": "system", "content": SYSTEM_PROMPT}]

    def reply(self, text: str) -> str:
        messages = [*self.messages, {"role": "user", "content": text}]
        try:
            for _ in range(self.max_iterations):
                response = self.llm.chat(messages, self.registry.get_tool_schemas())
                message = response["message"]
                content = message.get("content") or ""
                calls = message.get("tool_calls") or []
                if not calls:
                    self.messages.extend([{"role": "user", "content": text}, {"role": "assistant", "content": content}])
                    return content or "I received an empty reply."
                assistant = {"role": "assistant", "content": content, "tool_calls": []}
                messages.append(assistant)
                results = []
                for call in calls:
                    function = call["function"]
                    name, args = function["name"], function.get("arguments", {})
                    assistant["tool_calls"].append({"function": {"name": name, "arguments": args}})
                    result = self.registry.execute(name, args)
                    results.append({"role": "tool", "tool_name": name, "content": result})
                messages.extend(results)
        except Exception:
            return "I couldn't complete the request. Check that Ollama is running and the configured model is installed."
        return "I reached the tool-call limit. Please try a simpler request."
