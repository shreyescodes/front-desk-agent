"""The stand-in model must understand a birth date said the way most of the world says it, day first."""

from datetime import date

import pytest

from core.words import birth_date_in
from evals.stand_in import careful, name_in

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
    assert birth_date_in(words) == date(1987, 3, 17)


@pytest.mark.parametrize("words", MONTH_FIRST)
def test_month_first_still_works(words: str) -> None:
    assert birth_date_in(words) == date(1987, 3, 17)


def test_numbers_that_could_be_either_are_read_month_first() -> None:
    """The clinic is American: 01/02/1987 is January 2."""
    assert birth_date_in("01/02/1987") == date(1987, 1, 2)


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        ("17 March 1987. Sorry, March 18 1987", date(1987, 3, 18)),
        ("March 18 1987. No, 17 March 1987", date(1987, 3, 17)),
    ],
)
def test_the_last_date_said_wins(words: str, expected: date) -> None:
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


# What was said, turn by turn, the way the speech model wrote it down in real calls. The people are made up. Each of
# these left the caller without a name, or with the wrong one.
NAMES = [
    (["Hi, this is Maria Lopez, March 5th, 1985."], "Maria Lopez"),
    (["Suresh Agde 17th March 1987."], "Suresh Agde"),
    (["yes I am there so I am Suresh uh suresh hegde uh 17th march 1987"], "Suresh Hegde"),
    (["my name is suresh hegde"], "Suresh Hegde"),
    (["Hi, I am...", "Suresh.", "Hegde. My date of birth is... October"], "Suresh Hegde"),
    (["I am Suresh. I am, you know. uh 17th March. 1987.", "Hegde."], "Suresh Hegde"),
    (["Suresh Agde", "17th March 1987", "Suraj Hegde."], "Suraj Hegde"),  # they put it right
    (["This is Anika R J."], "Anika R J"),
    (["It's James O'Brien, born June second"], "James O'Brien"),
]
NO_NAME = [
    ["Hello?"],
    ["Hi, I'd like to book an appointment."],
    ["I'm a new patient."],
    ["Yes please."],
    ["17th March 1987"],
    ["I'm calling about a visit on Tuesday"],
    ["Suresh."],  # half of one
    ["It's my first time."],
    [],
]


@pytest.mark.parametrize(("said", "name"), [*NAMES, *((said, None) for said in NO_NAME)])
def test_a_name_the_way_it_is_heard(said: list[str], name: str | None) -> None:
    assert name_in(said) == name


def test_any_doctor_that_the_clinic_has() -> None:
    """The front desk can hire people. The request says who there is."""
    asked = {"properties": {"doctor": {"enum": ["Dr. Patel", "Dr. Ana Rao", "any", None]}}}
    tool = {"name": "find_slots", "parameters": asked}
    _, args = careful(["Dr. Rao tomorrow please"], {"find_slots": tool, "handoff": {}}, date(2027, 1, 11))
    assert (args["doctor"], args["day_from"]) == ("Dr. Ana Rao", "2027-01-12")


@pytest.mark.parametrize(
    ("words", "year"),
    [
        (
            "Born march fifth, nineteen thirty. 1985.",
            1985,
        ),  # from a recording. They said "nineteen eighty five" once
        ("Born march fifth, nineteen 1985.", 1985),
        ("5th of March 1930, 1985.", 1985),
        ("March 5th, 1985. 9845 067 890", 1985),  # a phone number is no year
    ],
)
def test_the_last_year_they_said_counts(words: str, year: int) -> None:
    assert birth_date_in(words) == date(year, 3, 5)


def test_a_number_is_no_name() -> None:
    assert name_in(["Hi, this is Maria Lopez.", "Born march fifth, nineteen thirty. 1985."]) == "Maria Lopez"
