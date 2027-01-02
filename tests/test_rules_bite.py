"""Take each guard away and check that the hostile world notices. A guard nobody has seen fail is a hope.

Each entry removes one line of defence and names the promise that must then break.
"""

import asyncio
import contextlib
import logging
import uuid
from collections.abc import Callable
from datetime import date
from typing import Any

import pytest

from core import desk as desk_module
from core import policy as policy_module
from core.booking import Bookings
from core.clinic import Patient, Reply
from core.desk import Desk
from core.names import whose
from core.policy import Policy, Result, State
from core.reconciler import Reconciler
from core.store import UNRESOLVED, Attempt
from server import phone as phone_module
from tests import test_failures, test_phone
from tests.world import BadClinic, one_day

logging.getLogger("frontdesk").setLevel(logging.CRITICAL)
Patch = pytest.MonkeyPatch
_write, _look = Bookings._write, Bookings._look
_tool = Desk.tool
_answered, _wrote = Policy.answered, Policy.wrote
_started, _said = Desk.caller_started, Desk.caller_said
_details, _jobs = Policy.details_answered, Desk._jobs


async def nothing(*_: Any) -> None:
    pass


def believe_the_name_it_gives(m: Patch) -> None:
    async def look_up(self: Desk, name: str, born: date) -> Patient | None:
        return whose(name, await self._clinic.born_on(born))

    m.setattr(Desk, "_look_up", look_up)


def silence_means(result: Result) -> Callable[[Patch], None]:
    async def write(self: Bookings, attempt: Any) -> Result:
        got = await _write(self, attempt)
        return result if got is Result.UNKNOWN else got

    return lambda m: m.setattr(Bookings, "_write", write)


def retry_without_keys(m: Patch) -> None:
    async def yes(self: BadClinic) -> bool:
        return True

    m.setattr(BadClinic, "honours_keys", yes)


def believe_the_second_no(m: Patch) -> None:
    async def write(self: Bookings, a: Any) -> Result:
        reply = await self._clinic.book(a.patient_id, a.slot, a.id)
        if reply is Reply.UNSURE:
            if await self._is_there(a):
                return Result.BOOKED
            if not await self._clinic.honours_keys():
                return Result.UNKNOWN
            reply = await self._clinic.book(a.patient_id, a.slot, a.id)
            if reply is Reply.UNSURE:
                return Result.UNKNOWN
        return Result[reply.name]

    m.setattr(Bookings, "_write", write)


def do_not_wait_for_the_read_back(m: Patch) -> None:
    def answered(self: Policy, label: str, words: str, read_back: str, now: Any) -> str | None:
        self.heard_at = now
        return _answered(self, label, words, read_back, now)

    m.setattr(Policy, "answered", answered)


def judge_only_the_last_sentence(m: Patch) -> None:
    async def said(self: Desk, words: str) -> bool:
        self._since_asked = ""
        return await _said(self, words)

    m.setattr(Desk, "caller_said", said)


def try_to_save_it_once(m: Patch) -> None:
    async def until_saved(self: Desk, *writes: Any) -> None:
        for write in writes:
            with contextlib.suppress(OSError):
                await write()

    m.setattr(Desk, "_until_saved", until_saved)


def a_lost_tool_call_counts(m: Patch) -> None:
    async def tool(self: Desk, name: str, args: Any) -> Any:
        done = await _tool(self, name, args)
        self._acted = self._replied = True
        return done

    m.setattr(Desk, "tool", tool)


def only_unsettled_people_wait(m: Patch) -> None:
    async def waiting(self: Any, patient_id: int, now: Any) -> bool:
        return any(a.patient_id == patient_id and a.state in UNRESOLVED for a in self.attempts.values())

    m.setattr("tests.world.MemoryStore.waiting_for_a_call", waiting)


def cancel_the_write_when_they_speak(m: Patch) -> None:
    def started(self: Desk) -> None:
        _started(self)
        for job in self._bookings._running:
            job.cancel()

    m.setattr(Desk, "caller_started", started)


def save_after_sending(m: Patch) -> None:
    async def see_it_through(self: Bookings, attempt: Attempt, finished: Any) -> None:
        result = await _write(self, attempt)
        await self._store.open(attempt)
        await self._save(attempt, result)
        await finished(attempt, result)

    async def send(self: Bookings, call_id: str, patient_id: int, slot: Any, finished: Any) -> Attempt:
        attempt = Attempt(str(uuid.uuid4()), call_id, patient_id, slot, self._clock.now())
        self._running.add(asyncio.create_task(see_it_through(self, attempt, finished)))
        return attempt

    m.setattr(Bookings, "send", send)


def try_again_after_unknown(m: Patch) -> None:
    def wrote(self: Policy, result: Result) -> str | None:
        return _wrote(self, Result.TAKEN if result is Result.UNKNOWN else result)

    m.setattr(Policy, "wrote", wrote)


def no_database_guard(m: Patch) -> None:
    async def open_anyway(self: Any, attempt: Any) -> None:
        self.attempts[attempt.id] = attempt

    m.setattr("tests.world.MemoryStore.open", open_anyway)


def look_blindly(where: Result) -> Callable[[Patch], None]:
    """Could not look, and so it is not there. In one of the two places where a look decides something."""

    async def look(self: Bookings, a: Any, *, not_there: Any, could_not_look: Result) -> Any:
        otherwise = not_there if could_not_look is where else could_not_look
        return await _look(self, a, not_there=not_there, could_not_look=otherwise)

    return lambda m: m.setattr(Bookings, "_look", look)


def both_of(*removals: Callable[[Patch], None]) -> Callable[[Patch], None]:
    def remove(m: Patch) -> None:
        for r in removals:
            r(m)

    return remove


def heard_or_not(m: Patch) -> None:
    def answered(self: Policy, words: str, wrong: bool = False) -> str | None:
        self.details_heard = True
        return _details(self, words, wrong)

    m.setattr(Policy, "details_answered", answered)


def forget_the_record(m: Patch) -> None:
    def jobs(self: Desk) -> list[tuple[str, str | None]]:
        self.policy.made, self.policy.may_be_made = None, False
        return _jobs(self)

    m.setattr(Desk, "_jobs", jobs)


REMOVALS: dict[str, tuple[Callable[[Patch], None], str]] = {
    "treat silence as booked": (silence_means(Result.BOOKED), "CLAIM"),
    "treat silence as a clean no": (silence_means(Result.TAKEN), "R4"),
    "retry without idempotency keys": (retry_without_keys, "R4"),
    "believe a 'no' to the second try": (believe_the_second_no, "R4"),
    "count a yes before the read-back was heard": (do_not_wait_for_the_read_back, "CONSENT"),
    "trust the model's word for 'yes'": (
        lambda m: m.setattr(policy_module, "agrees", lambda *_: True),
        "CONSENT",
    ),
    "judge only the last thing they said": (judge_only_the_last_sentence, "CONSENT"),
    "take a yes to any other question": (
        lambda m: m.setattr(Policy, "changed_the_subject", lambda self: None),
        "CONSENT",
    ),
    "ignore 'yes... but'": (
        lambda m: m.setattr(Desk, "caller_started", lambda self: None),
        "CONSENT",
    ),
    "ignore a no that comes too late": (
        lambda m: m.setattr(desk_module, "regrets", lambda _: False),
        "CONSENT",
    ),
    "trust the model about who is calling": (
        believe_the_name_it_gives,
        "R7",
    ),
    "cancel the write when the caller speaks": (cancel_the_write_when_they_speak, "R3"),
    "save the attempt after sending it": (save_after_sending, "R3"),
    "count a line as heard when it made no sound": (
        lambda m: m.setattr(Desk, "never_spoken", lambda self, line: self.played(line, True)),
        "BELIEF",
    ),
    "leave no work for the front desk": (lambda m: m.setattr(Desk, "_jobs", lambda self: []), "BELIEF"),
    "try to save a job only once": (try_to_save_it_once, "BELIEF"),
    "believe that a tool call was an answer": (a_lost_tool_call_counts, "DEAD AIR"),
    "forget a yes over the read-back": (
        lambda m: m.setattr(Desk, "_may_think_it_is_booked", lambda self: False),
        "BELIEF",
    ),
    "do not look for calls that never ended": (lambda m: m.setattr(Reconciler, "_close", nothing), "R3"),
    "do not look for good news nobody heard": (lambda m: m.setattr(Reconciler, "_tell", nothing), "BELIEF"),
    "let someone book again who does not know": (only_unsettled_people_wait, "R6"),
    "drop the emergency check": (lambda m: m.setattr(desk_module, "urgent", lambda _: None), "R8"),
    "write down a name that the caller did not say": (
        lambda m: m.setattr(desk_module, "said_exactly", lambda *_: True),
        "R2",
    ),
    "register somebody who may be there already": (
        lambda m: m.setattr(desk_module, "may_be_the_same", lambda *_: False),
        "TWICE",
    ),
    "take a yes to details they have not heard": (heard_or_not, "DETAILS"),
    "forget a record that they did not agree to": (forget_the_record, "RECORD"),
    "ask who they are for as long as the halves keep changing": (
        lambda m: m.setattr(policy_module, "MAX_WHO_ASKS", 10**6),
        "LOOP",
    ),
    "search for a day that only the model thought of": (
        lambda m: m.setattr(desk_module, "only_who", lambda *_: False),
        "GUESS",
    ),
    "take a yes with another phone number in it for a yes": (
        lambda m: m.setattr(Desk, "_what_is_wrong", lambda *_: ""),
        "NUMBER",
    ),
    "believe a taken when we could not look whose it is": (look_blindly(Result.UNKNOWN), "R4"),
    "hand off somebody who has only said hello": (
        lambda m: m.setattr(desk_module, "only_hello", lambda _: False),
        "HELLO",
    ),
    "allow a second attempt, no database guard": (
        both_of(try_again_after_unknown, no_database_guard),
        "R5",
    ),
}


@pytest.mark.parametrize("name", REMOVALS)
async def test_removing_a_guard_is_noticed(name: str, monkeypatch: Patch) -> None:
    remove, promise = REMOVALS[name]
    remove(monkeypatch)
    for seed in range(6000):
        world = await one_day(seed)
        if any(problem.startswith(promise) for problem in world.wrong):
            return
    pytest.fail(f"6,000 hostile days and nobody noticed: {name}")


async def test_the_database_alone_stops_a_second_attempt(monkeypatch: Patch) -> None:
    """R5 is guarded twice. With the policy's guard gone, the unique index still holds."""
    try_again_after_unknown(monkeypatch)
    for seed in range(1500):
        world = await one_day(seed)
        assert not any(problem.startswith("R5") for problem in world.wrong)


async def test_sending_a_booking_without_a_look_is_noticed(monkeypatch: Patch) -> None:
    """The hostile days hardly ever get there: twice in 15,000, with a clinic made for it. One test does, every time."""
    look_blindly(Result.REFUSED)(monkeypatch)
    with pytest.raises(AssertionError):
        await test_failures.test_a_clinic_that_cannot_look_is_not_sent_a_booking()


async def test_hearing_again_without_the_emergency_check_is_noticed(monkeypatch: Patch) -> None:
    """The hostile days have no sound in them, so this guard of the second hearing has its own test."""
    monkeypatch.setattr(phone_module, "urgent", lambda _: None)
    with pytest.raises(AssertionError):
        await test_phone.test_hearing_it_again_cannot_lose_an_emergency()


def test_every_state_is_reachable_or_final() -> None:
    assert {State.BOOKED, State.UNCONFIRMED, State.HANDED_OFF, State.LEFT} == policy_module.OVER


async def test_counting_synthesis_as_caller_silence_is_noticed(monkeypatch: Patch) -> None:
    from tests import test_prompt_audio

    async def ignore_pending_audio(mouth: phone_module.Mouth) -> None:
        await mouth.desk.silence()

    monkeypatch.setattr(phone_module.Mouth, "idle", ignore_pending_audio)
    with pytest.raises(AssertionError):
        await test_prompt_audio.test_waiting_to_play_is_not_caller_silence()


def test_caching_a_patient_read_back_is_noticed(monkeypatch: Patch) -> None:
    from server import speech
    from tests import test_prompt_audio

    read_back = "That's Dr. Patel, Tuesday, January 12 at 10 AM, for Demo Patient."
    monkeypatch.setattr(speech, "PUBLIC_PROMPTS", speech.PUBLIC_PROMPTS | {read_back})
    with pytest.raises(AssertionError):
        test_prompt_audio.test_reuses_only_fixed_prompt_audio()


async def test_losing_spelled_letters_on_the_second_pass_is_noticed(monkeypatch: Patch) -> None:
    from tests import test_voice_spelling

    monkeypatch.setattr(phone_module, "spelled", lambda _: [])
    with pytest.raises(AssertionError):
        await test_voice_spelling.test_whole_turn_cannot_throw_away_a_clear_spelling()


async def test_cutting_off_the_second_of_a_double_letter_is_noticed(monkeypatch: Patch) -> None:
    from core import names
    from tests import test_voice_spelling
    from tests.phone import Phone

    monkeypatch.setattr(names, "missed_double", lambda *_: False)
    phone = Phone()
    await phone.desk.start()
    try:
        with pytest.raises(AssertionError):
            await test_voice_spelling.test_prefix_before_a_double_letter_is_not_the_complete_name(phone)
    finally:
        await phone.desk.ended()


async def test_sending_rewritten_words_to_the_desk_is_noticed(monkeypatch: Patch) -> None:
    from tests import test_vaani

    monkeypatch.setenv("CALLER_LANGUAGE", "en-IN")
    original = phone_module.Gate._words

    async def use_model_text(gate: phone_module.Gate, frame: Any) -> str:
        await original(gate, frame)
        return phone_module.last_words(frame)

    monkeypatch.setattr(phone_module.Gate, "_words", use_model_text)
    with pytest.raises(AssertionError):
        await test_vaani.test_introduction_preserves_the_callers_words(
            "Myself Meera Joshi, born 6 February 1984.", "Meera Joshi"
        )
