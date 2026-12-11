"""Local Ollama chat client."""

from typing import Any
import logging
import socket
from itertools import chain
from time import perf_counter

from ollama import Client
import httpx
from ollama import ResponseError
from assistant.config import PROJECT_ROOT
from assistant.core.ollama_service import ensure_ollama

from assistant.config import LLM

logger = logging.getLogger("clem")


def diagnostic(error: BaseException) -> str:
    """Describe exception types and numeric codes without logging response bodies."""
    details = []
    categories = []
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        code = getattr(error, "winerror", None) or getattr(error, "errno", None)
        status = getattr(error, "status_code", None)
        if isinstance(error, ConnectionRefusedError) or code in {10061, 111, 61}:
            categories.append("connection refused")
        elif isinstance(error, socket.gaierror):
            categories.append("hostname resolution failed")
        elif isinstance(error, httpx.ConnectTimeout):
            categories.append("connection timeout")
        elif isinstance(error, httpx.ReadTimeout):
            categories.append("inference read timeout")
        elif isinstance(error, httpx.InvalidURL):
            categories.append("invalid endpoint")
        elif isinstance(error, ResponseError):
            categories.append("model or API endpoint unavailable" if status == 404 else "HTTP API error")
        elif isinstance(error, ValueError) and error.__cause__ is None:
            categories.append("invalid API response")
        details.append(type(error).__name__ + (f" code={code}" if isinstance(code, int) else "")
                     + (f" HTTP={status}" if isinstance(status, int) else ""))
        error = error.__cause__ or error.__context__
    return ", ".join(dict.fromkeys(categories)) + " [" + " -> ".join(details) + "]"


class OllamaLLM:
    def __init__(self, settings: LLM):
        self.settings = settings
        self.client = Client(host=settings.host, trust_env=False,
                             timeout=httpx.Timeout(120.0, connect=3.0))

    def _request(self, operation, **kwargs):
        for attempt in range(2):
            try:
                response = operation(**kwargs)
                if kwargs.get("stream"):
                    iterator = iter(response)
                    first = next(iterator, None)
                    if first is None:
                        raise ValueError("Empty Ollama response stream")
                    return chain((first,), iterator)
                return response
            except (ConnectionError, httpx.ConnectError, httpx.ConnectTimeout) as error:
                logger.warning("Ollama base endpoint=%s connection failed: %s",
                               self.settings.host, diagnostic(error))
                if attempt == 0 and ensure_ollama(
                        self.settings.host, PROJECT_ROOT / "data/logs/ollama.log"):
                    try:
                        models = self.client.list().models
                        names = {model.model for model in models}
                        wanted = self.settings.model
                        if wanted not in names and wanted + ":latest" not in names:
                            raise ResponseError("Configured model is not installed", status_code=404)
                    except Exception as check_error:
                        raise RuntimeError("Ollama model check failed: " + diagnostic(check_error)) from check_error
                    continue
                raise ConnectionError(
                    f"Ollama unavailable at {self.settings.host}: {diagnostic(error)}") from error
            except (httpx.TimeoutException, ResponseError, ValueError) as error:
                logger.error("Ollama request failed: %s", diagnostic(error))
                raise

    def chat(self, messages: list[dict], tools: list[dict], *, stream: bool = False,
             response_schema=None, model: str | None = None) -> Any:
        selected_model = model or self.settings.model
        extra = {"format": response_schema} if response_schema else {}
        options = {"num_ctx": self.settings.num_ctx,
                   "temperature": 0 if response_schema else self.settings.temperature}
        try:
            response = self._request(
                self.client.chat,
                model=selected_model, messages=messages, tools=tools,
                options=options, keep_alive=self.settings.keep_alive, stream=stream, **extra,
            )
        except ResponseError as error:
            if selected_model == self.settings.model or getattr(error, "status_code", None) != 404:
                raise
            logger.warning("Configured planner model %s unavailable; falling back to %s",
                           selected_model, self.settings.model)
            selected_model = self.settings.model
            response = self._request(
                self.client.chat,
                model=selected_model, messages=messages, tools=tools,
                options=options, keep_alive=self.settings.keep_alive, stream=stream, **extra,
            )
        if stream:
            return self._stream_with_metrics(response)
        self._log_metrics(response, selected_model)
        return response

    def warm(self) -> None:
        """Load the configured local model before the voice session is ready."""
        start = perf_counter()
        self._request(self.client.generate, model=self.settings.model, prompt="", keep_alive=self.settings.keep_alive, options={"num_ctx": self.settings.num_ctx})
        logger.info("LLM warm-up completed in %.3fs (model=%s)", perf_counter() - start, self.settings.model)

    def _stream_with_metrics(self, response):
        try:
            for chunk in response:
                if chunk.get("done"):
                    self._log_metrics(chunk)
                yield chunk
        except Exception as error:
            logger.error("Ollama response stream failed: %s", diagnostic(error))
            raise

    def _log_metrics(self, response: Any, model: str | None = None) -> None:
        metrics = [response.get(key) for key in ("load_duration", "prompt_eval_duration", "eval_duration")]
        if all(isinstance(value, (int, float)) for value in metrics):
            logger.info("LLM model=%s load=%.3fs prompt=%.3fs generation=%.3fs", model or self.settings.model, *(value / 1e9 for value in metrics))
