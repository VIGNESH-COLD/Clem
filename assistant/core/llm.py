"""Local Ollama chat client."""

from typing import Any
import logging
from time import perf_counter

from ollama import Client

from assistant.config import LLM

logger = logging.getLogger("clem")


class OllamaLLM:
    def __init__(self, settings: LLM):
        self.settings = settings
        self.client = Client(host=settings.host, timeout=120.0)

    def chat(self, messages: list[dict], tools: list[dict], *, stream: bool = False, response_schema=None) -> Any:
        response = self.client.chat(
            model=self.settings.model, messages=messages, tools=tools,
            options={"num_ctx": self.settings.num_ctx, "temperature": self.settings.temperature},
            keep_alive=self.settings.keep_alive, stream=stream,
            **({"format": response_schema} if response_schema else {}),
        )
        if stream:
            return self._stream_with_metrics(response)
        self._log_metrics(response)
        return response

    def warm(self) -> None:
        """Load the configured local model before the voice session is ready."""
        start = perf_counter()
        self.client.generate(model=self.settings.model, prompt="", keep_alive=self.settings.keep_alive, options={"num_ctx": self.settings.num_ctx})
        logger.info("LLM warm-up completed in %.3fs (model=%s)", perf_counter() - start, self.settings.model)

    def _stream_with_metrics(self, response):
        for chunk in response:
            if chunk.get("done"):
                self._log_metrics(chunk)
            yield chunk

    def _log_metrics(self, response: Any) -> None:
        metrics = [response.get(key) for key in ("load_duration", "prompt_eval_duration", "eval_duration")]
        if all(isinstance(value, (int, float)) for value in metrics):
            logger.info("LLM model=%s load=%.3fs prompt=%.3fs generation=%.3fs", self.settings.model, *(value / 1e9 for value in metrics))
