"""Start the local Ollama server when needed, without a second console."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from urllib.request import build_opener, ProxyHandler


def ollama_ready(host: str) -> bool:
    if host != "http://127.0.0.1:11434":
        return False
    try:
        # Local health checks must not be forwarded to a system proxy.
        with build_opener(ProxyHandler({})).open(host + "/api/version", timeout=1) as response:
            payload = json.loads(response.read(4096))
        return isinstance(payload.get("version"), str)
    except (OSError, ValueError, AttributeError):
        return False


def ensure_ollama(host: str, log_path: Path, timeout: float = 20) -> bool:
    """Reuse an existing server or launch one; return once its API is ready."""
    if host != "http://127.0.0.1:11434":
        return False
    if ollama_ready(host):
        return True
    executable = shutil.which("ollama")
    if not executable and os.environ.get("LOCALAPPDATA"):
        candidate = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Ollama" / "ollama.exe"
        if candidate.is_file():
            executable = str(candidate)
    if not executable:
        return False
    env = dict(os.environ, OLLAMA_HOST=host)
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("ab") as log:
            process = subprocess.Popen([executable, "serve"], stdin=subprocess.DEVNULL,
                                       stdout=log, stderr=subprocess.STDOUT, shell=False,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), env=env)
    except OSError:
        return False
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if ollama_ready(host):
            return True
        if process.poll() is not None:
            # Another instance may have won the startup race.
            return ollama_ready(host)
        time.sleep(0.25)
    return ollama_ready(host)
