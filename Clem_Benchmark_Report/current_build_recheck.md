# Current build recheck — 11 December 2026

This note is separate from the 81-task historical benchmark in `benchmark_summary.md`. That benchmark describes an earlier working tree. The current tree has 16 modified tracked files and three untracked test files. No Clem source was changed during this recheck.

| Probe | GUI observation | Independent check | Status |
| --- | --- | --- | --- |
| Launch `main.py --gui` | Clem window opened; Ollama startup reported ready. | Window title `Clem` was visible through the Windows app inventory. | PASS for launch only |
| `create folder clembenchmarkcurrent on desktop` | Clem replied `Error: Permission denied.` | `C:\Users\vigne\Desktop\clembenchmarkcurrent` did not exist afterward. | BLOCKED by this session's restricted filesystem permissions; no success claimed |
| Arithmetic entry | Windows input adapter rendered intended `125+48` as `125=48`; Clem remained `Working...` during observation. | No valid arithmetic answer observed. | NOT TESTED (input corrupted) |

The first background launch exited when its command session ended. Keeping `main.py --gui` in a live terminal session made the GUI visible. The Tkinter window exposed panes but no chat controls to accessibility inspection; screenshot coordinates and key presses were required. The `typeText` and `paste` actions did not insert the benchmark prompt, while individual key presses did. These are test-control limitations and should not be attributed to Clem without an independent reproduction.

The historical 21/81 strict success figure must not be presented as the measured score of the current modified build. A complete current-build score requires rerunning the 81 tasks in an interactive session with Desktop write access and reliable text entry. Preserve the existing historical evidence and results; do not merge this limited recheck into its denominator.
