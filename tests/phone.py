"""A phone call played by hand: the test is the caller, the loudspeaker and the model, on a virtual clock."""

import asyncio
from datetime import date, datetime, timedelta
from typing import Any

from core.booking import Bookings
from core.clinic import ClinicDown, Patient, Reply, Slot
from core.desk import A_BEAT, ALARMS, Desk, Handled, Spoken
from core.store import MemoryStore
from tests.world import DOCTORS, PATIENTS, Time, breathe

MARIA = "This is Maria Lopez, March 5th, 1985."
WHO = {"full_name": "Maria Lopez", "date_of_birth": "1985-03-05"}
TUESDAY = {"doctor": "Dr. Patel", "day_from": "2027-01-12", "day_to": "2027-01-12", "part_of_day": "any"}


class QuietClinic:
    """Does what it is told, at once, unless a test says otherwise."""

    def __init__(self, time: Time) -> None:
        self.time, self.takes, self.down, self.reply = time, 0.0, False, Reply.BOOKED
        self.booked: list[tuple[int, Slot]] = []
        self.registered: list[Patient] = []

    async def _answer(self) -> None:
        if self.takes:
            await self.time.pause(self.takes)
        if self.down:
            raise ClinicDown

    async def doctors(self) -> Any:
        return DOCTORS

    async def born_on(self, born: date) -> list[Patient]:
        await self._answer()
        return [p for p in [*PATIENTS, *self.registered] if p.born == born]

    async def register(self, first_name: str, last_name: str, born: date, phone: str) -> Patient:
        await self._answer()
        self.registered.append(Patient(100 + len(self.registered), first_name, last_name, born, phone))
        return self.registered[-1]

    async def unregister(self, patient_id: int) -> bool:
        await self._answer()
        there = [p for p in self.registered if p.id == patient_id]
        self.registered = [p for p in self.registered if p.id != patient_id]
        return bool(there)

    async def open_slots(self, start: datetime, end: datetime, doctor_id: int | None) -> list[Slot]:
        await self._answer()
        nine = datetime.fromisoformat("2027-01-12T09:00-05:00")
        starts = [nine + timedelta(minutes=30 * i) for i in (0, 1, 2, 4, 5, 9)]  # half past ten is taken
        slots = [Slot(DOCTORS[0], at, at + timedelta(minutes=30)) for at in starts]
        return [s for s in slots if start <= s.starts_at <= end]

    async def book(self, patient_id: int, slot: Slot, key: str) -> Reply:
        await self._answer()
        if self.reply is Reply.BOOKED:
            self.booked.append((patient_id, slot))
        return self.reply

    async def has_booking(self, patient_id: int, slot: Slot) -> bool:
        if self.down:
            raise ClinicDown
        return (patient_id, slot) in self.booked

    async def honours_keys(self) -> bool:
        return False


class Phone:
    """A caller, a loudspeaker and a model, played by the test."""

    def __init__(self, keep_words: bool = True, store: MemoryStore | None = None) -> None:
        self.time, self.store = Time(), store or MemoryStore()
        self.clinic = QuietClinic(self.time)
        self.queue: list[Spoken] = []
        self.new: list[str] = []
        self.hung_up = False
        bookings = Bookings(self.clinic, self.store, self.time)
        self.desk = Desk(
            clinic=self.clinic, bookings=bookings, store=self.store, clock=self.time,
            say=self._say, hang_up=self._hang_up, pause=self.time.pause, keep_words=keep_words,
        )  # fmt: skip

    async def _say(self, line: Spoken) -> None:
        if line.key in ALARMS:  # it cuts everything else, also what must otherwise finish (server/phone.py)
            cut, self.queue = [x for x in self.queue if x.key not in ALARMS], []
            for other in cut:
                await self.desk.played(other, False)
        self.queue.append(line)
        self.new.append(line.key)

    async def _hang_up(self) -> None:
        self.hung_up = True

    def said(self) -> list[str]:
        """The lines spoken since the last time we asked."""
        new, self.new = self.new, []
        return new

    async def listen(self) -> None:
        """Everything queued is played to the end."""
        while self.queue:
            await self.desk.played(self.queue.pop(0), True)

    async def cut_in(self) -> None:
        """The caller makes a sound while we are talking. What was still to be played is lost."""
        self.desk.caller_started()
        lost, self.queue = self.queue, []
        for line in lost:
            await self.desk.played(line, False)
        await breathe()

    async def tell(self, words: str, tool: str = "", **args: Any) -> Handled | None:
        """The caller says something, and the model makes this one tool call of it."""
        await self.cut_in()
        done = None
        if await self.desk.caller_said(words) and tool:
            job = asyncio.create_task(self.desk.tool(tool, args))
            await breathe()
            while not job.done():
                await self.time.advance(0.1)
            done = job.result()
        await breathe()
        return done

    async def tell_and_wait(self, words: str) -> None:
        """They say it and stop talking, for long enough that it was no breath."""
        await self.tell(words)
        await self.time.advance(A_BEAT)

    async def up_to_the_read_back(self) -> None:
        await self.tell(MARIA, "identify_patient", **WHO)
        await self.tell("Tuesday at ten", "find_slots", **TUESDAY, exact_time="10:00")
        assert self.said()[-2:] == ["read_back", "shall_i"]

    async def yes(self) -> None:
        await self.tell("Yes please.", "caller_answer", answer="yes")
