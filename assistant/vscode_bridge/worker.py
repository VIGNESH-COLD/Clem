"""Trusted entry point started by VS Code in a dedicated process task terminal."""
import os
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from assistant.tools.code_executor import run_source

if __name__ == "__main__":
    source, exchange = sys.argv[1:]
    directory = Path(exchange)
    result = run_source(source, cancelled=lambda: not directory.is_dir())
    if result.startswith("Error:"):
        print(result, file=sys.stderr, flush=True)
    else:
        for process in json.loads(result):
            print(process["stdout"], end="", flush=True)
            print(process["stderr"], end="", file=sys.stderr, flush=True)
    if not directory.is_dir():
        sys.exit(1)
    pending = directory / "output.tmp"
    pending.write_text(result, encoding="utf-8")
    os.replace(pending, directory / "output")
    sys.exit(int(result.startswith("Error:")))
