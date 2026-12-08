"""Opt-in local wake phrase detection using the existing offline recognizer."""

import logging
import re

logger = logging.getLogger('clem')


def matches_wake_phrase(transcript: str, phrase: str) -> bool:
    def normalized(value):
        return re.findall(r'\w+', value.casefold())
    expected = normalized(phrase)
    return bool(expected) and normalized(transcript) == expected


def wait_for_wake(microphone, recognizer, phrase, cancelled):
    """Listen locally until the exact phrase is heard; never execute the wake transcript."""
    while not cancelled():
        recording = microphone.record(cancelled)
        if recording is None or cancelled():
            continue
        transcript = recognizer.transcribe(recording.samples, language_hint='en')
        if not cancelled() and matches_wake_phrase(transcript, phrase):
            logger.info('Wake phrase detected')
            return True
    return False
