# hero-assistant — Clem

Local Windows voice assistant. Phase 2 adds security checks and audit logging to the text conversation loop. Desktop actions and voice are not implemented yet.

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

Ask `What time is it?` or `Echo hello`. Type `/quit` to leave. The loop is capped at six model rounds and logs tool names and outcome without recording input text.

Run the offline tests with `.\.venv\Scripts\python.exe -m pytest -q`.

Live acceptance requires an accessible local Ollama server. Ask for the current time, verify the response against your system clock, and check `data/logs/clem.log` for a successful `get_time` call.

## Phase 2: security layer

- `assistant/security/policy.py` restricts app names and resolves paths against configured user folders and the project, rejecting denied names, traversal, remote paths and resolved escapes.
- `assistant/security/confirm.py` requires a fresh typed `yes` for each confirmation-required action, with a 10-second timeout. Noninteractive input is refused. Voice confirmation comes later.
- `assistant/security/audit.py` appends JSON lines to `data/logs/audit.jsonl`. Argument values are redacted. Each attempted call has an outcome; authorized calls additionally have a pre-execution record with the same call ID.
- Register future path-bearing or app-bearing tools with explicit `path_args` or `app_args` metadata so policy runs at the registry boundary. Blocked tools are never exposed to the model. Only harmless example tools are registered in this phase.

```powershell
.\.venv\Scripts\python.exe -m pytest -q -rs
```

If Windows lacks symlink creation privileges, the real symlink escape test is skipped; run the same suite in an environment with symlink creation enabled to complete that acceptance check. A separate simulated resolved-path escape test checks the containment rule regardless.
