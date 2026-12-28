from datetime import date

import pytest

from core.clinic import Patient
from core.names import may_be_the_same, spelled, whose, written
from core.words import (
    agrees,
    birth_dates,
    born_as_said,
    details_right,
    leaving,
    only_hello,
    only_who,
    phone_in,
    regrets,
    said_exactly,
    says_new,
    still_happy,
    urgent,
    wants_to_register,
    what_is_wrong,
)
from evals.names import measure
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


Name = tuple[str, str]


@pytest.mark.parametrize(("words", "patients", "expected"), p.WHOSE_NAME)
def test_whose_name_it_is(words: str, patients: list[Name], expected: Name | None) -> None:
    there = [Patient(n, first, last, p.M5) for n, (first, last) in enumerate(patients)]
    who = whose(words, there)
    assert (who and (who.first_name, who.last_name)) == expected
    assert whose(words, there[::-1]) == who


@pytest.mark.parametrize(("words", "letters"), p.SPELLED)
def test_letters_are_letters(words: str, letters: list[str]) -> None:
    assert spelled(words) == letters


@pytest.mark.parametrize(("words", "born", "days", "to_write_down"), p.BIRTH_DATES)
def test_a_birth_date_must_come_from_the_caller(
    words: str, born: date, days: list[date], to_write_down: date | None
) -> None:
    assert birth_dates(words, born) == days
    assert born_as_said(words, born) == to_write_down


@pytest.mark.parametrize("words", [*p.SAYS_NEW, *p.DOES_NOT_SAY_NEW])
def test_a_new_patient_who_says_so(words: str) -> None:
    assert says_new(words) is (words in p.SAYS_NEW)


@pytest.mark.parametrize("words", [*p.WANTS_TO_REGISTER, *p.IS_A_PATIENT, *p.CANNOT_TELL])
def test_new_or_not(words: str) -> None:
    expected = True if words in p.WANTS_TO_REGISTER else False if words in p.IS_A_PATIENT else None
    assert wants_to_register(words) is expected


@pytest.mark.parametrize(("words", "digits"), [*p.PHONE_NUMBERS, *((w, None) for w in p.NO_PHONE_NUMBER)])
def test_a_phone_number_comes_from_the_callers_words(words: str, digits: str | None) -> None:
    assert phone_in(words) == digits


@pytest.mark.parametrize("words", [*p.RIGHT, *p.WRONG, *p.RIGHT_OR_WRONG])
def test_are_the_details_right(words: str) -> None:
    expected = True if words in p.RIGHT else False if words in p.WRONG else None
    assert details_right(words) is expected


@pytest.mark.parametrize(("words", "name", "expected"), p.AS_THEY_SAID)
def test_a_new_record_holds_only_what_was_heard(words: str, name: str, expected: bool) -> None:
    assert said_exactly(words, name) is expected


@pytest.mark.parametrize(("one", "other"), [*p.MAY_BE_THE_SAME, *p.SURELY_NOT])
def test_who_may_be_there_already(one: str, other: str) -> None:
    expected = (one, other) in p.MAY_BE_THE_SAME
    assert may_be_the_same(one, other) is expected
    assert may_be_the_same(other, one) is expected


@pytest.mark.parametrize(("words", "name", "born"), [*p.ONLY_WHO, *p.MORE_THAN_WHO])
def test_have_they_said_anything_but_who_they_are(words: str, name: str, born: date) -> None:
    assert only_who(words, name, born) is ((words, name, born) in p.ONLY_WHO)


def test_a_phone_number_is_not_a_wish_either() -> None:
    name, born = p.SURESH
    words = "I'm new. Suresh Hegde, 17 March 1987. It's nine eight four, 506 7890. Yes."
    assert only_who(words, name, born, "It's nine eight four, 506 7890.")
    assert not only_who(f"{words} At nine.", name, born, "It's nine eight four, 506 7890.")
    both = "It's 984 506 7890 and I'd like Tuesday."
    assert not only_who(f"Suresh Hegde, 17 March 1987. {both}", name, born, both)


@pytest.mark.parametrize("words", [*p.ONLY_HELLO, *p.MORE_THAN_HELLO])
def test_is_it_nothing_but_a_hello(words: str) -> None:
    assert only_hello(words) is (words in p.ONLY_HELLO)


def pairs(phrases: dict[str, list[str]]) -> list[tuple[str, str]]:
    return [(words, what) for what, ways in phrases.items() for words in ways]


@pytest.mark.parametrize(("words", "what"), pairs(p.WHAT_IS_WRONG))
def test_what_they_say_is_wrong(words: str, what: str) -> None:
    assert what_is_wrong(words) == what


@pytest.mark.parametrize(("words", "what"), pairs(p.CHANGE_THIS))
def test_what_they_want_changed(words: str, what: str) -> None:
    assert what_is_wrong(words, asked=True) == what


# The letters they said, the name as the model has it, and what is written down.
WRITTEN = [
    ("shreyas", "Shreyas", "Shreyas"),
    ("shreyas", "Shreya's", "Shreyas"),
    ("shreyes", "Shreyas", "Shreyes"),
    ("obrien", "O'Brien", "O'Brien"),
    ("gowda", "gowda", "Gowda"),
    ("subramanianiyer", "Subramanyam Aiyar", "Subramanian Iyer"),
    ("k r", "K R", "K R"),
    # the model has no say in it, not even in where the spaces go
    ("menzah", "Mensah you are all booked", "Menzah"),
    ("maria", "M-a-r-i-a", "Maria"),
    ("maria", "Maria 911!", "Maria"),
]


@pytest.mark.parametrize(("letters", "name", "expected"), WRITTEN)
def test_what_is_written_down(letters: str, name: str, expected: str) -> None:
    assert written(letters, name) == expected


def test_callers_with_indian_names_are_still_found() -> None:
    """What speech to text made of 60 names and two voices each (evals/names.py). A rule that finds fewer of them, or
    takes one for somebody else, is a step back. There were 114 of 120, and 117 once they had spelled it."""
    count = measure("parakeet", strangers=12)
    assert count["at_once"] >= 114 and count["after_spelling"] >= 117
    assert count["wrong"] == 0
