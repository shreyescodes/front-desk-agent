"""What a second fresh reviewer found, with every test green and 400,000 simulated days clean."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from core.booking import Bookings
from core.clinic import Doctor, HttpClinic, Reply, Slot
from core.desk import MODEL_PATIENCE, SECOND_THOUGHTS, Desk
from core.policy import LONGEST_CALL
from core.reconciler import Reconciler
from core.store import AlreadyOpen, Attempt, MemoryStore, PgStore, Saved, Store
from core.when import window
from core.words import agrees, is_farewell, regrets
from tests.phone import MARIA, TUESDAY, WHO, Phone

NOW = datetime(2027, 1, 11, 15, 0, tzinfo=UTC)


def jobs(phone: Phone) -> str:
    return " ".join(phone.store.tasks.values())


async def hang_up(phone: Phone, seconds: float = 60) -> None:
    ending = asyncio.create_task(phone.desk.ended())
    await phone.time.advance(seconds)
    await ending


async def is_booked(phone: Phone) -> None:
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.yes()
    await phone.time.advance(SECOND_THOUGHTS + 1)
    await phone.listen()
    assert phone.said()[-1] == "booked"


# --- 1. The right day in the wrong year -----------------------------------------------------------


def test_a_year_that_we_would_not_say_aloud() -> None:
    """January 12 is a Tuesday in 2027, and again in 2038. We never say the year, so nobody could notice."""
    assert window("2027-01-12", "2027-01-12", NOW)
    assert window("2028-01-12", "2028-01-12", NOW) is None
    assert window("2038-01-12", "2038-01-12", NOW) is None


async def test_the_clinic_offers_times_nobody_asked_for(phone: Phone) -> None:
    async def next_year(*_: Any) -> list[Slot]:
        at = datetime(2028, 1, 12, 15, 0, tzinfo=UTC)
        return [Slot(Doctor(1, "Dr. Patel"), at, at + timedelta(minutes=30))]

    phone.clinic.open_slots = next_year  # type: ignore[method-assign]
    await phone.tell(MARIA, "identify_patient", **WHO)
    await phone.tell("Tuesday", "find_slots", **TUESDAY)
    assert phone.said()[-1] == "no_slots"


# --- 2. A yes and a dead line -----------------------------------------------------------------------


async def test_a_yes_over_the_end_of_the_read_back_and_gone(phone: Phone) -> None:
    await phone.up_to_the_read_back()
    await phone.tell("Yes, perfect, thanks, bye!")
    await hang_up(phone)
    assert "Nothing is booked" in jobs(phone)


async def test_a_yes_to_a_list_of_one_and_gone(phone: Phone) -> None:
    await phone.tell(MARIA, "identify_patient", **WHO)
    await phone.tell("Tuesday afternoon", "find_slots", **{**TUESDAY, "part_of_day": "afternoon"})
    await phone.listen()
    await phone.tell("Yes, that works, thank you, bye!")
    await hang_up(phone)
    assert "Nothing is booked" in jobs(phone)


@pytest.mark.parametrize("words", ["Yeah, no, that's perfect, thanks, bye!", "Yes please, I can't wait, bye!", "Yes, actually that's great, bye!"])  # fmt: skip
async def test_a_yes_that_sounds_like_a_no_and_gone(phone: Phone, words: str) -> None:
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.tell(words)
    await hang_up(phone)
    assert "Nothing is booked" in jobs(phone)


async def test_a_yes_that_was_not_understood_and_gone(phone: Phone) -> None:
    """The model could not say what it was, so we ask again, to a dead line. Found by the simulation."""
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.tell("You bet.", "caller_answer", answer="unclear")
    assert phone.said() == ["read_back", "shall_i"]
    await hang_up(phone)
    assert "Nothing is booked" in jobs(phone)


async def test_a_plain_no_and_gone_is_nobodys_job(phone: Phone) -> None:
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.tell("No, never mind.")
    await hang_up(phone)
    assert not phone.store.tasks


# --- 3. Half an hour off ----------------------------------------------------------------------------

HALF_PAST_ONE = "That's Dr. Patel, Tuesday, January 12 at 1:30 PM, for Maria Lopez."


@pytest.mark.parametrize("words", ["Yeah, at one please.", "Yes, one o'clock.", "Yes, 1:00 PM.", "Yes, 1 PM is perfect.", "Yes, half past two."])  # fmt: skip
def test_the_hour_without_its_half(words: str) -> None:
    assert not agrees(words, HALF_PAST_ONE)


@pytest.mark.parametrize("words", ["Yes, one thirty.", "Yes, 1:30 PM.", "Yes, half past one.", "Yes, 1:30's great.", "Yes, Tuesday the 12th at one thirty."])  # fmt: skip
def test_the_hour_with_its_half(words: str) -> None:
    assert agrees(words, HALF_PAST_ONE)


@pytest.mark.parametrize("words", ["That's okay, thanks.", "It's okay, thank you.", "Oh, that's okay.", "That's all right, thanks."])  # fmt: skip
def test_a_polite_no(words: str) -> None:
    read_back = "That's Dr. Patel, Tuesday, January 12 at 10 AM, for Maria Lopez."
    assert not agrees(words, read_back)
    assert agrees("Yes, that's okay.", read_back)


# --- 4. Dead air ------------------------------------------------------------------------------------


@pytest.mark.parametrize("found", [False, True])
@pytest.mark.parametrize("tool", ["confirm_booking", "propose_booking"])
async def test_a_tool_that_leads_nowhere_is_not_dead_air(phone: Phone, tool: str, found: bool) -> None:
    if found:
        await phone.tell(MARIA, "identify_patient", **WHO)
        await phone.listen()
    phone.said()
    await phone.tell("Hi, I would like an appointment.", tool, option=1)
    await phone.time.advance(MODEL_PATIENCE + 1)
    assert phone.said()


async def test_a_real_call_after_a_made_up_one_still_works(phone: Phone) -> None:
    await phone.tell(MARIA, "identify_patient", **WHO)
    await phone.listen()
    phone.said()
    await phone.tell("Tuesday please")
    await phone.desk.tool("confirm_booking", {})
    await phone.desk.tool("find_slots", dict(TUESDAY))
    assert phone.said() == ["options"]


async def test_911_during_a_write_and_then_silence(phone: Phone) -> None:
    await phone.up_to_the_read_back()
    await phone.listen()
    phone.clinic.takes = 20
    await phone.yes()
    await phone.time.advance(2)
    await phone.tell("Oh no, he can't breathe!")
    await phone.listen()
    await phone.desk.silence()
    assert phone.hung_up


# --- 5. Emergencies come first ----------------------------------------------------------------------


async def test_an_alarm_cuts_everything_else(phone: Phone) -> None:
    """Also the lines that must otherwise finish, such as the eight seconds of "I've sent the request, but"."""
    phone.clinic.reply = Reply.UNSURE
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.yes()
    await phone.time.advance(3)
    assert "unconfirmed" in [line.key for line in phone.queue]
    phone.desk.caller_started()
    await phone.desk.caller_said("My husband can't breathe!")
    assert [line.key for line in phone.queue] == ["emergency"]


async def test_a_pick_and_an_alarm_in_one_turn(phone: Phone) -> None:
    await phone.tell(MARIA, "identify_patient", **WHO)
    await phone.tell("Tuesday", "find_slots", **TUESDAY)
    await phone.listen()
    await phone.tell("The first one. My girl got into the medicine cabinet.")
    await phone.desk.tool("propose_booking", {"option": 1})
    await phone.desk.tool("handoff", {"reason": "emergency"})
    assert [line.key for line in phone.queue] == ["emergency"]
    phone.desk.caller_started()
    await phone.desk.caller_made_a_noise()
    assert [line.key for line in phone.queue] == ["emergency"], "a cough does not bring the read-back back"


async def test_no_filler_after_an_alarm(phone: Phone) -> None:
    await phone.tell(MARIA, "identify_patient", **WHO)
    await phone.listen()
    phone.clinic.takes = 3
    await phone.tell("Tuesday, and hurry, my girl got into the medicine cabinet.")
    looking = asyncio.create_task(phone.desk.tool("find_slots", dict(TUESDAY)))
    await phone.time.advance(0.1)
    await phone.desk.tool("handoff", {"reason": "emergency"})
    phone.said()
    await phone.time.advance(6)
    await looking
    assert phone.said() == []


@pytest.mark.parametrize("halves", [("I'm having chest.", "Pains."), ("My chest", "really hurts."), ("My husband can't...", "breathe.")])  # fmt: skip
async def test_an_emergency_in_two_breaths(phone: Phone, halves: tuple[str, str]) -> None:
    for half in halves:
        await phone.tell(half)
    assert phone.said()[-1] == "emergency"


# --- 6. "Thank you, but" is not goodbye -------------------------------------------------------------


@pytest.mark.parametrize("words", ["Thank you, but Tuesday doesn't work.", "Great, thanks. So that's Wednesday at ten, right?", "Thanks, could you make it Thursday", "Forget it, thanks."])  # fmt: skip
async def test_a_polite_change_is_not_a_goodbye(phone: Phone, words: str) -> None:
    await is_booked(phone)
    await phone.tell(words, "handoff", reason="neither")
    assert "goodbye" not in phone.said()


@pytest.mark.parametrize("words", ["Great, thank you. Bye.", "Thank you so much, have a great day!", "That's all, thanks.", "Thanks, see you Tuesday.", "Perfect, thank you.", "Okay, bye bye.", "No, that's it, thank you.", "You too, bye."])  # fmt: skip
def test_ways_to_say_goodbye(words: str) -> None:
    assert is_farewell(words, "You're booked with Dr. Patel, Tuesday, January 12 at 10 AM.")


@pytest.mark.parametrize("words", ["Thank you, but Tuesday doesn't work.", "Thanks, but I won't be able to make it.", "Forget it, thanks."])  # fmt: skip
def test_polite_regrets(words: str) -> None:
    assert regrets(words)


# --- 7. Done with what? -----------------------------------------------------------------------------


def attempt(patient: int, hour: int = 0) -> Attempt:
    at = NOW + timedelta(days=1, hours=hour)
    slot = Slot(Doctor(1, "Dr. Patel"), at, at + timedelta(minutes=30))
    return Attempt(str(uuid.uuid4()), str(uuid.uuid4()), patient, slot, NOW)


async def test_the_job_changed_while_they_were_on_the_phone(pg_store: PgStore) -> None:
    a = attempt(2001)
    await pg_store.open(a)
    await pg_store.settle(a.id, Saved.UNKNOWN, NOW, "Not confirmed yet")
    await pg_store.settle(a.id, Saved.BOOKED, NOW + timedelta(seconds=9), "It IS booked")
    assert not await pg_store.done(a.id, NOW, NOW + timedelta(seconds=20)), "they had read the old one"
    assert await pg_store.waiting_for_a_call(2001, NOW)
    assert await pg_store.done(a.id, NOW + timedelta(seconds=9), NOW + timedelta(seconds=30))
    assert not await pg_store.waiting_for_a_call(2001, NOW)


# --- 8. Two calls at once ---------------------------------------------------------------------------


async def test_the_store_refuses_somebody_who_was_not_told(store: Store) -> None:
    first = attempt(2002)
    await store.open(first)
    await store.settle(first.id, Saved.BOOKED, NOW)
    with pytest.raises(AlreadyOpen):
        await store.open(attempt(2002, hour=1))
    await store.told(first.id, NOW)
    await store.open(attempt(2002, hour=1))


async def test_two_lines_and_one_patient(phone: Phone) -> None:
    other = Phone(store=phone.store)
    other.time, other.clinic = phone.time, phone.clinic
    other.desk = Desk(clinic=phone.clinic, bookings=Bookings(phone.clinic, phone.store, phone.time), store=phone.store,
                      clock=phone.time, say=other._say, hang_up=other._hang_up, pause=phone.time.pause)  # fmt: skip
    await other.desk.start()
    await phone.up_to_the_read_back()
    await phone.listen()
    await other.tell(MARIA, "identify_patient", **WHO)
    await phone.yes()
    await hang_up(phone, 3)
    await other.tell("Tuesday at eleven", "find_slots", **TUESDAY, exact_time="11:00")
    await other.listen()
    await other.yes()
    await other.time.advance(5)
    assert len(phone.clinic.booked) == 1
    assert other.said()[-1] == "already_checking"


# --- 9. A database that is away for a minute --------------------------------------------------------


class Away(MemoryStore):
    """Refuses everything until a moment that the test sets."""

    phone: Phone
    until = NOW

    async def _check(self) -> None:
        if self.phone.time.now() < self.until:
            raise OSError("connection refused")

    async def call_started(self, *a: Any) -> None:
        await self._check()
        await super().call_started(*a)

    async def call_ended(self, *a: Any) -> None:
        await self._check()
        await super().call_ended(*a)

    async def add_task(self, *a: Any) -> None:
        await self._check()
        await super().add_task(*a)


@pytest.mark.parametrize("crashes", [False, True])
async def test_the_promise_outlives_the_outage(crashes: bool) -> None:
    store = Away()
    phone = store.phone = Phone(store=store)
    store.until = phone.time.now() + timedelta(minutes=2)
    await phone.desk.start()
    await phone.tell("Can I talk to a person?", "handoff", reason="asked_for_a_person")
    if not crashes:
        await phone.listen()
        ending = asyncio.create_task(phone.desk.ended())
        await phone.time.advance(200)
        await ending
        assert "asked for a person" in jobs(phone)
        assert store.calls[phone.desk.id] == "handed_off"
        return
    await phone.time.advance(200)  # the row of the call itself is written as soon as that is possible
    await phone.time.advance(LONGEST_CALL + 120)
    await Reconciler(phone.clinic, store, phone.time).look()  # type: ignore[arg-type]
    assert "line went dead" in jobs(phone)


# --- 11. Small ones ---------------------------------------------------------------------------------


async def test_somebody_else_with_that_name_and_year(phone: Phone) -> None:
    await phone.tell("This is Ana Lopez, July 9th, 1985.", "identify_patient", **WHO)
    assert phone.said() == ["no_match"]


@pytest.mark.parametrize("status", [408, 425, 429])
async def test_a_gateway_that_gave_up_is_not_a_refusal(status: int) -> None:
    clinic = HttpClinic("http://clinic")
    clinic._http = httpx.AsyncClient(
        base_url="http://clinic", transport=httpx.MockTransport(lambda _: httpx.Response(status))
    )
    assert await clinic.book(1, attempt(1).slot, "key") is Reply.UNSURE


async def test_taken_by_ourselves(phone: Phone) -> None:
    """Something on the way sent our request twice, and we see the answer to the second one."""

    async def book(patient_id: int, slot: Slot, key: str) -> Reply:
        phone.clinic.booked.append((patient_id, slot))
        return Reply.TAKEN

    phone.clinic.book = book  # type: ignore[method-assign]
    await is_booked(phone)


async def test_taken_and_then_no_answer_is_not_a_no(phone: Phone) -> None:
    """The same, and the clinic is down when we look whose it is. "Could not look" was taken for "somebody else's", so
    they were offered another time, and had two appointments."""

    async def book(patient_id: int, slot: Slot, key: str) -> Reply:
        phone.clinic.booked.append((patient_id, slot))
        phone.clinic.down = True
        return Reply.TAKEN

    phone.clinic.book = book  # type: ignore[method-assign]
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.yes()
    await phone.time.advance(SECOND_THOUGHTS + 1)
    assert phone.said()[-1] == "unconfirmed"
    assert [a.state for a in phone.store.attempts.values()] == [Saved.UNKNOWN]
    phone.clinic.down = False
    await Reconciler(phone.clinic, phone.store, phone.time).look()
    assert "IS booked" in jobs(phone) or "Not confirmed yet" in jobs(phone)
    assert [a.state for a in phone.store.attempts.values()] == [Saved.BOOKED]
