from assistant.tools.registry import ToolRegistry


def test_schema_validation_and_policy():
    registry = ToolRegistry()

    @registry.tool(risk="safe")
    def repeat(text: str, count: int = 1) -> str:
        """Repeat text."""
        return text * count

    @registry.tool(risk="confirm")
    def forbidden() -> str:
        raise AssertionError("Must not run")

    schema = registry.get_tool_schemas()[0]["function"]
    assert schema["description"] == "Repeat text."
    assert schema["parameters"]["required"] == ["text"]
    assert registry.execute("repeat", {"text": "a"}) == "a"
    assert registry.execute("repeat", {"text": "a", "count": 2}) == "aa"
    assert registry.execute("repeat", {"text": "a", "count": "2"}).startswith("Error:")
    assert registry.execute("repeat", {"text": "a", "extra": 1}).startswith("Error:")
    assert registry.execute("missing", {}).startswith("Error:")
    assert registry.execute("forbidden", {}).startswith("Error:")
    assert len(registry.get_tool_schemas()) == 1
