# Clem live acceptance — 12 December 2026

## Scope and method

Ran the project virtual environment in Windows session 1 against the current, uncommitted checkout. The tests below used the real `Agent`, registered tools, configured local Ollama model, installed vision model, Windows Shell, Java runtime, and controlled browser where stated. Disposable file and Java project targets were confined to temporary directories under `data`; the real Desktop `thambi` folder was untouched. A temporary Notepad window was opened and a close request issued. The temporary directories were removed or recycled as noted. The historic 10 December run is in [clem-live-acceptance-2026-12-10.md](clem-live-acceptance-2026-12-10.md).

The full default suite returned **312 passed, 9 skipped, 3 warnings** in 45.74 seconds. These tests include mocks and do not establish GUI, audio, or full Windows desktop acceptance. `main.py --diagnostics` reported session 1, active console session 1, the Default desktop, 19 visible native windows, and **0 accessible UI Automation windows**.

## Fresh live results

| Request / workflow | Observation | Status |
| --- | --- | --- |
| `Open Notepad`; `List windows for Notepad`; `Type Clem acceptance probe 2026-12-12 in Notepad` | Clem opened a new Notepad instance. Window listing returned one visible native window (PID 20640), and the registered input tool returned `Inserted the text in Notepad.` A close request was issued afterward; the text was not independently inspected in the UI. | Tool-reported pass; visual contents unverified |
| `Create a text file at <disposable folder>\note.txt containing exactly Live Clem test` | Created the file. Reading bytes from disk returned exactly `Live Clem test`. | Pass |
| `Recycle folder <disposable project folder>` | Registered folder tool reported Recycle Bin success; the original folder path no longer existed. This was under `data`, not the actual Desktop. | Pass for project folder; Desktop remains unverified |
| `Recall my Clem live test phrase` after storing `cobalt penguin`; `Recall my passport number` | Returned the matching saved fact for the first query and `No matching saved fact.` for the second. Memory lived in a disposable SQLite database. | Pass |
| `Open Visual Studio Code`; `List windows for VS Code` | Launch reported `Error: vs code exited with status 0x80000003.` Window listing returned `[]`. The prior false success report is fixed, but VS Code itself still failed to launch in this session. | Fail: VS Code launch |
| Controlled browser `search` for `Spring Boot tutorials`, then `read` | Search returned `Error: Search page blocked by CAPTCHA verification.` Read showed Google's unusual-traffic challenge page. No CAPTCHA was solved. | Blocked by external challenge |
| `Describe my screen`; `What is on my screen?` | Both reached the local vision route, but the installed `moondream` model returned empty content: `The vision model returned no description.` | Fail: no description |
| `Open Calculator and calculate 125 * 48` | The registered Calculator tool raised `PermissionError`; Clem returned `Error: Permission denied.` Window listing was `[]`. | Fail in this session |
| `Create and run a Java project named ClemLiveCalculator on my Desktop ... Expected output: Sum: 30.` | In a temporary directory mapped as Desktop, the real model planned folder, `Main.java`, and run actions. `javac` and `java` exited 0 and stdout was `Sum: 30\n`. Clem nevertheless reported `Expected program output could not be verified` and no safe recovery: the expected-output line included a final sentence period. | Fail: exact-output verification of punctuated request |
| Same Java request with `Expected output: Sum: 30` as the final line, without a period | The model created the folder and source, compiled and ran it. All three registered actions completed; stdout was `Sum: 30\n`. The script supplied approval to the execution callback. | Pass for local Java project; VS Code was not part of this run |

## GUI and interactive workflows

An attempted `main.py --gui` startup remained running after 30 seconds but exposed no visible native window for its process. Its captured stdout stopped at `Checking local Ollama server...`; stderr was empty. The probe terminated only that launch process. A separate `pythonw` GUI launch exited before a visible window appeared. The cause of the startup stall is not established by these observations.

Because the GUI could not be controlled here, the following have **no fresh end-to-end acceptance**: GUI chat and approvals, physical English/Tamil microphone input and speech output, wake phrase, tray and companion controls, emergency hotkey, browser form submission, actual Desktop folder recycling, VS Code integrated terminal, and a full GUI Java project workflow. The configured Desktop could not be used for disposable creation in the earlier restricted-session diagnostic; the fresh recycle pass did not retest it. No result here establishes what will happen to `thambi`.

## Reproduction and next engineering work

1. Fix the exact-output parser or verifier so an unquoted sentence-final period does not produce a false failure when the requested program output is `Sum: 30`. Preserve meaningful punctuation when explicitly specified as part of output.
2. Diagnose why VS Code exits `0x80000003` and why Calculator raises `PermissionError` in this session; compare native window/process state and integrity levels in an ordinary signed-in desktop session.
3. Inspect the `moondream` response and captured image metadata for the empty screen description; do not infer visual success from routing alone.
4. Diagnose GUI startup past `Checking local Ollama server...` with stage timings and a bounded trace; only then perform physical voice, wake, tray, and full integrated-terminal acceptance.
5. Retest Google search on an unchallenged browser/network. Do not automate solving the challenge.
6. If testing real Desktop recycling, create uniquely named disposable folders in an ordinary interactive PowerShell session and use the opt-in recycle diagnostics described in [recycle-diagnostic-2026-12-10.md](recycle-diagnostic-2026-12-10.md). Do not use `thambi`.

## Engineering follow-up — 12 December 2026

- The Java expected-output parser captured `Sum: 30.` as literal output in the unquoted sentence. It now treats a final period on a single unquoted line as sentence punctuation. Quoted `"Done."` and multiline output retain their punctuation. A real temporary Java project compiled and ran with stdout `Sum: 30\n`; all three actions completed with the formerly failing request. A separate real Python execution that prints `Wrong` still fails verification against `Sum: 30`.
- Startup timing showed Ollama ready in 0.028 seconds, security policy in 0.004 seconds, tool registration in 0.019 seconds, and speech initialization in 2.430 seconds. Tk created its root and entered `mainloop` in `normal` state. No native GUI window was visible to the sandbox observer. The tray thread reported `PermissionError`. This evidence does **not** establish an Ollama stall or a bug in GUI initialization. Startup and callback exceptions now reach `data/logs/clem.log`, and unavailable Ollama is scheduled as a visible GUI error if Tk can display a window.
- The live screen capture was RGB at 1280×720 and produced a 140,902-byte JPEG. Ollama returned `done=True`, `done_reason=stop`, `eval_count=1`, and empty assistant content. A separate known 512×384 red-square JPEG also produced empty content with one output token. The failure occurs with a known image as well as the desktop capture, so the capture itself is not the demonstrated cause. Request metadata and raw response fields, excluding image bytes, are logged. Empty vision content is now an error status rather than a successful tool call. The model/runtime cause is still undetermined.
- The sandbox launch diagnostic ran in session 1 with low-integrity token `S-1-16-4096`. VS Code exited `0x80000003`. Calculator's `os.startfile` on its configured AppsFolder URI raised `PermissionError [WinError 5]`; the full traceback is in `data/logs/clem.log`. No launch or approval logic was changed.
- The user ran `scripts/desktop_launch_diagnostics.py` in a normal, unelevated PowerShell at medium integrity `S-1-16-8192`: VS Code returned `Opened vs code.` with a visible focused window (PID 11380), and Calculator returned `Calculated 125 * 48 in Calculator: 6,000`. Its immediate pre-compute window list was empty, showing asynchronous window discovery, but the compute command succeeded. These results establish that the launch failures observed here are sandbox-dependent; they do not prove every GUI workflow.
- `append_notepad` already reads the Edit control value back after `SetValue` and raises if it differs. A regression now forces a readback mismatch and checks that success is withheld. The earlier live probe did not independently inspect the UI and should still be labeled tool-verified rather than visually confirmed.
- Final full suite after these changes: **321 passed, 9 skipped, 3 warnings** in 30.85 seconds; `git diff --check` passed. The optional live-model, actual Desktop recycle, compiler/privilege gated checks remain skipped under their normal gates. Mocked GUI tests do not establish visible GUI behavior.

## Vision follow-up — 12 December 2026

The user launched Clem in a normal PowerShell session: the GUI appeared, but `Describe my screen` still returned `Error: Vision model returned no description.` Its log confirmed a valid 1280×720 RGB screenshot (88,478 JPEG bytes) and a completed Ollama response with empty content after one generated token. This rules out the sandbox GUI visibility issue as the cause of that specific empty response.

Controlled known-image prompts showed that `moondream` answers a short single question (53 output tokens for a red image), while progressively longer multi-instruction prompts yielded fragments and finally an empty response. The same options with a short question returned useful output, so `num_ctx` was not the demonstrated cause. The screen prompt is now a short visual question, with no tool execution from visual content; an optional Tamil request translates the returned text using the configured text LLM. A direct real-screen call produced nonempty content and reported success. **Accuracy was not verified**: Moondream may invent screen details, so this establishes only that the empty-response failure was resolved for this probe. Normal GUI accuracy still needs the user's visual check.

Full suite after this prompt change: **322 passed, 9 skipped, 3 warnings**. The controlled screen tests assert the short prompt, separate Tamil translation, and error classification for empty content.
