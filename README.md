# hero-assistant — Clem

Local Windows voice assistant. Phase 5 adds explicitly triggered microphone input, local transcription, and voice replies.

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

The Ollama list must include the configured LLM (currently `qwen2.5:3b`) and `nomic-embed-text`. To check GPU use, load the local model with `ollama run qwen2.5:3b`, send a short prompt, then run in a second terminal:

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

## Phase 3: application and file tools

```powershell
.\.venv\Scripts\python.exe main.py --text
```

Try these requests:

- `Open Notepad.`
- `Open my Downloads folder.` (type `yes` when prompted)
- `Find my resume PDF and open it.` (confirm the selected path)
- `List my running apps.`
- `Open command prompt.` (should be refused)

Supported file tools: `find_files`, `list_folder`, `read_text_file`, `open_file`, `move_file`, `delete_file`. Searches are limited to 20 visible results and a five-second traversal budget. Open, move, recycle, app close and website opening require confirmation. Opening executable/script/shortcut files is refused. Move only handles single files and never overwrites an existing destination; delete uses the Recycle Bin. Test move/delete only on disposable files.

App opening uses the configured allowlist. Close requests are graceful and limited to windows associated with processes started by Clem; shell-owned or reused app windows may need to be closed manually. Website opening accepts public HTTP(S) addresses, rejects explicit local/ambiguous addresses, and does not fetch content. Browser DNS resolution and navigation are outside Clem's control; the confirmation displays the requested URL before opening.

The tool tests mock app and browser opening as well as Recycle Bin calls; run the interactive examples above to test actual Windows integration.

Exact commands such as `Open Notepad` bypass Ollama while still using the security registry. General requests use the LLM. `data/logs/clem.log` reports direct action and LLM-round timings.

On startup, Clem checks the explicit `app_candidates` list in `config.yaml` and enables only candidates whose configured executable exists. The setup script reports detected apps as well. Type `List available apps` to see the supported names without waiting for the LLM. `app_aliases` lets common names such as `Visual Studio Code` resolve to `vs code`. Unknown apps remain blocked; to add another trusted app, explicitly add its absolute executable path to `apps` or its known install locations to `app_candidates`.

For deterministic file opening, use `find <filename> in Downloads and open it` (also Documents or Desktop). Clem searches actual filenames, then prompts for confirmation if exactly one match exists. It reports missing or ambiguous matches rather than inventing a path.

`Open Downloads`, `Open my Documents folder` and `Open Desktop` use the same confirmed file-opening tool directly, without LLM inference.

## Phase 4: speech output

Test the local Piper voice directly:

```powershell
.\.venv\Scripts\python.exe -m assistant.audio.tts "Hello, I am ready."
```

Start Clem with typed input and spoken replies:

```powershell
.\.venv\Scripts\python.exe main.py
```

Type `/stop` to stop speech, or enter another command to cancel the current playback. `--text` disables speech completely. Voice, playback speed, output device and audio-block size are configurable under `tts` in `config.yaml`. Use `python -m sounddevice` to inspect audio device IDs.

Piper runs on CPU, and a background queue plays sentences in order. Explicit explanation requests and tool-free final rounds stream sentence by sentence; tool-capable rounds wait until their results are known before speaking. Audio is not written to disk. On the installed voice, the direct CLI smoke test submitted its first audio block in 0.342 seconds (queue-to-output submission, excluding initial model load); actual audible latency depends on the Windows audio device. Check `data/logs/clem.log` for timings and playback errors.

## Phase 5: push-to-talk voice input

```powershell
.\.venv\Scripts\python.exe main.py --voice
```

Wait for the ready message, then press **F8** (or **Enter** in the Clem console) and say `Open Notepad`. About 700 ms of silence ends recording; the transcript is printed and Clem acts through the same secured registry. In continuous conversation mode, Clem listens again after each spoken reply until five seconds without speech, then pauses until another keypress. Set `audio.continuous_conversation: false` for one keypress per utterance. Press F8 during playback to interrupt. **Esc** stops speech, cancels pending tool calls, and exits voice mode. Already completed actions cannot be undone by interruption.

Microphone recording occurs only after an explicit hotkey and stays in memory. Confirmation-required actions still require typed `yes` at the console. `main.py` retains typed input with spoken replies, and `main.py --text` is text-only. If a microphone or local speech model is unavailable, Clem falls back to typed input.

The installed cached `base` Whisper model runs on CPU with int8 and four threads. Runtime loading is local-only; `scripts/setup.ps1` prepares the configured model on a fresh installation. The model, language, microphone, hotkey, silence threshold, and capture limits are configurable in `config.yaml`.

Initial smoke measurements: synthetic Piper speech `Open Notepad` was correctly transcribed in 1.252 seconds (excluding model loading and microphone capture). Live utterance latency is logged as `End of speech to transcript ready` and `End of speech to first audio submission`; verify those values using a real spoken command before completing Phase 5 acceptance.

The voice mode now warms Qwen 2.5 3B before the ready message and keeps it loaded for 30 minutes. Change `llm.model` back to `qwen2.5:7b` if accuracy degrades. The log separates Ollama model load, prompt processing and generation latency, so cold and warm requests can be compared.

Speech recognition now prefers multilingual Whisper `small` for improved accuracy. Prepare its model files once in PowerShell (an internet connection is needed only for the download):

```powershell
.\.venv\Scripts\python.exe -c "from faster_whisper import WhisperModel; WhisperModel('small', device='cpu', compute_type='int8', cpu_threads=4, download_root='models/whisper'); print('Whisper small ready')"
```

Restart voice mode afterward. If `small` is not yet cached, Clem explicitly warns and uses the existing `base` model. `STT model loaded: small` in the log confirms that the requested model is active.

### English and Tamil voice

Whisper automatically detects the utterance language (`stt.language: auto`). Use `en` or `ta` in the configuration to force English or Tamil if automatic detection has difficulty with short speech. The LLM is prompted to reply in the user's language; replies containing Tamil script use a separate local Tamil Piper voice.

Download the Tamil voice once:

```powershell
.\.venv\Scripts\python.exe -m piper_tts.download_voices --download-dir models ta_IN-google-medium
```

Restart Clem and try speaking Tamil or English. Tamil replies are displayed as text if the Tamil voice is missing. The voice selection stays local and does not use an online speech service.
