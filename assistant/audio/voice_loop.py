"""Explicit push-to-talk session; the microphone is closed between requests."""

import logging
import msvcrt
import sys
from threading import Event, Lock
from time import perf_counter

import keyboard
import sounddevice as sd

from assistant.audio.mic import Microphone
from assistant.audio.stt import SpeechRecognizer
from assistant.audio.tts import SentenceBuffer, SpeechQueue, contains_tamil
from assistant.config import Config
from assistant.core.agent import Agent

logger = logging.getLogger("clem")


class VoiceControls:
    """Hotkey callbacks only signal events and invalidate playback, never run tools."""

    def __init__(self, speech: SpeechQueue):
        self.speech = speech
        self.trigger = Event()
        self.shutdown = Event()
        self.interrupted = Event()
        self.recording = Event()
        self.confirm_close = None
        self._lock = Lock()

    def activate(self) -> None:
        with self._lock:
            if self.shutdown.is_set() or self.recording.is_set():
                return
            self.speech.stop()
            self.interrupted.set()
            self.trigger.set()
            logger.info("Voice activation received")

    def emergency_stop(self) -> None:
        with self._lock:
            self.shutdown.set()
            self.interrupted.set()
            self.speech.stop()
            self.trigger.set()

    def begin_recording(self) -> bool:
        with self._lock:
            if self.shutdown.is_set():
                return False
            self.trigger.clear()
            self.interrupted.clear()
            self.recording.set()
            return True

    def cancelled(self) -> bool:
        return self.shutdown.is_set() or self.interrupted.is_set()


def run_voice_loop(config: Config, agent: Agent, speech: SpeechQueue, controls: VoiceControls) -> None:
    """Wait for explicit activation, then optionally continue the conversation."""
    sd.check_input_settings(device=config.audio.input_device, channels=1, dtype="float32", samplerate=config.audio.sample_rate)
    microphone = Microphone(config.audio)
    recognizer = SpeechRecognizer(config.stt)
    tamil_turn = False

    def confirm_close(name: str) -> bool:
        if controls.cancelled():
            return False
        question = f"{name} செயலியை மூடலாமா?" if tamil_turn else f"Should I close {name}?"
        print(question, flush=True)
        speech.speak(question)
        speech.wait()
        deadline = perf_counter() + config.security.confirmation_timeout_seconds

        def expired() -> bool:
            return controls.cancelled() or perf_counter() >= deadline

        if expired():
            return False
        print("Listening for confirmation. Say yes or no.", flush=True)
        answer = microphone.record(expired)
        if answer is None or expired():
            return False
        heard = recognizer.transcribe(answer.samples, language_hint="ta" if tamil_turn else "en")
        return not expired() and heard.strip().casefold().rstrip(".!?") in {"yes", "ஆம்", "ஆமாம்"}

    controls.confirm_close = confirm_close
    handles = []
    try:
        handles.append(keyboard.add_hotkey(config.audio.push_to_talk, controls.activate, trigger_on_release=False))
        handles.append(keyboard.add_hotkey(config.security.emergency_hotkey, controls.emergency_stop))
        logger.info("Voice input ready")
        print(f"{config.assistant_name}: ready (voice mode). Press {config.audio.push_to_talk} or Enter in this console, then speak. Press {config.security.emergency_hotkey} to stop and exit.", flush=True)
        active_session = False
        while not controls.shutdown.is_set():
            if not active_session and sys.stdin.isatty() and msvcrt.kbhit():
                char = msvcrt.getwch()
                if char == "\r":
                    controls.activate()
                elif char == "\x1b":
                    controls.emergency_stop()
                elif char in ("\x00", "\xe0"):
                    msvcrt.getwch()
            if not active_session and not controls.trigger.wait(timeout=0.1):
                continue
            if not controls.begin_recording():
                break
            active_session = config.audio.continuous_conversation
            print("Listening...", flush=True)
            try:
                recording = microphone.record(controls.cancelled)
            finally:
                controls.recording.clear()
            if recording is None or controls.cancelled():
                if not controls.cancelled():
                    active_session = False
                    print("Conversation paused. Press F8 or Enter to resume.", flush=True)
                    logger.info("Voice capture ended without detected speech")
                continue
            logger.info("End of speech detected; capture completed in %.3fs", perf_counter() - recording.ended_at)
            text = recognizer.transcribe(recording.samples)
            logger.info("End of speech to transcript ready: %.3fs", perf_counter() - recording.ended_at)
            if not text or controls.cancelled():
                if not controls.cancelled():
                    print("Please repeat in English or Tamil.", flush=True)
                continue
            print(f"You: {text}", flush=True)
            tamil_turn = contains_tamil(text)
            if text.casefold().strip(" .!?") in {"stop", "stop listening", "we'll stop", "we’ll stop"}:
                active_session = False
                print("Conversation paused. Press F8 or Enter to resume.", flush=True)
                continue
            buffer = SentenceBuffer()
            streamed = False
            first = True

            def enqueue(sentence: str) -> None:
                nonlocal first
                if not controls.cancelled():
                    speech.enqueue(sentence, origin=recording.ended_at if first else None)
                    first = False

            def on_text(chunk: str) -> None:
                nonlocal streamed
                streamed = True
                for sentence in buffer.feed(chunk):
                    enqueue(sentence)

            reply = agent.reply(text, on_text=on_text, cancelled=controls.cancelled)
            if controls.cancelled():
                speech.stop()
                continue
            print(f"{config.assistant_name}: {reply}", flush=True)
            if streamed:
                for sentence in buffer.finish():
                    enqueue(sentence)
            else:
                speech.speak(reply, origin=recording.ended_at, tamil_status=contains_tamil(text))
            if active_session:
                # Do not reopen the microphone while Clem's own voice is playing.
                speech.wait()
    finally:
        controls.emergency_stop()
        for handle in handles:
            keyboard.remove_hotkey(handle)
