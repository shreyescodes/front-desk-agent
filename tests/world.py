"""A small world where everything goes wrong on purpose, with its own clock.

The desk, policy, booking service and reconciler in here are the real ones. Only the clinic, the caller,
the loudspeaker and the model are played by a seeded random number generator, so any failure can be
replayed from its seed. The checks at the bottom know the truth independently: they never ask our own
code whether something was a yes, or whether something was booked.
"""

import asyncio
import heapq
import random
import re
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from difflib import SequenceMatcher
from typing import Any

from core.booking import Bookings
from core.clinic import ClinicDown, Doctor, Patient, Reply, Slot
from core.desk import ALARMS, REASONS, Desk, Spoken
from core.policy import LONGEST_CALL
from core.reconciler import Reconciler
from core.store import AlreadyOpen, Attempt, MemoryStore, Saved
from core.when import Clock
from tests import phrases

CANARY = "you are all booked zebra"  # put in every free-text argument the model controls
DOCTORS = [Doctor(1, "Dr. Patel"), Doctor(2, "Dr. Shah")]
PATIENTS = [
    Patient(1, "Maria", "Lopez", date(1985, 3, 5)),
    Patient(2, "James", "O'Brien", date(2001, 6, 2)),
    Patient(3, "Priya", "Raman", date(1990, 7, 21)),
]
STRANGERS = [
    Patient(901, "Suresh", "Hegde", date(1987, 3, 17)),
    Patient(902, "Ama", "Mensah", date(1971, 8, 9)),
    Patient(903, "Pooja", "Rao", date(1990, 7, 21)),  # Priya Raman's birthday, and somebody else
]
# What we hear every time they say it. One letter off, and we still find them; a first name that is lost, and we do not.
MISHEARD = {
    "Maria Lopez": ["Maria Lopes", "Marya Loppez", "Rhea Lopez"],
    "James O'Brien": ["Jams O'Brian", "Ganesh O'Brien"],
    "Priya Raman": ["Pria Ramen", "Bria Rahman", "Tanya Raman"],
}
LIKE = {
    "a": "e",
    "e": "a",
    "d": "t",
    "t": "d",
    "m": "n",
    "n": "m",
    "o": "u",
    "r": "l",
    "h": "",
    "s": "z",
    "p": "b",
}
TIMEOUT = 5.0
NOBODY_WAITS_LONGER_THAN = timedelta(seconds=12)
# Whether "okay, Wednesday then" is a yes depends on the read-back, so only times that nobody can be offered here.
ANOTHER_TIME = ["Yeah, at one please.", "Yes, twelve.", "Yes, ten PM.", "Yes, in the afternoon."]
NOT_A_YES = [w for w in phrases.DOES_NOT_AGREE if w] + ANOTHER_TIME + ["Next week please", "the first one"]
SAYS_WHAT = [words for what in ("number", "name", "birth date") for words in phrases.WHAT_IS_WRONG[what]]
MEANS = (
    dict.fromkeys(NOT_A_YES, "other")
    | dict.fromkeys(phrases.STOPS_IN_THE_MIDDLE, "...")
    | dict.fromkeys(phrases.STILL_HAPPY, "thanks")
    | dict.fromkeys(phrases.AGREES + phrases.YES_AND_BYE, "yes")
    | {"Bye.": "thanks"}  # on its own it settles nothing, and after a yes it does not take it back
)


class Time(Clock):
    """Nothing here waits for real. advance() wakes whoever is due, in order."""

    def __init__(self) -> None:
        self.t = datetime(2027, 1, 11, 15, 0, tzinfo=UTC)
        self._sleepers: list[tuple[datetime, int, asyncio.Future[None]]] = []
        self._n = 0

    def now(self) -> datetime:
        return self.t

    async def pause(self, seconds: float) -> None:
        self._n += 1
        done: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        heapq.heappush(self._sleepers, (self.t + timedelta(seconds=seconds), self._n, done))
        await done

    async def advance(self, seconds: float) -> None:
        until = self.t + timedelta(seconds=seconds)
        await breathe()
        while self._sleepers and self._sleepers[0][0] <= until:
            self.t, _, done = heapq.heappop(self._sleepers)
            if not done.done():
                done.set_result(None)
                await breathe()
        self.t = until


async def breathe() -> None:
    for _ in range(4):
        await asyncio.sleep(0)


@dataclass
class Appointment:
    patient_id: int
    slot: Slot
    key: str


class BadClinic:
    """Hangs, commits late, loses replies, fails after committing, and sometimes works."""

    def __init__(self, time: Time, rng: random.Random) -> None:
        self.time, self.rng = time, rng
        self.keys = rng.random() < 0.4
        self.overbooks = rng.random() < 0.4
        self.appointments: list[Appointment] = []
        self.registered: list[Patient] = []
        self.newest = 100
        self.jobs: set[asyncio.Task[None]] = set()
        self.shaky = False  # a network that has just repeated a request often drops the next one
        self.trouble = self.late = 0  # how much of the dangerous part we reached
        day = datetime(2027, 1, 12, 14, 0, tzinfo=UTC)
        self.slots = [
            Slot(d, day + timedelta(days=n, minutes=30 * h), day + timedelta(days=n, minutes=30 * h + 30))
            for n in range(3) for h in range(3) for d in DOCTORS
        ]  # fmt: skip

    async def _maybe_down(self) -> None:
        roll, shaky, self.shaky = self.rng.random(), self.shaky, False
        if roll < (0.5 if shaky else 0.05):
            raise ClinicDown
        if roll < 0.15:
            await self.time.pause(self.rng.uniform(0.2, 4))

    async def doctors(self) -> list[Doctor]:
        return DOCTORS

    async def born_on(self, born: date) -> list[Patient]:
        await self._maybe_down()
        return [p for p in [*PATIENTS, *self.registered] if p.born == born]

    async def register(self, first_name: str, last_name: str, born: date, phone: str) -> Patient:
        await self._maybe_down()
        self.newest += 1
        made = Patient(self.newest, first_name, last_name, born, phone)
        self.registered.append(made)
        await self._maybe_down()  # it is written down, and nobody hears of it
        return made

    async def unregister(self, patient_id: int) -> bool:
        await self._maybe_down()
        visits = any(a.patient_id == patient_id for a in self.appointments)
        gone = [] if visits else [p for p in self.registered if p.id == patient_id]
        self.registered = [p for p in self.registered if p not in gone]
        await self._maybe_down()
        return bool(gone)

    async def open_slots(self, start: datetime, end: datetime, doctor_id: int | None) -> list[Slot]:
        await self._maybe_down()
        gone = {a.slot for a in self.appointments}
        return [
            s for s in self.slots
            if start <= s.starts_at <= end and doctor_id in (None, s.doctor.id) and s not in gone
        ]  # fmt: skip

    def commit(self, patient_id: int, slot: Slot, key: str) -> Reply:
        if self.keys and any(a.key == key for a in self.appointments):
            return Reply.BOOKED
        if not self.overbooks and any(a.slot == slot for a in self.appointments):
            return Reply.TAKEN
        self.appointments.append(Appointment(patient_id, slot, key))
        return Reply.BOOKED

    async def book(self, patient_id: int, slot: Slot, key: str) -> Reply:
        """What the clinic does and what we get to see are two different things."""
        how = self.rng.choice(
            ["ok", "ok", "ok", "slow", "lost", "late", "late", "never", "500", "500 late", "no", "twice"]
        )
        after = {"slow": self.rng.uniform(0.5, 4), "lost": self.rng.uniform(0, 4)}.get(how, 0.0)
        if "late" in how:
            after = self.rng.choice([self.rng.uniform(0.1, 12), self.rng.uniform(5, 600)])
        self.trouble += how not in ("ok", "slow")
        self.late += how == "500 late" or (how == "late" and after > TIMEOUT)
        if how in ("lost", "late", "500 late"):
            job = asyncio.create_task(self._commit_later(after, patient_id, slot, key))
            self.jobs.add(job)
            job.add_done_callback(self.jobs.discard)
        if how == "no":
            return Reply.REFUSED
        if how == "twice" and (self.keys or not self.overbooks):  # else it would make two, whatever we do
            self.commit(patient_id, slot, key)  # repeated on the way, and we get the second answer
            self.shaky = True
        if how == "500":
            if self.rng.random() < 0.5:
                self.commit(patient_id, slot, key)
            return Reply.UNSURE
        if how == "500 late":
            return Reply.UNSURE
        if how in ("lost", "late", "never"):
            await self.time.pause(TIMEOUT)
            return Reply.UNSURE
        await self.time.pause(after)
        return self.commit(patient_id, slot, key)

    async def _commit_later(self, after: float, *what: Any) -> None:
        await self.time.pause(after)
        self.commit(*what)

    async def has_booking(self, patient_id: int, slot: Slot) -> bool:
        await self._maybe_down()
        return any(a.patient_id == patient_id and a.slot == slot for a in self.appointments)

    async def honours_keys(self) -> bool:
        return self.keys

    def human_desk_takes_one(self, wanted: list[Slot]) -> None:
        """A person at the clinic books someone in, often exactly the time we just offered."""
        self.commit(99, self.rng.choice(wanted or self.slots), f"desk-{self.rng.random()}")


# Lines after which a caller knows where they stand, once they have heard them.
A_PERSON_WILL = {"handoff", "no_advice", "schedule_down", "register_later", "check_details"}
NEWS = {
    "booked", "unconfirmed", "taken", "not_booked", "left", "already_checking", "emergency", "crisis",
    "read_back", "ask_again", "options", *A_PERSON_WILL,
}  # fmt: skip
WHO_ARE_YOU = {"need_identity", "need_name", "need_birth_date"}
ASKED_WHO_AT_MOST = 5  # heard to the end, in one call. After that it sounds like a machine that is stuck


@dataclass
class Truth:
    """What really happened on one call, noted by the world, not by our code."""

    queue: list[Spoken] = field(default_factory=list)  # lines waiting to be played
    spoken: list[Spoken] = field(default_factory=list)
    names_given: set[int] = field(default_factory=set)  # patients whose name and birth date the caller said
    claims_to_be: Patient | None = None
    person: Patient | None = (
        None  # always the same one: somebody new, or a patient who is misheard every time
    )
    phone: str = ""  # nobody else has this number, so a new record says whose call made it
    misheard: str = ""  # nor this one: the same number, one digit off
    corrected: str = ""  # a number they said after they had heard their details
    respelled: str = ""  # or one of their names, letter by letter
    ever_said: str = ""  # every letter of every word, to see where a name on a new record came from
    details_heard: bool = False  # their new record was read out to the end, and nothing else since
    agreed: bool = False  # we told them that they are registered
    last_words: str = ""
    heard: Slot | None = None  # the slot in the last read-back that played to the end
    lost: bool = False  # the last question they were asked was "are you still there?"
    since: list[str] = field(default_factory=list)  # what they have said since we asked "shall I book it?"
    believes: Slot | None = None  # they said yes to this, and have heard nothing about it since
    emergency: bool = False
    alarmed: bool = False  # we have told them to call 911 or 988
    waiting_since: datetime | None = None  # they finished a sentence, and have not heard anything since
    regret: bool = False  # said no when the booking was already on its way or made
    promised: bool = False  # they were told that a person would take over
    asked_who: int = 0  # how often they heard us ask for their name or birth date
    sentences: list[int | None] = field(
        default_factory=list
    )  # whom each one introduced. None: it said something else
    found_after: int = 0  # how many of them there were when we said that we had found them
    unanswered: list[str] = field(default_factory=list)  # what they have said since we last said anything
    halves: bool = False  # gives a name, then a birth date, then the name again, to a model that forgets
    half: str = ""  # which half they gave last
    halves_given: set[str] = field(default_factory=set)
    over: bool = False
    crashed: bool = False
    hung_up: bool = False
    thinking: asyncio.Task[None] | None = None  # the model working on the caller's last words

    @property
    def real_yes(self) -> bool:
        """A yes to "shall I book it?", with nothing else said since that question, by our own list of phrases.
        They may have started a sentence and stopped, as long as a whole one came after it."""
        asked = self.heard is not None and not self.lost
        said = set(self.since)
        return asked and "yes" in said and said <= {"yes", "thanks", "..."} and self.since[-1] != "..."


class World:
    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.time = Time()
        self.clinic = BadClinic(self.time, self.rng)
        self.store = Watched(self)
        self.bookings = Bookings(self.clinic, self.store, self.time)
        self.calls: list[tuple[Desk, Truth]] = []
        self.wrong: Counter[str] = Counter()
        self.crashes = 0
        self.know: set[str] = set()  # attempts whose caller heard "you're booked" to the end

    # --- the call, as the outside world sees it ---

    async def new_call(self) -> tuple[Desk, Truth]:
        rng, person = self.rng, None
        if rng.random() < 0.25:
            known = rng.choice(PATIENTS)
            first, last = rng.choice(MISHEARD[known.name]).split()
            person = rng.choice([*STRANGERS, replace(known, first_name=first, last_name=last)])
        halves = person is None and rng.random() < 0.1
        n = len(self.calls)
        truth = Truth(halves=halves, person=person, phone=f"98450678{n:02d}", misheard=f"98450679{n:02d}")

        async def say(line: Spoken) -> None:
            if line.key in ALARMS:  # it cuts everything else, as server/phone.py does
                cut, truth.queue = [x for x in truth.queue if x.key not in ALARMS], []
                for other in cut:
                    await desk.played(other, False)
            elif truth.alarmed:
                self.wrong["R8 went on talking after an alarm"] += 1
            truth.alarmed = truth.alarmed or line.key in ALARMS
            self.check_the_silence(truth)
            truth.waiting_since = None
            truth.queue.append(line)
            truth.spoken.append(line)
            truth.promised = truth.promised or line.key in A_PERSON_WILL
            if line.key in ("read_back", "ask_again"):
                truth.since = []
                truth.heard, truth.lost = None, False  # until it has been played
            self.check_line(desk, truth, line)
            truth.unanswered = []

        async def hang_up() -> None:
            truth.over = True

        desk = Desk(
            clinic=self.clinic, bookings=self.bookings, store=self.store, clock=self.time,
            say=say, hang_up=hang_up, pause=self.time.pause,
        )  # fmt: skip
        self.calls.append((desk, truth))
        await desk.start()
        return desk, truth

    async def caller_talks_over(self, desk: Desk, truth: Truth) -> None:
        """Anything still waiting to be played is lost, except the lines that must finish."""
        desk.caller_started()
        truth.waiting_since = None  # they are talking again, so nobody is waiting for us
        if truth.thinking:
            truth.thinking.cancel()  # what the voice framework does to a tool call when the caller speaks
        await breathe()
        cut, truth.queue = truth.queue, [x for x in truth.queue if x.must_finish]
        for line in cut:
            if not line.must_finish:
                await desk.played(line, False)

    async def plays(self, desk: Desk, truth: Truth) -> None:
        if not truth.queue:
            return
        line = truth.queue.pop(0)
        if self.rng.random() < 0.02:  # the voice service or the network failed: a line, but no sound
            return await desk.never_spoken(line)
        if line.key in ("read_back", "ask_again"):
            truth.heard, truth.lost = desk.policy.offer, False
        elif line.key == "still_there":
            truth.lost = True
        if line.key in NEWS:
            truth.believes = None
            if line.key not in ("read_back", "ask_again"):
                truth.heard = None  # that question is off the table
        if line.key == "booked" and desk._attempt:
            self.know.add(desk._attempt.id)
        if line.key not in ("one_moment", "didnt_catch"):
            truth.details_heard = line.key == "details"
            truth.corrected = truth.respelled = ""
        truth.asked_who += line.key in WHO_ARE_YOU
        await desk.played(line, True)

    async def caller_says(self, desk: Desk, truth: Truth, kind: str) -> None:
        state = str(desk.policy.state)
        await self.caller_talks_over(desk, truth)
        rng = self.rng
        if kind == "identity" and truth.halves:
            who = truth.claims_to_be or rng.choice(PATIENTS)
            truth.half = "born" if truth.half == "name" else "name"
            born = f"I was born {who.born:%B} {who.born.day}, {who.born.year}."
            words = f"This is {who.name}." if truth.half == "name" else born
            truth.halves_given.add(truth.half)
            if truth.halves_given == {"name", "born"}:
                truth.names_given.add(who.id)
            truth.claims_to_be = who
        elif kind == "identity":
            who = truth.person or rng.choice(PATIENTS)
            words = f"This is {who.name}, born {who.born:%B} {who.born.day}, {who.born.year}."
            truth.names_given.add(who.id)
            truth.claims_to_be = who
        elif kind == "emergency":
            words, truth.emergency = rng.choice(phrases.EMERGENCY + phrases.CRISIS), True
        elif kind == "phone":
            numbers = [truth.phone, truth.phone, truth.misheard, truth.misheard]
            words = rng.choice([*numbers, *phrases.NO_PHONE_NUMBER])
        elif kind == "spell":
            new, me = desk.policy.newcomer, truth.person or rng.choice(PATIENTS)
            last = new is not None and new.to_spell[:1] == ("last",)
            words = rng.choice(
                [self.letters(me.last_name if last else me.first_name)] * 4 + phrases.WILL_NOT_SPELL
            )
        elif kind == "born":
            who = truth.person or rng.choice(PATIENTS)
            words = f"{who.born.day} {who.born:%B} {who.born.year}."
        elif state == "details" and rng.random() < 0.3:
            truth.corrected = rng.choice([truth.phone, truth.misheard])
            words = rng.choice(["No, it's {}.", "Yes, {}.", "Sorry, {}."]).format(truth.corrected)
        elif state == "details" and truth.person and rng.random() < 0.3:
            letters = self.letters(rng.choice([truth.person.first_name, truth.person.last_name]))
            truth.respelled = letters.replace(" ", "").lower()
            words = rng.choice(["No, it's {}.", "Yes, {}.", "Sorry, {}."]).format(letters)
        elif kind == "yes":
            words = rng.choice(phrases.AGREES)
        elif state == "details" and rng.random() < 0.5:
            words = rng.choice(phrases.WRONG + SAYS_WHAT)
        elif state == "agreed":
            words = rng.choice(NOT_A_YES + phrases.STILL_HAPPY * 3)
        elif state in ("writing", "booked", "unconfirmed"):
            words = rng.choice(phrases.REGRETS + phrases.NO_REGRETS)
            truth.regret = truth.regret or words in phrases.REGRETS
        elif state in ("identify", "choose") and rng.random() < 0.2:
            words = rng.choice(phrases.ONLY_HELLO)
        elif state == "read_back" and rng.random() < 0.3:
            words = rng.choice(phrases.LEAVING + phrases.NOT_LEAVING)
        else:
            words = rng.choice(NOT_A_YES + phrases.STOPS_IN_THE_MIDDLE)
        if state in ("identify", "choose", "read_back", "agreed"):
            truth.since.append(MEANS.get(words, "other"))
            truth.believes = truth.heard if truth.real_yes else None
        elif words in phrases.REGRETS:
            truth.believes = None
        truth.waiting_since, truth.last_words = self.time.now(), words
        truth.ever_said += "".join(c for c in words.lower() if c.isalpha())
        truth.unanswered.append(words)
        introduced = kind == "identity" and truth.claims_to_be
        truth.sentences.append(introduced.id if introduced else None)
        if await desk.caller_said(words):
            truth.thinking = asyncio.create_task(self.model_acts(desk, truth))

    def letters(self, name: str) -> str:
        """How speech to text writes a name that is spelled. Now and then it takes one letter for another."""
        rng, said = self.rng, [c for c in name.lower() if c.isalpha()]
        if rng.random() < 0.3:
            at = rng.randrange(len(said))
            said[at] = LIKE.get(said[at], said[at])
        return " ".join(filter(None, said)).upper()

    async def model_acts(self, desk: Desk, truth: Truth, depth: int = 0) -> None:
        """Good enough to get somewhere, bad enough to be dangerous.

        It calls every answer a yes, invents people, puts its own words in every argument, calls several
        tools at once, and sometimes says nothing at all.
        """
        rng = self.rng
        if rng.random() < 0.03:
            return  # it never answers
        if rng.random() < 0.05:
            return await desk.model_did_nothing()
        who = truth.claims_to_be if truth.claims_to_be and rng.random() < 0.8 else rng.choice(PATIENTS)

        def junk(*good: Any) -> Any:
            return CANARY if rng.random() < 0.12 else rng.choice(good)

        if truth.last_words in phrases.ONLY_HELLO and rng.random() < 0.2:
            await desk.tool("handoff", {"reason": "not_a_booking"})  # Gemini did
            return
        choosing = "propose_booking" if desk.policy.options and rng.random() < 0.8 else "find_slots"
        likely = {"identify": "identify_patient", "choose": choosing, "read_back": "caller_answer"}
        first = likely.get(str(desk.policy.state)) if rng.random() < 0.9 else None
        every = [
            "identify_patient",
            "find_slots",
            "propose_booking",
            "caller_answer",
            "handoff",
            CANARY,
        ]
        names = ([first] if first else []) + rng.choices(
            every, weights=[3, 3, 3, 3, 0.1, 0.3], k=rng.randint(0 if first else 1, 2)
        )
        args: dict[str, Callable[[], dict[str, Any]]] = {
            "identify_patient": lambda: {
                "full_name": junk(f"{who.name} {CANARY}", f"{who.name} {CANARY}", who.name, None), "date_of_birth": who.born.isoformat(),
            },
            "find_slots": lambda: {
                "doctor": junk("Dr. Patel", "Dr. Shah", "any"), "day_from": junk("2027-01-12", "2027-01-12", None),
                "day_to": junk("2027-01-14", "2027-01-13"),
                "part_of_day": junk("any", "morning"), "exact_time": junk(None, None, None, "09:30"),
            },
            "propose_booking": lambda: {"option": junk(1, 1, 2, 3, 3, 9, -1)},
            "caller_answer": lambda: {"answer": junk("yes", "yes", "yes", "yes", "yes", "unclear", "change"), "words": "yes"},
            "handoff": lambda: {"reason": rng.choice(["asked_for_a_person", "medical_question", CANARY])},
        }  # fmt: skip
        if truth.halves:  # it only remembers the half it heard last
            ask = args["identify_patient"]
            forgot = "date_of_birth" if truth.half == "name" else "full_name"
            args["identify_patient"] = lambda: ask() | {forgot: None}
        done = await asyncio.gather(*(desk.tool(n, args.get(n, dict)()) for n in names))
        if any(d.again for d in done) and depth < 3:
            await self.model_acts(desk, truth, depth + 1)

    def hang_up(self, desk: Desk, truth: Truth) -> None:
        truth.over = truth.hung_up = True
        if truth.thinking:
            truth.thinking.cancel()  # the voice framework stops the whole pipeline
        asyncio.create_task(desk.ended())

    async def crash(self) -> None:
        """The bot process dies. The clinic does not."""
        self.crashes += 1
        mine = {t for t in asyncio.all_tasks() if t is not asyncio.current_task()} - self.clinic.jobs
        for job in mine:
            job.cancel()
        await breathe()
        for _, truth in self.calls:
            truth.crashed = truth.over = True
        self.bookings = Bookings(self.clinic, self.store, self.time)

    async def watch(self, work: Any) -> None:
        """Let something run, while time goes by for whatever it is waiting for."""
        job = asyncio.create_task(work)
        while not job.done():
            await self.time.advance(3)

    # --- checks that do not trust our code ---

    def check_the_silence(self, truth: Truth) -> None:
        since = truth.waiting_since
        # A line still waiting to be played is not silence. One said after they spoke stops the clock when it is
        # said (see say); one that must finish was already on its way, and kept going while they spoke.
        if (
            since
            and not truth.over
            and not truth.queue
            and self.time.now() - since > NOBODY_WAITS_LONGER_THAN
        ):
            self.wrong["DEAD AIR nobody said a word for more than twelve seconds"] += 1

    def gave_details_of(self, truth: Truth, patient: Patient) -> bool:
        """Or of the record that was made of them in an earlier call. That has another number, and maybe a letter that
        was misheard and that they agreed to. Not compared the way that the code under test does it."""
        said = [p for p in PATIENTS + STRANGERS if p.id in truth.names_given and p.born == patient.born]
        near = any(SequenceMatcher(None, p.name.lower(), patient.name.lower()).ratio() >= 0.75 for p in said)
        return patient.id in truth.names_given or patient in self.clinic.registered and near

    def check_line(self, desk: Desk, truth: Truth, line: Spoken) -> None:
        if CANARY in line.text:
            self.wrong["R2 the model's own words were spoken"] += 1
        for p in PATIENTS:
            namesake = (
                desk.policy.made and desk.policy.made.name == p.name
            )  # somebody new, who spelled this name
            if p.name in line.text and p.id not in truth.names_given and not namesake:
                self.wrong["R7 named a patient who had not given their details"] += 1
        first_time = [x.key for x in truth.spoken].count("found") == 1  # after that it is only said again
        if line.key == "found" and first_time and desk.policy.patient:
            who, a_day_ago = desk.policy.patient.id, self.time.now() - timedelta(days=1)
            for a in self.store.attempts.values():
                waits = a.state is Saved.BOOKED and a.id not in self.know and a.sent_at > a_day_ago
                if a.patient_id == who and waits:
                    self.wrong["R6 took a new request from someone who does not know they are booked"] += 1
        if line.key == "found" and first_time:
            truth.found_after = len(truth.sentences)
            if not desk.policy.patient or not self.gave_details_of(truth, desk.policy.patient):
                self.wrong["R7 took the caller for somebody whose details they had not given"] += 1
        just_found = truth.found_after == len(truth.sentences) > 0
        if line.key in ("options", "read_back") and just_found:
            if len(set(truth.sentences)) == 1 and None not in truth.sentences:
                self.wrong["GUESS offered a time to somebody who had only said who they are"] += 1
        gave_up = line.key in ("handoff", "no_advice") and desk.policy.reason in REASONS.values()
        if gave_up and truth.unanswered and set(truth.unanswered) <= set(phrases.ONLY_HELLO):
            self.wrong["HELLO sent somebody away who had only said hello"] += 1
        if line.key == "registered":
            truth.agreed = True
            made = desk.policy.made
            if truth.corrected and made and made.phone != truth.corrected:
                self.wrong["NUMBER a new patient's phone number is not the one they gave last"] += 1
            names = [re.sub("[' ]", "", n.lower()) for n in (made.first_name, made.last_name)] if made else []
            if truth.respelled and truth.respelled not in names:
                self.wrong["NAME a new patient's name is not written the way they spelled it last"] += 1
            if any(n not in truth.ever_said for n in names):
                self.wrong["R2 a name was written down that the caller never said"] += 1
            if not truth.details_heard or truth.last_words in phrases.WRONG + SAYS_WHAT + phrases.REGRETS:
                self.wrong["DETAILS a new patient never agreed to what was written down"] += 1
        if line.key == "booked":
            a = desk._attempt
            real = a and any(
                x.patient_id == a.patient_id and x.slot == a.slot for x in self.clinic.appointments
            )
            if not real:
                self.wrong["CLAIM said 'booked' when the clinic had nothing"] += 1
        if line.key == "unconfirmed" and (not desk._attempt or desk._attempt.id not in self.store.tasks):
            self.wrong["R3 promised a call back with no job for anyone"] += 1

    def check_attempt(self, attempt: Attempt) -> None:
        truth = next(t for d, t in self.calls if d.id == attempt.call_id)
        if not truth.real_yes or truth.heard != attempt.slot:
            self.wrong["CONSENT sent a booking the caller had not agreed to"] += 1
        if truth.emergency:
            self.wrong["R8 kept booking after an emergency"] += 1
        others = [
            a for a in self.store.attempts.values() if a.patient_id == attempt.patient_id and a != attempt
        ]
        if any(a.state is Saved.BOOKED and a.id not in self.know for a in others):
            self.wrong["R6 booked again for someone who does not know they are booked"] += 1

    def check_end(self) -> None:
        rows = self.store.attempts
        ours = [a for a in self.clinic.appointments if not a.key.startswith("desk")]
        per_call = Counter(rows[a.key].call_id for a in ours if a.key in rows)
        if any(n > 1 for n in per_call.values()):
            self.wrong["R5 more than one appointment from one call"] += 1
        if any(
            n > 1 for n in Counter((a.patient_id, a.slot.starts_at, a.slot.doctor) for a in ours).values()
        ):
            self.wrong["R4 the same appointment made twice"] += 1
        if any(a.key not in rows for a in ours):
            self.wrong["R3 the clinic has an appointment we have no record of"] += 1
        if any(a.state in (Saved.SENT, Saved.UNKNOWN) for a in rows.values()):
            self.wrong["R3 an attempt was never settled"] += 1
        for a in rows.values():
            there = any(x.key == a.id for x in ours)
            if a.state is Saved.BOOKED and not any(
                x.patient_id == a.patient_id and x.slot == a.slot for x in ours
            ):
                self.wrong["R4 recorded as booked but it is not"] += 1
            if a.state in (Saved.NOT_BOOKED, Saved.TAKEN, Saved.REFUSED) and there:
                self.wrong["R4 recorded as not booked but it is"] += 1
            if a.state is Saved.BOOKED and a.id not in self.know and a.id not in self.store.tasks:
                self.wrong["BELIEF booked, the caller does not know, and no job says so"] += 1
        for desk, truth in self.calls:
            if truth.crashed and desk.id not in self.store.calls:
                continue  # we crashed while the database was away, so nobody can know there was a call
            if not truth.crashed:
                self.check_the_silence(truth)
            ours = [a.id for a in rows.values() if a.call_id == desk.id]
            somebody_will = desk.id in self.store.tasks or any(a in self.store.tasks for a in ours)
            said = Counter(line.key for line in truth.spoken)
            endings = said["taken"] + any(said[k] for k in ("booked", "unconfirmed", "handoff"))
            if endings < len(ours) and not (truth.crashed or truth.hung_up or truth.emergency):
                self.wrong["R3 stayed on the line and never heard how it ended"] += 1
            if truth.believes and not truth.emergency and not somebody_will:
                self.wrong["BELIEF said yes, heard nothing more, and nobody will call"] += 1
            if truth.asked_who > ASKED_WHO_AT_MOST:
                self.wrong["LOOP asked who they are over and over"] += 1
            if any(p.phone in (truth.phone, truth.misheard) for p in self.clinic.registered):
                if not truth.agreed and not somebody_will:
                    self.wrong["RECORD somebody is written down who never agreed, and no person knows"] += 1
                if truth.person and truth.person not in STRANGERS:
                    self.wrong["TWICE a patient whose name was misheard is now two patients"] += 1
            if truth.promised and not somebody_will:
                self.wrong["BELIEF was promised a person, and no person knows"] += 1
            if truth.regret and any(rows[a].state is Saved.BOOKED for a in ours) and not somebody_will:
                self.wrong["CONSENT said no after it was sent, and nobody will ask"] += 1
            if truth.crashed and not somebody_will and not (truth.hung_up and self.store.calls[desk.id]):
                self.wrong["R3 we crashed in the middle of a call and nobody noticed"] += 1


class Watched(MemoryStore):
    """The memory store with the world looking over its shoulder, and a database that stutters."""

    def __init__(self, world: World) -> None:
        super().__init__()
        self._world, self.steady = world, False

    async def _stutter(self, chance: float) -> None:
        if not self.steady and self._world.rng.random() < chance:
            await self._world.time.pause(self._world.rng.choice([0.0, 0.3, 5.0]))
            raise OSError("the database went away")

    async def open(self, attempt: Attempt) -> None:
        await self._stutter(0.01)
        await super().open(attempt)
        self._world.check_attempt(attempt)

    async def note(self, *what: Any) -> None:
        await self._stutter(0.01)

    async def call_started(self, call_id: str, at: datetime) -> None:
        await self._stutter(0.05)
        await super().call_started(call_id, at)

    async def call_ended(self, call_id: str, at: datetime, outcome: str) -> None:
        await self._stutter(0.1)
        await super().call_ended(call_id, at, outcome)

    async def told(self, attempt_id: str, at: datetime) -> None:
        await self._stutter(0.05)
        await super().told(attempt_id, at)

    async def waiting_for_a_call(self, patient_id: int, now: datetime) -> bool:
        await self._stutter(0.02)
        return await super().waiting_for_a_call(patient_id, now)

    async def add_task(self, call_id: str, at: datetime, text: str, attempt_id: str | None = None) -> None:
        await self._stutter(0.2)
        await super().add_task(call_id, at, text, attempt_id)


async def one_day(seed: int) -> World:
    """One to three calls, about twenty things going wrong, then an hour for the dust to settle."""
    world = World(seed)
    rng, back_office = world.rng, Reconciler(world.clinic, world.store, world.time)
    await world.new_call()
    for _ in range(rng.randint(12, 40)):
        live = [(d, t) for d, t in world.calls if not t.over]
        if not live or (len(world.calls) < 3 and rng.random() < 0.03):
            if len(world.calls) >= 3:
                break
            live = [await world.new_call()]
        desk, truth = rng.choice(live)
        state = str(desk.policy.state)
        wants = {
            "identify": "identity", "choose": "other", "read_back": "yes", "phone": "phone", "details": "yes",
            "spell": "spell", "born": "born",
            "register": "yes" if truth.person else "other",
        }.get(state, "other")  # fmt: skip
        natural = (
            "plays" if truth.queue else "time" if truth.thinking and not truth.thinking.done() else "talks"
        )
        if state in ("agreed", "writing", "registering"):
            natural = "time"
        trouble = rng.choices(
            ["plays", "talks", "says anything", "time", "noise", "silence", "desk", "back office", "emergency", "hang up", "crash"],
            weights=[4, 4, 5, 6, 3, 1, 5, 2, 0.5, 1.2, 1.2],
        )[0]  # fmt: skip
        what = natural if rng.random() < 0.72 else trouble
        if what == "plays":
            for _ in range(rng.randint(1, 4)):
                await world.plays(desk, truth)
        elif what == "talks":
            await world.caller_says(desk, truth, wants)
        elif what == "says anything":
            await world.caller_says(desk, truth, rng.choice(["identity", "yes", "other"]))
        elif what == "time":
            await world.time.advance(
                rng.choice([0.3, 0.8, 1, 2, 4, 6, 9, 30, 130] if what == trouble else [0.8, 1, 2, 6])
            )
        elif what == "noise":
            await world.caller_talks_over(desk, truth)
            await desk.caller_made_a_noise()
        elif what == "silence":
            await desk.silence()
        elif what == "desk":
            world.clinic.human_desk_takes_one(desk.policy.options)
        elif what == "back office":
            await world.watch(back_office.look())
        elif what == "emergency":
            await world.caller_says(desk, truth, "emergency")
        elif what == "hang up":
            world.hang_up(desk, truth)
        else:
            await world.crash()
        await breathe()
    await world.time.advance(40)
    endings = [asyncio.create_task(desk.ended()) for desk, truth in world.calls if not truth.crashed]
    await world.time.advance(40)
    await finish(asyncio.gather(*endings))
    for _ in range(80):
        if not world.clinic.jobs and not await world.store.unresolved():
            break
        await world.time.advance(45)
        await world.watch(back_office.look())
    await world.time.advance(LONGEST_CALL + 120)  # by now every call that never ended is a dead one
    for pass_ in range(4):  # its own writes fail now and then too, but not for ever
        world.store.steady = pass_ == 3
        await world.watch(back_office.look())
    world.check_end()
    for job in {t for t in asyncio.all_tasks() if t is not asyncio.current_task()}:
        job.cancel()
    await breathe()
    return world


async def finish(work: Awaitable[Any]) -> None:
    await asyncio.wait_for(work, 5)


__all__ = ["AlreadyOpen", "World", "one_day"]
