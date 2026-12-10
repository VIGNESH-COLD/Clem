# Clem live acceptance — 10 December 2026

## Method and scope

Ran the actual `main.py --text` agent in its project virtual environment on Windows session 1, checked native windows separately through the desktop control surface, and ran `CLEM_LIVE_OLLAMA=1 .venv/Scripts/python.exe -m pytest -q`. The GUI process launched but its window was minimized and inaccessible to the computer control API; a separate GUI startup probe did not expose a usable window. GUI, microphone, English/Tamil speech, wake word, tray and emergency hotkey therefore have unit coverage only, not live acceptance in this run. No claim of exhaustive live verification is made.

The test data was confined to `data/live-acceptance`; a request to create on Desktop returned permission denied in this restricted execution environment. The real `Desktop/thambi` was untouched. Disposable `ClemProbe`, `sum.py`, and their contents were recycled through the registered tools after the run and verified absent. The temporary memory fact was forgotten. A blank Notepad window opened for the test was closed. No permanent deletion, ACL change or elevation occurred.

## Live results

| Feature / request | Observed result | Status |
| --- | --- | --- |
| `hello`, `2+3` | Natural reply and `5` | Pass |
| `List applications in the system` | 165 Start menu entries | Pass |
| `Open Notepad` | Clem said opened; native `Untitled - Notepad` window observed | Pass |
| `Type Hello from Clem live test in Notepad` | `Opened notepad` then `A visible application window could not be verified`; editor stayed blank | Fail |
| `Create a folder named ClemLiveProbe on my Desktop` | `Permission denied` in the restricted environment | Environment blocked |
| `Create folder C:\Users\vigne\Desktop\PROJECTS\Clem\data\live-acceptance\ClemProbe` | Folder created | Pass |
| `Create a text file at ...\note.txt containing exactly Live Clem test` | Routed to folder creation; `Choose a new folder with an existing parent` | Fail, natural-language routing |
| `Write Live Clem test to ...\note.txt`; `Read ...\note.txt` | File created and exact content read | Pass |
| `Copy ...\note.txt to ...\copy.txt` | Copy created | Pass |
| `Move ...\copy.txt to ...\moved.txt` | Confirmation accepted; move completed | Pass |
| `Delete ...\moved.txt` | Confirmation accepted; moved to Recycle Bin | Pass |
| `Delete folder C:\...\ClemProbe` | Attempted `open_file`, then permission error | Fail, routing |
| `Recycle folder C:\...\ClemProbe` | Planner rejected path; follow-up was misinterpreted | Fail, routing/planning |
| Registered `delete_folder` on disposable project folder | Recycled; original path absent | Pass at tool layer, not natural-language route |
| `Check environment` | Detailed environment report | Pass |
| `Remember ... cobalt penguin`; `Recall` | Fact stored and listed; `Forget ...` removed it | Pass |
| `Recall my Clem live test phrase` | Returned an unrelated earlier phrase | Fail, retrieval/answering |
| `Search Google for Java tutorials` | Reported Google Search opened | Partial; tab contents not verified |
| `Browser search Spring Boot tutorials` | Returned Google bot-check URL, not search results | Fail, external challenge |
| `What's the latest news on astronomy?` | Returned text and source URLs | Partial; factual freshness not audited |
| `Write print('Sum: 30') to ...\sum.py`; `Run ...\sum.py` | File created, run exit code 0, stdout exactly `Sum: 30\n` | Pass |
| `List running apps` | Returned Chrome and Notepad | Pass |
| `List windows for Notepad` | Returned `[]` while native Notepad window existed | Fail, desktop window access |
| `Describe my screen`; `What is on my screen?` | Planner rejected an app name / `Open exactly one window of that app first` | Fail, routing and window access |
| `Create and run a Java project named ClemLiveCalculator in ...` | Attempted `run_java_project` on parent directory; entry-file validation failed; no source created | Fail, task planning |
| `Open PowerShell and show system information` | CIM command failed: `Access to a CIM resource was not available to the client` | Environment blocked |
| `Open Visual Studio Code` | Clem said opened, but no Code process or native window appeared | Fail, false success report |
| `Close Notepad` | Requested confirmation, then closed native window | Pass with unwanted confirmation for stated user preference |

`main.py --diagnostics` reported Windows session 1, 21 visible native windows and **0 accessible windows** at one observation. This matches the Notepad write and window listing failures; the exact cause of UI Automation inaccessibility was not established. No inference that all desktop functions fail follows from that one measurement.

## Automated suite

With `CLEM_LIVE_OLLAMA=1`: **189 passed, 6 skipped, 1 dependency warning** in 36.23 seconds. Skips include opt-in real Desktop recycling and other environment-gated tests. This suite covers mocked voice, wake word, task planning, browser, tools and recovery behavior; it does not establish live microphone or GUI acceptance.

## Next fixes justified by this run

1. Inspect the direct intent router for `create_text_file`, absolute-path `delete_folder`, and screen description. Add natural-language regression tests for the exact failed phrases before changing routing.
2. Diagnose UI Automation visibility from Clem's process using native window enumeration, foreground/session/integrity information and the actual exception before changing focus or input behavior.
3. Make `open_app` verify a native window or healthy process before reporting success; record the launch error for VS Code.
4. Feed the planner a contained Java project destination and verify each created source/action dependency before allowing `run_java_project`. Retest the exact `Sum: 30` request.
5. Resolve specific memory recall against the stored fact; do not substitute a different remembered phrase.
6. Run GUI, voice, wake word, browser forms, Desktop folder recycling and VS Code integrated terminal from an unrestricted interactive session after the above blockers are addressed. None was verified live here.
