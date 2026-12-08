"""Opt-in end-to-end check using the configured Ollama service and real files."""
import os
from pathlib import Path
import tempfile

import pytest

from assistant.config import PROJECT_ROOT, load_config
from assistant.core.agent import Agent
from assistant.core.llm import OllamaLLM
from assistant.security.audit import AuditLog
from assistant.security.policy import Policy
from assistant.tools.files import register_file_tools
from assistant.tools.registry import ToolRegistry


@pytest.mark.skipif(os.environ.get("CLEM_LIVE_OLLAMA") != "1", reason="opt-in local model test")
def test_live_planner_creates_requested_document():
    config = load_config()
    with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "data") as temp:
        root = Path(temp)
        policy = Policy(config, roots=[root])
        policy.folders["desktop"] = root
        registry = ToolRegistry(policy=policy, audit=AuditLog(root / "audit.jsonl"))
        register_file_tools(registry, policy, config.file_tools)
        agent = Agent(OllamaLLM(config.llm), registry, route_intent=True)
        result = agent.reply("Make a folder called Study on my Desktop and put a file named note.txt inside it containing exactly Revision.")
        path = root / "Study/note.txt"
        assert path.is_file(), result
        assert path.read_bytes() == b"Revision", result
