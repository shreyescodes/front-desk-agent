"""One rule at a time, in the order a call goes. The hostile world covers what nobody thought to write here."""

import asyncio
import re
from datetime import datetime
from typing import Any

import pytest

from core.clinic import Reply
from core.desk import MODEL_PATIENCE, SECOND_THOUGHTS
from core.store import MemoryStore
from tests.phone import MARIA, TUESDAY, WHO, Phone

# --- who is calling -----------------------------------------------------------------------------


async def test_half_an_answer_gets_the_other_question(phone: Phone) -> None:
    await phone.tell("Hi, I need an appointment.", "identify_patient", full_name=None, date_of_birth=None)
    await phone.tell("Maria Lopez.", "identify_patient", full_name="Maria Lopez", date_of_birth=None)
    assert phone.said() == ["need_identity", "need_birth_date"]
    await phone.tell("March 5th, 1985.", "identify_patient", **WHO)
    assert phone.said() == ["found"]


async def test_a_slow_speaker_is_not_going_round_in_circles(phone: Phone) -> None:
    """Every piece is progress. Only the same question over and over leads to the front desk."""
    for words, name in (("Hello?", None), ("Hi. Um.", None), ("Maria.", "Maria"), ("Lopez.", "Maria Lopez"), ("Uh, March.", "Maria Lopez")):  # fmt: skip
        await phone.tell(words, "identify_patient", full_name=name, date_of_birth=None)
    assert phone.said() == ["need_identity"] * 2 + ["need_birth_date"] * 3
    await phone.tell("March 5th, 1985.", "identify_patient", **WHO)
    assert phone.said() == ["found"]


async def test_nobody_can_find_out_who_is_a_patient(phone: Phone) -> None:
    """R7. No such person, and a real patient with the wrong birth date, get the same call."""
    heard = []
    for words, who in (
        ("This is Nobody Atall, March 5th, 1985.", {"full_name": "Nobody Atall", "date_of_birth": "1985-03-05"}),
        ("This is Maria Lopez, March 6th, 1985.", {"full_name": "Maria Lopez", "date_of_birth": "1985-03-06"}),
    ):  # fmt: skip
        other = Phone()
        await other.desk.start()
        await other.tell(words, "identify_patient", **who)
        await other.tell(words, "identify_patient", **who)
        heard.append(other.said())
    assert heard[0] == heard[1] == ["greeting", "no_match", "handoff"]


async def test_the_model_cannot_bring_a_patient_of_its_own(phone: Phone) -> None:
    await phone.tell("Hi, it's Bob.", "identify_patient", **WHO)
    assert phone.said() == ["no_match"]
    assert phone.desk.policy.patient is None


async def test_a_match_is_written_down_by_number_for_the_patients_dashboard() -> None:
    """Only the clinic's number for them. Their dashboard finds the call by it; nobody else learns more."""

    class Reads(MemoryStore):
        def __init__(self) -> None:
            super().__init__()
            self.matched: list[dict[str, Any]] = []

        async def note(self, call_id: str, at: datetime, kind: str, data: dict[str, Any]) -> None:
            if kind == "matched":
                self.matched.append(data)

    store = Reads()
    phone = Phone(store=store)
    await phone.desk.start()
    await phone.tell("Hi, it's Bob.", "identify_patient", **WHO)
    await asyncio.sleep(0.05)
    assert store.matched == []
    await phone.tell(MARIA, "identify_patient", **WHO)
    await asyncio.sleep(0.05)
    assert phone.desk.policy.patient
    assert store.matched == [{"patient_id": phone.desk.policy.patient.id}]


async def test_who_and_when_in_one_breath(phone: Phone) -> None:
    done = await phone.tell(f"{MARIA} Tuesday at ten.", "identify_patient", **WHO)
    assert done and done.again, "the model must get to run once more on the same words"
    await phone.desk.tool("find_slots", TUESDAY | {"exact_time": "10:00"})
    assert phone.said() == ["found", "read_back", "shall_i"]


async def test_nothing_personal_is_written_down_when_words_are_not_kept() -> None:
    """KEEP_WORDS=0. The trace still shows what happened, but not to whom."""

    class Reads(MemoryStore):
        seen = ""

        async def note(self, call_id: str, at: datetime, kind: str, data: dict[str, Any]) -> None:
            self.seen += f"{kind} {data}\n"

    phone = Phone(keep_words=False, store=Reads())
    await phone.desk.start()
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.tell("Yes please, I'm Maria.", "caller_answer", answer="yes")
    seen = phone.store.seen  # type: ignore[attr-defined]
    assert "read_back" in seen and "caller_answer" in seen
    assert not re.search("maria|lopez|1985|march", seen, re.I), seen


# --- which time ---------------------------------------------------------------------------------


async def test_a_time_that_is_gone_gets_the_ones_around_it(phone: Phone) -> None:
    await phone.tell(MARIA, "identify_patient", **WHO)
    await phone.tell("Half past ten", "find_slots", **TUESDAY, exact_time="10:30")
    assert phone.queue[-1].text == (
        "Dr. Patel has Tuesday, January 12 at 9:30 AM, 10 AM, or 11 AM. Which would you like?"
    )


async def test_a_whole_day_gets_early_middle_and_late(phone: Phone) -> None:
    await phone.tell(MARIA, "identify_patient", **WHO)
    await phone.tell("Tuesday", "find_slots", **TUESDAY)
    assert phone.queue[-1].text == (
        "Dr. Patel has Tuesday, January 12 at 9 AM, 11 AM, or 1:30 PM. Which would you like?"
    )


async def test_saying_nothing_about_when_is_not_a_search(phone: Phone) -> None:
    await phone.tell(MARIA, "identify_patient", **WHO)
    phone.said()
    await phone.tell("Umm, let me see.", "find_slots", doctor=None, day_from=None, day_to=None)
    assert phone.said() == ["need_preference"]
    await phone.tell("Dr. Patel, I guess.", "find_slots", doctor="Dr. Patel", day_from=None, day_to=None)
    assert phone.said() == ["options"]


# --- is that a yes ------------------------------------------------------------------------------


async def test_a_yes_over_the_read_back_does_not_count(phone: Phone) -> None:
    await phone.up_to_the_read_back()
    await phone.yes()  # nothing has been played yet
    assert phone.said() == ["read_back", "shall_i"]
    await phone.time.advance(5)
    assert not phone.clinic.booked


async def test_a_yes_over_the_question_does_count(phone: Phone) -> None:
    await phone.up_to_the_read_back()
    await phone.desk.played(phone.queue.pop(0), True)  # the facts, but not "Shall I book it?"
    await phone.yes()
    await phone.time.advance(5)
    assert phone.said() == ["sending", "booked"]
    assert len(phone.clinic.booked) == 1


async def test_yes_and_then_but(phone: Phone) -> None:
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.yes()
    await phone.time.advance(SECOND_THOUGHTS / 2)
    await phone.tell("...but can you do eleven?", "caller_answer", answer="yes")
    await phone.time.advance(5)
    assert phone.said() == ["sending", "ask_again", "yes_or_no"]
    assert not phone.clinic.booked


async def test_yes_and_then_thanks(phone: Phone) -> None:
    """People say thanks. It must not undo the yes, and it must not get the whole read-back again."""
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.yes()
    await phone.time.advance(SECOND_THOUGHTS / 2)
    await phone.tell("Thanks.")
    await phone.time.advance(SECOND_THOUGHTS / 2 + 0.1)
    assert not phone.clinic.booked, "the moment for second thoughts starts again"
    await phone.time.advance(5)
    assert phone.said() == ["sending", "booked"]


async def test_yes_and_then_a_noise(phone: Phone) -> None:
    """It may have been a cough. It may have been a "no" the microphone lost. So ask."""
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.yes()
    await phone.cut_in()
    await phone.desk.caller_made_a_noise()
    await phone.time.advance(10)
    assert phone.said() == ["sending", "read_back", "shall_i"]
    assert not phone.clinic.booked


async def test_yes_and_then_the_line_goes_dead(phone: Phone) -> None:
    """They said yes, so they think they have an appointment. Dropping it now is how people turn up to nothing."""
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.tell("Yes please, thanks, bye!", "caller_answer", answer="yes")
    ending = asyncio.create_task(phone.desk.ended())
    await phone.time.advance(SECOND_THOUGHTS + 1)
    await ending
    assert len(phone.clinic.booked) == 1
    assert "IS booked, but they left before hearing it" in " ".join(phone.store.tasks.values())


async def test_hanging_up_on_the_question(phone: Phone) -> None:
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.desk.ended()
    await phone.time.advance(60)
    assert not phone.clinic.booked
    assert "Nothing is booked" in " ".join(phone.store.tasks.values())


async def test_saying_no_and_goodbye(phone: Phone) -> None:
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.tell("No, leave it, I'll call another day. Bye.")
    assert phone.said() == ["left"]
    await phone.listen()
    assert phone.hung_up
    await phone.desk.ended()
    assert not phone.store.tasks


# --- the booking --------------------------------------------------------------------------------


async def test_hanging_up_while_it_is_being_sent(phone: Phone) -> None:
    """R3. It is booked, the caller does not know, and somebody has to tell them."""
    await phone.up_to_the_read_back()
    await phone.listen()
    phone.clinic.takes = 3
    await phone.yes()
    await phone.time.advance(SECOND_THOUGHTS + 0.3)
    ending = asyncio.create_task(phone.desk.ended())
    await phone.time.advance(10)
    await ending
    assert len(phone.clinic.booked) == 1
    assert "IS booked, but they left before hearing it" in " ".join(phone.store.tasks.values())


async def test_talking_while_it_is_being_sent(phone: Phone) -> None:
    await phone.up_to_the_read_back()
    await phone.listen()
    phone.clinic.takes = 3
    await phone.yes()
    await phone.time.advance(SECOND_THOUGHTS + 0.3)
    await phone.tell("Thanks, you're great.")
    await phone.time.advance(10)
    assert phone.said() == ["sending", "still_waiting", "booked"]
    assert len(phone.clinic.booked) == 1


async def test_a_no_that_comes_too_late(phone: Phone) -> None:
    """Found on a spoken call: "Yes." (half a second) "Actually no, wait." and the booking had just gone out.
    It cannot be called back, so the caller is told the truth, offered a way out, and somebody checks."""
    await phone.up_to_the_read_back()
    await phone.listen()
    phone.clinic.takes = 3
    await phone.yes()
    await phone.time.advance(SECOND_THOUGHTS + 0.3)
    await phone.tell("Actually no, wait.")
    await phone.time.advance(10)
    assert phone.said() == ["sending", "already_sent", "booked", "if_not"]
    await phone.listen()
    await phone.tell("I don't want it.")
    assert phone.said() == ["handoff"]
    await phone.desk.ended()
    assert "changed their mind" in " ".join(phone.store.tasks.values())


async def test_an_emergency_while_it_is_being_sent(phone: Phone) -> None:
    """R8. Nothing is said over 'call 911', not even good news."""
    await phone.up_to_the_read_back()
    await phone.listen()
    phone.clinic.takes = 3
    await phone.yes()
    await phone.time.advance(SECOND_THOUGHTS + 0.3)
    await phone.tell("Oh no, my husband can't breathe!")
    await phone.time.advance(10)
    assert phone.said() == ["sending", "emergency"]
    await phone.desk.ended()
    assert "IS booked" in " ".join(phone.store.tasks.values())


@pytest.mark.parametrize("kind", ["emergency", "crisis"])
async def test_the_model_can_raise_the_alarm_too(phone: Phone, kind: str) -> None:
    """R8, the second net. The word list has never heard of this one."""
    await phone.tell("My little girl got into the medicine cabinet.", "handoff", reason=kind)
    assert phone.said() == [kind]


async def test_the_front_desk_is_told_why_in_plain_words(phone: Phone) -> None:
    await phone.tell("Can I talk to a real person?", "handoff", reason="asked_for_a_person")
    await phone.desk.ended()
    assert list(phone.store.tasks.values()) == [
        "Take over from the assistant: a caller we could not match, asked for a person."
    ]


async def test_a_refusal_is_not_a_booking(phone: Phone) -> None:
    await phone.up_to_the_read_back()
    await phone.listen()
    phone.clinic.reply = Reply.REFUSED
    await phone.yes()
    await phone.time.advance(5)
    assert phone.said() == ["sending", "handoff"]


# --- when things go quiet or wrong --------------------------------------------------------------


async def test_a_cough_gets_the_line_again(phone: Phone) -> None:
    await phone.tell(MARIA, "identify_patient", **WHO)
    await phone.tell("Tuesday", "find_slots", **TUESDAY)
    phone.said()
    await phone.cut_in()
    await phone.desk.caller_made_a_noise()
    assert phone.said() == ["options"]


async def test_silence_gets_a_question_before_a_goodbye(phone: Phone) -> None:
    """Found on a spoken call: somebody who had given only their name got "Goodbye" the first time they paused."""
    await phone.tell("Maria Lopez.", "identify_patient", full_name="Maria Lopez", date_of_birth=None)
    phone.said()
    await phone.desk.silence()
    assert phone.said() == ["still_there"]
    await phone.tell("Yes, one second.", "identify_patient", full_name="Maria Lopez", date_of_birth=None)
    phone.said()
    await phone.desk.silence()
    await phone.desk.silence()
    assert phone.said() == ["still_there", "goodbye"]
    await phone.listen()
    assert phone.hung_up


async def test_a_pause_in_the_middle_of_a_sentence(phone: Phone) -> None:
    """Found on the first real voice call. "Hi, this is Maria Lopez..." (breath) "...March 5th" is two turns.
    The second one cancels the model's answer to the first, and a cancelled answer looks like an empty one."""
    await phone.tell("Hi, this is Maria Lopez.")
    phone.desk.caller_started()
    await phone.desk.model_failed()
    assert phone.said() == []
    await phone.tell("March 5th, 1985.", "identify_patient", **WHO)
    assert phone.said() == ["found"]


async def test_a_breath_is_not_half_an_answer(phone: Phone) -> None:
    """Also from a spoken call: "born March 5th" (half a second) "1985" should not get "And what's your...?"."""
    await phone.cut_in()
    await phone.desk.caller_said("Maria Lopez, born March 5th.")
    half = {"full_name": "Maria Lopez", "date_of_birth": None}
    thinking = asyncio.create_task(phone.desk.tool("identify_patient", half))
    await phone.time.advance(0.5)
    await phone.tell("1985.", "identify_patient", **WHO)
    await phone.time.advance(3)
    assert thinking.done()
    assert phone.said() == ["found"]


async def test_an_answer_the_microphone_lost(phone: Phone) -> None:
    """Found on the first call from a browser: "Yes please" came out of the speech model as nothing at all, and
    the agent sat there for thirteen seconds."""
    await phone.up_to_the_read_back()
    await phone.listen()
    await phone.cut_in()
    await phone.desk.caller_made_a_noise()
    assert phone.said() == ["didnt_catch"]
    await phone.listen()
    await phone.desk.caller_made_a_noise()
    assert phone.said() == [], "once is polite, every time is a machine arguing with a fan"
    await phone.yes()
    await phone.time.advance(5)
    assert phone.said() == ["sending", "booked"]


async def test_a_cough_while_the_model_is_thinking(phone: Phone) -> None:
    """The cough cancels the model, so nobody is working on what they said. Better to ask than to go quiet."""
    await phone.tell(MARIA, "identify_patient", **WHO)
    await phone.listen()
    phone.said()
    await phone.tell("Tuesday at ten.")
    await phone.cut_in()
    await phone.desk.caller_made_a_noise()
    assert phone.said() == ["need_preference"]


async def test_a_slow_clinic_does_not_mean_silence(phone: Phone) -> None:
    phone.clinic.takes = 3
    await phone.tell(MARIA, "identify_patient", **WHO)
    assert phone.said()[:2] == ["one_moment", "found"]


async def test_a_clinic_that_is_down(phone: Phone) -> None:
    phone.clinic.down = True
    await phone.tell(MARIA, "identify_patient", **WHO)
    assert phone.said() == ["schedule_down"]
    await phone.listen()
    assert phone.hung_up


async def test_a_model_that_never_answers(phone: Phone) -> None:
    await phone.tell(MARIA)
    await phone.time.advance(MODEL_PATIENCE + 1)
    assert phone.said() == ["handoff"]
