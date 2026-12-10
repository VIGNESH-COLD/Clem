# Windows Desktop recycle diagnostic — 10 December 2026

## Observed facts

- Installed Send2Trash: **2.2.0**; pywin32: **312**; Python: project `.venv` Python 3.11.9.
- Imported backend: `send2trash.win.modern` in `.venv/Lib/site-packages/send2trash/win/modern.py`. The installed code initializes COM, creates `CLSID_FileOperation`/`IID_IFileOperation`, sets `FOF_NOCONFIRMATION`, `FOF_NOERRORUI`, `FOF_SILENT`, `FOFX_EARLYFAILURE`, `FOFX_ADDUNDORECORD`, and `FOFX_RECYCLEONDELETE`, calls `DeleteItem`, `PerformOperations`, and `GetAnyOperationsAborted`, and uninitializes COM. It is **IFileOperation**, not SHFileOperation. Success returns `None`; COM errors become `OSError` with the HRESULT in `winerror`. An aborted operation can raise `OSError` with the return value in `winerror`.
- GUI code calls `agent.reply` on a Python `threading.Thread` from `assistant/ui/gui.py`. The registered folder tool calls a spawned Python worker through `subprocess.run`. The worker invokes Send2Trash on its main thread; it does not use the Tk GUI thread.
- Current process identity from read-only checks: `HERO\vigne`, interactive session 1, non-admin. Configured Desktop: `C:\Users\vigne\Desktop`; `thambi` is a regular empty directory. Its inherited ACL grants `HERO\vigne` Full Control. Its owner is `BUILTIN\Administrators`. None of these observations proves that its Shell recycle operation can complete.
- The original `thambi` recycle attempt predates stage diagnostics. Its **HRESULT, Win32 code, errno and first failing Shell call are unavailable**. No new operation was attempted on `thambi`.

## Controlled evidence in this execution environment

PowerShell independently created two uniquely named empty directories under `data/recycle-diagnostic`. Direct Send2Trash recycled the first (PID 23132, native thread 24920, user `vigne`, session 1). Clem's registered `delete_folder` tool recycled the second (parent PID 19352, native thread 10776; worker PID 19184, native thread 20616; both user `vigne`, session 1). The worker returned `{"ok":true}`, the Shell call returned `None`, and final verification found the original path absent. No exception or HRESULT was produced. The detailed flushed stage log is at `data/recycle-diagnostic/stages-673ff08aff7e40ebae0e1192064cf2d2.jsonl`.

The prior attempt to create a disposable folder on the actual Desktop from the restricted test environment stalled inside Python `tempfile.mkdtemp`, **before Send2Trash**. A faulthandler trace showed that stage. This is a test environment write limitation; it is not evidence of a Desktop Shell recycle error. An attempted GUI comparison here stopped at `Checking local Ollama server...` before the Clem window appeared. Therefore A/B/C on three actual Desktop folders have **not** been completed.

## Diagnostic markers and timeout interpretation

Set `CLEM_RECYCLE_DIAGNOSTICS` to a writable JSONL path before launching Clem. The opt-in markers capture PID, native thread ID, username, session ID and path at target validation, metadata, worker startup, Send2Trash entry/exit, worker completion, and final path verification. Exception markers include `repr`, `errno`, `winerror`, `hresult` and the immediate exception cause. The worker's JSON result captures those values too. The installed library does not expose successful `PerformOperations` and `GetAnyOperationsAborted` values independently; both are only visible through its exception behavior. Capturing them separately would require a diagnostic-only wrapper at those backend calls.

`subprocess.run(..., timeout=15)` terminates and waits for the Python worker on timeout. Clem reports `shell_timeout` with an **uncertain Shell operation state**, never success, and does not retry. An out-of-process Windows Shell operation could outlive its Python caller, so a timeout is not proof that recycling failed or completed. Check the original path and Recycle Bin before any further action.

## Remaining interactive comparison

In a normal, unelevated PowerShell window, create **three different empty folders** with unique names under `[Environment]::GetFolderPath('Desktop')` using `New-Item -ItemType Directory`. Record their exact paths. Never use `thambi`. Use the same venv and `CLEM_RECYCLE_DIAGNOSTICS` log for the following:

1. **A — direct:** invoke `send2trash.send2trash(pathA)` from `.venv/Scripts/python.exe`; record return/exception and whether `pathA` remains.
2. **B — GUI:** launch `main.py --gui` with the diagnostic environment variable set, then ask Clem to recycle `pathB` through its existing registered tool; record the UI result and whether `pathB` remains.
3. **C — test context:** run the opt-in `test_disposable_configured_desktop` with `CLEM_LIVE_DESKTOP_RECYCLE=1`; it creates its own separate Desktop folder. Record the pytest result and stage log. Do not enable `test_real_thambi_manual_acceptance`.

**First established failing stage:** Desktop test-data creation inside the restricted execution environment; the actual interactive Desktop recycle failure stage remains unknown. The next justified code change depends on the A/B/C stage logs. If A succeeds and B fails, compare worker process identity, COM result and confirmation/path validation. If both fail at `PerformOperations`, investigate the exact HRESULT and Shell configuration. Do not add an alternate recycle API or elevation before that evidence exists.
