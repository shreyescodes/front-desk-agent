"""Unavailable dates, from the first search to an explicit choice and read-back."""

from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from core.clinic import ClinicDown, Slot
from core.policy import State
from core.when import CLINIC_TZ, FURTHEST
from evals.stand_in import option_in, search_in, time_in
from server.model import tools_for
from tests.phone import MARIA, TUESDAY, WHO, Phone
from tests.world import DOCTORS


def opening(day: int, hour: int, doctor: int = 0) -> Slot:
    at = datetime(2027, 1, day, hour, tzinfo=CLINIC_TZ)
    return Slot(DOCTORS[doctor], at, at + timedelta(minutes=30))


async def ask(phone: Phone, responses: list, **args: str) -> AsyncMock:
    await phone.tell(MARIA, "identify_patient", **WHO)
    await phone.listen()
    phone.said()
    search = AsyncMock(side_effect=responses)
    phone.clinic.open_slots = search
    await phone.tell("Tuesday with Dr. Patel", "find_slots", **(TUESDAY | args))
    return search


async def test_closed_day_gives_two_distinct_dates_for_same_doctor(phone: Phone) -> None:
    slots = [opening(14, 10), opening(13, 8), opening(13, 10), opening(13, 9, 1), opening(15, 9)]
    search = await ask(phone, [[], slots], exact_time="10:00")
    assert search.await_count == 2
    assert search.await_args.args[2] == 1
    assert phone.said() == ["options"]
    text = phone.queue[-1].text
    assert "sorry" in text.lower() and "available" in text.lower()
    assert "Wednesday, January 13 at 10 AM" in text and "Thursday, January 14 at 10 AM" in text
    assert "Dr. Patel" in text and "Dr. Shah" not in text
    assert phone.desk.policy.options == [opening(13, 10), opening(14, 10)]
    assert phone.desk.policy.state is State.CHOOSE and not phone.clinic.booked
    choices = next(t.description for t in tools_for(phone.desk).standard_tools if t.name == "propose_booking")
    for reply in ("Thursday", "the second one", "January fourteenth", "Thursday at ten"):
        assert option_in(reply.lower(), choices) == 2
    assert option_in("thursday at 11", choices) is None
    assert option_in("january 21", choices) is None
    await phone.listen()
    await phone.tell("The second one", "propose_booking", option=2)
    assert phone.said() == ["read_back", "shall_i"]
    assert "Thursday, January 14 at 10 AM" in phone.queue[-2].text
    assert not phone.clinic.booked
    await phone.listen()
    await phone.yes()
    await phone.time.advance(2)
    assert phone.clinic.booked == [(1, opening(14, 10))]


async def test_one_real_option_still_requires_a_choice(phone: Phone) -> None:
    await ask(phone, [[], [opening(13, 9), opening(13, 10)]], exact_time="10:00")
    assert phone.said() == ["options"]
    assert "Would that work?" in phone.queue[-1].text
    assert phone.desk.policy.offer is None
    assert phone.desk.policy.options == [opening(13, 10)]


async def test_empty_fallback_and_out_of_range_results(phone: Phone) -> None:
    await ask(phone, [[], [opening(12, 9), opening(30, 9), opening(15, 10, 1)]])
    assert phone.said() == ["no_slots"] and "sorry" in phone.queue[-1].text.lower()
    assert not phone.desk.policy.options


async def test_last_searchable_day_is_never_extended(phone: Phone) -> None:
    last = (phone.time.now().astimezone(CLINIC_TZ) + FURTHEST).date().isoformat()
    search = await ask(phone, [[]], day_from=last, day_to=last)
    assert search.await_count == 1 and phone.said() == ["no_slots"]


async def test_a_clinic_outage_is_not_a_closed_day(phone: Phone) -> None:
    await ask(phone, [[], ClinicDown()])
    assert phone.said() == ["schedule_down"]


async def test_an_interruption_discards_late_alternatives(phone: Phone) -> None:
    await phone.tell(MARIA, "identify_patient", **WHO)
    await phone.listen()
    phone.said()

    async def lookup(start, *_):
        if start.day == 12:
            return []
        phone.desk.caller_started()
        return [opening(13, 9)]

    phone.clinic.open_slots = lookup
    await phone.tell("Tuesday", "find_slots", **TUESDAY)
    assert phone.said() == [] and not phone.desk.policy.options


@pytest.mark.parametrize("words", ["today", "saturday", "january sixteenth"])
def test_a_specific_date_selects_one_day(words: str) -> None:
    today = datetime(2027, 1, 16).date()
    search = search_in(words, today)
    assert search and search["day_from"] == search["day_to"]
    if words == "today":
        assert search["day_from"] == today.isoformat()


def test_dotted_times_and_unrelated_dates_do_not_pick_stale_options() -> None:
    offered = "1 = Dr. Patel, Tuesday, January 12 at 10 AM; 2 = Dr. Patel, Wednesday, January 13 at 10 AM."
    assert time_in("tuesday at 10.30 please") == "10:30"
    assert option_in("tuesday at 11 please", offered) is None
    assert option_in("january 13", offered) == 2


@pytest.mark.parametrize("words", ["the 14th", "the fourteenth", "jan 14", "14th of january"])
def test_alternative_dates_can_be_chosen_by_day_number(words: str) -> None:
    offered = "1 = Dr. Patel, Tuesday, January 12 at 10 AM; 2 = Dr. Patel, Thursday, January 14 at 10 AM."
    assert option_in(words, offered) == 2


def test_ambiguous_or_invalid_date_never_selects_a_slot() -> None:
    offered = "1 = Dr. Patel, Tuesday, January 12 at 10 AM; 2 = Dr. Patel, Thursday, January 14 at 10 AM."
    assert option_in("not the second one", offered) is None
    assert option_in("second one at noon", offered) is None
    assert option_in("no, neither of those", offered) is None
    assert not search_in("february 31st", datetime(2027, 1, 1).date())


async def test_changing_to_a_closed_day_during_read_back_asks_for_a_new_choice(phone: Phone) -> None:
    from evals.stand_in import careful

    await ask(phone, [[opening(12, 10)], [], [opening(18, 10), opening(19, 10)]], exact_time="10:00")
    await phone.listen()
    phone.said()
    tools = {t.name: t.to_default_dict() for t in tools_for(phone.desk).standard_tools}
    today = phone.time.now().astimezone(CLINIC_TZ).date()
    words = "Could I do Sunday at ten?"
    name, args = careful(["Doctor Patel on Tuesday at ten", words], tools, today)
    assert name == "find_slots" and args["doctor"] == "Dr. Patel"
    await phone.tell(words, name, **args)
    assert phone.said() == ["options"]
    assert phone.desk.policy.offer is None and phone.desk.policy.heard_at is None
    assert "sorry" in phone.queue[-1].text.lower()
    assert not phone.clinic.booked


async def test_late_today_can_still_offer_tomorrow(phone: Phone) -> None:
    phone.time.t = datetime(2027, 1, 11, 23, 30, tzinfo=CLINIC_TZ)
    search = await ask(phone, [[opening(12, 9)]], day_from="2027-01-11", day_to="2027-01-11")
    assert search.await_count == 1 and phone.said() == ["options"]
    assert phone.desk.policy.options == [opening(12, 9)]


async def test_no_afternoon_does_not_mean_the_date_is_closed(phone: Phone) -> None:
    search = await ask(phone, [[opening(12, 10)], [opening(13, 14)]], part_of_day="afternoon")
    assert search.await_count == 1 and phone.said() == ["options"]
    assert phone.desk.policy.options == [opening(12, 10)]
    assert "date isn't available" not in phone.queue[-1].text


@pytest.mark.parametrize(
    "answer", ["I can't do Monday", "Monday or Tuesday?", "the first or the second", "Tuesday doesn't work"]
)
def test_questions_or_rejections_are_not_a_choice(answer: str) -> None:
    offered = "1 = Dr. Patel, Monday, January 11 at 10 AM; 2 = Dr. Patel, Tuesday, January 12 at 10 AM."
    assert option_in(answer.lower(), offered) is None


def test_another_date_keeps_the_requested_doctor_until_the_caller_changes_it() -> None:
    from evals.stand_in import careful

    today = datetime(2027, 1, 11).date()
    tools = {
        "find_slots": {"parameters": {"properties": {"doctor": {"enum": ["Dr. Patel", "Dr. Shah", "any"]}}}},
        "propose_booking": {"description": "1 = Dr. Patel, Tuesday, January 12 at 10 AM."},
    }
    for words, doctor in (
        ("How about Sunday?", "Dr. Patel"),
        ("Any doctor on Sunday", "any"),
        ("Dr. Shah on Tuesday", "Dr. Shah"),
    ):
        name, args = careful(["Dr. Patel please", words], tools, today)
        assert name == "find_slots" and args["doctor"] == doctor


@pytest.mark.parametrize("words", ["Yes. Actually no, wait.", "Yes. Actually no weight."])
async def test_a_retracted_yes_in_one_turn_cannot_book_the_alternative(phone: Phone, words: str) -> None:
    await ask(phone, [[], [opening(13, 10), opening(14, 10)]])
    await phone.listen()
    await phone.tell("The second one", "propose_booking", option=2)
    await phone.listen()
    phone.said()
    await phone.tell(words, "caller_answer", answer="yes")
    await phone.time.advance(5)
    assert phone.said() == ["ask_again", "yes_or_no"]
    assert not phone.clinic.booked and not phone.store.attempts
