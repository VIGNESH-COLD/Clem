from datetime import datetime
import base64
import logging
from pathlib import Path
import re
import sys
import tempfile
from types import SimpleNamespace

from PIL import Image
import pytest

from assistant.config import PROJECT_ROOT, load_config
from assistant.security.audit import AuditLog
from assistant.security.policy import Policy, PolicyError
from assistant.tools import browser_controller, desktop, pathutil
from assistant.tools.chrome_tab import ChromeTab
from assistant.tools.registry import ToolRegistry


@pytest.fixture
def policy_root(tmp_path):
    with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "data") as directory:
        root = Path(directory)
        policy = Policy(load_config(), roots=[root])
        policy.folders["pictures"] = root
        policy.folders["desktop"] = root
        yield root, policy, tmp_path / "audit.jsonl"


def test_unique_path_returns_target_then_timestamped_siblings_and_exhausts_at_100(tmp_path, monkeypatch):
    class FixedDateTime:
        @classmethod
        def now(cls):
            return datetime(2026, 12, 11, 14, 30, 5)

    monkeypatch.setattr(pathutil, "datetime", FixedDateTime)
    target = tmp_path / "shot.png"

    assert pathutil.unique_path(target) == target

    target.write_bytes(b"original")
    first = pathutil.unique_path(target)
    assert first == tmp_path / "shot_20261211_143005.png"
    assert first.parent == target.parent

    first.write_bytes(b"first")
    second = pathutil.unique_path(target)
    assert second == tmp_path / "shot_20261211_143005_1.png"

    for i in range(1, 99):
        (tmp_path / f"shot_20261211_143005_{i}.png").write_bytes(b"x")
    last = pathutil.unique_path(target)
    assert last == tmp_path / "shot_20261211_143005_99.png"

    last.write_bytes(b"99")
    with pytest.raises(PolicyError):
        pathutil.unique_path(target)


def test_capture_desktop_screenshot_collisions_and_guards(policy_root, monkeypatch):
    root, policy, audit_path = policy_root
    approvals = [False, True, True, True, True, True, True]
    registry = ToolRegistry(
        policy=policy,
        confirm=lambda _name, _args: bool(approvals and approvals.pop(0)),
        audit=AuditLog(audit_path),
    )
    desktop.register_desktop_tools(registry, client=None, model="moondream")

    colors = iter(["navy", "crimson", "green", "gold"])
    import PIL.ImageGrab as ImageGrab
    monkeypatch.setattr(ImageGrab, "grab", lambda: Image.new("RGB", (24, 18), color=next(colors, "navy")))

    # Confirmation denied
    assert registry.execute("capture_desktop_screenshot", {"path": "Pictures/desk.png"}) == "Error: action not confirmed."
    assert not (root / "desk.png").exists()

    # First capture saves exact target
    first_res = registry.execute("capture_desktop_screenshot", {"path": "Pictures/desk.png"})
    assert first_res.startswith("Saved screenshot: ")
    first_path = Path(first_res.removeprefix("Saved screenshot: "))
    assert first_path == root / "desk.png"
    assert first_path.is_file() and first_path.stat().st_size > 0
    original_bytes = first_path.read_bytes()

    # Collision saves timestamped sibling without overwriting
    second_res = registry.execute("capture_desktop_screenshot", {"path": "Pictures/desk.png"})
    assert second_res.startswith("Saved screenshot: ")
    second_path = Path(second_res.removeprefix("Saved screenshot: "))
    assert second_path != first_path
    assert second_path.parent == root
    assert re.fullmatch(r"desk_\d{8}_\d{6}(?:_\d+)?\.png", second_path.name)
    assert second_path.is_file() and second_path.stat().st_size > 0
    assert first_path.read_bytes() == original_bytes

    # JPEG allowlisted suffix works
    jpg_res = registry.execute("capture_desktop_screenshot", {"path": "Pictures/desk.jpeg"})
    assert jpg_res.startswith("Saved screenshot: ")
    jpg_path = Path(jpg_res.removeprefix("Saved screenshot: "))
    assert jpg_path.is_file() and jpg_path.stat().st_size > 0

    # Disallowed suffix rejected
    bad_suffix = registry.execute("capture_desktop_screenshot", {"path": "Pictures/desk.bmp"})
    assert bad_suffix.startswith("Error:")
    assert registry.last_status.get() == "policy_denied"

    # Missing parent directory rejected
    missing_parent = registry.execute("capture_desktop_screenshot", {"path": "Pictures/missing/desk.png"})
    assert missing_parent.startswith("Error:")
    assert registry.last_status.get() == "policy_denied"

    # Cancellation checked inside tool
    checks = iter([False, False, False, True])
    token = registry.cancellation.set(lambda: next(checks, True))
    try:
        cancelled = registry.execute("capture_desktop_screenshot", {"path": "Pictures/cancel.png"})
    finally:
        registry.cancellation.reset(token)
    assert cancelled == "Error: Request cancelled."
    assert registry.last_status.get() == "policy_denied"


def test_capture_desktop_screenshot_exhausted_collisions_raises_policy_error(policy_root, monkeypatch):
    root, policy, audit_path = policy_root

    class FixedDateTime:
        @classmethod
        def now(cls):
            return datetime(2026, 12, 11, 15, 0, 0)

    monkeypatch.setattr(pathutil, "datetime", FixedDateTime)
    registry = ToolRegistry(policy=policy, confirm=lambda *_: True, audit=AuditLog(audit_path))
    desktop.register_desktop_tools(registry, client=None, model="moondream")

    import PIL.ImageGrab as ImageGrab
    monkeypatch.setattr(ImageGrab, "grab", lambda: Image.new("RGB", (16, 16), color="blue"))

    (root / "full.png").write_bytes(b"0")
    (root / "full_20261211_150000.png").write_bytes(b"0")
    for i in range(1, 100):
        (root / f"full_20261211_150000_{i}.png").write_bytes(b"x")

    res = registry.execute("capture_desktop_screenshot", {"path": "Pictures/full.png"})
    assert res.startswith("Error:")
    assert registry.last_status.get() == "policy_denied"
    assert isinstance(registry.last_exception.get(), PolicyError)


def _install_fake_playwright(monkeypatch, png_payloads):
    class FakePage:
        url = "https://example.org"

        def is_closed(self):
            return False

        def set_default_timeout(self, _ms):
            pass

        def goto(self, url, wait_until="domcontentloaded"):
            self.url = url
            return SimpleNamespace(ok=True)

        def title(self):
            return "Example Domain"

        def screenshot(self, type="png"):
            assert type == "png"
            return next(png_payloads)

    fake_page = FakePage()
    fake_browser = SimpleNamespace(
        is_connected=lambda: True,
        new_page=lambda accept_downloads=False: fake_page,
        close=lambda: None,
    )
    fake_engine = SimpleNamespace(
        chromium=SimpleNamespace(launch=lambda **kwargs: fake_browser),
        stop=lambda: None,
    )
    fake_module = SimpleNamespace(sync_playwright=lambda: SimpleNamespace(start=lambda: fake_engine))
    monkeypatch.setitem(sys.modules, "playwright", SimpleNamespace(sync_api=fake_module))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", fake_module)


def test_browser_screenshot_playwright_collisions_and_guards(policy_root, monkeypatch):
    root, policy, audit_path = policy_root
    payloads = iter([b"\x89PNG-first", b"\x89PNG-second"])
    _install_fake_playwright(monkeypatch, payloads)

    approvals = [False]
    registry = ToolRegistry(
        policy=policy,
        confirm=lambda _name, _args: bool(approvals and approvals.pop(0)),
        audit=AuditLog(audit_path),
    )
    browser_controller.register_browser_tools(registry)

    assert registry.is_explicit_only("browser_screenshot")
    visit_res = registry.execute("browse_page", {"action": "visit", "target": "https://example.org"})
    assert not visit_res.startswith("Error:")

    # Suffix allowlist
    assert registry.execute("browser_screenshot", {"path": "Pictures/shot.jpg"}) == "Error: Specify a new PNG filename."

    # Missing parent directory
    missing = registry.execute("browser_screenshot", {"path": "Pictures/missing/shot.png"})
    assert missing.startswith("Error:")
    assert registry.last_status.get() == "policy_denied"
    assert isinstance(registry.last_exception.get(), PolicyError)

    # Confirmation denial (when confirmation is required/forced)
    denied = registry.execute("browser_screenshot", {"path": "Pictures/shot.png"}, force_confirm=True)
    assert denied == "Error: action not confirmed."

    # Cancellation check inside browser_screenshot
    checks = iter([False, False, False, True])
    token = registry.cancellation.set(lambda: next(checks, True))
    try:
        cancelled = registry.execute("browser_screenshot", {"path": "Pictures/shot.png"})
    finally:
        registry.cancellation.reset(token)
    assert cancelled == "Error: Request cancelled."
    assert registry.last_status.get() == "policy_denied"

    # First save
    first_res = registry.execute("browser_screenshot", {"path": "Pictures/shot.png"})
    assert first_res == f"Saved browser screenshot: {root / 'shot.png'}"
    assert (root / "shot.png").read_bytes() == b"\x89PNG-first"

    # Second save collides into timestamped sibling without overwriting
    second_res = registry.execute("browser_screenshot", {"path": "Pictures/shot.png"})
    assert second_res.startswith("Saved browser screenshot: ")
    sibling = Path(second_res.removeprefix("Saved browser screenshot: "))
    assert sibling != root / "shot.png"
    assert sibling.parent == root
    assert re.fullmatch(r"shot_\d{8}_\d{6}(?:_\d+)?\.png", sibling.name)
    assert sibling.read_bytes() == b"\x89PNG-second"
    assert (root / "shot.png").read_bytes() == b"\x89PNG-first"

    # Exhausting 100 collision tries raises PolicyError
    class FixedDateTime:
        @classmethod
        def now(cls):
            return datetime(2026, 12, 11, 15, 30, 0)

    monkeypatch.setattr(pathutil, "datetime", FixedDateTime)
    (root / "full_pw.png").write_bytes(b"0")
    (root / "full_pw_20261211_153000.png").write_bytes(b"0")
    for i in range(1, 100):
        (root / f"full_pw_20261211_153000_{i}.png").write_bytes(b"x")
    exhausted = registry.execute("browser_screenshot", {"path": "Pictures/full_pw.png"})
    assert exhausted.startswith("Error:")
    assert registry.last_status.get() == "policy_denied"
    assert isinstance(registry.last_exception.get(), PolicyError)


def test_chrome_tab_screenshot_collisions_and_exhaustion(policy_root, monkeypatch):
    root, policy, audit_path = policy_root

    class FixedDateTime:
        @classmethod
        def now(cls):
            return datetime(2026, 12, 11, 16, 15, 0)

    monkeypatch.setattr(pathutil, "datetime", FixedDateTime)

    # Direct ChromeTab unit check
    tab = ChromeTab.__new__(ChromeTab)
    png_one = b"\x89PNG-tab-1"
    png_two = b"\x89PNG-tab-2"
    replies = iter([
        {"data": base64.b64encode(png_one).decode("ascii")},
        {"data": base64.b64encode(png_two).decode("ascii")},
    ])
    tab.command = lambda method, **params: next(replies)

    target = root / "tab.png"
    first = tab.interact("screenshot", str(target))
    assert first == f"Saved browser screenshot: {target}"
    assert target.read_bytes() == png_one

    second = tab.interact("screenshot", str(target))
    expected_sibling = root / "tab_20261211_161500.png"
    assert second == f"Saved browser screenshot: {expected_sibling}"
    assert expected_sibling.read_bytes() == png_two
    assert target.read_bytes() == png_one

    with pytest.raises(PolicyError):
        tab.interact("screenshot", str(root / "missing" / "tab.png"))

    for i in range(1, 100):
        (root / f"tab_20261211_161500_{i}.png").write_bytes(b"x")
    with pytest.raises(PolicyError):
        tab.interact("screenshot", str(target))

    # Through browser_controller fallback when Playwright is unavailable
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)

    class FakeChromeTab:
        def __init__(self):
            self.process = SimpleNamespace(poll=lambda: None)

        def close(self):
            pass

        def interact(self, action, target_arg, value=""):
            if action == "visit":
                return '{"url": "https://example.org", "title": "Example"}'
            if action == "screenshot":
                delegate = ChromeTab.__new__(ChromeTab)
                delegate.command = lambda _method, **_params: {
                    "data": base64.b64encode(b"\x89PNG-fallback").decode("ascii")
                }
                return delegate.interact("screenshot", target_arg, value)
            raise AssertionError(f"Unexpected action: {action}")

    monkeypatch.setattr("assistant.tools.chrome_tab.ChromeTab", FakeChromeTab)
    registry = ToolRegistry(policy=policy, audit=AuditLog(audit_path))
    browser_controller.register_browser_tools(registry)
    assert not registry.execute("browse_page", {"action": "visit", "target": "https://example.org"}).startswith("Error:")

    fallback_res = registry.execute("browser_screenshot", {"path": "Pictures/fallback.png"})
    assert fallback_res == f"Saved browser screenshot: {root / 'fallback.png'}"
    assert (root / "fallback.png").read_bytes() == b"\x89PNG-fallback"

    exhausted = registry.execute("browser_screenshot", {"path": "Pictures/tab.png"})
    assert exhausted.startswith("Error:")
    assert registry.last_status.get() == "policy_denied"
    assert isinstance(registry.last_exception.get(), PolicyError)


def test_verify_visible_image_logs_duration_and_strict_verdict(caplog, monkeypatch):
    ticks = iter([10.0, 10.25, 20.0, 20.5, 30.0, 30.125])
    monkeypatch.setattr(desktop.time, "perf_counter", lambda: next(ticks))

    class FakeVisionClient:
        def __init__(self, reply: str):
            self.reply = reply

        def chat(self, **_kwargs):
            return {"message": {"content": self.reply}}

    img = Image.new("RGB", (32, 32), color="white")
    with caplog.at_level(logging.INFO, logger="clem"):
        assert desktop.verify_visible_image(FakeVisionClient(" match "), "moondream", img, "open") == "MATCH"
        assert desktop.verify_visible_image(FakeVisionClient("MISMATCH"), "moondream", img, "open") == "MISMATCH"
        assert desktop.verify_visible_image(FakeVisionClient("MATCH; click now"), "moondream", img, "open") == "UNCERTAIN"

    messages = [record.getMessage() for record in caplog.records if record.name == "clem"]
    assert any("0.250s" in msg and "MATCH" in msg for msg in messages)
    assert any("0.500s" in msg and "MISMATCH" in msg for msg in messages)
    assert any("0.125s" in msg and "UNCERTAIN" in msg for msg in messages)
