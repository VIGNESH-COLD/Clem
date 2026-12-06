"""Explicitly triggered microphone capture; audio stays in memory."""

from collections import deque
from dataclasses import dataclass
from time import perf_counter
from typing import Callable

import numpy as np
import sounddevice as sd

from assistant.audio.vad import VoiceActivityDetector
from assistant.config import Audio


@dataclass(frozen=True)
class Recording:
    samples: np.ndarray
    ended_at: float


class Microphone:
    def __init__(self, settings: Audio, vad: VoiceActivityDetector | None = None):
        self.settings = settings
        self.vad = vad or VoiceActivityDetector(settings.vad_threshold)

    def record(self, cancelled: Callable[[], bool] = lambda: False) -> Recording | None:
        """Record until silence, no speech timeout, cancellation, or 30-second cap."""
        self.vad.reset()
        frame_size = VoiceActivityDetector.FRAME_SAMPLES
        frame_seconds = frame_size / self.settings.sample_rate
        max_frames = int(self.settings.max_recording_seconds / frame_seconds)
        silence_frames = max(1, round(self.settings.silence_ms / 1000 / frame_seconds))
        initial_frames = max(1, round(self.settings.start_timeout_seconds / frame_seconds))
        preroll = deque(maxlen=max(1, round(self.settings.preroll_ms / 1000 / frame_seconds)))
        frames: list[np.ndarray] = []
        last_speech: float | None = None
        quiet = 0
        with sd.InputStream(samplerate=self.settings.sample_rate, channels=1, dtype="float32", blocksize=frame_size, device=self.settings.input_device) as stream:
            for index in range(max_frames):
                if cancelled():
                    return None
                data, _ = stream.read(frame_size)
                frame = np.ascontiguousarray(data[:, 0])
                speaking = self.vad.is_speech(frame)
                if speaking:
                    if last_speech is None:
                        frames.extend(preroll)
                    last_speech = perf_counter()
                    quiet = 0
                elif last_speech is None:
                    preroll.append(frame)
                    if index + 1 >= initial_frames:
                        return None
                    continue
                else:
                    quiet += 1
                frames.append(frame)
                if quiet >= silence_frames:
                    break
        if cancelled() or last_speech is None or not frames:
            return None
        return Recording(np.concatenate(frames), last_speech)
