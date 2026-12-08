from assistant.audio.wakeword import matches_wake_phrase, wait_for_wake
from threading import Event
from types import SimpleNamespace


def test_exact_phrase_only():
    assert matches_wake_phrase('Hey, Clem!', 'hey clem')
    assert not matches_wake_phrase('Hey Clem open Notepad', 'hey clem')
    assert not matches_wake_phrase('Clem', 'hey clem')


def test_wake_only_after_phrase():
    samples = iter(['background speech', 'Hey Clem.'])
    microphone = SimpleNamespace(record=lambda cancel: SimpleNamespace(samples=next(samples)))
    recognizer = SimpleNamespace(transcribe=lambda samples, **kw: samples)
    assert wait_for_wake(microphone, recognizer, 'hey clem', lambda: False)


def test_cancellation_during_recognition():
    stopped = Event()
    microphone = SimpleNamespace(record=lambda cancel: SimpleNamespace(samples='Hey Clem'))
    def recognize(samples, **kw):
        stopped.set()
        return samples
    recognizer = SimpleNamespace(transcribe=recognize)
    assert not wait_for_wake(microphone, recognizer, 'hey clem', stopped.is_set)
