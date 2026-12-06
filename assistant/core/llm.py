"""Local Ollama chat client."""

from typing import Any

from ollama import Client

from assistant.config import LLM


class OllamaLLM:
    def __init__(self, settings: LLM):
        self.settings = settings
        self.client = Client(host=settings.host)

    def chat(self, messages: list[dict], tools: list[dict], *, stream: bool = False) -> Any:
        return self.client.chat(
            model=self.settings.model, messages=messages, tools=tools,
            options={"num_ctx": self.settings.num_ctx, "temperature": self.settings.temperature},
            keep_alive=self.settings.keep_alive, stream=stream,
        )
