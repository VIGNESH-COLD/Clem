# hero-assistant — Clem

Local Windows voice assistant. Phase 1 adds a text conversation loop with local Ollama and two harmless demonstration tools. Desktop actions and voice are not implemented yet.

## Setup on Windows

Install Python 3.11 and Git, then run Ollama in another terminal (`ollama serve` if not already running). In PowerShell, from this project folder:

```powershell
powershell -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\setup.ps1
```

This installs project dependencies in `.venv`, pulls the two approved models and downloads the Piper voice. It does not install system-wide packages.

## Phase 0 acceptance

```powershell
.\.venv\Scripts\python.exe -c "import assistant.config"
.\.venv\Scripts\python.exe -m pytest -q
ollama list
.\.venv\Scripts\python.exe main.py --text
```

The Ollama list must include `qwen2.5:7b` and `nomic-embed-text`. To check GPU use, load the local model with `ollama run qwen2.5:7b`, send a short prompt, then run in a second terminal:

```powershell
.\.venv\Scripts\python.exe scripts\check_gpu.py
```

GPU confirmation is separate from Phase 1 benchmarking. Configuration lives in `config.yaml`; models and logs are excluded from Git.

## Phase 1: text assistant

With Ollama running and the configured model installed:

```powershell
.\.venv\Scripts\python.exe main.py --text
```

Ask `What time is it?` or `Echo hello`. Type `/quit` to leave. The model can call only the registered safe tools; confirmation-required tools are refused until Phase 2. The loop is capped at six model rounds and logs tool names and outcome without recording input text.

Run the offline tests with `.\.venv\Scripts\python.exe -m pytest -q`.

Live acceptance requires an accessible local Ollama server. Ask for the current time, verify the response against your system clock, and check `data/logs/clem.log` for a successful `get_time` call.
