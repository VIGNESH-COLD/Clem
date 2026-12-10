# Clem engineering verification, 8–10 December 2026

## Ollama connection investigation on 10 December

The configured base URL is http://127.0.0.1:11434. The installed Ollama client posts inference to /api/chat and lists models at /api/tags. Configuration comes from validated YAML with a literal loopback host. Clem passes that host explicitly, so OLLAMA_HOST does not select a different client endpoint.

Before edits, PowerShell Invoke-RestMethod, a Python urllib request from the virtual environment, and OllamaLLM all failed with connection refused. The underlying Windows error was 10061. The Ollama SDK wrapped httpx ConnectError in a generic ConnectionError. The live tests instantiate the client without running main.py, which previously owned service startup. No server was accepting connections on the configured port.

The client now disables proxy inheritance for local requests, separates the three-second connect timeout from the 120-second inference timeout, and invokes existing local service startup after a connection failure. It checks model availability after startup and makes at most one connection retry. Initial planning retains its existing two-attempt timeout budget; recovery planning retains its one-attempt budget. Exhausted planning failures return an error without delegating to conversational execution. Diagnostic logs include exception chains and numeric OS/HTTP codes while excluding response bodies and arbitrary exception text. Original causes remain attached to raised exceptions and initial/recovery planning records, alongside the original tool failure. Streaming connections are opened inside the retry boundary; a stream that has already delivered content is never replayed.

After startup, PowerShell and Python both returned Ollama version 0.40.17. Direct qwen2.5:3b inference through OllamaLLM returned READY. The targeted live planner, recovery and connection suite returned **29 passed, 2 skipped in 85.98 seconds**. Initial planning, directory repair and output repair all passed. The skips were for unavailable gcc and g++. Five new deterministic regressions check bounded connection retry, retained exception causes, safe diagnostics, no planning fallback, deferred streaming connections and missing models. They supplement the real model tests.

An overlapping full-suite run returned **179 passed, 1 failed, 3 skipped**: directory recovery exhausted its 120-second inference read timeout. Separate endpoint probes also intermittently lost access to the service between managed command sessions. These observations are distinct from the original connection refusal and must not be counted as successful verification.

The final sequential full-suite run with `CLEM_LIVE_OLLAMA=1` returned **180 passed, 3 skipped, 0 failed in 82.08 seconds**. Output is retained locally at `data/ollama-regression.txt`. The three skips were Windows directory-link privileges, gcc and g++; no Ollama test was skipped. The existing optional urllib3 SOCKS dependency warning remains. The three previously failing live tests passed using real model-generated plans. The output-repair test verified stdout `42`, preserved the original `print(41)` file and required a distinct approval for each corrected execution. Existing deterministic regressions cover duplicate-mutation prevention and approval denial. `git diff --check` passed.

Investigation edits are in assistant/core/llm.py, assistant/core/task_engine.py, tests/test_ollama_connection.py and this report. Cold model loading still takes substantial time on this host. Service startup depends on an installed executable and Windows launch permissions. The checks establish the cause reproduced here; the earlier PowerShell log alone did not retain its underlying exception.

## Assessment

The working tree contains incremental changes to the existing planner, registry, recovery adapters, Windows runner and GUI. The automated suite and the live probes establish the results below. Interactive Windows acceptance remains open.

## Baseline and environment

The complete suite before edits produced **162 passed, 2 skipped**. One skip required opt-in Ollama testing. The other required Windows directory-link privileges. The urllib3 optional SOCKS warning was already present.

The project virtual environment used Python 3.11.9, ollama 0.6.5, pydantic 2.14.4, pywinauto 0.6.9, faster-whisper 1.2.1 and piper-tts 1.9.0. The configured model was qwen2.5:3b with a 4096-token context. The local API also reported moondream, nomic-embed-text and qwen2.5:7b. Java and javac reported 25.0.3, Node 22.17.1, npm 10.9.2. Neither gcc nor g++ was on PATH. Playwright was declared in requirements and initially absent. Installing its wheel into Clem's virtual environment installed Playwright 1.65.3 and greenlet 3.5.6.

## Architecture audit and changes

- The GUI, voice and text entry points call Agent.reply. RequestExecution carries the request identifier, tool calls, targets, cancellation and progress. Explicit memory commands, configured app opens, task protocols and ordinary model-assisted conversation have separate routing decisions. Desktop plans and the ordinary model tool loop also retain their own sequencing. Task-level recovery and dependency records apply to generic plans. A single registry call can succeed while the surrounding task fails verification.
- Agent and task_engine now send more explicit operations straight to their established handlers. Follow-up requests can read the last captured program output and exit code without repeating the execution. Clearing chat discards that reference and the previous app target. SQLite facts have their own lifecycle.
- task_engine uses the registered tool schemas for structured planning. The prompt uses shorter catalog entries when the client already receives the full schema. Structured Ollama plans use deterministic temperature. Explicit single-run expected-output labels in the current request take precedence over generated expectations. Project plans creating a new folder have a ten-source-file limit.
- task_failure and task_recovery distinguish page reads from browser actions that change state. Read retries preserve the target. Recovery requests expose just the relevant tools and, for file repairs, constrain the schema to known destinations. The validator independently checks the resulting plan. Compiler and output repairs stage unchanged dependencies. Later attempts read the verified staging contents that produced the latest failure. Java recovery declines a project with unmanaged sibling Java compilation inputs.
- Generated Python syntax failures can enter source recovery. Python workflows can carry generated companion files used by the isolated interpreter. An ordinary Python exception after the program has started can follow a side effect, so Clem stops. The real regression writes a marker before raising an exception and checks the marker occurs exactly once.
- Execution verification uses process rows, final phase, exit status and requested stdout. Planned moves and recycling check observable path changes. Failed postconditions update the request's tool-call record. Windows Job Object execution now polls cancellation and terminates the job. VS Code fallback reports the editor launch failure and retains the external process result separately. Each integrated task still uses a dedicated exchange directory and terminal. Its worker observes exchange removal when the caller cancels.
- Playwright checks the current page, validates navigation and form destinations, and classifies browser exceptions. A lost page requires fresh navigation. A read, screenshot or field operation cannot silently substitute a new blank page. Opening a public site in the user's normal browser and operating a controlled browser remain separate actions.
- Screenshot-guided input now passes proposed clicks, key presses and typing through an explicit confirmation tool. It resolves an allowlisted application and checks the window handle, process, bounds, focus and click target. The model cannot call this primitive through ordinary planning. Completion requires another visual assessment. Visual operations remain dependent on model accuracy and desktop access.
- The Tk GUI formerly treated a detached tray launch as success. Windows denied tray creation asynchronously during a live test. The tray loop now signals readiness before the GUI hides. If Windows refuses startup, the GUI remains accessible through the taskbar and exits cleanly.

## Feature preservation matrix

Each row names the implementation and the strongest evidence from this checkout. **Unit** includes mocked external interfaces. **Integration** uses real local components with controlled inputs. **Live** records a host or service observation. An empty window or process list establishes that enumeration ran, without establishing that an existing target could be controlled.

| Capability | Implementation | Evidence and outstanding acceptance |
|---|---|---|
| Known apps, Start menu discovery, running apps, session launch records | tools/apps.py | Live inventories returned configured names, 165 Start menu entries, and empty running and launched lists. |
| App and Start menu launch, close, process monitoring and approved termination | tools/apps.py, security/policy.py | Implemented. Unit coverage for configured opens, aliases and close. A successful full process lifecycle or Start menu launch was not observed here. |
| Window discovery, visibility, focus, minimized/maximized state, switch, restore and resize | tools/apps.py | Routing and state-check tests passed. Live UI Automation returned zero visible windows. |
| Accessible controls, blank Notepad input and menus | tools/apps.py, core/desktop_plan.py | Unit coverage includes existing-text protection and bounded workflows. Live Calculator inspection reported no suitable window. Real UI interaction remains open. |
| Screen descriptions, questions, visual plan verification and screenshot-directed clicks, keys and text | tools/desktop.py, tools/apps.py | Model and input-boundary tests passed. Real screenshot-to-input completion remains unverified. |
| List, find, filter by location/extension, read, directly open, find and open, open known folders | tools/files.py, core/agent.py | Filesystem and routing tests cover local fixtures and ambiguous or missing results. Opening an actual associated desktop viewer remains unverified. |
| Create folders and empty or populated files, Desktop defaults, copy, move, recycle, overwrite protection | tools/files.py | Real temporary filesystem workflows and recovery tests. A separate live disposable-file recycle returned success and the original path disappeared. |
| Generate Java, Python, JavaScript, C and C++ source and multi-file projects, select an entry, optionally run, open in VS Code | core/task_engine.py, core/source_project.py, tools/apps.py | Validated plans and generated-source fixtures. Project-size regression rejects an oversized project before creation. No end-to-end live generation trial for every language. |
| Standalone Python, JavaScript, Java, C and C++ execution, Java projects, stdout, stderr, exit and output verification | tools/code_executor.py, core/task_engine.py | Real Python, Java and JavaScript. C/C++ missing-tool behavior tested. Header-dependent C/C++ live rebuilds skipped for missing compilers. The runner supports a C/C++ entry and included headers, not a general multi-translation-unit build. Isolated Python preserves its existing import behavior. |
| Workspace or source launch, integrated-terminal visibility, task execution and external fallback | tools/apps.py, tools/vscode_execution.py, vscode_bridge | Unit checks for bridge results, timeouts and fallback. Live Code.exe exited 0x80000003. External fallback printed 42 and exited zero. Workspace trust, terminal visibility, concurrent interactive terminals and integrated output remain unverified live. |
| CMD and PowerShell, Python/OS diagnostics, installed runtime/package versions, executable discovery, DNS | tools/terminal_manager.py, tools/diagnostics.py | Real version capture and environment inspection. PyPI DNS succeeded. Interactive console windows remain unverified. |
| Approved pip wheel install into Clem's environment | tools/terminal_manager.py, tools/registry.py | Implemented with registry approval. Playwright installation used the venv's pip during engineering verification. An interactive Clem package-install approval remains unverified. |
| Public website open, Google results open, general/news search, source links, URL reads and summaries | tools/web.py, core/agent.py | Unit coverage for URL rules, fallback providers and untrusted results. Live search-provider summarization was not exercised. |
| Chrome launch, controlled search, navigation, page reads, numbered/relevant results, named links | tools/apps.py, tools/browser_controller.py, tools/chrome_tab.py | Native Chrome debugging launch exited 0x80000003. Playwright opened example.org and read its text. Search-result selection and link handling have partial unit coverage. |
| Labeled field fill, named buttons, submit, PNG screenshots | tools/browser_controller.py, tools/chrome_tab.py | Field-verification and approval tests. Playwright saved a real PNG from the loaded page. End-to-end live form submission remains unverified. |
| Direct commands, conversation, explanations, time, echo, ambiguity, follow-ups | core/agent.py, tools/examples.py | Routing and tool-loop unit tests. A live Tk request reached the memory tool. Free-form phrasing and conversation quality depend on the model. |
| Dynamic plans, dependencies, partial completion, cancellation and progress | core/task_engine.py, tools/registry.py | Unit and integration tests. Live Ollama produced an ordered three-operation folder/write/copy plan using a 33-tool catalog. A separate live request created a folder and verified the requested file bytes. |
| Reviewable desktop plans, approval, rejection, explicit sequences and visual checks | core/desktop_plan.py, core/agent.py | Unit tests include invalid plans, denial and cancellation. Live visual desktop-plan acceptance remains open. |
| Missing parents, generated-source compilation, wrong output, second repair, original preservation and fresh approval | core/task_recovery.py, core/task_failure.py | Real directory and compiler/runtime integration fixtures. Java and JS multi-file tests use a controlled planner. Live Ollama recovery trials inject an initial fault, then use real corrective inference, registered tools and real filesystem or process effects. Approval callbacks in those trials are automated. |
| Missing dependencies, network failures, GUI state failures, timeouts and other tool failures | tool adapters, core/task_failure.py | Structured and legacy classification coexist. Safe read-only observations can retry. An unidentified dependency, unsafe mutation or uncertain execution can end the task. Automatic dependency installation and arbitrary application-state repair remain outside the implemented recovery strategies. |
| English/Tamil recognition and speech generation, VAD, push-to-talk, continuous mode, interruption and muting | audio, ui/gui.py | Real Piper-to-Whisper: English phrase matched. Tamil transcription differed by one word. Unit tests cover recording and interruption logic. Duplex hardware captured 42,205 frames, but recognition of the emitted test question failed. End-to-end acoustic acceptance remains open. |
| Wake phrase, background operation, tray open/mute/stop/quit, emergency stop | audio/wakeword.py, ui/tray.py, ui/gui.py | Wake/cancel logic and tray failure tests. Live tray startup was denied by Windows. The Tk GUI processed a request and exited after the fallback change. Physical hotkey, live wake phrase and tray-menu acceptance remain open. |
| Explicit save, recall, exact deletion, persistent SQLite, temporary history and clear chat | core/memory.py, core/agent.py | Real SQLite reopen and deletion tests. A live Tk Send action stored an isolated fact retrievable by the agent. Execution results stay in request/conversation state. |
| Security, containment, audit records and redaction | security, tools/registry.py, tools/execution_manager.py | Tests cover path validation, app policy, denied actions, audit redaction and fresh execution approval. Real Windows timeout, child cleanup and cancellation tests passed. Actual directory-link creation skipped for insufficient privilege. Job Objects constrain lifetime and memory; programs still execute with the Windows user's filesystem permissions. |

## Modified components and tests

Production edits are in core/agent.py, core/llm.py, core/task_engine.py, core/task_failure.py, core/task_recovery.py, tools/apps.py, tools/browser_controller.py, tools/code_executor.py, tools/desktop.py, tools/execution_manager.py, tools/registry.py, tools/vscode_execution.py, vscode_bridge/worker.py, ui/gui.py and ui/tray.py, all under assistant/.

The new components are a confirmed window-input primitive and a tray startup/readiness helper, alongside extensions to existing recovery, execution and result contracts. The original planner and registry remain the execution path.

Regression additions cover safe browser reads versus navigation, denied visual input, Job Object cancellation, tray startup denial, multiple repair revisions, source-size limits by file count, Python companion data, unsafe runtime replay, authoritative expected output, C/C++ header repairs, live directory repair and live output repair. The VS Code fallback regression also asserts backend failure classification, external result preservation and cancellation propagation.

## Remaining engineering limits

Generic task recovery still has bounded adapters for missing prerequisites, observations and generated source. It cannot safely infer arbitrary build systems or retry a non-idempotent application operation with an unknown result. Structured errors and verifiers are strongest on planned actions and registered process execution. Some direct handlers still return legacy text. Browser page navigation is verified independently of whether an arbitrary website achieved a business outcome. Window handles and visual assessments depend on a usable interactive desktop.

## Final regression and reproduction

On 10 December the default suite returned **172 passed, 6 skipped, 0 failed**. Three skips require opt-in Ollama inference, two require the C/C++ compilers, and one requires Windows directory-link privileges. The existing urllib3 optional SOCKS warning remained.

A cold Ollama start exposed a routing failure during verification. Inference exceeded the client read timeout and the former router delegated the same request to the conversational tool loop, which produced a partial filesystem change. Initial inference timeouts now consume the existing two-call planning budget. An exhausted timeout produces a recorded planning failure before tool execution. Tests exercise successful recovery from a first timeout and exhaustion with no file written.

Run the default suite from the Clem project directory with:

~~~powershell
.\.venv\Scripts\python.exe -m pytest -q -rs
~~~

With the configured Ollama service running, include real model planning and recovery with:

~~~powershell
$env:CLEM_LIVE_OLLAMA = "1"
.\.venv\Scripts\python.exe -m pytest -q -rs
~~~

The final full suite with live Ollama enabled returned **175 passed, 3 skipped, 0 failed** in 119.86 seconds. All three opt-in tests passed using the configured local model. The remaining skips were gcc, g++ and directory-link privilege. Python bytecode compilation and the tracked diff whitespace check also passed.
