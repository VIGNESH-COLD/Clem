# Clem Benchmark — Prioritized Improvement Roadmap

## Critical (Prevents Fundamental Operation)
- **Fix Planner Model Availability & Schema**: Pull `qwen2.5:7b` (or align `config.yaml` to an installed model) and simplify the planner output schema so `qwen2.5:3b` does not fail validation after 40s+.
- **Fix Nested Path Validation**: Allow `create_folder` and project scaffolding tools to accept relative paths under Desktop/allowed roots without falsely triggering `Specify a single folder name` or `Choose a new folder with an existing parent`.
- **Fix Java Execution Under Job Object (`P3-01`)**: Pass `-XX:+UseSerialGC -Xmx256m` (or increase Job Object commit limit) when running `java` so the JVM does not crash on startup.

## High (Causes Frequent Task Failures)
- **Fix Content Search vs Filename Search (`P2-10`)**: Route keyword-in-file queries to a content-grep tool instead of filename globbing.
- **Fix File Editing & PDF Summarization (`P2-09`, `P3-06`)**: Ensure `read_file` returns full content (not 1-char truncation) and pass extracted PDF text directly into the summary writer.
- **Allow Common System Apps & Terminal Inspection**: Allowlist safe Windows Settings URIs (`ms-settings:display`) and read-only CMD commands (`cd`, `dir`, `--version`).
- **Restore Web Search & Browser Routing**: Diagnose why web search providers returned empty results and fix URL navigation routing (`en.wikipedia.org` vs Google).

## Medium (Reduces Reliability or Efficiency)
- **Format `<untrusted_file_metadata>` for Users**: Summarize file search/duplicate/largest-file results in clean Markdown instead of dumping raw JSON blocks.
- **Increase Scan Limits / Streaming**: Avoid premature timeouts on Desktop/Downloads recursive scans (`P1-10`, `P2-01`, `P7-05`).
- **Desktop UI Driving**: Add UIA/keyboard support for Notepad text entry + Save As and Calculator arithmetic.

## Low (Minor Usability Improvements)
- **Clearer Error Messages**: Distinguish `File not found` from `Only supported text files may be read` (`P6-04`).
- **Visual Focus Handling**: Improve `focus_app` reliability when VS Code or Chrome already has multiple windows open (`P1-04`).
