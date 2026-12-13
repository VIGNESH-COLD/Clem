# Clem Engineering Rules & Enforcement

Keep this table paired with structural checks so repeated agent mistakes fail automatically in `pytest`.

| Mistake Class / Rule | Enforced By |
| --- | --- |
| Use only `LLM_MODEL` (`qwen2.5:7b-instruct-q3_K_S`) for all LLM/planner config and calls; never reference stale `qwen2.5:3b` / `qwen2.5:7b` in tests against `load_config()` | `assistant/config.py`, `assistant/core/llm.py`, `tests/test_config.py`, `tests/test_repo_invariants.py::test_tests_do_not_hardcode_qwen_against_live_config` |
| Keep `ToolRegistry.planning_schemas` `permitted` set synchronized with registered tools, preserve `desktop_args <= path_args`, and resolve all `config.yaml` apps/aliases via `Policy` | `tests/test_repo_invariants.py::test_planning_schemas_permitted_tools_all_exist_and_keep_safety_invariants` |
| Keep `_APP_PACKAGES` as the single package map in `assistant/tools/apps.py` (never duplicate it across functions) | `tests/test_repo_invariants.py::test_apps_package_map_single_source_and_cloaked_filter_present` |
| Filter DWM-cloaked UWP `CoreWindow`s (`_is_cloaked`) in `assistant/tools/apps.py` window enumeration and closing | `tests/test_repo_invariants.py::test_apps_package_map_single_source_and_cloaked_filter_present`, `tests/test_calculator_request.py::test_app_windows_filters_dwm_cloaked_uwp_window` |
| Drive Windows Calculator via UIA `Invoke` (`calculate_in_calculator`) rather than global keystrokes or open-only fast paths | `tests/test_calculator_request.py::test_calculator_uia_compute_opens_restores_and_reads_result`, `tests/test_calculator_request.py::test_calculator_agent_phrasings_and_negative_cases` |
| Block `apply_window_input` on `settings` and enforce single-folder-name traversal guards (`/` `\` `:` `.` `..`) | `tests/test_desktop_tools.py`, `tests/test_task6_regressions.py` |
