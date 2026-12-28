"""Sending one booking to a system that may be slow, silent or wrong, and never losing track of it.

The write belongs to this service, not to the phone call. The caller can talk over it or hang up, and
it still finishes. If this whole process dies, the attempt was saved first, and reconciler.py finds it.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

from core.clinic import Clinic, ClinicDown, Reply, Slot
from core.policy import Result
from core.store import Attempt, Saved, Store
from core.when import Clock, spoken

log = logging.getLogger("frontdesk.booking")
Finished = Callable[[Attempt, Result], Awaitable[None]]


class Bookings:
    def __init__(self, clinic: Clinic, store: Store, clock: Clock) -> None:
        self._clinic, self._store, self._clock = clinic, store, clock
        self._running: set[asyncio.Task[None]] = set()

    async def send(self, call_id: str, patient_id: int, slot: Slot, finished: Finished) -> Attempt:
        """Save, then send. If it cannot be saved it is not sent (AlreadyOpen, or the database is down)."""
        attempt = Attempt(str(uuid.uuid4()), call_id, patient_id, slot, self._clock.now())
        await self._store.open(attempt)
        self.keep(self._see_it_through(attempt, finished))
        return attempt

    def keep(self, work: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        """Something that must go on after the call it belongs to is over."""
        job = asyncio.create_task(work)
        self._running.add(job)
        job.add_done_callback(self._running.discard)
        return job

    async def all_done(self, seconds: float) -> None:
        """Before a planned stop: let what is on its way arrive. The back office finds whatever does not."""
        if self._running:
            await asyncio.wait(self._running, timeout=seconds)

    async def _see_it_through(self, attempt: Attempt, finished: Finished) -> None:
        try:
            result = await self._write(attempt)
            await self._save(attempt, result)
        except Exception:  # whatever went wrong, all we truly know is that we do not know
            log.exception("attempt %s: outcome could not be saved", attempt.id)
            result = Result.UNKNOWN
        await finished(attempt, result)

    async def _write(self, attempt: Attempt) -> Result:
        # They may have hung up on the good news and called again. Nothing is sent yet, so nothing is lost by stopping.
        if early := await self._look(attempt, not_there=None, could_not_look=Result.REFUSED):
            return early
        reply = await self._clinic.book(attempt.patient_id, attempt.slot, attempt.id)
        if reply is Reply.TAKEN:  # by somebody else, or by us: our request may have arrived twice
            return await self._look(attempt, not_there=Result.TAKEN, could_not_look=Result.UNKNOWN)
        if reply is Reply.UNSURE:
            if await self._is_there(attempt):
                return Result.BOOKED
            # "Not there" is not "not booked": it may still be on its way. Sending it again is only safe
            # if this clinic promises that the same key can never make a second appointment.
            if not await self._clinic.honours_keys():
                return Result.UNKNOWN
            again = await self._clinic.book(attempt.patient_id, attempt.slot, attempt.id)
            # A "no" to the second try says nothing about the first, which may still land. Only a yes counts.
            found = again is Reply.BOOKED or await self._is_there(attempt)
            return Result.BOOKED if found else Result.UNKNOWN
        return Result.BOOKED if reply is Reply.BOOKED else Result.REFUSED

    async def _look[T](self, attempt: Attempt, *, not_there: T, could_not_look: Result) -> T | Result:
        """Could not look is not "not there" (R4). Whoever asks has to say what each of them means."""
        try:
            there = await self._clinic.has_booking(attempt.patient_id, attempt.slot)
        except ClinicDown:
            return could_not_look
        return Result.BOOKED if there else not_there

    async def _is_there(self, attempt: Attempt) -> bool:
        """Only where a wrong no does no harm: what follows is a safe second try, or "we do not know"."""
        try:
            return await self._clinic.has_booking(attempt.patient_id, attempt.slot)
        except ClinicDown:
            return False

    async def _save(self, attempt: Attempt, result: Result) -> None:
        task = None
        if result is Result.UNKNOWN:
            task = f"Call patient {attempt.patient_id}. We promised a call back about {describe(attempt)}. Not confirmed yet."
        if not await self._store.settle(attempt.id, Saved[result.name], self._clock.now(), task):
            log.warning("attempt %s was already settled by the reconciler", attempt.id)


def describe(attempt: Attempt) -> str:
    return f"{attempt.slot.doctor.name}, {spoken(attempt.slot.starts_at)}"
