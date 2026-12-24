"""Whisper hears more than Moonshine, and on silence it can hear things that were never said."""

from typing import Any

import pytest

from server.config import speech
from server.speech import heard_in, phantom


def segment(text: str, no_speech: float = 0.01, compression: float = 1.2) -> dict[str, Any]:
    return {"text": text, "no_speech_prob": no_speech, "compression_ratio": compression}


def test_what_was_said_is_kept() -> None:
    result = {"segments": [segment(" My name is Anika R J."), segment(" Born 17 March 1987. ")]}
    assert heard_in(result) == "My name is Anika R J. Born 17 March 1987."


def test_a_line_heard_in_silence_is_dropped() -> None:
    """Whisper's best-known invention: "Thank you." in a stretch with nobody speaking."""
    assert heard_in({"segments": [segment(" Thank you.", no_speech=0.9)]}) == ""


def test_the_same_words_over_and_over_are_dropped() -> None:
    looping = segment(" yes yes yes yes yes yes yes yes yes yes yes yes", compression=3.1)
    assert heard_in({"segments": [segment(" Yes."), looping]}) == "Yes."


def test_nothing_heard_is_nothing() -> None:
    assert heard_in({"segments": []}) == ""
    assert heard_in({}) == ""


@pytest.mark.parametrize(
    "words", ["Thank you.", "thank you", "you", "Thanks for watching!", "Bye.", "Thank you very much."]
)
def test_what_whisper_hears_in_noise_needs_a_second_opinion(words: str) -> None:
    """From a real call: in eight bits of noise Whisper heard "Thank you." seven times and "you" once. Moonshine
    heard nothing in any of them.
    Alone, "Thank you." is a goodbye once the result is told, and "Bye." is one at any time."""
    assert phantom(words)


@pytest.mark.parametrize(
    "words",
    ["Thank you, but Tuesday doesn't work.", "Yes. Thank you.", "I am Anika RJ.", "Okay, bye then.", ""],
)
def test_anything_more_is_taken_as_said(words: str) -> None:
    assert not phantom(words)


def test_whisper_is_a_choice_that_needs_no_key() -> None:
    assert speech({"SPEECH": "whisper"}) == "whisper"
    assert speech({"SPEECH": "whisper", "DEEPGRAM_API_KEY": "x"}) == "whisper"
