from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from assistant.config import LLM_MODEL, PROJECT_ROOT, load_config


def test_default_config():
    config = load_config()
    assert config.assistant_name == "Clem"
    assert config.llm.model == LLM_MODEL
    assert config.llm.planner_model == LLM_MODEL
    assert config.llm.num_ctx == 4096
    assert config.stt.language == "auto"
    assert config.security.log_retention_days == 30
    assert config.paths.logs == PROJECT_ROOT / "data" / "logs"


def test_invalid_llm_model_rejected(tmp_path: Path):
    raw = yaml.safe_load((PROJECT_ROOT / "config.yaml").read_text(encoding="utf-8"))
    raw["llm"]["model"] = "qwen2.5:3b"
    path = tmp_path / "invalid_model.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(ValidationError):
        load_config(path)


def test_invalid_context(tmp_path: Path):
    raw = yaml.safe_load((PROJECT_ROOT / "config.yaml").read_text(encoding="utf-8"))
    raw["llm"]["num_ctx"] = 0
    path = tmp_path / "invalid.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(ValidationError):
        load_config(path)
