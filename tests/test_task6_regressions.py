import pytest

from assistant.core.agent import Agent
from assistant.security.audit import AuditLog
from assistant.tools.registry import ToolRegistry


class UnusedLLM:
    def chat(self, *args, **kwargs):
        raise AssertionError("Direct deterministic routes must not invoke the LLM")


@pytest.mark.parametrize("bad_name", ["a/b", r"a\b", "C:foo", ".", ".."])
@pytest.mark.parametrize(
    "prompt_template",
    [
        "create folder named {name}",
        "create folder named {name} in Desktop",
    ],
)
def test_task6a_rejects_invalid_single_folder_names(tmp_path, bad_name, prompt_template):
    registry = ToolRegistry(audit=AuditLog(tmp_path / "audit.jsonl"))
    calls = []

    @registry.tool()
    def create_folder(path: str) -> str:
        calls.append(path)
        return f"Created folder: {path}"

    reply = Agent(UnusedLLM(), registry).reply(prompt_template.format(name=bad_name))
    assert reply == "Specify a single folder name."
    assert calls == []


def test_task6a_explicit_nested_folder_path_still_routes_to_create_folder(tmp_path):
    registry = ToolRegistry(audit=AuditLog(tmp_path / "audit.jsonl"))
    calls = []

    @registry.tool()
    def create_folder(path: str) -> str:
        calls.append(("create_folder", {"path": path}))
        return f"Created folder: {path}"

    reply = Agent(UnusedLLM(), registry).reply("create folder at Desktop/a/b")
    assert reply == "Created folder: Desktop/a/b"
    assert calls == [("create_folder", {"path": "Desktop/a/b"})]


@pytest.mark.parametrize(
    ("prompt", "expected_calls"),
    [
        (
            "open chrome and search for python",
            [("open_chrome_target", {"target": "python"})],
        ),
        (
            "open chrome and search python",
            [("open_chrome_target", {"target": "python"})],
        ),
        (
            "open chrome, search for python",
            [("open_chrome_target", {"target": "python"})],
        ),
        (
            "open chrome and search the web python",
            [("open_chrome_target", {"target": "python"})],
        ),
        (
            "open chrome and search for python and open the first result",
            [
                ("browse_page", {"action": "search", "target": "python"}),
                ("browse_page", {"action": "result", "target": "1"}),
            ],
        ),
        (
            "open chrome and search python and open the first result",
            [
                ("browse_page", {"action": "search", "target": "python"}),
                ("browse_page", {"action": "result", "target": "1"}),
            ],
        ),
        (
            "open chrome and search for python and open a relevant result",
            [
                ("browse_page", {"action": "search", "target": "python"}),
                ("browse_page", {"action": "relevant", "target": "python"}),
            ],
        ),
        (
            "open chrome and search python and open a relevant result",
            [
                ("browse_page", {"action": "search", "target": "python"}),
                ("browse_page", {"action": "relevant", "target": "python"}),
            ],
        ),
    ],
)
def test_task8_open_chrome_routing(tmp_path, prompt, expected_calls):
    registry = ToolRegistry(audit=AuditLog(tmp_path / "audit.jsonl"))
    calls = []

    @registry.tool()
    def browse_page(action: str, target: str) -> str:
        calls.append(("browse_page", {"action": action, "target": target}))
        return f"browse:{action}:{target}"

    @registry.tool(explicit_only=True)
    def open_chrome_target(target: str) -> str:
        calls.append(("open_chrome_target", {"target": target}))
        return f"chrome:{target}"

    reply = Agent(UnusedLLM(), registry).reply(prompt)
    assert calls == expected_calls
    expected_tool, expected_args = expected_calls[-1]
    if expected_tool == "open_chrome_target":
        assert reply == f"chrome:{expected_args['target']}"
    else:
        assert reply == f"browse:{expected_args['action']}:{expected_args['target']}"
