from types import SimpleNamespace

import numpy as np

from assistant.audio import mic
from assistant.audio.stt import SpeechRecognizer
from assistant.audio.voice_loop import VoiceControls
from assistant.audio import voice_loop
from assistant.config import load_config


def test_capture_stops_after_silence(monkeypatch):
    settings = load_config().audio.model_copy(update={"silence_ms": 64})
    states = iter([False, True, True, False, False])

    class Detector:
        def reset(self):
            pass

        def is_speech(self, frame):
            return next(states)

    class Stream:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self, frames):
            return np.zeros((frames, 1), dtype=np.float32), False

    monkeypatch.setattr(mic.sd, "InputStream", lambda **kwargs: Stream())
    recording = mic.Microphone(settings, vad=Detector()).record()
    assert recording is not None and len(recording.samples) == 5 * 512
    assert mic.Microphone(settings, vad=Detector()).record(lambda: True) is None


def test_transcription_settings_and_short_filter():
    class Model:
        def transcribe(self, samples, **kwargs):
            assert kwargs["beam_size"] == 1 and kwargs["vad_filter"] is True
            assert kwargs["language"] is None
            return [SimpleNamespace(text=" Open Notepad.")], None

    stt = SpeechRecognizer(load_config().stt, model=Model())
    assert stt.transcribe(np.zeros(512, dtype=np.float32)) == "Open Notepad."
    assert stt.transcribe(np.array([], dtype=np.float32)) == ""


def test_hotkey_barge_in_and_emergency_stop():
    stops = []
    controls = VoiceControls(SimpleNamespace(stop=lambda: stops.append(True)))
    controls.activate()
    assert controls.trigger.is_set() and controls.cancelled()
    assert controls.begin_recording() and not controls.cancelled()
    controls.activate()  # Ignore duplicate trigger while already recording.
    assert len(stops) == 1
    controls.recording.clear()
    controls.activate()
    assert controls.cancelled() and controls.trigger.is_set()
    controls.emergency_stop()
    assert not controls.begin_recording() and controls.shutdown.is_set()


def test_continuous_session_uses_one_activation(monkeypatch):
    config = load_config()
    spoken = []
    waits = []
    speech = SimpleNamespace(stop=lambda: None, speak=lambda text, **kwargs: spoken.append(text), wait=lambda: waits.append(True))
    controls = VoiceControls(speech)
    captures = iter([SimpleNamespace(samples=np.zeros(512), ended_at=0), SimpleNamespace(samples=np.zeros(512), ended_at=0), None])
    transcripts = iter(["Hello", "Open Notepad"])
    monkeypatch.setattr(voice_loop.sd, "check_input_settings", lambda **kwargs: None)
    monkeypatch.setattr(voice_loop, "Microphone", lambda settings: SimpleNamespace(record=lambda cancelled: next(captures)))
    monkeypatch.setattr(voice_loop, "SpeechRecognizer", lambda settings: SimpleNamespace(transcribe=lambda samples: next(transcripts)))
    monkeypatch.setattr(voice_loop.keyboard, "add_hotkey", lambda *args, **kwargs: object())
    monkeypatch.setattr(voice_loop.keyboard, "remove_hotkey", lambda handle: None)
    controls.activate()
    def wait(timeout):
        if controls.trigger.is_set():
            return True
        controls.emergency_stop()
        return False
    monkeypatch.setattr(controls.trigger, "wait", wait)
    agent = SimpleNamespace(reply=lambda text, **kwargs: text)
    voice_loop.run_voice_loop(config, agent, speech, controls)
    assert spoken == ["Hello", "Open Notepad"]
    assert waits == [True, True]


def test_spoken_close_confirmation(monkeypatch):
    config = load_config()
    speech = SimpleNamespace(stop=lambda: None, speak=lambda *a, **kw: None, wait=lambda: None)
    controls = VoiceControls(speech)
    recording = SimpleNamespace(samples=np.zeros(512), ended_at=0)
    answers = iter(["Close Notepad.", "Yes.", "no", "yes please"])
    def transcribe(samples, **kwargs):
        if kwargs:
            assert kwargs["language_hint"] == "en"
        return next(answers)
    monkeypatch.setattr(voice_loop.sd, "check_input_settings", lambda **kw: None)
    monkeypatch.setattr(voice_loop, "Microphone", lambda settings: SimpleNamespace(record=lambda expired: recording))
    monkeypatch.setattr(voice_loop, "SpeechRecognizer", lambda settings: SimpleNamespace(transcribe=transcribe))
    monkeypatch.setattr(voice_loop.keyboard, "add_hotkey", lambda *a, **kw: None)
    monkeypatch.setattr(voice_loop.keyboard, "remove_hotkey", lambda handle: None)
    controls.activate()
    def reply(text, **kwargs):
        assert [controls.confirm_close("notepad") for _ in range(3)] == [True, False, False]
        controls.emergency_stop()
        return ""
    voice_loop.run_voice_loop(config, SimpleNamespace(reply=reply), speech, controls)
