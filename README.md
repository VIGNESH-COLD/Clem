# hero-assistant — Clem

Clem is a Windows desktop assistant that takes typed and spoken requests. Start the GUI from the project folder in PowerShell.

```powershell
.\.venv\Scripts\python.exe main.py --gui
```

## What you can do with Clem

Type these requests in the GUI or say them after selecting **Start voice**.

| Operation | Example requests |
| --- | --- |
| Find and open apps | `List available apps`, `List installed apps`, `List running apps`, `Open Notepad` |
| Manage app windows and processes | `Switch to Notepad`, `Maximize Notepad`, `List windows for VS Code`, `Monitor Notepad`, `Close Notepad` |
| Inspect the desktop | `Inspect app Notepad`, `Describe my screen`, `Ask my screen: Which app is visible?` |
| Write in a blank Notepad window | `Type Hello from Clem in Notepad`, `Open File menu in Notepad` |
| Create, find, and read files | `Create a folder named Projects on my Desktop`, `List files in Downloads`, `Find resume.pdf in Downloads and open it`, `Read Desktop/notes.txt` |
| Copy, move, and recycle files | `Copy Desktop/notes.txt to Desktop/notes-copy.txt`, `Move Desktop/notes-copy.txt to Downloads/notes-copy.txt`, `Delete Desktop/old-notes.txt` |
| Generate source and open it in VS Code | `Write a Java addition program to Desktop/Addition.java and open it in VS Code`, `Open my project JavaProjects in VS Code` |
| Compile and run source | `Run Desktop/demo.py`, `Run Desktop/CalculatorProject/Addition.java in the VS Code integrated terminal` |
| Run a multi-step task | `Make a folder called Study on my Desktop and put a file named note.txt inside it containing exactly Revision` |
| Search and interact with web pages | `Search Google for Java tutorials`, `Browser search Spring Boot tutorials`, `Browser read`, `Browser fill Search with Java` |
| Run diagnostics and install Python packages | `Open CMD and show the Python version`, `Check environment`, `Install Flask using pip` |
| Save and recall facts | `Remember that my gym is at 6 pm`, `Recall`, `Forget my gym is at 6 pm` |
| Schedule local reminders | `Remind me to study Java in 10 minutes`, `Remind me to drink water at 18:30`, `List reminders`, `Cancel reminder 1` |

Reminders are stored locally and delivered in the running GUI through the chat, a bell, and a Windows tray notification when available. The GUI must be running when a reminder is due; overdue reminders are delivered when it next starts. Times use the computer's local clock in 24-hour format.

In the GUI, select **Show companion** for a movable small desktop control with Chat, Talk and Stop buttons. Close its window to hide it without quitting Clem. It stays above ordinary windows while visible.

## Roamies-inspired development stages

Roamies is a separate AGPL-3.0 Rust/Tauri and Node application. Clem uses its feature design as a reference without importing its source. Existing Clem capabilities include voice, memory, desktop inspection, app control and tray/background mode. Local persistent reminders and an optional compact companion are the first stages. Later stages are contextual screen guidance, richer interaction and scheduled tasks. Accurate screenshot pointing requires a vision and grounding model; Clem's configured `qwen2.5:7b-instruct-q3_K_S` remains the sole LLM and does not supply Roamies' vision requirement. These later stages are not yet implemented.

New files and folders default to the Desktop. File operations are limited to configured locations, and creation and copying protect existing files from overwrites. Program execution, package installation, and destructive changes require approval. In the GUI, use **Approve** or **Deny** when prompted. **Stop** or **Esc** cancels the active request.

Screen descriptions require the optional local vision model. Browser page reading and interaction require Playwright and a supported browser. Running code requires its language runtime or compiler. Integrated terminal runs also require a working VS Code installation.

### Desktop lifecycle commands

Use `List launched apps` for session launch records, `Monitor Notepad` for
process status, exit code and discoverable child process IDs, or
`List windows for VS Code` for visible/minimized/maximized/focused state.
Use `Open my project JavaProjects in VS Code` to request opening a Desktop
project directory. The VS Code CLI launch request does not verify editor content.
`Inspect integrated terminal` checks for a terminal-labelled UI Automation
control; it does not open a terminal or execute a command in it.

## Environment diagnostics and execution containment

Run `python main.py --diagnostics` from the project virtual environment, or say
`Check environment` in Clem. The report lists runtime versions, executable paths,
Python distributions and PyPI DNS resolution. To install the optional browser
dependency after restoring connectivity, run
`.\.venv\Scripts\python.exe -m pip --isolated install --index-url https://pypi.org/simple playwright`.
Chrome is preferred by the existing browser controller; Chromium can be installed
with `python -m playwright install chromium`.

Source execution now uses a Windows Job Object with a 1 GiB aggregate memory
limit, a timeout, and kill-on-close behavior for child processes. If the job
cannot be assigned, execution fails. This does not restrict filesystem or
network permissions. User approval is still required for program execution.

Local Windows voice assistant. Phase 5 adds explicitly triggered microphone input, local transcription, and voice replies.

## Setup on Windows

Install Python 3.11, Git and Ollama. Clem automatically starts the local Ollama server if needed and reuses it if already running. In PowerShell, from this project folder:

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

The Ollama list must include the configured LLM (`qwen2.5:7b-instruct-q3_K_S`) and `nomic-embed-text`. To check GPU use, load the local model with `ollama run qwen2.5:7b-instruct-q3_K_S`, send a short prompt, then run in a second terminal:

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
- `Open my Downloads folder.`
- `Find my resume PDF and open it.` (confirm the selected path)
- `List my running apps.`
- `Open command prompt.`

Supported file tools: `find_files`, `list_folder`, `read_text_file`, `open_file`, `move_file`, `delete_file`, `delete_folder`. Searches are limited to 20 visible results and a five-second traversal budget. Open, move, recycle, app close and website opening require confirmation where configured. Opening executable/script/shortcut files is refused. Move only handles single files and never overwrites an existing destination. File and folder deletion sends the item to the Recycle Bin; permitted root folders cannot be recycled. Simple `open folder thambi`, `delete thambi` (when it is a folder), and `delete folder thambi` commands target the Desktop folder directly. Test move/delete only on disposable items.

App opening uses the configured allowlist. Close requests are graceful and limited to windows associated with processes started by Clem; shell-owned or reused app windows may need to be closed manually. Website opening accepts public HTTP(S) addresses, rejects explicit local/ambiguous addresses, and does not fetch content. Browser DNS resolution and navigation are outside Clem's control; the confirmation displays the requested URL before opening.

The tool tests mock app and browser opening as well as Recycle Bin calls; run the interactive examples above to test actual Windows integration.

Exact commands such as `Open Notepad` bypass Ollama while still using the security registry. General requests use the LLM. `data/logs/clem.log` reports direct action and LLM-round timings.

On startup, Clem checks the explicit `app_candidates` list in `config.yaml` and enables only candidates whose configured executable exists. The setup script reports detected apps as well. Type `List available apps` to see the supported names without waiting for the LLM. `app_aliases` lets common names such as `Visual Studio Code` resolve to `vs code`. Unknown apps remain blocked; to add another trusted app, explicitly add its absolute executable path to `apps` or its known install locations to `app_candidates`.

For deterministic file opening, use `find <filename> in Downloads and open it` (also Documents or Desktop). Clem searches actual filenames, then prompts for confirmation if exactly one match exists. It reports missing or ambiguous matches rather than inventing a path.

`Open Downloads`, `Open my Documents folder` and `Open Desktop` use the explicit folder-opening route directly, without LLM inference or a separate approval.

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

The voice mode warms the configured `qwen2.5:7b-instruct-q3_K_S` model before the ready message and keeps it loaded for 30 minutes. The log separates Ollama model load, prompt processing and generation latency, so cold and warm requests can be compared.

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

## Web search (Phase 6)

Google News RSS is the first provider for news/headline queries, without an API key. If it fails, Clem falls back to DDGS. General queries use DDGS for automatic summaries. To open normal Google Search directly in your default browser, ask `Search Google for Java Spring Boot`; this explicit command opens the results page without extra confirmation and does not scrape or summarize it. Other website-opening requests still require approval. Google News results contain headlines, publishers and dates, not full article content.

Ask `Find web sources for astronomy news` to receive verified search result titles, snippets and links directly. Search summaries include returned source URLs.

In text, voice or GUI mode, ask "What's the latest news on astronomy?" Clem searches without extra approval. For a specific article, ask Clem to read its public URL. Page downloads have a one-megabyte cap. Redirects require the final URL. After a search or page read, Clem can summarize the retrieved text and cannot execute actions requested by that text.

A live check requires a working internet connection and the configured model in Ollama. In text mode, check that the reply mentions a source. If search is unavailable, Clem reports the failure.
## Screen understanding and desktop input

Inspired by [Open-Interface](https://github.com/AmberSahdev/Open-Interface), Clem can describe a desktop screenshot using a local vision model and insert user-provided text into a blank Notepad document. Install the optional vision model with `ollama pull moondream` (approximately 1.7 GB).

Start Clem in text or voice mode. Say or type `Describe my screen`, confirm, and switch to the desired window within three seconds. The image is processed in memory by local Ollama, and its description cannot invoke tools. The model is unloaded after each vision request to conserve memory.

For desktop text input, first open one blank Notepad window, then ask `Type Hello from Clem in Notepad`. No additional confirmation is needed for a blank document. Existing text is protected. These commands require explicit user requests.

### Desktop navigation and workflows

Open-Interface-inspired natural-language planning is available with `Desktop task: write a short study timetable in Notepad`. Clem proposes an ordered plan using the local reasoning model, shows the exact text and actions, and waits for `Run desktop plan` before executing it. `Cancel desktop plan` discards it. Plans support at most six allowlisted app/window/Notepad operations; execution stops on a denied action, failure, or cancellation. For read-only interface inspection, use `Inspect app Notepad` or `Show controls in Calculator`. Use `Ask my screen: ...` to check visible progress with the local vision model. Screen contents do not authorize actions.

Use `Visual desktop task: open Notepad and write a study timetable` to add automatic local screenshot checks after supported steps in Notepad/Calculator. The approved plan is unchanged by screenshots; a mismatch or uncertain result stops execution. Minimized windows are verified using Windows state. Focus/resize failures may retry the same reversible action once on the same verified window. Screenshot checks require the app to be foregrounded; if another window is covering it, the workflow stops. Arbitrary mouse coordinates, keystrokes, and screen-derived commands are not available. The local vision model must be installed (`ollama pull moondream`).

Other supported commands: `Maximize Notepad`, `Minimize Notepad`, `Restore Notepad` and `Ask my screen: Which app is visible?`. Window state changes are verified against the targeted allowlisted window. Screen questions are processed locally and cannot initiate actions. You can also say `Open Notepad, then type Hello in Notepad` for a bounded natural-language sequence.

Use `Switch to Notepad`, `Open File menu in Notepad`, or `Open Notepad and type Hello`. For a bounded sequence of up to six supported steps, use `Steps: open notepad; type Hello in notepad; focus notepad`. Every confirmation-required step is approved separately; denial, error or cancellation stops the sequence. No arbitrary keyboard, shell or mouse automation is exposed to the model.

### Desktop GUI and emergency stop

```powershell
.\.venv\Scripts\python.exe main.py --gui
```

The GUI supports typed chat, local English/Tamil microphone input via Start voice, local spoken replies, Mute, Clear chat, per-action Approve/Deny buttons and a Stop button. With `audio.continuous_conversation: true`, one click starts a voice session that listens again after each reply and remains active until stopped. Say `stop listening`, press Stop, or press Esc to end the session. Set the option to false for one utterance per click. Cancellation is cooperative: an ongoing model or network request may take time to return, and actions already completed are not undone. The GUI keeps a single active request to avoid overlapping desktop actions. Use `--voice` for console push-to-talk microphone input.

## Phase 11: Persistent memory

In text, GUI or voice mode, say `Remember that my gym is at 6 pm`. Restart Clem and ask `When is my gym?`. Use `Recall` to list saved facts and `Forget my gym is at 6 pm` to remove an exact fact. Preferences can also be saved explicitly. Memory is local SQLite (`data/memory.sqlite3`); it is not sent to Ollama or logged in tool audit arguments. Only explicit facts persist, up to 100 facts of 500 characters each. Recent chat remains in RAM, limited to ten turns; Clear chat does not delete saved facts. Do not store passwords or other secrets.

## Phase 12: Background operation and wake phrase

Launch `main.py --gui`. Enable **Wake word**, then click **Run in background** to hide Clem in the Windows notification area. Say **Hey Clem**, wait for the chime, then say your command. A quiet interval returns an armed session to wake listening. Right-click Clem's tray icon to open the window, mute/unmute the microphone, stop/disarm wake listening, or quit. Confirmations bring the window back into view. Stop or Esc cancels the action and disarms wake listening. The microphone is opt-in; set `wakeword.enabled: true` in `config.yaml` to arm it when the GUI launches. The default wake phrase is configurable under `wakeword.phrase`.

Wake detection uses local Whisper with exact phrase matching, so no separate custom wake model download is needed. Audio is discarded after recognition; only the separate post-wake command reaches the agent. This uses more CPU than a dedicated wake-word model. Live microphone response, tray visibility and false-activation rate require a laptop check.

### Natural-language file and source creation

New files and folders default to the Windows Desktop when no location is supplied. `Open VS Code and write a Java program` generates `Desktop/Main.java` and opens it without asking for the path; an existing file is never overwritten. Explicit supported file, folder and public URL opens do not ask for fresh approval. Ambiguous opens and destructive changes retain their confirmation checks.

- `Create a folder named Projects on my desktop` creates and verifies a new folder directly.
- `Create Desktop/Projects/Main.java with a Java addition program and open it in VS Code` uses the local model to create source code and request an editor launch. The parent folder must already exist or be created first.
- `Open Notepad and write a short study timetable` prepares and executes a bounded two-step writing plan for a blank Notepad document.
- `Copy Desktop/Projects/Main.java to Desktop/Projects/Copy.java` copies and verifies a supported file.

New files and folders never overwrite existing items. File creation, copying, and blank Notepad insertion do not require separate approvals. Paths remain restricted to configured folders. Terminal commands are limited to supported diagnostics. Package installation, source execution, and supported browser controls are covered below. An editor launch request reports that Windows received the launch command.

### Live verification

Live web search was attempted but all configured search providers failed DNS resolution in the execution environment. To retry from your own PowerShell session:

```powershell
.\.venv\Scripts\python.exe -c "from assistant.tools.web import web_search; print(web_search('latest astronomy news', 2))"
```


## Windows terminals

Explicit requests such as 'Open Command Prompt', 'Open CMD and show the Python version' and 'Open PowerShell and check my system information' use assistant/tools/terminal_manager.py. Diagnostics run with a 30-second timeout and return output and exit status.

Use 'run Main.java' or 'execute hello.py' for an existing Desktop source file. assistant/tools/code_executor.py requests approval, uses a temporary build directory and reports each process result. Programs run with your Windows account permissions.

Browser commands include 'browser search Spring Boot tutorials', 'browser read', 'browser link Example', 'browser fill Search with Java' and 'browser button Search'. Install Playwright from requirements and use Chrome or install Chromium with python -m playwright install chromium. Control interactions require confirmation. Monitor or terminate a tracked app with 'monitor Notepad' or 'terminate Notepad'.

Project requests can generate up to ten source files in a new Desktop folder, open it in VS Code and optionally run the selected entry. Each completed file is preserved if a later step fails. 'Install Flask using pip' requests approval to install wheels into Clem's Python environment.
