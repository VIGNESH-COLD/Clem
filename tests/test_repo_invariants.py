import ast
from pathlib import Path
from types import SimpleNamespace

from assistant.config import LLM_MODEL, PROJECT_ROOT, load_config
from assistant.security.audit import AuditLog
from assistant.security.policy import Policy
from assistant.tools import apps, browser_controller, code_executor, desktop, diagnostics, files, terminal_manager, web
from assistant.tools.registry import ToolRegistry


def test_tests_do_not_hardcode_qwen_against_live_config():
    """Class A: tests reading load_config() must use the locked LLM_MODEL, not stale qwen2.5:3b/7b literals."""
    config = load_config()
    assert LLM_MODEL == "qwen2.5:7b-instruct-q3_K_S"
    assert config.llm.model == LLM_MODEL
    assert config.llm.planner_model == LLM_MODEL

    offenders = []
    for path in sorted((PROJECT_ROOT / "tests").glob("test_*.py")):
        if path.name == "test_repo_invariants.py":
            continue
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            fn_src = ast.get_source_segment(source, node) or ""
            if "load_config()" in fn_src and ("qwen2.5:3b" in fn_src or '"qwen2.5:7b"' in fn_src):
                offenders.append(f"{path.name}:{node.name}")
    assert offenders == [], (
        "Tests must not hardcode stale 'qwen2.5:3b' or 'qwen2.5:7b' against load_config(). "
        "Use LLM_MODEL / model.settings.model instead: " + ", ".join(offenders)
    )


def test_planning_schemas_permitted_tools_all_exist_and_keep_safety_invariants(tmp_path):
    """Class B: hand-synced planning allowlist must match real registered tools and safety rules."""
    config = load_config()
    policy = Policy(config)
    registry = ToolRegistry(policy=policy, confirm=lambda *_: True, audit=AuditLog(tmp_path / "audit.jsonl"))
    client = SimpleNamespace()
    apps.register_app_tools(registry, policy, client, config.vision_model)
    diagnostics.register_diagnostics(registry, policy)
    files.register_file_tools(registry, policy, config.file_tools)
    browser_controller.register_browser_tools(registry)
    code_executor.register_code_tools(registry)
    terminal_manager.register_terminal_tools(registry)
    web.register_web_tools(registry)
    desktop.register_desktop_tools(registry, client, config.vision_model)

    # Extract the permitted set directly from ToolRegistry.planning_schemas AST so typos are caught.
    reg_source = (PROJECT_ROOT / "assistant" / "tools" / "registry.py").read_text(encoding="utf-8")
    reg_tree = ast.parse(reg_source)
    permitted: set[str] = set()
    for node in ast.walk(reg_tree):
        if isinstance(node, ast.FunctionDef) and node.name == "planning_schemas":
            for inner in ast.walk(node):
                if isinstance(inner, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == "permitted" for t in inner.targets
                ) and isinstance(inner.value, ast.Set):
                    permitted = {elt.value for elt in inner.value.elts if isinstance(elt, ast.Constant)}
                    break

    assert permitted, "Could not locate permitted tool set in ToolRegistry.planning_schemas"
    missing = permitted - set(registry._tools)
    assert missing == set(), f"planning_schemas permitted set references unregistered tools: {sorted(missing)}"
    assert "calculate_in_calculator" in permitted

    # Every tool must preserve desktop_args <= path_args.
    for name, (_, _, _, path_args, _) in registry._tools.items():
        assert set(registry._desktop_args[name]) <= set(path_args), f"Unchecked desktop_args on {name}"

    # Every configured app and alias in config.yaml must resolve cleanly.
    for app_name in config.apps:
        assert policy.resolve_app(app_name)
    for alias, target in config.app_aliases.items():
        if target.casefold().strip() in policy.apps:
            assert policy.canonical_app_name(alias) == target.casefold().strip()


def test_apps_package_map_single_source_and_cloaked_filter_present():
    """Class B/C: apps.py must keep one _APP_PACKAGES source of truth and filter cloaked UWP windows."""
    apps_source = (PROJECT_ROOT / "assistant" / "tools" / "apps.py").read_text(encoding="utf-8")
    assert apps_source.count("Microsoft.WindowsNotepad") == 1, "Duplicated package map in apps.py; use _APP_PACKAGES"
    assert "_is_cloaked" in apps_source, "apps.py must filter DWM-cloaked UWP windows via _is_cloaked"
