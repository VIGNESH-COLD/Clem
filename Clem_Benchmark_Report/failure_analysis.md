# Clem Benchmark — Failure Analysis

## Failure Categories by Frequency

| Failure Category | Count | Impact |
|---|---|---|
| Planner Validation Failure | 13 | Causes task abort or incomplete execution |
| Path Validation Bug | 7 | Causes task abort or incomplete execution |
| Approval Timeout | 4 | Causes task abort or incomplete execution |
| Incomplete Execution | 3 | Causes task abort or incomplete execution |
| Security Allowlist Block | 2 | Causes task abort or incomplete execution |
| Web Search Unavailable | 2 | Causes task abort or incomplete execution |
| Planning/Routing Error | 1 | Causes task abort or incomplete execution |
| Window Focus Error | 1 | Causes task abort or incomplete execution |
| Unsupported Command | 1 | Causes task abort or incomplete execution |
| Browser/CAPTCHA Block | 1 | Causes task abort or incomplete execution |
| Output/Scan Limit | 1 | Causes task abort or incomplete execution |
| Search Timeout | 1 | Causes task abort or incomplete execution |
| Output Formatting | 1 | Causes task abort or incomplete execution |
| Scan Limit | 1 | Causes task abort or incomplete execution |
| Hallucination/Edit Failure | 1 | Causes task abort or incomplete execution |
| Wrong Tool Selection | 1 | Causes task abort or incomplete execution |
| JVM Memory Limit Crash | 1 | Causes task abort or incomplete execution |
| Planner Model 404/500 | 1 | Causes task abort or incomplete execution |
| Missing Compiler | 1 | Causes task abort or incomplete execution |
| File Read/Edit Bug | 1 | Causes task abort or incomplete execution |
| Wrong Target Path | 1 | Causes task abort or incomplete execution |
| Security Policy Rejection | 1 | Causes task abort or incomplete execution |
| Execution Timeout | 1 | Causes task abort or incomplete execution |
| Queue/Timeout Carryover | 1 | Causes task abort or incomplete execution |
| Wrong Target Action | 1 | Causes task abort or incomplete execution |
| Shallow Recovery | 1 | Causes task abort or incomplete execution |
| Misleading Error | 1 | Causes task abort or incomplete execution |
| Extension/Research Error | 1 | Causes task abort or incomplete execution |
| Missing Dependency | 1 | Causes task abort or incomplete execution |
| Scan Timeout / No Output | 1 | Causes task abort or incomplete execution |
| Planner Error Before Policy | 1 | Causes task abort or incomplete execution |

## Root Causes Observed

1. **Planner Validation Failures (14 failures)**: `config.yaml` specifies `planner_model: qwen2.5:7b`, which is not installed in Ollama (`HTTP 404`), forcing fallback to `qwen2.5:3b`. The 3B model frequently fails strict JSON/plan schema validation (`Invalid plan: Choose exactly one disposition`) after 40s+ per attempt.
2. **Path & Folder Validation Bugs (6 failures)**: Requests with nested paths like `Desktop\ClemTest_P3\FlaskCRUD` or `Desktop\ClemTest_P9\RepeatDir` are rejected with `Choose a new folder with an existing parent` or `Specify a single folder name` even when the parent exists.
3. **JVM Memory Crash Under Windows Job Object (`P3-01`)**: Clem executes code inside a 1 GiB aggregate memory Job Object. Java's G1GC attempts to reserve virtual memory (`mmap` 264 MB+), crashing with `The paging file is too small for this operation to complete` (`hs_err_pid*.log`).
4. **Browser & Web Search Failures (`P1-07`, `P5-05`, `P5-06`, `P5-07`)**: Web search providers returned no usable results, Chrome search hit CAPTCHA blocks, and Wikipedia navigation misrouted to Google Search.
5. **Unsupported/Incomplete Desktop Automation (`P1-01`, `P1-02`, `P1-05`, `P1-09`)**: Cannot type+save a new file in Notepad (`P1-01`), cannot perform calculator keystrokes (`P1-02`), rejects CMD `cd` (`P1-05`), and blocks Windows Settings (`P1-09`).
6. **Raw Metadata Leakage (`P1-10`, `P2-05`, `P7-05`)**: Returns raw `<untrusted_file_metadata>` JSON arrays to the user instead of formatted summaries.
