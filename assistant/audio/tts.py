"""Local CPU Piper synthesis and cancellable sentence playback."""

import argparse
from datetime import date
import logging
from pathlib import Path
from queue import Queue
import re
from threading import Lock, Thread
from time import perf_counter
from typing import Callable

import sounddevice as sd
from piper_tts import PiperVoice
from piper_tts.config import SynthesisConfig

from assistant.config import TTS, load_config
from assistant.logging_setup import configure_logging

logger = logging.getLogger("clem")


def contains_tamil(text: str) -> bool:
    return any("\u0b80" <= char <= "\u0bff" for char in text)


def clean_for_speech(text: str) -> str:
    """Remove code and URLs; keep human-readable Markdown labels."""
    text = re.sub(r"```.*?(?:```|$)", " ", text, flags=re.S)
    text = re.sub(r"`[^`]*`", " ", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://[^\s<>]+|www\.[^\s<>]+", " ", text, flags=re.I)
    text = re.sub(r"(?m)^\s*(?:#{1,6}|[-*+]|\d+\.)\s+", "", text)
    text = re.sub(r"[*_~#|]", "", text)

    def spoken_date(match: re.Match) -> str:
        try:
            value = date.fromisoformat(match[0])
            return f"{value.strftime('%B')} {value.day}, {value.year}"
        except ValueError:
            return match[0]

    text = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", spoken_date, text)
    return " ".join(text.split())


class SentenceBuffer:
    """Emit complete sentences from partial model text, keeping fenced code intact."""

    def __init__(self):
        self.buffer = ""

    def feed(self, text: str) -> list[str]:
        self.buffer += text
        sentences = []
        while True:
            boundary = next((match for match in re.finditer(r"[.!?](?:[\"']?)(?=\s)", self.buffer) if self.buffer[:match.end()].count("```") % 2 == 0), None)
            if boundary is None:
                break
            sentence = clean_for_speech(self.buffer[:boundary.end()])
            self.buffer = self.buffer[boundary.end():]
            if sentence:
                sentences.append(sentence)
        return sentences

    def finish(self) -> list[str]:
        sentence, self.buffer = clean_for_speech(self.buffer), ""
        return [sentence] if sentence else []


class SpeechQueue:
    def __init__(self, settings: TTS, models: Path, *, voice=None, tamil_voice=None, player: Callable | None = None):
        self.settings = settings
        self.voice = voice if voice is not None else PiperVoice.load(models / f"{settings.voice}.onnx", use_cuda=False)
        self.tamil_voice = tamil_voice
        if voice is None and self.tamil_voice is None and settings.tamil_voice:
            tamil_path = models / f"{settings.tamil_voice}.onnx"
            if tamil_path.is_file() and tamil_path.with_suffix(".onnx.json").is_file():
                try:
                    self.tamil_voice = PiperVoice.load(tamil_path, use_cuda=False)
                    logger.info("Tamil TTS voice loaded: %s", settings.tamil_voice)
                except Exception as error:
                    logger.warning("Tamil voice unavailable: %s", type(error).__name__)
            else:
                logger.info("Tamil voice not installed; Tamil replies remain text-only")
        self._player = player or self._play
        self._queue: Queue = Queue()
        self._lock = Lock()
        self._generation = 0
        self._closed = False
        self._error: str | None = None
        self._worker = Thread(target=self._run, name="clem-speech", daemon=True)
        self._worker.start()

    @property
    def error(self) -> str | None:
        return self._error

    def enqueue(self, sentence: str, *, origin: float | None = None) -> None:
        sentence = clean_for_speech(sentence)
        with self._lock:
            if sentence and not self._closed:
                self._queue.put((self._generation, sentence, perf_counter(), origin))

    def speak(self, text: str, *, origin: float | None = None, tamil_status: bool = False) -> None:
        # Direct commands bypass the language model and return fixed English status messages.
        opened = re.fullmatch(r"Opened ([\w -]+)\.", text)
        if tamil_status and opened:
            text = f"{opened.group(1)} திறக்கப்பட்டது."
        text = {
            "Opened the requested item.": "நீங்கள் கேட்ட கோப்பு அல்லது கோப்புறை திறக்கப்பட்டது.",
            "Error: action not confirmed.": "நீங்கள் உறுதி செய்யாததால் செயல் ரத்து செய்யப்பட்டது.",
            "Request cancelled.": "கோரிக்கை ரத்து செய்யப்பட்டது.",
        }.get(text, text) if tamil_status else text
        buffer = SentenceBuffer()
        for index, sentence in enumerate(buffer.feed(text) + buffer.finish()):
            self.enqueue(sentence, origin=origin if index == 0 else None)

    def _cancelled(self, generation: int) -> bool:
        with self._lock:
            return self._closed or generation != self._generation

    def _play(self, chunk, cancelled: Callable[[], bool], on_start: Callable[[], None]) -> None:
        if cancelled():
            return
        with sd.OutputStream(samplerate=chunk.sample_rate, channels=1, dtype="float32", device=self.settings.output_device, latency="low") as stream:
            audio = chunk.audio_float_array
            for index in range(0, len(audio), self.settings.playback_block_frames):
                if cancelled():
                    stream.abort()
                    return
                stream.write(audio[index:index + self.settings.playback_block_frames].reshape(-1, 1))
                if index == 0:
                    on_start()

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is None:
                    return
                generation, sentence, queued_at, origin = item
                if self._cancelled(generation):
                    continue
                started = False

                def first_audio() -> None:
                    nonlocal started
                    if not started:
                        started = True
                        logger.info("TTS first audio submitted in %.3fs", perf_counter() - queued_at)
                        if origin is not None:
                            logger.info("End of speech to first audio submission: %.3fs", perf_counter() - origin)

                tamil = contains_tamil(sentence)
                selected_voice = self.tamil_voice if tamil else self.voice
                if selected_voice is None:
                    print("Tamil voice not installed; see the Tamil text reply.", flush=True)
                    continue
                synthesis = SynthesisConfig(length_scale=1 / self.settings.speed, speaker_id=self.settings.tamil_speaker_id if tamil else None)
                for chunk in selected_voice.synthesize(sentence, syn_config=synthesis):
                    if self._cancelled(generation):
                        break
                    self._player(chunk, lambda: self._cancelled(generation), first_audio)
            except Exception as error:
                self._error = type(error).__name__
                logger.error("TTS playback failed: %s", self._error)
            finally:
                self._queue.task_done()

    def stop(self) -> None:
        """Invalidate queued and active speech; playback checks every audio block."""
        with self._lock:
            self._generation += 1

    def wait(self) -> None:
        self._queue.join()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._queue.put(None)
        self._worker.join()


def main() -> None:
    parser = argparse.ArgumentParser(description="Speak a sentence with local Piper")
    parser.add_argument("text", nargs="+", help="Text to speak")
    args = parser.parse_args()
    config = load_config()
    configure_logging(config)
    speech = SpeechQueue(config.tts, config.paths.models)
    try:
        speech.speak(" ".join(args.text))
        speech.wait()
        if speech.error:
            raise SystemExit(f"Speech playback failed: {speech.error}")
    finally:
        speech.close()


if __name__ == "__main__":
    main()
