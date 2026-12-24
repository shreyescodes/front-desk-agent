"""The stand-in model must understand a birth date said the way most of the world says it, day first."""

from datetime import date

import pytest

from evals.stand_in import birth_date_in, careful

DAY_FIRST = [
    "17 March 1987",
    "17th March 1987",
    "17 March, 1987",
    "the 17th of March 1987",
    "seventeenth March nineteen eighty seven",
    "seventeenth of March, nineteen eighty-seven",
    "17/03/1987",
    "17-3-1987",
]

MONTH_FIRST = [
    "March 17 1987",
    "March 17th, 1987",
    "march seventeenth nineteen eighty seven",
    "3/17/1987",
]


@pytest.mark.parametrize("words", DAY_FIRST)
def test_day_first(words: str) -> None:
    assert birth_date_in(words) == "1987-03-17"


@pytest.mark.parametrize("words", MONTH_FIRST)
def test_month_first_still_works(words: str) -> None:
    assert birth_date_in(words) == "1987-03-17"


def test_numbers_that_could_be_either_are_read_month_first() -> None:
    """The clinic is American: 01/02/1987 is January 2."""
    assert birth_date_in("01/02/1987") == "1987-01-02"


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        ("17 March 1987. Sorry, March 18 1987", "1987-03-18"),
        ("March 18 1987. No, 17 March 1987", "1987-03-17"),
    ],
)
def test_the_last_date_said_wins(words: str, expected: str) -> None:
    assert birth_date_in(words) == expected


@pytest.mark.parametrize("words", ["February 30 1990", "31/31/1987", "30 February 1990", "171987"])
def test_a_date_that_does_not_exist_is_no_date(words: str) -> None:
    assert birth_date_in(words) is None


def test_a_caller_who_gives_the_date_on_its_own_line() -> None:
    """From a real call: the name, then "My date of birth is", then the date."""
    said = ["I am Annika Rj", "My date of birth is", "17 March 1987"]
    tools = {"identify_patient": {}}
    assert careful(said, tools, date(2026, 12, 24)) == (
        "identify_patient",
        {"full_name": "Annika Rj", "date_of_birth": "1987-03-17"},
    )
