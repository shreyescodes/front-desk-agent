"""Parakeet and Whisper hear more than Moonshine, and in a noise they can hear things that were never said."""

from typing import Any

import numpy as np
import pytest

from server import speech as ears
from server.config import speech
from server.speech import LocalEars, ears_and_voice, heard_in, phantom, without_silence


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
    "words",
    ["Thank you.", "thank you", "you", "Thanks for watching!", "Bye.", "Thank you very much."]
    + ["Yeah.", "Okay.", "'Kay.", "Mm-hmm.", "Mm", "Uh", "Yes."],
)
def test_what_they_hear_in_noise_needs_a_second_opinion(words: str) -> None:
    """Parakeet heard the ones on the second line in made-up noises, "Yes." aside. From a real call: in eight bits of noise Whisper heard "Thank you." seven times and "you" once. Moonshine
    heard nothing in any of them.
    Alone, "Thank you." is a goodbye once the result is told, and "Bye." is one at any time."""
    assert phantom(words)


@pytest.mark.parametrize(
    "words",
    ["Thank you, but Tuesday doesn't work.", "Yes. Thank you.", "I am Anika RJ.", "Okay, bye then.", ""]
    + ["Yes, book it.", "No.", "Nope."],
)
def test_anything_more_is_taken_as_said(words: str) -> None:
    assert not phantom(words)


def test_whisper_is_a_choice_that_needs_no_key() -> None:
    assert speech({"SPEECH": "whisper"}) == "whisper"
    assert speech({"SPEECH": "whisper", "DEEPGRAM_API_KEY": "x"}) == "whisper"


@pytest.mark.parametrize(
    ("first", "second", "taken"),
    [
        ("Yeah.", "", ""),  # a cough may not book an appointment
        ("Yeah.", "Yellow.", "Yeah."),  # there was a word. The better ears say which
        ("Mm-hmm.", "7890", "7890"),  # from a spoken call: the end of a phone number
        ("", "five oh six", "five oh six"),
        ("", "Yes.", ""),  # one pair of ears is not enough, whichever it is
        ("Mm-hmm.", "Mm.", "Mm-hmm."),
        ("", "", ""),
        ("No.", "", "No."),  # to lose a no is worse than to hear one too many
        ("My name is Shreyas Gowda.", "anything", "My name is Shreyas Gowda."),
    ],
)
def test_a_lone_yes_needs_both_pairs_of_ears(
    monkeypatch: pytest.MonkeyPatch, first: str, second: str, taken: str
) -> None:
    monkeypatch.setattr(ears, "load_parakeet", lambda: first)
    monkeypatch.setattr(ears, "load_moonshine", lambda: second)
    monkeypatch.setattr(ears, "listen", lambda model, sound: model)
    hearing = LocalEars.__new__(LocalEars)
    assert hearing._hear(np.full(8000, 9000, np.int16).tobytes()) == taken


def test_the_silence_around_a_word_goes() -> None:
    word = np.full(3200, 0.5, np.float32)
    around = np.concatenate([np.zeros(16000, np.float32), word, np.zeros(16000, np.float32)])
    assert len(without_silence(around)) == 3200 + 2 * 3200
    assert len(without_silence(np.zeros(100, np.float32))) == 100


@pytest.mark.parametrize(("given", "used"), [(None, "en"), ("", "en"), ("en-IN", "en-IN")])
def test_deepgram_is_told_which_english(
    monkeypatch: pytest.MonkeyPatch, given: str | None, used: str
) -> None:
    monkeypatch.setenv("SPEECH", "deepgram")
    monkeypatch.setenv("DEEPGRAM_API_KEY", "none")
    monkeypatch.delenv("CALLER_LANGUAGE", raising=False)  # exercise the default and the legacy setting
    monkeypatch.delenv("DEEPGRAM_LANGUAGE", raising=False)
    if given is not None:
        monkeypatch.setenv("DEEPGRAM_LANGUAGE", given)
    hearing, _ = ears_and_voice()
    assert str(hearing._settings.language) == used  # type: ignore[union-attr]


async def test_the_pieces_of_a_turn_are_heard_again_as_one(monkeypatch: pytest.MonkeyPatch) -> None:
    hearing, given = LocalEars.__new__(LocalEars), list[int]()
    hearing._turn_sound, hearing._user_id = [], ""

    def hear(audio: bytes) -> str:
        given.append(len(audio) // 2)
        return "words"

    monkeypatch.setattr(hearing, "_hear", hear)
    word = np.full(3200, 9000, np.int16).tobytes()
    quiet = bytes(2 * 16000)
    async for _ in hearing.run_stt(quiet + word + quiet):
        pass
    assert await hearing.whole_turn() == "", "one piece was already heard whole"
    for _ in range(2):
        async for _ in hearing.run_stt(quiet + word + quiet):
            pass
    given.clear()
    assert await hearing.whole_turn() == "words"
    assert given == [2 * (3200 + 2 * 3200)], "both pieces, less the silence between them"
    assert await hearing.whole_turn() == "", "and the next turn starts empty"
