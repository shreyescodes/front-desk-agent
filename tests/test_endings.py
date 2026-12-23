"""Whatever the caller believes when the line goes dead has to be true, or somebody has to have the job of
calling them. And whatever goes wrong inside, 911 comes first.

Most of these were found by a fresh reviewer who had not seen the code being written.
"""

import asyncio
import re
from datetime import date, datetime, timedelta
from typing import Any

import pytest

from core.clinic import Patient, Reply
from core.desk import MODEL_PATIENCE, SECOND_THOUGHTS
from core.policy import LONGEST_CALL
from core.reconciler import Reconciler
from core.store import MemoryStore, Saved
from tests.phone import MARIA, TUESDAY, WHO, Phone


async def booked(phone: Phone, takes: float = 0.0) -> None:
    """Up to the moment the clinic has said yes and the caller has not heard it yet."""
    await phone.up_to_the_read_back()
    await phone.listen()
    phone.clinic.takes = takes
    await phone.yes()
    await phone.time.advance(SECOND_THOUGHTS + takes + 0.1)


def jobs(phone: Phone) -> str:
    return " ".join(phone.store.tasks.values())


# --- a yes answers the last question, and nothing else --------------------------------------------


async def test_a_yes_to_are_you_still_there(phone: Phone) -> None:
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.desk.silence()
    await phone.listen()
    await phone.yes()
    await phone.time.advance(5)
    assert phone.said() == ["still_there", "read_back", "shall_i"]
    assert not phone.clinic.booked


async def test_an_okay_after_asking_for_another_day(phone: Phone) -> None:
    """ "Anything on Wednesday?" "One moment while I check." "Okay." is not a yes to Tuesday."""
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.tell("Do you have anything on Wednesday?")
    await phone.tell("Okay.", "caller_answer", answer="yes")
    await phone.time.advance(5)
    assert not phone.clinic.booked


async def test_a_yes_with_another_time_in_it(phone: Phone) -> None:
    """ "Yeah, at one please." "Is that a yes or a no?" "Yes." They think it is one o'clock. So say the time again,
    and only count a yes that comes after it."""
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.tell("Yeah, at one please.", "caller_answer", answer="yes")
    assert "10 AM" in phone.queue[0].text
    await phone.yes()  # before they have heard it
    assert phone.said()[-2:] == ["read_back", "shall_i"]
    await phone.time.advance(5)
    assert not phone.clinic.booked


async def test_a_yes_to_a_different_question(phone: Phone) -> None:
    """The model points at a time that was never offered, so we read the list again. "Sounds good" to a list is
    not a yes to the time before it. Found by the simulation."""
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.tell("Yes.", "propose_booking", option=3)
    await phone.listen()
    await phone.tell("Sounds good.", "caller_answer", answer="yes")
    await phone.time.advance(5)
    assert phone.said() == ["options", "read_back", "shall_i"]
    assert not phone.clinic.booked


async def test_a_no_in_two_breaths(phone: Phone) -> None:
    """ "No," (a breath) "that's okay." The second half stops the model before it has labelled the first."""
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.tell("No.")
    await phone.tell("That's okay.", "caller_answer", answer="yes")
    await phone.time.advance(5)
    assert not phone.clinic.booked


async def test_a_yes_in_two_breaths_and_goodbye(phone: Phone) -> None:
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.yes()
    await phone.time.advance(0.7)
    await phone.tell("Thanks, bye!")
    ending = asyncio.create_task(phone.desk.ended())
    await phone.time.advance(5)
    await ending
    assert len(phone.clinic.booked) == 1
    assert "IS booked" in jobs(phone)


async def test_goodbye_before_the_model_has_answered(phone: Phone) -> None:
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.tell("Sounds good.")
    await phone.tell("Bye!")
    assert "left" not in phone.said(), "they said yes, so do not tell them that nothing is booked and hang up"
    await phone.desk.ended()
    assert "Nothing is booked" in jobs(phone)


async def test_goodbye_without_an_answer(phone: Phone) -> None:
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.tell("Bye.")
    assert phone.said() == ["left"]
    await phone.desk.ended()
    assert "Nothing is booked" in jobs(phone)


# --- a no after the clinic has said yes -----------------------------------------------------------


@pytest.mark.parametrize("no", ["Actually no, wait.", "Please cancel it.", "Can you cancel that, thanks.", "I can't do Tuesday."])  # fmt: skip
async def test_a_no_when_it_is_already_booked(phone: Phone, no: str) -> None:
    """The normal case with a quick clinic: it is booked before they have finished saying no."""
    await booked(phone)
    phone.said()
    await phone.listen()
    await phone.tell(no)
    assert phone.said() == ["handoff"]
    await phone.desk.ended()
    assert "changed their mind" in jobs(phone)


async def test_a_no_over_the_good_news(phone: Phone) -> None:
    await booked(phone)
    phone.said()
    await phone.desk.caller_said("Actually no, wait.")  # the news must finish, so it is still being played
    assert phone.said() == ["if_not"]
    await phone.listen()
    await phone.tell("No, I don't want it.")
    assert phone.said() == ["handoff"]


async def test_keeping_it_after_all(phone: Phone) -> None:
    await booked(phone)
    await phone.desk.caller_said("Wait.")
    await phone.listen()
    phone.said()
    await phone.tell("Okay, keep it. Thank you, bye.")
    assert phone.said() == ["goodbye"]


async def test_every_promise_to_pass_them_on_is_a_job(phone: Phone) -> None:
    await booked(phone)
    await phone.listen()
    await phone.tell("And what do I bring?")
    await phone.tell("Yes, but what do I bring?")
    assert phone.said()[-1] == "handoff"
    await phone.desk.ended()
    assert "Take over from the assistant: patient 1" in jobs(phone)


# --- the time was taken -----------------------------------------------------------------------------


async def test_hanging_up_before_hearing_that_it_was_taken(phone: Phone) -> None:
    phone.clinic.reply = Reply.TAKEN
    await booked(phone)
    await phone.desk.ended()
    assert "Nothing is booked" in jobs(phone)


async def test_hanging_up_on_the_second_question(phone: Phone) -> None:
    """The first time was taken, and they know it. The question about the second one is still open."""
    phone.clinic.reply = Reply.TAKEN
    await booked(phone)
    await phone.listen()
    await phone.tell("Eleven then", "find_slots", **TUESDAY, exact_time="11:00")
    await phone.listen()
    await phone.tell("Yes please, bye.")
    await phone.desk.ended()
    assert "11 AM?" in jobs(phone) and "Nothing is booked" in jobs(phone)


async def test_the_second_booking_is_not_told_yet(phone: Phone) -> None:
    phone.clinic.reply = Reply.TAKEN
    await booked(phone)
    await phone.listen()
    phone.clinic.reply = Reply.BOOKED
    await phone.tell("Eleven then", "find_slots", **TUESDAY, exact_time="11:00")
    await phone.listen()
    await phone.yes()
    await phone.time.advance(SECOND_THOUGHTS + 0.1)
    await phone.desk.ended()
    assert "11 AM IS booked, but they left before hearing it" in jobs(phone)


# --- emergencies ------------------------------------------------------------------------------------


async def test_nothing_is_said_after_911(phone: Phone) -> None:
    await booked(phone, takes=0)
    phone = Phone()
    await phone.desk.start()
    await phone.up_to_the_read_back()
    await phone.listen()
    phone.clinic.takes = 30
    await phone.yes()
    await phone.time.advance(SECOND_THOUGHTS + 0.5)
    phone.said()
    await phone.tell("Oh no, he can't breathe!")
    await phone.time.advance(20)
    assert phone.said() == ["emergency"]
    await phone.tell("What do I do?")
    assert phone.said() == ["emergency"]


async def test_the_alarm_is_heard_behind_another_tool_call(phone: Phone) -> None:
    await phone.tell("I'm Maria and my little girl got into the medicine cabinet.", "identify_patient", full_name="Maria", date_of_birth=None)  # fmt: skip
    phone.said()
    await phone.desk.tool("handoff", {"reason": "emergency"})
    assert phone.said() == ["emergency"]


@pytest.mark.parametrize("takes", [0.0, 30.0])
async def test_the_model_still_listens_for_an_alarm_after_the_yes(phone: Phone, takes: float) -> None:
    await phone.up_to_the_read_back()
    await phone.listen()
    phone.clinic.takes = takes
    await phone.yes()
    await phone.time.advance(SECOND_THOUGHTS + 0.5)
    await phone.listen()
    phone.said()
    await phone.tell("Wait, his eyes rolled back.", "handoff", reason="emergency")
    assert phone.said()[-1] == "emergency"
    await phone.tell("Hm.", "handoff", reason="asked_for_a_person")
    assert phone.said() == ["emergency"]


class Broken(MemoryStore):
    """A database that has gone away in the middle of the call."""

    def __init__(self, phone_time: Any, how: str) -> None:
        super().__init__()
        self.time, self.how, self.on = phone_time, how, False

    async def _suffer(self) -> None:
        if self.on and self.how == "fails":
            raise OSError("connection refused")
        if self.on:
            await self.time.pause(3600)

    async def note(self, *a: Any) -> None:
        await self._suffer()

    async def call_started(self, *a: Any) -> None:
        await self._suffer()

    async def waiting_for_a_call(self, *a: Any) -> bool:
        await self._suffer()
        return False


@pytest.mark.parametrize("how", ["fails", "hangs"])
async def test_911_does_not_wait_for_the_database(how: str) -> None:
    phone = Phone()
    store = Broken(phone.time, how)
    phone = Phone(store=store)
    store.time, store.on = phone.time, True
    starting = asyncio.create_task(phone.desk.start())
    await phone.time.advance(0.01)
    assert phone.said() == ["greeting"]
    await phone.desk.caller_said("I can't breathe")
    assert phone.said() == ["emergency"]
    starting.cancel()


# --- when our own side breaks -----------------------------------------------------------------------


async def test_a_bug_or_a_dead_database_is_not_dead_air(phone: Phone) -> None:
    async def boom(name: str, born: date) -> list[Patient]:
        raise KeyError("born")

    phone.clinic.find_patients = boom  # type: ignore[method-assign]
    await phone.tell(MARIA, "identify_patient", **WHO)
    assert phone.said() == ["handoff"]


async def test_a_date_beyond_the_end_of_time(phone: Phone) -> None:
    await phone.tell(MARIA, "identify_patient", **WHO)
    phone.said()
    await phone.tell("Whenever", "find_slots", doctor="any", day_from="9999-12-31", day_to="9999-12-31")
    assert phone.said() == ["need_preference"]


async def test_a_sound_right_after_the_yes_does_not_leave_it_deaf(phone: Phone) -> None:
    """The yes is in, and they breathe in at the very same moment."""
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.cut_in()
    await phone.desk.caller_said("Yes please.")
    answering = asyncio.create_task(phone.desk.tool("caller_answer", {"answer": "yes"}))
    await asyncio.sleep(0)
    phone.desk.caller_started()
    answering.cancel()  # what the framework does
    await phone.tell("Yes.", "caller_answer", answer="yes")
    await phone.time.advance(5)
    assert len(phone.clinic.booked) == 1


async def test_a_slow_clinic_twice_is_not_a_silent_model(phone: Phone) -> None:
    """Who and when in one breath: two lookups, each just under the limit."""
    phone.clinic.takes = 4.6
    done = await phone.tell(f"{MARIA} Tuesday at ten.", "identify_patient", **WHO)
    assert done and done.again
    looking = asyncio.create_task(phone.desk.tool("find_slots", TUESDAY | {"exact_time": "10:00"}))
    while not looking.done():
        await phone.time.advance(0.1)
    assert "handoff" not in phone.said()
    await phone.time.advance(MODEL_PATIENCE)


# --- what is left behind when we crash --------------------------------------------------------------


async def later(phone: Phone, seconds: float) -> None:
    await phone.time.advance(seconds)
    await Reconciler(phone.clinic, phone.store, phone.time).look()  # type: ignore[arg-type]


async def test_a_crash_between_the_booking_and_the_good_news(phone: Phone) -> None:
    await booked(phone)
    assert [a.state for a in phone.store.attempts.values()] == [Saved.BOOKED]
    await later(phone, 120)  # the bot is gone: nobody calls ended()
    assert "IS booked" in jobs(phone)


async def test_good_news_that_was_heard_is_nobodys_job(phone: Phone) -> None:
    await booked(phone)
    await phone.listen()
    await phone.desk.ended()
    await later(phone, 120)
    await later(phone, LONGEST_CALL + 120)
    assert not phone.store.tasks


async def test_a_crash_before_anything_was_sent(phone: Phone) -> None:
    await phone.up_to_the_read_back()
    await later(phone, LONGEST_CALL + 120)
    assert re.search("line went dead", jobs(phone))
    phone.store.tasks.clear()
    await later(phone, 60)
    assert not phone.store.tasks, "once is enough"


async def test_calling_back_before_the_front_desk_has(phone: Phone) -> None:
    """The line dropped before the good news. They ring again, and must not book a second one."""
    await booked(phone)
    await phone.desk.ended()
    again = Phone(store=phone.store)
    again.time.t = phone.time.t + timedelta(minutes=1)
    await again.desk.start()
    await again.tell(MARIA, "identify_patient", **WHO)
    assert again.said() == ["greeting", "already_checking"]
    much_later = Phone(store=phone.store)
    much_later.time.t = phone.time.t + timedelta(days=2)
    await much_later.desk.start()
    await much_later.tell(MARIA, "identify_patient", **WHO)
    assert much_later.said() == ["greeting", "found"]


async def test_calling_back_when_it_turned_out_to_be_booked(phone: Phone) -> None:
    """ "I couldn't confirm it." A minute later we find that it is booked after all, and only the front desk knows."""
    phone.clinic.reply = Reply.UNSURE
    await booked(phone)
    await phone.listen()
    await phone.desk.ended()
    [attempt] = phone.store.attempts.values()
    phone.clinic.booked.append((attempt.patient_id, attempt.slot))
    await later(phone, 60)
    assert "IS booked" in jobs(phone)
    again = Phone(store=phone.store)
    again.time.t = phone.time.t
    await again.desk.start()
    await again.tell(MARIA, "identify_patient", **WHO)
    assert again.said() == ["greeting", "already_checking"]


async def test_a_crash_after_the_database_was_away_for_a_moment() -> None:
    class Late(MemoryStore):
        left = 2

        async def call_started(self, call_id: str, at: datetime) -> None:
            if self.left:
                self.left -= 1
                raise OSError("connection reset")
            await super().call_started(call_id, at)

    phone = Phone(store=Late())
    await phone.desk.start()
    await later(phone, LONGEST_CALL + 120)
    assert "line went dead" in jobs(phone)


async def test_the_front_desk_hears_even_if_the_database_stutters() -> None:
    class Stutters(MemoryStore):
        left = 2

        async def add_task(
            self, call_id: str, at: datetime, text: str, attempt_id: str | None = None
        ) -> None:
            if self.left:
                self.left -= 1
                raise OSError("connection reset")
            await super().add_task(call_id, at, text, attempt_id)

        async def call_ended(self, *a: Any) -> None:
            raise OSError("connection reset")

    phone = Phone(store=Stutters())
    await phone.desk.start()
    await booked(phone)
    ending = asyncio.create_task(phone.desk.ended())
    await phone.time.advance(30)
    await ending
    assert "IS booked" in jobs(phone)
