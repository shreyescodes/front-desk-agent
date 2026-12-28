"""Every way the clinic can fail, against the real booking service, over real HTTP, on real Postgres.

The rows run side by side, each with its own made-up patient. Times are scaled down: the client gives
up after 0.4 s and "late" means 1 s.
"""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from core.booking import Bookings
from core.clinic import ClinicDown, HttpClinic, Slot
from core.policy import Result
from core.reconciler import Reconciler
from core.store import Attempt, MemoryStore, PgStore
from core.when import Clock
from tests.phone import QuietClinic, Time

B, U = Result.BOOKED, Result.UNKNOWN
# clinic's fault, honours keys, what the call is told, appointments a moment later, attempt's final state
TABLE = [
    ("none", False, B, 1, "BOOKED"),
    ("none", True, B, 1, "BOOKED"),
    ("reply_lost", False, B, 1, "BOOKED"),
    ("reply_lost", True, B, 1, "BOOKED"),
    ("error_after_commit", False, B, 1, "BOOKED"),
    ("error_after_commit", True, B, 1, "BOOKED"),
    ("commits_late", False, U, 1, "BOOKED"),
    ("commits_late", True, U, 1, "BOOKED"),
    ("hangs", False, U, 0, "NOT_BOOKED"),
    ("hangs", True, U, 0, "NOT_BOOKED"),
    ("error", False, U, 0, "NOT_BOOKED"),
    ("error", True, U, 0, "NOT_BOOKED"),
]


class Later(Clock):
    """The same clock, but it has already been 20 minutes."""

    def now(self) -> datetime:
        return datetime.now(UTC) + timedelta(minutes=20)


@pytest.mark.parametrize("overbooking", [False, True])
async def test_the_failure_table(clinic_url: str, pg_store: PgStore, overbooking: bool) -> None:
    async with httpx.AsyncClient(base_url=clinic_url, timeout=10) as http:
        start = datetime(2027, 2 + overbooking, 1, tzinfo=UTC)
        slots = await HttpClinic(clinic_url).open_slots(start, start + timedelta(days=10), None)
        rows = await asyncio.gather(
            *(row(http, clinic_url, pg_store, overbooking, slots[i], *r) for i, r in enumerate(TABLE))
        )
    for expected, got in zip(TABLE, rows, strict=True):
        assert got == expected


async def row(
    http: httpx.AsyncClient, url: str, store: PgStore, overbooking: bool, slot: Slot,
    fault: str, keys: bool, *_: object,
) -> tuple[str, bool, Result, int, str]:  # fmt: skip
    who = (await http.post("/_patients")).json()["id"]
    switches = {
        "fault": fault,
        "late_by": 1.0,
        "idempotency_keys": keys,
        "overbooking": overbooking,
        "patient_id": who,
    }
    await http.put("/_switches", json=switches)
    clinic, told = (
        HttpClinic(url, timeout=0.4, keys=keys),
        asyncio.get_running_loop().create_future(),
    )
    bookings = Bookings(clinic, store, Clock())

    async def finished(attempt: Attempt, result: Result) -> None:
        if result is B:
            await store.told(attempt.id, Clock().now())  # what the desk does once they have heard it
        told.set_result(result)

    attempt = await bookings.send(str(uuid.uuid4()), who, slot, finished)
    result = await told
    await asyncio.sleep(1.6)  # time for every late commit to land
    there = len((await http.get("/appointments", params={"patient_id": who})).json())
    await Reconciler(clinic, OnlyThis(store, attempt.id), Later()).look()
    [final] = await store.query("SELECT state FROM attempt WHERE id = %s", attempt.id)
    tasks = await store.query("SELECT text FROM staff_task WHERE id = %s", attempt.id)
    assert bool(tasks) == (result is U), (
        "someone must be told exactly when the caller was promised a call back"
    )
    return fault, keys, result, there, final["state"]


class OnlyThis:
    """The reconciler sees one attempt, so that rows running side by side do not touch each other."""

    def __init__(self, store: PgStore, attempt_id: str) -> None:
        self._store, self._id = store, attempt_id

    async def unresolved(self) -> list[Attempt]:
        return [a for a in await self._store.unresolved() if a.id == self._id]

    async def untold(self, before: datetime) -> list[Attempt]:
        return [a for a in await self._store.untold(before) if a.id == self._id]

    async def broken_off(self, before: datetime) -> list[str]:
        return []

    def __getattr__(self, name: str) -> object:
        return getattr(self._store, name)


async def test_a_clinic_that_cannot_look_is_not_sent_a_booking() -> None:
    """They heard "you're booked", hung up, and called again for the same time. The clinic is down when we look for it
    and up again a moment later. "Could not look" was once taken for "not there", and they had two appointments."""

    class DownForAMoment(QuietClinic):
        async def has_booking(self, patient_id: int, slot: Slot) -> bool:
            raise ClinicDown

    clinic, told = DownForAMoment(Time()), list[Result]()
    [slot, *_] = await clinic.open_slots(
        datetime.min.replace(tzinfo=UTC), datetime.max.replace(tzinfo=UTC), None
    )
    clinic.booked = [(1, slot)]

    async def finished(attempt: Attempt, result: Result) -> None:
        told.append(result)

    bookings = Bookings(clinic, MemoryStore(), Clock())
    await bookings.send("a second call", 1, slot, finished)
    await bookings.all_done(1)
    assert told == [Result.REFUSED] and clinic.booked == [(1, slot)]
