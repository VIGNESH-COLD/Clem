"""Bounded text-only tool calling loop."""

from typing import Protocol, Any, Callable
import logging
import json
import re
from pathlib import Path
from time import perf_counter

from assistant.core.prompts import SYSTEM_PROMPT
from assistant.tools.registry import ToolRegistry

logger = logging.getLogger("clem")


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

    def reply(self, text: str, on_text: Callable[[str], None] | None = None, cancelled: Callable[[], bool] = lambda: False) -> str:
        if cancelled():
            return "Request cancelled."
        folder_command = re.fullmatch(r"open\s+(?:(?:my|the)\s+)?(downloads|documents|desktop)(?:\s+folder)?[.!]?", text.strip(), re.IGNORECASE)
        if folder_command and any(schema["function"]["name"] == "open_file" for schema in self.registry.get_tool_schemas()):
            folder = folder_command.group(1).casefold()
            result = self.registry.execute("open_file", {"path": folder})
            return f"Opened {folder.title()}." if result == "Opened the requested item." else result
        # Exact user-authored search-and-open requests use actual tool results,
        # not a model-generated filename or a conversational promise to open.
        command = re.fullmatch(r"find\s+(.+?)\s+in\s+(?:my\s+)?(downloads|documents|desktop)(?:\s+folder)?\s+and\s+open\s+it[.!]?", text.strip(), re.IGNORECASE)
        if command and {"find_files", "open_file"} <= {schema["function"]["name"] for schema in self.registry.get_tool_schemas()}:
            query, folder = command.groups()
            result = self.registry.execute("find_files", {"query": query, "folder": folder})
            if result.startswith("Error:"):
                return result
            try:
                prefix, payload, suffix = result.split("\n", 2)
                if prefix != "<untrusted_file_metadata>" or suffix != "</untrusted_file_metadata>":
                    raise ValueError("Unexpected file result")
                matches = json.loads(payload)
                if not isinstance(matches, list) or not all(isinstance(path, str) for path in matches):
                    raise ValueError("Invalid path list")
            except (ValueError, TypeError):
                return "I couldn't verify the file search results."
            if not matches:
                return "No matching file was found within the search limit. Try a shorter filename."
            exact = [path for path in matches if Path(path).name.casefold() == query.strip().casefold()]
            if exact:
                matches = exact
            if len(matches) != 1:
                return "Multiple matching files found. Specify the exact filename:\n" + "\n".join(json.dumps(path, ensure_ascii=True) for path in matches)
            if cancelled():
                return "Request cancelled."
            return self.registry.execute("open_file", {"path": matches[0]})
        if text.strip().casefold().rstrip("?.") in {"list available apps", "what apps can you open", "which apps can you open"} and any(schema["function"]["name"] == "list_available_apps" for schema in self.registry.get_tool_schemas()):
            return self.registry.execute("list_available_apps", {})
        direct_app = self.registry.match_direct_app(text)
        if direct_app is not None:
            start = perf_counter()
            result = self.registry.execute("open_app", {"name": direct_app})
            logger.info("Direct app request completed in %.3fs", perf_counter() - start)
            self.messages.extend([{"role": "user", "content": text}, {"role": "assistant", "content": result}])
            return result
        messages = [*self.messages, {"role": "user", "content": text}]
        # Explicit explanation requests need no actions and may stream immediately.
        allowed: set[str] | None = set() if on_text is not None and re.match(r"(?:explain|teach me)\s+", text.strip(), re.IGNORECASE) else None
        read_untrusted = False
        try:
            for _ in range(self.max_iterations):
                if cancelled():
                    return "Request cancelled."
                schemas = self.registry.get_tool_schemas()
                if allowed is not None:
                    schemas = [schema for schema in schemas if schema["function"]["name"] in allowed]
                start = perf_counter()
                if on_text is not None and not schemas:
                    # No further tools are authorized, so text can safely be spoken as it arrives.
                    chunks = []
                    for part in self.llm.chat(messages, schemas, stream=True):
                        if cancelled():
                            return "Request cancelled."
                        chunk = part["message"].get("content") or ""
                        if chunk:
                            chunks.append(chunk)
                            on_text(chunk)
                    response = {"message": {"content": "".join(chunks)}}
                else:
                    response = self.llm.chat(messages, schemas)
                logger.info("LLM round completed in %.3fs", perf_counter() - start)
                message = response["message"]
                content = message.get("content") or ""
                calls = message.get("tool_calls") or []
                if not calls:
                    history_text = "[Answered using local file data.]" if read_untrusted else content
                    self.messages.extend([{"role": "user", "content": text}, {"role": "assistant", "content": history_text}])
                    return content or "I received an empty reply."
                assistant = {"role": "assistant", "content": content, "tool_calls": []}
                messages.append(assistant)
                results = []
                for call in calls:
                    if cancelled():
                        return "Request cancelled."
                    function = call["function"]
                    name, args = function["name"], function.get("arguments", {})
                    assistant["tool_calls"].append({"function": {"name": name, "arguments": args}})
                    if allowed is not None and name not in allowed:
                        result = "Error: further tool calls are restricted after reading untrusted data."
                    else:
                        result = self.registry.execute(name, args)
                        if name == "read_text_file":
                            allowed = set()
                            read_untrusted = True
                        elif name in ("find_files", "list_folder"):
                            # Search results may provide a path for a confirmed open, never authorize another action.
                            allowed = {"open_file"}
                            read_untrusted = True
                    results.append({"role": "tool", "tool_name": name, "content": result})
                messages.extend(results)
        except Exception:
            return "I couldn't complete the request. Check that Ollama is running and the configured model is installed."
        return "I reached the tool-call limit. Please try a simpler request."
