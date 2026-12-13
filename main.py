"""Phase 5 typed or push-to-talk input with local voice output."""

import argparse
import sys
from contextlib import contextmanager
from time import perf_counter

from assistant.config import load_config
from assistant.logging_setup import configure_logging
from assistant.core.agent import Agent
from assistant.core.llm import OllamaLLM
from assistant.core.ollama_service import ensure_ollama
from assistant.core.memory import Memory, register_memory_tools
from assistant.core.reminders import Reminders
from assistant.tools import examples
from assistant.tools.browser_controller import register_browser_tools
from assistant.tools.diagnostics import register_diagnostics, environment_report
from assistant.tools.code_executor import register_code_tools
from assistant.tools.terminal_manager import register_terminal_tools
from assistant.tools.apps import register_app_tools
from assistant.tools.files import register_file_tools
from assistant.tools.web import register_web_tools
from assistant.tools.desktop import register_desktop_tools
from assistant.tools.registry import registry
from assistant.security.policy import Policy
from assistant.security.confirm import TextConfirmation
from assistant.security.audit import AuditLog


@contextmanager
def startup_stage(logger, name):
    start = perf_counter()
    logger.info("Startup stage %s started", name)
    try:
        yield
    except BaseException:
        logger.exception("Startup stage %s failed after %.3fs", name, perf_counter() - start)
        raise
    logger.info("Startup stage %s completed in %.3fs", name, perf_counter() - start)


def main() -> None:
    parser = argparse.ArgumentParser(description="Clem local desktop assistant")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--text", action="store_true", help="No audio")
    modes.add_argument("--voice", action="store_true", help="Push-to-talk microphone input and spoken output")
    modes.add_argument("--gui", action="store_true", help="Desktop chat with approval and stop controls")
    modes.add_argument("--diagnostics", action="store_true", help="Report environment availability")
    args = parser.parse_args()
    config = load_config()
    if args.diagnostics:
        import json
        print(json.dumps(environment_report(Policy(config)), indent=2))
        return
    logger = configure_logging(config)
    previous_hook = sys.excepthook
    def log_unhandled(exc_type, exc_value, exc_traceback):
        logger.critical("Unhandled Clem exception", exc_info=(exc_type, exc_value, exc_traceback))
        previous_hook(exc_type, exc_value, exc_traceback)
    sys.excepthook = log_unhandled
    logger.info("Clem started")
    print("Checking local Ollama server...", flush=True)
    with startup_stage(logger, "ollama"):
        ollama_available = ensure_ollama(config.llm.host, config.paths.logs / "ollama.log")
    if ollama_available:
        logger.info("Local Ollama server ready")
    else:
        logger.warning("Local Ollama startup unavailable")
        print("Ollama could not start. Check that it is installed and see data/logs/ollama.log. Direct commands remain available.", flush=True)
    with startup_stage(logger, "security policy"):
        policy = Policy(config)
    confirmation = TextConfirmation(config.security.confirmation_timeout_seconds)
    audit = AuditLog(config.paths.logs / "audit.jsonl")
    registry.configure_security(policy=policy, confirm=confirmation, audit=audit)
    llm = OllamaLLM(config.llm)
    with startup_stage(logger, "tool registration"):
        register_app_tools(registry, policy, llm.client, config.vision_model)
        register_diagnostics(registry, policy)
        register_file_tools(registry, policy, config.file_tools)
        register_browser_tools(registry)
        register_code_tools(registry)
        register_terminal_tools(registry)
        register_web_tools(registry)
        register_desktop_tools(registry, llm.client, config.vision_model)
    memory = Memory(config.paths.data / "memory.sqlite3")
    register_memory_tools(registry, memory)
    reminders = Reminders(config.paths.data / "reminders.sqlite3")
    agent = Agent(llm, registry, config.llm.max_tool_iterations, memory=memory, route_intent=True, reminders=reminders)
    speech = None
    if not args.text:
        try:
            with startup_stage(logger, "speech initialization"):
                from assistant.audio.tts import SpeechQueue, SentenceBuffer, contains_tamil
                speech = SpeechQueue(config.tts, config.paths.models)
        except Exception as error:
            logger.exception("Voice startup failed")
            print("Voice output unavailable; continuing in text mode.")
    if args.gui:
        try:
            from assistant.ui.gui import run_gui
            with startup_stage(logger, "GUI initialization and mainloop"):
                run_gui(agent, name=config.assistant_name, confirmation_timeout=config.security.confirmation_timeout_seconds, speech=speech, emergency_hotkey=config.security.emergency_hotkey, config=config, startup_error=None if ollama_available else "Local Ollama is unavailable. Direct commands remain available; see data/logs/clem.log.")
        finally:
            if speech:
                speech.close()
        return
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
                if name == "close_app":
                    return bool(controls.confirm_close and controls.confirm_close(arguments["name"]))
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
    from threading import Event
    stopped = Event()
    handle = None
    try:
        import keyboard
        def emergency():
            stopped.set()
            agent.pending_desktop_plan = None
            if speech:
                speech.stop()
        handle = keyboard.add_hotkey(config.security.emergency_hotkey, emergency)
    except Exception:
        logger.warning("Emergency hotkey unavailable")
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
                agent.pending_desktop_plan = None
                continue
            stopped.clear()
            if speech:
                buffer = SentenceBuffer()
                streamed = []

                def on_text(chunk: str) -> None:
                    if stopped.is_set():
                        return
                    streamed.append(chunk)
                    for sentence in buffer.feed(chunk):
                        speech.enqueue(sentence)

                reply = agent.reply(text, on_text=on_text, cancelled=stopped.is_set)
                if stopped.is_set():
                    speech.stop()
                elif streamed:
                    for sentence in buffer.finish():
                        speech.enqueue(sentence)
                else:
                    speech.speak(reply, tamil_status=contains_tamil(text))
            else:
                reply = agent.reply(text, cancelled=stopped.is_set)
            print(f"{config.assistant_name}: {reply}")
    finally:
        if handle is not None:
            keyboard.remove_hotkey(handle)
        if speech:
            speech.close()


if __name__ == "__main__":
    main()
