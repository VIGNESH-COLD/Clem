"""Validated configuration for Clem."""

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LLM_MODEL = "qwen2.5:7b-instruct-q3_K_S"


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LLM(Settings):
    model: Literal["qwen2.5:7b-instruct-q3_K_S"] = LLM_MODEL
    planner_model: Literal["qwen2.5:7b-instruct-q3_K_S"] = LLM_MODEL
    host: Literal["http://127.0.0.1:11434"]
    num_ctx: int = Field(ge=1024, le=8192)
    temperature: float = Field(ge=0, le=2)
    keep_alive: str
    max_tool_iterations: int = Field(default=6, ge=1, le=6)
    warm_on_voice_start: bool = True


class STT(Settings):
    model: str
    language: Literal["auto", "en", "ta"]
    device: Literal["cpu"]
    compute_type: Literal["int8"]
    beam_size: int = Field(ge=1)
    cpu_threads: int = Field(default=4, ge=1, le=12)
    min_transcript_chars: int = Field(default=3, ge=1)


class TTS(Settings):
    voice: str
    tamil_voice: str | None = None
    tamil_speaker_id: int = Field(default=0, ge=0)
    speed: float = Field(gt=0)
    output_device: str | int | None
    playback_block_frames: int = Field(default=1024, ge=128, le=4096)


class Audio(Settings):
    sample_rate: Literal[16000]
    silence_ms: int = Field(gt=0)
    max_recording_seconds: int = Field(gt=0, le=30)
    input_device: str | int | None
    push_to_talk: str
    vad_threshold: float = Field(default=0.5, gt=0, lt=1)
    start_timeout_seconds: float = Field(default=5, gt=0, le=30)
    preroll_ms: int = Field(default=300, ge=0, le=1000)
    continuous_conversation: bool = True


class Wakeword(Settings):
    enabled: bool
    threshold: float = Field(ge=0, le=1)
    phrase: str = Field(default="hey clem", min_length=3, max_length=80)


class Security(Settings):
    confirmation_timeout_seconds: int = Field(gt=0)
    emergency_hotkey: str
    website_allowlist: list[str]
    log_retention_days: int = Field(gt=0)
    denied_path_components: list[str] = Field(default_factory=list)
    denied_file_patterns: list[str] = Field(default_factory=list)


class Paths(Settings):
    data: Path
    models: Path
    logs: Path
    known_folders: list[Literal["Documents", "Downloads", "Desktop", "Pictures"]]


class RAG(Settings):
    embedding_model: str
    chunk_tokens: int = Field(gt=0)
    overlap_tokens: int = Field(ge=0)
    top_k: int = Field(gt=0)


class Debug(Settings):
    save_audio: bool


class FileTools(Settings):
    max_results: int = Field(default=20, ge=1, le=20)
    search_timeout_seconds: float = Field(default=5, gt=0, le=5)
    max_read_chars: int = Field(default=6000, ge=1, le=6000)
    text_extensions: list[str] = Field(default_factory=lambda: [".txt", ".md", ".py", ".json", ".csv"])
    open_extensions: list[str] = Field(default_factory=lambda: [".txt", ".pdf", ".docx", ".xlsx", ".pptx", ".png", ".jpg", ".jpeg", ".csv", ".mp3", ".mp4"])


class Config(Settings):
    assistant_name: str
    llm: LLM
    stt: STT
    tts: TTS
    audio: Audio
    wakeword: Wakeword
    security: Security
    paths: Paths
    rag: RAG
    apps: dict[str, str]
    app_candidates: dict[str, list[str]] = Field(default_factory=dict)
    app_aliases: dict[str, str] = Field(default_factory=dict)
    debug: Debug
    file_tools: FileTools = Field(default_factory=FileTools)
    vision_model: str = "moondream"


def load_config(path: Path = PROJECT_ROOT / "config.yaml") -> Config:
    """Read YAML safely and validate all settings."""
    with path.open(encoding="utf-8") as stream:
        config = Config.model_validate(yaml.safe_load(stream))
    if config.rag.overlap_tokens >= config.rag.chunk_tokens:
        raise ValueError("RAG overlap must be smaller than the chunk size")
    for key in ("data", "models", "logs"):
        target = (PROJECT_ROOT / getattr(config.paths, key)).resolve()
        if not target.is_relative_to(PROJECT_ROOT) or target == PROJECT_ROOT:
            raise ValueError(f"paths.{key} must be inside the project")
        setattr(config.paths, key, target)
    return config
