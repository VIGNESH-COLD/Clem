from assistant.tools.browser_relevance import relevant_url
from assistant.tools.vscode_diagnostics import discover


def test_discover_from_cli(tmp_path, monkeypatch):
    editor = tmp_path / "Code.exe"
    editor.touch()
    cli = tmp_path / "bin" / "code.cmd"
    monkeypatch.setattr("assistant.tools.vscode_diagnostics.shutil.which", lambda _: str(cli))
    assert editor in discover()


def test_relevance_requires_query_match():
    candidates = [{"title": "Unrelated news", "url": "https://example.org/news"},
                  {"title": "Docker tutorials", "url": "https://example.org/docker"}]
    assert relevant_url("Docker tutorials", candidates) == candidates[1]["url"]
    assert relevant_url("Java Spring Boot", candidates) is None
