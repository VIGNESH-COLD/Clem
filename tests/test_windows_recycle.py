"""Disposable Windows Shell tests. Never operate on the real thambi folder."""

import os
import sys
from pathlib import Path

import pytest
from send2trash import send2trash

from assistant.security.policy import known_folder
from assistant.tools.recycle import RecycleFailure, classify, recycle

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows Shell only")


@pytest.mark.parametrize("kind", ["file", "empty", "nested", "contents", "unicode"])
def test_disposable_items_recycle(tmp_path, kind):
    target = tmp_path / ("தமிழ் folder" if kind == "unicode" else "item")
    if kind == "file":
        target.write_text("sample", encoding="utf-8")
    else:
        target.mkdir()
        if kind == "nested":
            (target / "sub").mkdir()
            (target / "sub" / "data.txt").write_text("sample")
        elif kind in ("contents", "unicode"):
            (target / "data.txt").write_text("sample")
    result = recycle(target, send2trash)
    assert result.recycled and result.verified and result.category == "success"
    assert not target.exists()


@pytest.mark.skipif(os.environ.get("CLEM_LIVE_DESKTOP_RECYCLE") != "1",
                    reason="Run only in an interactive Windows session with Desktop write access")
def test_disposable_configured_desktop():
    desktop = known_folder("Desktop")
    if not desktop.is_dir():
        pytest.skip("Configured Desktop unavailable")
    import tempfile
    # tempfile makes a uniquely named folder on the user's actual Desktop.
    with tempfile.TemporaryDirectory(prefix="clem-recycle-test-", dir=desktop) as name:
        target = Path(name) / "nested"
        target.mkdir()
        (target / "note.txt").write_text("test")
        assert recycle(target, send2trash).verified
        assert not target.exists()
    assert desktop == known_folder("Desktop")


def test_missing_and_denied_preserve_original(tmp_path):
    target = tmp_path / "keep"
    with pytest.raises(RecycleFailure) as missing:
        recycle(target, send2trash)
    assert missing.value.result.category == "missing"
    target.mkdir()
    def deny(_):
        raise OSError(None, "Access denied", str(target), -2147024891)
    with pytest.raises(RecycleFailure) as denied:
        recycle(target, deny)
    assert denied.value.result.category == "access_denied"
    assert denied.value.result.hresult == 0x80070005
    assert target.exists()


def test_sharing_violation_preserves_original(tmp_path):
    target = tmp_path / "locked"
    target.mkdir()
    def locked(_):
        raise OSError(None, "Sharing violation", str(target), -2147024864)
    with pytest.raises(RecycleFailure) as failure:
        recycle(target, locked)
    assert failure.value.result.category == "sharing_violation"
    assert target.exists()


def test_reparse_point_never_followed(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("safe")
    link = tmp_path / "link"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Creating links requires privilege or Developer Mode")
    with pytest.raises(RecycleFailure) as failure:
        recycle(link, lambda _: pytest.fail("Shell should not be called"))
    assert failure.value.result.category == "reparse_point"
    assert (outside / "keep.txt").exists()


@pytest.mark.skip(reason="Real Desktop/thambi requires fresh explicit approval; never run in automation")
def test_real_thambi_manual_acceptance():
    target = known_folder("Desktop") / "thambi"
    assert recycle(target, send2trash).verified
