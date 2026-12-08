# Phase 5 live desktop checklist

## Phase 5.1 launcher diagnosis

From a regular PowerShell window in the signed-in desktop, run:

```powershell
.\.venv\Scripts\python.exe -m assistant.tools.vscode_diagnostics --output data/logs/vscode-desktop-diagnostics.json
```

The report records the executable, version, launch arguments, process IDs, exit codes,
captured output and first unverified stage. A surviving launcher is insufficient
to establish window readiness. Compare with opening VS Code from the Start menu.
The diagnostic leaves launched windows open and retains its temporary profiles
and logs. Their location is recorded in diagnostic_directory. Close those
diagnostic windows before removing the temporary profiles.
If the executable exits abnormally, do not attempt the Calculator workflow yet.
The earlier restricted execution environment returned 0x80000003 for all four
launch variants and denied Application event-log access. This does not identify
the failing component.

Start Clem from a regular PowerShell window in the signed-in Windows desktop.

1. Run `.\.venv\Scripts\python.exe main.py --gui`. Keep a blank Notepad window available and close other blank Notepad windows.
2. Ask Clem to focus Notepad. Check the foreground window visually. Ask it to write a unique study schedule and compare the resulting text.
3. With a free Desktop/Calculator directory name, request “Create a Java project named Calculator on my Desktop, open it in VS Code, write an addition program, compile it and run it.”
4. Confirm the source execution. Verify the workspace path and inspect Main.java. Confirm the dedicated task terminal displays the compiler and program results and compare the output to the operands in the source.
5. Repeat with a new project and decline execution. Verify no process task starts. Test a compile error and verify no Java run result follows it.
6. Record session, actual window titles, compiler and runtime exit codes, output and failures. A launch PID, mock or passing pytest run alone does not satisfy any live check.
