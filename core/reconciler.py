"""Finds out what really happened to every attempt we were not sure about, and tells the front desk.

Runs in its own process (server/backoffice.py), so it works even when the voice bot has crashed.
"""

import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta

from core.booking import describe
from core.clinic import Clinic, ClinicDown
from core.policy import LONGEST_CALL
from core.store import Attempt, Saved, Store
from core.when import Clock

log = logging.getLogger("frontdesk.reconciler")

# How long to keep looking for a late booking before a person has to sort it out.
GIVE_UP_AFTER = timedelta(minutes=15)


class Reconciler:
    def __init__(self, clinic: Clinic, store: Store, clock: Clock, clinic_timeout: float = 5.0) -> None:
        self._clinic, self._store, self._clock = clinic, store, clock
        # One booking asks the clinic at most six things. An attempt that is twice as old as that belongs to
        # a bot that is not coming back.
        self._abandoned_after = timedelta(seconds=12 * clinic_timeout)

    async def look(self) -> None:
        """One pass over everything that nobody has finished."""
        now = self._clock.now()
        too_long = now - timedelta(seconds=LONGEST_CALL) - self._abandoned_after
        await self._each(self._store.unresolved(), self._settle)
        await self._each(self._store.untold(now - self._abandoned_after), self._tell)
        await self._each(self._store.broken_off(too_long), self._close)

    async def _each[T](self, rows: Awaitable[list[T]], handle: Callable[[T], Awaitable[None]]) -> None:
        """One bad row must not stop the others. The next pass tries it again."""
        try:
            for row in await rows:
                try:
                    await handle(row)
                except Exception as problem:
                    log.error("one row failed: %s", type(problem).__name__)
        except Exception as problem:
            log.error("could not read our own records: %s", type(problem).__name__)

    async def _settle(self, attempt: Attempt) -> None:
        """We were not sure, or the bot never came back to say. Ask the clinic."""
        now, age = self._clock.now(), self._clock.now() - attempt.sent_at
        if attempt.state is Saved.SENT and age < self._abandoned_after:
            return
        try:
            there = await self._clinic.has_booking(attempt.patient_id, attempt.slot)
        except ClinicDown:
            return  # no answer is not "no": the front desk already has the first task
        who, what = f"patient {attempt.patient_id}", describe(attempt)
        if there:
            state, task = Saved.BOOKED, f"Call {who} to confirm: {what} IS booked. They do not know yet."
        elif age > GIVE_UP_AFTER:
            state = Saved.NOT_BOOKED
            task = f"Call {who} and book by hand: {what} never appeared. Check the schedule first."
        else:
            return
        await self._store.settle(attempt.id, state, now, task)
        log.info("attempt %s: %s after %d s", attempt.id, state, age.total_seconds())

    async def _tell(self, attempt: Attempt) -> None:
        """Booked, but the bot died before the caller had heard it, or could not leave word."""
        text = (
            f"Call patient {attempt.patient_id} to confirm: {describe(attempt)} IS booked. They may not know."
        )
        await self._store.add_task(attempt.call_id, self._clock.now(), text, attempt.id)

    async def _close(self, call_id: str) -> None:
        """No call lasts longer than LONGEST_CALL. One that never ended was cut short by us."""
        text = "The line went dead in the middle of this call. Look at what they said, and call them."
        await self._store.add_task(call_id, self._clock.now(), text)
        await self._store.call_ended(call_id, self._clock.now(), "broke_off")
