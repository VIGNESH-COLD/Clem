import pytest

from assistant.ui.gui import continue_voice_session


@pytest.mark.parametrize("outcome", ["done", "quiet"])
def test_continuous_voice_reopens_microphone(outcome):
    assert continue_voice_session(True, True, outcome, False)


@pytest.mark.parametrize("outcome", ["failed", "voice_stop"])
def test_voice_session_stops_on_failure_or_voice_stop(outcome):
    assert not continue_voice_session(True, True, outcome, False)


def test_cancel_and_one_shot_never_reopen_microphone():
    assert not continue_voice_session(True, True, "done", True)
    assert not continue_voice_session(True, False, "done", False)
    assert not continue_voice_session(False, True, "done", False)

def test_tray_startup_denied_keeps_gui_reachable():
    import queue
    from threading import Event
    from unittest.mock import Mock
    from assistant.ui.tray import start_tray
    icon = Mock()
    icon.run.side_effect = PermissionError()
    ready = Event()
    events = queue.Queue()
    start_tray(icon, ready, Event(), events)
    assert events.get(timeout=3)[0] == "tray_unavailable"
    assert not ready.is_set()
