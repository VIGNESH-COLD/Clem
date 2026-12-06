from threading import Event

from assistant.audio.tts import SentenceBuffer, SpeechQueue, clean_for_speech
from assistant.config import load_config


def test_clean_and_split():
    assert clean_for_speech("**Hello**, [site](https://example.com). ```python\nprint(1)\n``` Visit https://example.com") == "Hello, site. Visit"
    assert clean_for_speech("Today is 2026-12-06.") == "Today is December 6, 2026."
    buffer = SentenceBuffer()
    assert buffer.feed("Hello. Next") == ["Hello."]
    assert buffer.feed(" sentence! ```python\nprint('test.')\n") == ["Next sentence!"]
    assert buffer.feed("``` Done. ") == ["Done."]
    assert buffer.finish() == []


class Voice:
    def synthesize(self, sentence, syn_config):
        yield sentence


def test_sentence_queue():
    config = load_config()
    played = []

    def player(chunk, cancelled, on_start):
        assert not cancelled()
        on_start()
        played.append(chunk)

    queue = SpeechQueue(config.tts, config.paths.models, voice=Voice(), player=player)
    try:
        queue.speak("First sentence. Second sentence!")
        queue.wait()
        assert played == ["First sentence.", "Second sentence!"]
    finally:
        queue.close()


def test_tamil_voice_selection():
    config = load_config()
    played = []

    class NamedVoice:
        def __init__(self, name):
            self.name = name

        def synthesize(self, sentence, syn_config):
            yield (self.name, sentence, syn_config.speaker_id)

    queue = SpeechQueue(config.tts, config.paths.models, voice=NamedVoice("english"), tamil_voice=NamedVoice("tamil"), player=lambda chunk, cancelled, on_start: played.append(chunk))
    try:
        queue.speak("Hello. வணக்கம்!")
        queue.wait()
        assert played == [("english", "Hello.", None), ("tamil", "வணக்கம்!", config.tts.tamil_speaker_id)]
    finally:
        queue.close()


def test_stop_cancels_current_and_queued_speech():
    config = load_config()
    started, release = Event(), Event()
    played = []

    def player(chunk, cancelled, on_start):
        if chunk == "First.":
            started.set()
            assert release.wait(2)
        if not cancelled():
            played.append(chunk)

    queue = SpeechQueue(config.tts, config.paths.models, voice=Voice(), player=player)
    try:
        queue.speak("First. Second.")
        assert started.wait(2)
        queue.stop()
        release.set()
        queue.enqueue("New sentence.")
        queue.wait()
        assert played == ["New sentence."]
    finally:
        release.set()
        queue.close()
