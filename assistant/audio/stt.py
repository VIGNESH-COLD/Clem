"""Local faster-whisper transcription, CPU int8 only."""

import numpy as np
import logging
from faster_whisper import WhisperModel

from assistant.config import PROJECT_ROOT, STT

logger = logging.getLogger("clem")


class SpeechRecognizer:
    def __init__(self, settings: STT, *, model=None):
        self.settings = settings
        self.model = model if model is not None else self._load_model()

    def _load_model(self):
        options = dict(device="cpu", compute_type="int8", cpu_threads=self.settings.cpu_threads, local_files_only=True)
        for cache in (str(PROJECT_ROOT / "models" / "whisper"), None):
            try:
                model = WhisperModel(self.settings.model, download_root=cache, **options)
                logger.info("STT model loaded: %s", self.settings.model)
                return model
            except Exception:
                continue
        if self.settings.model != "base":
            print(f"Whisper {self.settings.model} is unavailable locally; using cached base until downloaded.", flush=True)
            logger.warning("STT fallback to base: %s unavailable", self.settings.model)
            return WhisperModel("base", **options)
        raise RuntimeError("The configured Whisper model is not cached locally.")

    def transcribe(self, samples: np.ndarray, *, language_hint: str | None = None) -> str:
        if not len(samples):
            return ""
        language = language_hint or (None if self.settings.language.casefold() == "auto" else self.settings.language)
        segments, info = self.model.transcribe(samples, language=language, beam_size=self.settings.beam_size, vad_filter=True, condition_on_previous_text=False)
        if info is not None:
            logger.info("STT detected language: %s", info.language)
            if info.language not in {"en", "ta"}:
                return ""
        transcript = " ".join(segment.text.strip() for segment in segments).strip()
        return transcript if len(transcript) >= self.settings.min_transcript_chars else ""
