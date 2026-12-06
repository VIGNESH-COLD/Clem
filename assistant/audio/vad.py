"""CPU Silero voice activity detection."""

import numpy as np
import torch
from silero_vad import load_silero_vad


class VoiceActivityDetector:
    FRAME_SAMPLES = 512  # Silero's 32 ms frame at 16 kHz.

    def __init__(self, threshold: float):
        self.threshold = threshold
        self.model = load_silero_vad(onnx=True)

    def reset(self) -> None:
        self.model.reset_states()

    def is_speech(self, frame: np.ndarray) -> bool:
        with torch.inference_mode():
            score = self.model(torch.from_numpy(frame), 16000).item()
        return score >= self.threshold
