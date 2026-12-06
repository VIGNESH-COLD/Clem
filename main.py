"""Phase 1 text assistant entry point."""

import argparse

from assistant.config import load_config
from assistant.logging_setup import configure_logging
from assistant.core.agent import Agent
from assistant.core.llm import OllamaLLM
from assistant.tools import examples
from assistant.tools.registry import registry


def main() -> None:
    parser = argparse.ArgumentParser(description="Clem (Phase 1)")
    parser.add_argument("--text", action="store_true", help="No audio")
    parser.parse_args()
    config = load_config()
    configure_logging(config).info("Phase 1 started")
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
