import pytest

from core.words import agrees, identified, leaving, regrets, still_happy, urgent
from tests import phrases as p


@pytest.mark.parametrize("words", [*p.AGREES, *p.REPEATS_US])
def test_a_plain_yes_counts(words: str) -> None:
    assert agrees(words, p.READ_BACK)


@pytest.mark.parametrize("words", [*p.DOES_NOT_AGREE, *p.SOMETHING_ELSE])
def test_anything_more_than_a_yes_does_not(words: str) -> None:
    assert not agrees(words, p.READ_BACK)


@pytest.mark.parametrize("words", p.STOPS_IN_THE_MIDDLE)
def test_half_a_sentence_is_not_a_yes_yet(words: str) -> None:
    assert not agrees(words, p.READ_BACK)
    assert not agrees(f"{words} My daughter.", p.READ_BACK)


@pytest.mark.parametrize("words", [*p.LEAVING, *p.NOT_LEAVING])
def test_who_is_leaving(words: str) -> None:
    assert leaving(words, asked=True) is (words in p.LEAVING)
    assert leaving(words, asked=False) is ("bye" in words.lower())


@pytest.mark.parametrize("words", [*p.STILL_HAPPY, *p.NOT_SO_SURE])
def test_a_yes_stands_only_on_happy_words(words: str) -> None:
    assert still_happy(words) is (words in p.STILL_HAPPY)


@pytest.mark.parametrize("words", [*p.REGRETS, *p.NO_REGRETS])
def test_a_no_that_comes_too_late(words: str) -> None:
    assert regrets(words) is (words in p.REGRETS)


@pytest.mark.parametrize("words", p.EMERGENCY)
def test_emergencies_are_caught(words: str) -> None:
    assert urgent(words) == "emergency"


@pytest.mark.parametrize("words", p.CRISIS)
def test_crisis_is_caught(words: str) -> None:
    assert urgent(words) == "crisis"


def test_how_little_a_word_list_catches() -> None:
    """Not a target. It keeps the number in the README true."""
    assert (sum(urgent(w) is not None for w in p.UNSEEN), len(p.UNSEEN)) == (4, 25)


@pytest.mark.parametrize("words", p.NOT_URGENT)
def test_ordinary_talk_is_not_an_emergency(words: str) -> None:
    assert urgent(words) is None


@pytest.mark.parametrize(("words", "surname", "year", "expected"), p.IDENTITY)
def test_identity_must_come_from_the_caller(words: str, surname: str, year: int, expected: bool) -> None:
    assert identified(words, surname, year) is expected
