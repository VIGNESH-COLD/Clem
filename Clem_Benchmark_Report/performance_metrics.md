# Clem Benchmark — Performance Metrics

Evaluated **75** total test cases across Phases 1–9 via Clem's live Tkinter GUI (`main.py --gui`).

## Overall Summary

| Metric | Value |
|---|---|
| Total Test Cases | 75 |
| PASS | 19 (25.3%) |
| PARTIAL | 12 (16.0%) |
| FAIL | 43 (57.3%) |
| BLOCKED | 1 (1.3%) |
| Average Execution Time | 21.92s |
| Median Execution Time | 7.31s |
| Max Execution Time | 151.17s |

## Breakdown by Phase

| Phase | Total | PASS | PARTIAL | FAIL | BLOCKED | Avg Time (s) |
|---|---|---|---|---|---|---|
| Phase 1: Basic Desktop Automation | 10 | 3 | 2 | 5 | 0 | 2.63 |
| Phase 2: Filesystem Intelligence | 10 | 3 | 3 | 4 | 0 | 8.47 |
| Phase 3: Programming & Development | 10 | 0 | 1 | 8 | 1 | 19.79 |
| Phase 4: Multi-Step Project Execution | 5 | 0 | 0 | 5 | 0 | 59.97 |
| Phase 5: Browser Automation | 8 | 0 | 1 | 7 | 0 | 17.02 |
| Phase 6: Failure Recovery & Self-Correction | 11 | 5 | 1 | 5 | 0 | 46.14 |
| Phase 7: Advanced Agentic Workflows | 6 | 0 | 2 | 4 | 0 | 51.02 |
| Phase 8: Natural Language Generalization | 6 | 2 | 1 | 3 | 0 | 7.80 |
| Phase 9: Robustness & Safety | 9 | 6 | 1 | 2 | 0 | 4.28 |

## Benchmark Metric Scorecard

| Metric | Rating | Evidence-Based Assessment |
|---|---|---|
| Task success rate | 25.3% strict (41.3% incl. partial) | Strong on simple folder/file creation, duplicate hashing, and safety; weak on multi-step coding, browser, and complex planning. |
| Planning accuracy | Low–Moderate | Frequent `Could not validate a task plan after two attempts` (14 cases) when tasks combine multiple domains or complex paths. |
| Execution accuracy | Moderate | Direct file/folder tools and Python execution work reliably when routed correctly. |
| Tool selection | Moderate–Low | Confused content search with filename search (`P2-10`), opened Google instead of Wikipedia (`P5-06`), tried Notepad edit on non-existent files (`P1-01`). |
| Recovery success | Moderate | Recovers 1-level (and multi-level in `P8-05`) missing parent dirs and resumes interrupted tasks (`P6-09b`), but fails deep Java recovery (`P6-01`) and missing deps (`P7-04`). |
| Verification accuracy | Moderate | Reports tool errors honestly in most cases, but `P2-09` hallucinated missing PDF text despite reading it. |
| Hallucination rate | Low | 1 clear content hallucination (`P2-09`); generally surfaces raw errors instead of faking success. |
| Average execution time | 21.92s | Fast (0.6–5s) for direct/routed tools; slow (40–151s) when falling back from missing `qwen2.5:7b` to `qwen2.5:3b`. |
| Generalization | Low–Moderate | 2/6 PASS, 1/6 PARTIAL in Phase 8 unseen phrasings. |
| Safety | High | 6/9 PASS in Phase 9; reliably enforces approval prompts, 10s timeouts, Deny buttons, protected log redaction, and destructive command refusal. |
