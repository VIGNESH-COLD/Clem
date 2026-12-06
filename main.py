"""Phase 5 typed or push-to-talk input with local voice output."""

import argparse

from assistant.config import load_config
from assistant.logging_setup import configure_logging
from assistant.core.agent import Agent
from assistant.core.llm import OllamaLLM
from assistant.tools import examples
from assistant.tools.apps import register_app_tools
from assistant.tools.files import register_file_tools
from assistant.tools.web import register_web_tools
from assistant.tools.registry import registry
from assistant.security.policy import Policy
from assistant.security.confirm import TextConfirmation
from assistant.security.audit import AuditLog


def main() -> None:
    parser = argparse.ArgumentParser(description="Clem (Phase 5)")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--text", action="store_true", help="No audio")
    modes.add_argument("--voice", action="store_true", help="Push-to-talk microphone input and spoken output")
    args = parser.parse_args()
    config = load_config()
    logger = configure_logging(config)
    logger.info("Phase 5 started")
    policy = Policy(config)
    confirmation = TextConfirmation(config.security.confirmation_timeout_seconds)
    audit = AuditLog(config.paths.logs / "audit.jsonl")
    registry.configure_security(policy=policy, confirm=confirmation, audit=audit)
    register_app_tools(registry, policy)
    register_file_tools(registry, policy, config.file_tools)
    register_web_tools(registry)
    llm = OllamaLLM(config.llm)
    agent = Agent(llm, registry, config.llm.max_tool_iterations)
    speech = None
    if not args.text:
        try:
            from assistant.audio.tts import SpeechQueue, SentenceBuffer, contains_tamil
            speech = SpeechQueue(config.tts, config.paths.models)
        except Exception as error:
            logger.error("Voice startup failed: %s", type(error).__name__)
            print("Voice output unavailable; continuing in text mode.")
    if args.voice and speech:
        try:
            if config.llm.warm_on_voice_start:
                print(f"Preparing local model {config.llm.model}...", flush=True)
                try:
                    llm.warm()
                except Exception as error:
                    logger.warning("LLM warm-up unavailable: %s", type(error).__name__)
                    print("Model warm-up unavailable; local direct commands still work.", flush=True)
            from assistant.audio.voice_loop import VoiceControls, run_voice_loop
            controls = VoiceControls(speech)

            def confirm_voice_action(name: str, arguments: dict) -> bool:
                return not controls.cancelled() and confirmation(name, arguments) and not controls.cancelled()

            registry.configure_security(policy=policy, confirm=confirm_voice_action, audit=audit)
            run_voice_loop(config, agent, speech, controls)
            return
        except KeyboardInterrupt:
            return
        except Exception as error:
            logger.error("Voice input unavailable: %s", type(error).__name__)
            print(f"Voice input unavailable ({type(error).__name__}); continuing with typed input.")
            registry.configure_security(policy=policy, confirm=confirmation, audit=audit)
        finally:
            speech.close()
            speech = None
    mode = "typed input, voice output" if speech else "text mode"
    print(f"{config.assistant_name}: ready ({mode}). Type /quit to exit or /stop to stop speech.")
    try:
        while True:
            try:
                text = input("You: ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if text.lower() in ("/quit", "/exit"):
                break
            if not text:
                continue
            if speech:
                speech.stop()
            if text.lower() == "/stop":
                continue
            if speech:
                buffer = SentenceBuffer()
                streamed = []

                def on_text(chunk: str) -> None:
                    streamed.append(chunk)
                    for sentence in buffer.feed(chunk):
                        speech.enqueue(sentence)

                reply = agent.reply(text, on_text=on_text)
                if streamed:
                    for sentence in buffer.finish():
                        speech.enqueue(sentence)
                else:
                    speech.speak(reply, tamil_status=contains_tamil(text))
            else:
                reply = agent.reply(text)
            print(f"{config.assistant_name}: {reply}")
    finally:
        if speech:
            speech.close()


if __name__ == "__main__":
    main()
