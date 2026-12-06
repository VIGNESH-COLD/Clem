"""Phase 2 text assistant entry point."""

import argparse

from assistant.config import load_config
from assistant.logging_setup import configure_logging
from assistant.core.agent import Agent
from assistant.core.llm import OllamaLLM
from assistant.tools import examples
from assistant.tools.registry import registry
from assistant.security.policy import Policy
from assistant.security.confirm import TextConfirmation
from assistant.security.audit import AuditLog


def main() -> None:
    parser = argparse.ArgumentParser(description="Clem (Phase 2)")
    parser.add_argument("--text", action="store_true", help="No audio")
    parser.parse_args()
    config = load_config()
    configure_logging(config).info("Phase 2 started")
    registry.configure_security(policy=Policy(config), confirm=TextConfirmation(config.security.confirmation_timeout_seconds), audit=AuditLog(config.paths.logs / "audit.jsonl"))
    agent = Agent(OllamaLLM(config.llm), registry, config.llm.max_tool_iterations)
    print(f"{config.assistant_name}: ready (text mode). Type /quit to exit.")
    while True:
        try:
            text = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if text.lower() in ("/quit", "/exit"):
            break
        if text:
            print(f"{config.assistant_name}: {agent.reply(text)}")


if __name__ == "__main__":
    main()
