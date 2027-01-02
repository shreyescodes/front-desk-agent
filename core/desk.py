"""One phone call. Hears the caller and the model, asks the policy what is allowed, and does it.

The voice framework calls the methods marked "from the phone". Everything the caller hears goes out
through _say, which only takes lines from lines.py.
"""

import asyncio
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from functools import partial
from typing import Any

from core import lines
from core.booking import Bookings, describe
from core.clinic import Clinic, ClinicDown, Doctor, Patient, Slot
from core.names import (
    SAME,
    alike,
    confirms_double,
    may_be_the_same,
    missed_double,
    name_words,
    single_letter,
    spelled,
    spelled_names,
    whose,
)
from core.policy import LONGEST_CALL, NEWCOMER, NO_ANSWER, TELL_US, Newcomer, Policy, Result, State
from core.store import AlreadyOpen, Attempt, Store
from core.when import CLINIC_TZ, Clock, spoken, window
from core.words import (
    DIGITS,
    a_piece,
    birth_date_in,
    birth_dates,
    born_as_said,
    has_yes,
    leaving,
    only_hello,
    only_who,
    phone_in,
    regrets,
    said_exactly,
    says_new,
    still_happy,
    urgent,
    what_is_wrong,
)

log = logging.getLogger("frontdesk.desk")

# Seconds between "yes" and sending, so that "yes... actually no" can still stop it. It costs nothing: the
# caller is listening to "one moment while I send that to the clinic", which takes longer to say.
SECOND_THOUGHTS = 1.5
A_BEAT = 1.0  # seconds before asking for what is missing: they may only be breathing
FILLER_AFTER = 1.0  # seconds of silence before we say we are checking
STILL_WAITING_EVERY = 6.0
MODEL_PATIENCE = 8.0  # a model that has not answered by now is not going to save this call
PROMISES_A_PERSON = {"handoff", "no_advice", "schedule_down", "register_later", "check_details"}
# Not cut off if the caller talks over them. A call that ends on a promise ends on all of it.
MUST_FINISH = {
    "booked",
    "if_not",
    "unconfirmed",
    "emergency",
    "crisis",
    "already_checking",
    *PROMISES_A_PERSON,
}
THEN_HANG_UP = {"goodbye", "left", "already_checking", *PROMISES_A_PERSON}
ALARMS = {"emergency", "crisis"}
ASKS = {"read_back": "shall_i", "ask_again": "yes_or_no"}  # the facts, and the question that follows them
# After any other line, a yes is a yes to that line, and not to "shall I book it?".
KEEPS_THE_QUESTION = {*ASKS, *ASKS.values(), "sending", "one_moment", "didnt_catch"}
RESULTS = {"booked", "unconfirmed", "taken"}
# Once they have heard one of these to the end, "shall I book it?" is no longer hanging in the air.
SETTLES_IT = RESULTS | PROMISES_A_PERSON | ALARMS | {"not_booked", "left", "already_checking"}
NOT_KEPT = "(not kept)"
Write = Callable[[], Awaitable[None]]


@dataclass(frozen=True)
class Spoken:
    id: int
    key: str
    text: str
    must_finish: bool


@dataclass(frozen=True)
class Handled:
    """What the model is told about its tool call. `again` means: same words, one more tool call."""

    status: str
    again: bool = False


class Desk:
    def __init__(
        self,
        *,
        clinic: Clinic,
        bookings: Bookings,
        store: Store,
        clock: Clock,
        say: Callable[[Spoken], Awaitable[None]],
        hang_up: Callable[[], Awaitable[None]],
        pause: Callable[[float], Awaitable[None]] = asyncio.sleep,
        keep_words: bool = True,
        call_id: str = "",
    ) -> None:
        self.id = call_id or str(uuid.uuid4())
        self.policy = Policy()
        self.doctors: list[Doctor] = []
        self._clinic, self._bookings, self._store, self._clock = clinic, bookings, store, clock
        self._voice, self._hang_up, self._pause, self._keep_words = say, hang_up, pause, keep_words
        self._ended = False
        # What the caller said.
        self._all_words = ""  # in the whole call, to check who they said they are
        self._second_try = ""  # what they said since we asked them to spell it
        self._last_words = ""  # the turn before this one: "I'm having chest" (a breath) "pains"
        self._since_we_spoke = ""  # everything that we have not answered yet
        self._since_asked = ""  # since we last asked "shall I book it?", to check what they answered
        self._number = ""  # since we first asked for a phone number, to tell it from a time or a day
        self._pieces = list[str]()  # since they last heard us ask: people stop for breath halfway
        self._heard_as = (
            "",
            "",
        )  # their first and last name, as the model wrote them. Only ever compared with
        self._turn = 0
        self._found_in = -1  # the turn in which we found out who they are
        self._talking = False  # they are in the middle of saying something
        self._said_yes = False  # just now, and then they went on talking
        self._noises = 0  # sounds with no words in them, since their last words
        # What the model did with it.
        self._asked_model = 0  # how many times it was asked
        self._acted = False  # one tool call per turn does something; the rest are ignored
        # What we said.
        self._lines = 0
        self._cut: list[str] = []  # lines the caller talked over, in case it was only a cough
        self._replied = True  # we have said something since they last spoke
        self._asked_if_there = False  # and it was "are you still there?"
        self._promised_a_person = False  # "the front desk will call you back"
        self._last_line = 0  # the id of a line after which we hang up, while it is still to be heard
        self._read_back = ""
        self._open_question = ""  # a yes to this may be hanging in the air when the line goes dead
        self._question_heard = False  # to the end
        self._unanswered = False  # they had said something to the one before, and not heard us ask again
        # The booking.
        self._attempt: Attempt | None = None
        self._result: Result | None = None
        self._told = False  # they heard the result to the end
        self._commit: asyncio.Task[None] | None = None
        self._timers: set[asyncio.Task[None]] = set()
        # What still has to be written down. The caller never waits for the database.
        self._unwritten: list[Write] = []
        self._writer: asyncio.Task[None] | None = None

    # --- from the phone -----------------------------------------------------------------------

    async def start(self) -> None:
        now = self._clock.now()
        self._later(self._time_limit())
        self._bookings.keep(self._until_saved(partial(self._store.call_started, self.id, now)))
        await self._say("greeting")  # waits for nothing that can fail, because it says to call 911
        try:
            self.doctors = await self._clinic.doctors()
        except ClinicDown:
            pass  # we will say so when it matters

    @property
    def caller_has_spoken(self) -> bool:
        return self._turn > 0

    def caller_started(self) -> None:
        """They began to speak. If a booking was about to go out, it does not."""
        self._talking = True
        if self.policy.state is State.AGREED:
            if self._commit:
                self._commit.cancel()
            self.policy.second_thoughts()
            self._said_yes = True

    async def caller_said(self, words: str) -> bool:
        """A finished turn. Returns whether the model should hear it too."""
        self.caller_started()
        self._since_we_spoke = words if self._replied else f"{self._since_we_spoke} {words}"
        self._turn += 1
        self._asked_model += 1  # whatever it was thinking about is over
        self._talking = self._acted = self._replied = self._asked_if_there = False
        self._cut, self._noises = [], 0
        said_yes, self._said_yes = self._said_yes, False
        self._all_words += f" {words}"
        self._second_try += f" {words}"
        self._since_asked += f" {words}"
        self.note("caller", words=words if self._keep_words else NOT_KEPT)
        policy = self.policy
        before, self._last_words = self._last_words.rstrip(" .,!?\u2026"), words
        if kind := urgent(words) or urgent(f"{before} {words}") or policy.urgent:
            await self._say(policy.stop(kind))
            return False
        if policy.over or policy.state is State.WRITING:
            await self._answer_without_the_model(words)
            self._acted = True  # it may still raise the alarm, and nothing else
            return True
        if policy.state in NEWCOMER and not leaving(words, asked=True):
            self._acted = True  # only their own words count here; the model may still raise the alarm
            await self._somebody_new(words)
            return True
        policy.says_new = policy.says_new or policy.state is State.IDENTIFY and says_new(words)
        if said_yes and still_happy(words):
            policy.yes_stands()
            self._commit = asyncio.create_task(self._send_after_a_moment())
            return False
        asked = policy.state is State.READ_BACK
        if leaving(self._since_asked if asked else words, asked):
            await self._say(policy.leave())
            return False
        self._ask_the_model()
        return True

    async def _somebody_new(self, words: str) -> None:
        """Are you new? Your number? Is that right? The model is not asked, and what it says is not heard."""
        policy = self.policy
        if policy.state is State.REGISTER:
            await self._say(policy.new_or_not(words))
        elif policy.state in TELL_US:
            letters = spelled(words)
            spelling = policy.state is State.SPELL and (bool(letters) or single_letter(words))
            token = words.strip(" .,!").lower()
            if (
                policy.state in (State.SPELL, State.PHONE)
                and not spelling
                and not letters
                and token.isalpha()
                and token not in DIGITS
            ):
                # A clipped syllable or an acknowledgement is neither a new spelling
                # nor an attempt at ten digits. Give them time to finish.
                self._later(self._unless_there_is_more(policy.state, False, fragment=True))
            elif more := self._more_about_them(words):
                await self._go_on(policy.told_us(more))
            elif a_piece(words) or spelling:  # "984" (a breath) "506 7890"
                self._later(self._unless_there_is_more(policy.state, a_piece(words)))
            else:
                await self._say(policy.nothing_useful(use_heard_name=use_previous_spelling(words)))
        elif policy.state is State.REGISTERING:
            await self._say("still_waiting")
        else:
            wrong = self._what_is_wrong(words)
            if wrong == "something" and (line := policy.what_did_we_get_wrong()):
                await self._say(line)
                return
            if wrong and wrong != "something" and policy.made and policy.correcting():
                self._later(self._checking(self._put_right(policy.made.id, wrong, words)))
                return
            line = policy.details_answered(words, bool(wrong))
            if policy.at_the_clinic and policy.made:
                self._later(self._checking(self._take_out(policy.made.id)))
            await self._say(line)
            if policy.patient:
                self.note("matched", patient_id=policy.patient.id)
                self._acted = False  # they may have said when they want to come before we asked who they are
                self._found_in = self._turn
                self._ask_the_model()

    async def _unless_there_is_more(self, state: State, digits: bool, *, fragment: bool = False) -> None:
        turn = self._turn
        # An isolated letter needs time for the next one, even over a slow connection.
        await self._pause(2.5 if state is State.SPELL and single_letter(self._last_words) else A_BEAT)
        if self._talking or turn != self._turn or self.policy.state is not state:
            return
        if fragment and (who := self.policy.newcomer):
            await self._say("need_phone" if state is State.PHONE else f"spell_{who.to_spell[0]}_again")
            return
        number = state is State.PHONE and digits
        await self._say(self.policy.only_a_piece() if number else self.policy.nothing_useful())

    def _more_about_them(self, words: str) -> Newcomer | None:
        """What we asked for, if it is in there. From their own words, and nothing the model made of them."""
        policy, who = self.policy, self.policy.newcomer
        if not who:
            return None
        if policy.state is State.SPELL and not (spelled(words) or single_letter(words)):
            # On a retry, do not accept the rejected letters again just because
            # the caller said "yeah" over the question.
            if not (policy.asks and use_previous_spelling(words)):
                return None
        else:
            self._pieces.append(words)
        so_far_said = " ".join(self._pieces)
        if policy.state is State.PHONE:
            # A correction can arrive just as we start asking for a number.
            if not a_piece(words) and (names := spelled_names([words], (who.first, who.last))):
                if missed_double(who.last, names.get("last", "").lower()):
                    return replace(who, to_spell=("last",))
                if all(alike(value, getattr(who, half)) >= SAME for half, value in names.items()):
                    return self._spelled(who, names)
            self._number += f" {words}"
            phone = phone_in(words) or phone_in(so_far_said)
            return replace(who, phone=phone) if phone else None
        if policy.state is State.BORN:
            born = birth_date_in(words) or birth_date_in(so_far_said)
            return replace(who, born=born) if born else None
        asked = who.to_spell[0]
        current = spelled(words)
        repeated = bool(current and any(spelled(turn) == current for turn in self._pieces[:-1]))
        twice = repeated or (policy.asks > 0 and not single_letter(words))
        so_far = who.first if asked == "last" else ""
        for insist in (False, True)[: 1 + twice]:
            for said in ([words], self._pieces):
                if names := spelled_names(said, self._heard_as, asked, so_far, insist):
                    return self._spelled(who, names)
        return None

    def _spelled(self, who: Newcomer, names: dict[str, str]) -> Newcomer:
        left = tuple(half for half in who.to_spell if half not in names)
        return replace(
            who, first=names.get("first", who.first), last=names.get("last", who.last), to_spell=left
        )

    async def _go_on(self, line: str | None) -> None:
        """Ask for the next thing. When there is nothing left to ask, the clinic writes them down."""
        self._pieces = []
        if self.policy.at_the_clinic:
            self._later(self._checking(self._register()))
        await self._say(line)

    def _what_is_wrong(self, words: str) -> str:
        """Of what we have just read out. Any other number, name or date than ours is a no, whatever comes before it."""
        who = self.policy.newcomer
        if who and phone_in(words) not in (None, who.phone):
            return "number"
        if (
            who
            and (names := spelled_names([words], (who.first, who.last)))
            and self._spelled(who, names) != who
        ):
            return "name"
        if who and birth_date_in(words) not in (None, who.born):
            return "birth date"
        wrong = what_is_wrong(words, self.policy.asked_what)
        if wrong == "something" and who and name_words(words, f"{who.first} {who.last}"):
            return "name"  # "No, it's Hegde, not Agde"
        return wrong

    async def _put_right(self, patient_id: int, what: str, words: str) -> None:
        """One wrong letter is no reason to end the call. The clinic cannot change a record, so it gets a new one."""
        before, line = self.policy.newcomer, self.policy.ask_again(what, await self._remove(patient_id))
        if self.policy.state in TELL_US and before:  # they may have said the right one in the same breath
            self._pieces = []
            names = spelled_names([words], (before.first, before.last)) if what == "name" else {}
            more = (
                self._spelled(replace(before, to_spell=()), names) if names else self._more_about_them(words)
            )
            line = self.policy.told_us(more) if more else line
        await self._go_on(line)

    async def _register(self) -> None:
        policy, who = self.policy, self.policy.newcomer
        if not who or not who.born:
            return
        name = f"{who.first} {who.last}"
        try:
            twins = [p for p in await self._clinic.born_on(who.born) if may_be_the_same(name, p.name)]
            if policy.state is not State.REGISTERING:  # an alarm, or the call ran too long
                return
            if twins:
                reason = f"says they are new, but may be patient {twins[0].id}: look, then book their visit"
                line = policy.not_registered(reason)
            else:
                policy.may_be_made = True
                made = await self._clinic.register(who.first, who.last, who.born, who.phone)
                line = policy.registered(made)
                self.note("registered", patient_id=policy.made.id if policy.made else None)
        except ClinicDown:
            line = policy.not_registered(NO_ANSWER)
        except Exception as problem:
            log.error("registering failed: %s", type(problem).__name__)  # R9
            line = policy.not_registered("says they are new, and something broke on our side")
        await self._say(line)

    async def _take_out(self, patient_id: int) -> None:
        """They say it is wrong. A wrong record is worse than none."""
        await self._say(self.policy.taken_out(await self._remove(patient_id)))

    async def _remove(self, patient_id: int) -> bool:
        try:
            return await self._clinic.unregister(patient_id)
        except ClinicDown:
            pass  # then it is somebody's job
        except Exception as problem:
            log.error("taking a record out failed: %s", type(problem).__name__)
        return False

    async def _answer_without_the_model(self, words: str) -> None:
        """The booking is on its way, or decided. What they say now cannot change it, only what comes next."""
        policy, changed_their_mind = self.policy, regrets(words)
        first_no = changed_their_mind and not policy.regret
        if self._last_line and policy.state is State.HANDED_OFF:
            return  # they are still hearing how it ends, and it ends the call; saying it twice helps nobody
        if policy.state is not State.HANDED_OFF:
            policy.regret = policy.regret or changed_their_mind
        if policy.state is State.WRITING:
            await self._say("already_sent" if changed_their_mind else "still_waiting")
        elif policy.state is State.BOOKED and first_no and not self._told:
            await self._say("if_not")  # they are still listening to the good news
        else:
            ours = lines.booked(self._attempt.slot) if self._attempt else ""
            await self._say(policy.afterwards(words, self._told, ours))

    async def caller_made_a_noise(self) -> None:
        """A sound with no words in it: a cough, a door, or an answer the microphone lost."""
        self.note("noise")
        cut, self._cut, self._talking, self._said_yes = self._cut, [], False, False
        self._noises += 1
        if self._noises > 3:  # it is a noisy room; the silence timer takes over
            return
        waiting_for_them = {State.IDENTIFY, State.CHOOSE, State.READ_BACK} | NEWCOMER - {State.REGISTERING}
        asking = self.policy.state in waiting_for_them
        if not self._replied:  # it stopped the model, so nobody is working on their last words any more
            await self._say(self.policy.nothing_useful())
        elif asking and not cut and self._noises == 1:
            await self._say("didnt_catch")
        for key in cut:  # say again what they did not get to hear
            if key == "sending":  # it also stopped the booking, so ask again
                await self._say(self.policy.nothing_useful())
            elif key not in (*ASKS.values(), "didnt_catch"):  # a question comes with its facts
                await self._say(key)

    async def tool(self, name: str, args: dict[str, Any]) -> Handled:
        """The model wants something done. It gets one step per turn, and only a step this state allows.

        The one exception is an alarm, which it may raise at any time.
        """
        steps = {
            "identify_patient": self._identify,
            "find_slots": self._find,
            "propose_booking": self._propose,
            "caller_answer": self._answer,
            "handoff": self._hand_off,
        }
        alarm = name == "handoff" and args.get("reason") in ALARMS and not self.policy.urgent
        busy = self.policy.over or self.policy.state in (State.AGREED, State.WRITING, *NEWCOMER)
        ignored = self._ended or not alarm and (name not in steps or busy or self._acted)
        self._acted = self._acted or not ignored  # a call that leads nowhere leaves _watch_the_model on guard
        hide = not self._keep_words and name == "identify_patient"
        self.note("model", tool=name, args=NOT_KEPT if hide else args, ignored=ignored)
        if ignored:
            return Handled("ignored")
        try:
            return await steps[name](args)
        except ClinicDown:
            await self._say(self.policy.hand_off("the clinic's system did not answer", "schedule_down"))
            return Handled("the clinic's system is down")
        except Exception as problem:  # a bug, or our database. Either way somebody is waiting on the line.
            log.error("%s failed: %s", name, type(problem).__name__)  # R9: no details, they may be personal
            await self._say(self.policy.hand_off("something broke on our side"))
            return Handled("something broke")

    async def model_did_nothing(self) -> None:
        """No tool call. Whatever text the model wrote instead is not spoken, by design."""
        if not self._acted and not self._talking:
            self._acted = True
            await self._say(self.policy.nothing_useful())

    async def model_failed(self) -> None:
        """It returned an error, or nothing at all.

        If the caller is talking again, it did not fail: we stopped it, because they had more to say.
        """
        if not self._acted and not self._talking:
            self._acted = True
            await self._say(self.policy.hand_off("the language model did not answer"))

    async def unsaid(self, text: str) -> None:
        self.note("unsaid", text=text if self._keep_words else NOT_KEPT)

    async def played(self, line: Spoken, finished: bool) -> None:
        """A line reached the caller's ear, whole or not."""
        self.note("heard" if finished else "cut_off", line=line.key)
        if not finished:
            self._cut.append(line.key)
            if line.id == self._last_line:
                self._last_line = 0  # they did not hear it, so it may be said again
            return
        if line.key in ASKS:
            self.policy.read_back_heard(self._clock.now())
            self._question_heard = True
        elif line.key in SETTLES_IT:
            self._open_question = ""
        elif line.key == "options":
            self._unanswered = False
        if line.key not in KEEPS_THE_QUESTION:
            self.policy.changed_the_subject()
        if line.key == "details" and (made := self.policy.made) and line.text == lines.details(made):
            self.policy.details_heard = (
                True  # these ones, not those with the number they have put right since
            )
        if line.key.endswith("_again"):
            self._pieces = []  # they know that we want all of it
        if line.key in RESULTS:
            self._told = True
        if line.key == "booked" and (attempt := self._attempt):  # "not confirmed" is not the same as told
            now = self._clock.now()
            self._write_down(lambda: self._store.told(attempt.id, now))
        if line.key in THEN_HANG_UP:
            await self._hang_up()

    async def never_spoken(self, line: Spoken) -> None:
        """It was said, but no sound came out. They have not heard it, whatever it was."""
        self.note("never_spoken", line=line.key)
        if line.key in THEN_HANG_UP:
            await self._hang_up()

    async def silence(self) -> None:
        if self.policy.urgent:
            return await self._hang_up()  # a booking on its way carries on without the line
        if self.policy.state in (State.AGREED, State.WRITING, State.REGISTERING):
            return
        if self.policy.over or self._asked_if_there:
            await self._say("goodbye")
        else:
            self._asked_if_there = True
            await self._say("still_there")

    async def ended(self) -> None:
        """The line is dead. A yes is still a yes, and a booking on its way carries on."""
        if self._ended:
            return
        self._ended = True
        for job in self._timers:
            job.cancel()
        if self.policy.state in (State.AGREED, State.WRITING) and self._commit:
            await asyncio.shield(self._commit)
        await self._wrap_up()

    # --- the model's five tools ---------------------------------------------------------------

    async def _identify(self, args: dict[str, Any]) -> Handled:
        turn, name = self._turn, str(args.get("full_name") or "")
        try:
            born = date.fromisoformat(str(args.get("date_of_birth")))
        except ValueError:
            born = None
        previous = self.policy.newcomer
        letters = spelled(self._last_words)
        if self.policy.state is State.IDENTIFY and self.policy.missing == "clarify_last" and previous:
            if confirms_double(previous.last, self._last_words):
                letters = [previous.last.lower()]
            elif not letters and not birth_date_in(self._last_words):
                await self._say(self.policy.clarify_last())
                return Handled("still waiting for the spelling")
        if self.policy.state is not State.IDENTIFY or not name or not born:
            await self._pause(A_BEAT)
            if self._talking or turn != self._turn:
                return Handled("they had more to say")
            await self._say(self.policy.still_need(has_name=bool(name), has_birth_date=bool(born)))
            return Handled("not enough yet")
        patient = await self._checking(self._look_up(name, born))
        if turn != self._turn:
            return Handled("the caller said something else meanwhile")
        if not patient and self.policy.wants_the_date_again(bool(birth_date_in(self._second_try))):
            if (
                previous
                and previous.as_heard
                and previous.born
                and letters
                and missed_double(previous.last, letters[-1])
            ):
                await self._say(self.policy.clarify_last())
                return Handled("check the spelling")
            await self._say(self.policy.still_need(has_name=True, has_birth_date=False))
            return Handled("half of the second try")
        if patient:  # so that the patient can see this call on their dashboard
            self.note("matched", patient_id=patient.id)
        if patient and await self._store.waiting_for_a_call(patient.id, self._clock.now()):  # R6
            await self._say(
                self.policy.hand_off("still waits for a call about another one", "already_checking")
            )
            return Handled("the front desk is already on an earlier request")
        first, _, last = (name.title() if name.islower() else name).partition(" ")
        # For registration only, prefer a fresh spelling that agrees with the name
        # the caller actually said. The model can add a letter from "I said".
        if (
            previous
            and previous.as_heard
            and letters
            and previous.first.lower() == first.lower()
            and previous.last.lower() == letters[-1]
        ):
            new = replace(previous, born=born_as_said(self._all_words, born), to_spell=("first",))
        else:
            as_heard = said_exactly(self._all_words, name)
            new = Newcomer(first, last, born_as_said(self._all_words, born), as_heard=as_heard)
        self._heard_as = (new.first, new.last)
        self._second_try = ""
        await self._say(self.policy.matched(patient, new))
        if not patient:
            return Handled("no match")
        self._acted = False  # they may have asked for a time in the same breath
        self._found_in = turn
        self._ask_the_model()
        return Handled("matched", again=True)

    async def _look_up(self, name: str, born: date) -> Patient | None:
        """By birth date, and then by how the name sounds: it is rarely written down the way that the clinic has it.

        Two keys again. The model cannot bring a patient that the caller did not name, and a caller cannot recite a
        list of names until one fits."""
        for day in birth_dates(self._all_words, born):
            patients = await self._clinic.born_on(day)
            patient = whose(self._all_words, patients)
            if patient and patient == whose(name, patients):
                return patient
        return None

    async def _find(self, args: dict[str, Any]) -> Handled:
        turn = self._turn
        now = self._clock.now()
        span = window(args.get("day_from"), args.get("day_to"), now)
        today = now.astimezone(CLINIC_TZ).date()
        # In the last hour of today even a normally open clinic has no eligible slot.
        late_today = not span and args.get("day_from") == args.get("day_to") == today.isoformat()
        said_something = args.get("doctor") or args.get("day_from") or args.get("day_to")
        who = self.policy.patient
        if who and turn == self._found_in and only_who(self._all_words, who.name, who.born, self._number):
            said_something = (
                None  # we asked it again after "I found you". The day is its own idea, not the caller's
            )
        if (
            self.policy.state not in (State.CHOOSE, State.READ_BACK)
            or not (span or late_today)
            or not said_something
        ):
            await self._say(self.policy.nothing_useful())
            return Handled("not enough yet")
        doctor = next((d.id for d in self.doctors if d.name == args.get("doctor")), None)
        exact, part = args.get("exact_time"), args.get("part_of_day")
        slots = await self._checking(self._openings(span, doctor)) if span else []
        if turn != self._turn or self._talking:
            return Handled("the caller said something else meanwhile")
        wanted = [s for s in slots if fits(s, part, exact)]
        # If only the preferred part of the day is full, keep the actual date.
        choices = wanted or (closest(slots, exact) if exact else slots)
        other_dates = False
        if not choices:
            last = span[1].astimezone(CLINIC_TZ).date() if span else today
            later = window(last + timedelta(days=1), last + timedelta(days=14), self._clock.now())
            if later:
                available = await self._checking(self._openings(later, doctor))
                if turn != self._turn or self._talking:
                    return Handled("the caller said something else meanwhile")
                choices = alternative_dates(available, part, exact)
                other_dates = bool(choices)
        line = self.policy.offered(choices)
        if exact and len(wanted) == 1:
            # They named a time and it is free. Go straight to the read-back, not to a list of one.
            return await self._propose({"option": 1})
        await self._say(line, other_dates=other_dates)
        return Handled("offered: " + "; ".join(describe_slot(s) for s in self.policy.options))

    async def _openings(self, span: tuple[datetime, datetime], doctor: int | None) -> list[Slot]:
        slots = await self._clinic.open_slots(*span, doctor)
        return [
            s
            for s in slots
            if span[0] <= s.starts_at <= span[1] and (doctor is None or s.doctor.id == doctor)
        ]

    async def _propose(self, args: dict[str, Any]) -> Handled:
        option = args.get("option")
        line = self.policy.proposed(option if isinstance(option, int) else 0)
        await self._say(line or self.policy.nothing_useful())
        return Handled(str(self.policy.state))

    async def _answer(self, args: dict[str, Any]) -> Handled:
        label, now = str(args.get("answer")), self._clock.now()
        line = self.policy.answered(label, self._since_asked, self._read_back, now)
        if self.policy.state is State.AGREED:  # before we speak: anything after an await can be interrupted
            self._commit = asyncio.create_task(self._send_after_a_moment())
        await self._say(line or self.policy.nothing_useful())
        return Handled(str(self.policy.state))

    async def _hand_off(self, args: dict[str, Any]) -> Handled:
        reason = str(args.get("reason"))
        if reason in ALARMS:  # the model may also raise the alarm; one sign is enough
            await self._say(self.policy.stop(reason))
        elif only_hello(self._since_we_spoke):  # not a request, but the model has to call something
            await self._say(self.policy.nothing_useful())
            return Handled("they only said hello")
        else:
            line = "no_advice" if reason == "medical_question" else "handoff"
            await self._say(self.policy.hand_off(REASONS.get(reason, "asked for something else"), line))
        return Handled("handed off")

    # --- booking ------------------------------------------------------------------------------

    async def _send_after_a_moment(self) -> None:
        await self._pause(SECOND_THOUGHTS)
        patient, slot = self.policy.patient, self.policy.sending()
        if patient is None or slot is None:
            return
        self._attempt, self._result, self._told = None, None, False
        try:
            self._attempt = await self._bookings.send(self.id, patient.id, slot, self._wrote)
        except AlreadyOpen:  # the database said no: another call got there first
            self.policy.wrote(Result.REFUSED)
            self.policy.reason = "already has an unsettled request"
            await self._say("already_checking")
            return
        except Exception as problem:  # we could not save it, so we did not send it
            log.error("could not save the attempt: %s", type(problem).__name__)
            line = self.policy.wrote(Result.REFUSED)
            self.policy.reason = f"we could not send their request for {describe_slot(slot)}"
            await self._say(line)
            return
        self.note("clinic", asked=describe(self._attempt), attempt=self._attempt.id)
        self._later(self._keep_them_company())

    async def _keep_them_company(self) -> None:
        while self.policy.state is State.WRITING and not self.policy.urgent:
            await self._pause(STILL_WAITING_EVERY)
            if self.policy.state is State.WRITING and not self.policy.urgent:
                await self._say("still_waiting")

    async def _wrote(self, attempt: Attempt, result: Result) -> None:
        """Called by the booking service, even if the caller has gone."""
        self._attempt, self._result = attempt, result
        self.note("result", result=str(result), attempt=attempt.id)
        await self._say(self.policy.wrote(result))
        if self._ended:
            await self._wrap_up()

    # --- after the call -----------------------------------------------------------------------

    async def _wrap_up(self) -> None:
        """First the front desk, then our own paperwork."""
        now, outcome = self._clock.now(), str(self.policy.state)
        writes: list[Write] = [
            partial(self._store.add_task, self.id, now, text, attempt_id) for text, attempt_id in self._jobs()
        ]
        # Still being sent? Then _wrote comes back here.
        if self.policy.state is not State.WRITING:
            writes.append(partial(self._store.call_ended, self.id, now, outcome))
        # The call ends last. If we die before that, the back office finds a call that never ended (reconciler.py).
        saving = self._bookings.keep(self._until_saved(*writes))
        await self._at_most(20, saving)
        if self._writer:
            await self._at_most(5, self._writer)

    def _jobs(self) -> list[tuple[str, str | None]]:
        """What the front desk has to do, so that nobody is left believing something that is not true."""
        p, jobs = self.policy, list[tuple[str, str | None]]()
        who = f"patient {p.patient.id}" if p.patient else "a caller we could not match"
        look = " They may be registered already: look if there is a record." if p.may_be_made else ""
        not_agreed = p.made and not p.patient
        if not_agreed and p.made:
            who = f"new patient {p.made.id}, who has not said that their details are right"
        what = describe(self._attempt) if self._attempt else ""
        if self._attempt and not self._told:
            if self._result is Result.BOOKED:
                text = f"Call {who}: {what} IS booked, but they left before hearing it."
                jobs.append((text, self._attempt.id))
            elif self._result is Result.TAKEN:
                text = f"Call {who}: they said yes to {what} and left before hearing that it was taken. Nothing is booked."
                jobs.append((text, self._attempt.id))
        if p.regret and self._result in (Result.BOOKED, Result.UNKNOWN):
            jobs.append(
                (f"Call {who}: they changed their mind about {what}. Ask if they still want it.", None)
            )
        elif p.state is State.HANDED_OFF:
            jobs.append((f"Take over from the assistant: {who}, {p.reason}.{look}", None))
        elif not_agreed or p.may_be_made:
            jobs.append((f"Call {who}: the call ended while we were registering them.{look}", None))
        elif self._promised_a_person:
            jobs.append((f"Take over from the assistant: {who} wanted something more.", None))
        elif self._may_think_it_is_booked():
            jobs.append((f'Call {who}: they left on "{self._open_question}" Nothing is booked.', None))
        return jobs

    def _may_think_it_is_booked(self) -> bool:
        """The line went dead on a question about a time. Better one call too many than somebody who turns up."""
        if not self._open_question or self._attempt and not self._told:
            return False
        said = self._since_asked
        plain_no = regrets(said) and not has_yes(said)
        return not plain_no and (self._question_heard or self._unanswered or bool(said.strip()))

    async def _until_saved(self, *writes: Write) -> None:
        """In this order, and however long our database is away. Runs outside the call, which may be over."""
        for write in writes:
            wait = 1.0
            while True:
                try:
                    await write()
                    break
                except Exception as problem:
                    log.error("could not save call %s: %s", self.id, type(problem).__name__)
                    await self._pause(wait)
                    wait = min(2 * wait, 30.0)

    async def _at_most(self, seconds: float, job: asyncio.Task[None]) -> None:
        """Wait for it, but not for ever. It goes on without us."""
        timer = asyncio.ensure_future(self._pause(seconds))
        await asyncio.wait({job, timer}, return_when=asyncio.FIRST_COMPLETED)
        timer.cancel()

    # --- helpers ------------------------------------------------------------------------------

    async def _say(self, key: str | None, *, other_dates: bool = False) -> None:
        p = self.policy
        if key is None or self._ended or p.urgent and key not in ALARMS:  # nothing comes after "call 911"
            return
        if key == "need_preference":
            text = lines.need_preference(self.doctors)
        elif key == "options":
            text = lines.options(p.options, other_dates=other_dates)
        elif key == "read_back" and p.offer and p.patient:
            text = self._read_back = lines.read_back(p.offer, p.patient)
        elif key == "ask_again" and p.offer:
            text = lines.ask_again(p.offer)
        elif key == "details" and p.made:
            text = lines.details(p.made)
        elif key == "booked" and self._attempt and self._result is Result.BOOKED:
            text = lines.booked(self._attempt.slot)
        else:
            text = lines.FIXED[key]
        if key in ASKS or key == "options":
            self._unanswered = self._may_think_it_is_booked()
            self._since_asked, self._question_heard = "", False  # from here on, they are answering this
            self._open_question = (
                f"Shall I book {describe_slot(p.offer)}?" if key in ASKS and p.offer else text
            )
        if key not in KEEPS_THE_QUESTION:
            p.changed_the_subject()
        self._promised_a_person = self._promised_a_person or key in PROMISES_A_PERSON
        self._replied = True
        self._lines += 1
        hide = not self._keep_words and key in ("read_back", "details")  # the only lines with a name in them
        self.note("agent", line=key, text=NOT_KEPT if hide else text, state=str(p.state))
        if key in THEN_HANG_UP:
            self._last_line = self._lines
        await self._voice(Spoken(self._lines, key, text, key in MUST_FINISH))
        if key in ASKS:
            await self._say(ASKS[key])  # a separate line, so a "yes" over the question still counts
        elif key == "booked" and p.regret:
            await self._say("if_not")

    def _ask_the_model(self) -> None:
        self._asked_model += 1
        self._later(self._watch_the_model(self._asked_model))

    async def _watch_the_model(self, question: int) -> None:
        await self._pause(MODEL_PATIENCE)
        if question != self._asked_model:
            return
        if not self._replied:  # it did something, and the caller still has not heard a word
            self._acted = False
        await self.model_failed()

    async def _time_limit(self) -> None:
        await self._pause(LONGEST_CALL)
        await self._say(self.policy.hand_off("the call ran too long"))

    async def _checking[T](self, question: Awaitable[T]) -> T:
        """Ask the clinic something, and fill the silence if it is slow."""
        filler = self._later(self._say_later(FILLER_AFTER, "one_moment"))
        try:
            return await question
        finally:
            filler.cancel()

    async def _say_later(self, seconds: float, key: str) -> None:
        await self._pause(seconds)
        await self._say(key)

    def _later(self, work: Any) -> asyncio.Task[None]:
        job: asyncio.Task[None] = asyncio.create_task(work)
        self._timers.add(job)
        job.add_done_callback(self._timers.discard)
        return job

    def note(self, kind: str, **data: Any) -> None:
        """One line in the trace."""
        now = self._clock.now()
        self._write_down(lambda: self._store.note(self.id, now, kind, data))

    def _write_down(self, write: Write) -> None:
        """In order, in the background. The call never waits for it, and goes on if it fails."""
        self._unwritten.append(write)
        if not self._writer or self._writer.done():
            self._writer = asyncio.create_task(self._write_it_all_down())

    async def _write_it_all_down(self) -> None:
        while self._unwritten:
            try:
                await self._unwritten.pop(0)()
            except Exception as problem:
                log.error("could not write to the trace: %s", type(problem).__name__)


REASONS = {
    "asked_for_a_person": "asked for a person",
    "not_a_booking": "wanted something other than a new booking",
    "medical_question": "asked a medical question",
}


def use_previous_spelling(words: str) -> bool:
    return bool(re.search(r"\b(?:usual way|like it sounds|i (?:already )?told you)\b", words, re.I))


def fits(slot: Slot, part_of_day: Any, exact_time: Any) -> bool:
    local = slot.starts_at.astimezone(CLINIC_TZ)
    if exact_time:
        return f"{local:%H:%M}" == str(exact_time)
    return {"morning": local.hour < 12, "afternoon": local.hour >= 12}.get(str(part_of_day), True)


def distance_in_minutes(slot: Slot, exact_time: Any) -> int:
    local = slot.starts_at.astimezone(CLINIC_TZ)
    try:
        hour, minute = map(int, str(exact_time).split(":"))
    except ValueError:
        return 0
    return abs(local.hour * 60 + local.minute - hour * 60 - minute)


def closest(slots: list[Slot], exact_time: Any) -> list[Slot]:
    """They asked for ten and ten is gone: offer half past nine, not eight in the morning."""
    nearest = sorted(slots, key=lambda s: distance_in_minutes(s, exact_time))[:3]
    return sorted(nearest, key=lambda s: s.starts_at)


def alternative_dates(slots: list[Slot], part: Any, exact: Any) -> list[Slot]:
    """One appointment per clinic day. Prefer the requested time, then the nearest opening."""
    by_day: dict[date, list[Slot]] = {}
    for slot in sorted(slots, key=lambda s: s.starts_at):
        by_day.setdefault(slot.starts_at.astimezone(CLINIC_TZ).date(), []).append(slot)
    choices = []
    for day in by_day.values():
        if exact:
            choices.append(min(day, key=lambda s: distance_in_minutes(s, exact)))
        else:
            choices.append(next((s for s in day if fits(s, part, None)), day[0]))
        if len(choices) == 2:
            break
    return choices


def describe_slot(slot: Slot) -> str:
    return f"{slot.doctor.name}, {spoken(slot.starts_at)}"
