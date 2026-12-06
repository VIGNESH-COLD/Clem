"""Report whether the configured local Ollama model is GPU-resident."""

import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from assistant.config import load_config


def gpu_percentage(row: str) -> int:
    """Parse Ollama's GPU-only or mixed CPU/GPU processor column."""
    mixed = re.search(r"\b\d+%\s*/\s*(\d+)%\s+CPU/GPU\b", row)
    if mixed:
        return int(mixed.group(1))
    gpu = re.search(r"\b(\d+)%\s+GPU\b", row)
    return int(gpu.group(1)) if gpu else 0


def main() -> int:
    config = load_config()
    try:
        result = subprocess.run(["ollama", "ps"], capture_output=True, text=True, timeout=15, check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"Cannot query Ollama: {exc}")
        return 1
    print(result.stdout.strip())
    for row in result.stdout.splitlines()[1:]:
        fields = row.split()
        if fields and fields[0] == config.llm.model:
            percentage = gpu_percentage(row)
            if percentage > 0:
                print(f"GPU use confirmed: {percentage}% GPU, {100 - percentage}% CPU.")
                return 0
            print("GPU use not confirmed.")
            return 1
    print(f"Model {config.llm.model} is not loaded. Load it locally first, then retry.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
