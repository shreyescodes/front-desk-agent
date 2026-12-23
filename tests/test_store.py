"""The same promises, checked on the memory store (used by the fuzzer) and on Postgres (used for real)."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from itertools import count

import pytest

from core.clinic import Doctor, Slot
from core.store import AlreadyOpen, Attempt, PgStore, Saved, Store

NOW = datetime(2027, 1, 11, 15, 0, tzinfo=UTC)
SLOT = Slot(Doctor(1, "Dr. Patel"), NOW + timedelta(days=1), NOW + timedelta(days=1, minutes=30))
patients = count(1000)


def attempt(call: str | None = None, patient: int | None = None) -> Attempt:
    return Attempt(str(uuid.uuid4()), call or str(uuid.uuid4()), patient or next(patients), SLOT, NOW)


async def test_one_attempt_per_call(store: Store) -> None:
    first = attempt()
    await store.open(first)
    await store.settle(first.id, Saved.BOOKED, NOW)
    with pytest.raises(AlreadyOpen):
        await store.open(attempt(call=first.call_id))


async def test_a_taken_slot_does_not_use_up_the_attempt(store: Store) -> None:
    first = attempt()
    await store.open(first)
    await store.settle(first.id, Saved.TAKEN, NOW)
    await store.open(attempt(call=first.call_id, patient=first.patient_id))


@pytest.mark.parametrize("state", [None, Saved.UNKNOWN])
async def test_an_unsettled_patient_cannot_book_from_another_call(store: Store, state: Saved | None) -> None:
    first = attempt()
    await store.open(first)
    if state:
        await store.settle(first.id, state, NOW, "call them")
    with pytest.raises(AlreadyOpen):
        await store.open(attempt(patient=first.patient_id))
    await store.settle(first.id, Saved.NOT_BOOKED, NOW, "book by hand")
    await store.open(attempt(patient=first.patient_id))


async def test_a_settled_attempt_stays_settled(store: Store) -> None:
    a = attempt()
    await store.open(a)
    assert await store.settle(a.id, Saved.UNKNOWN, NOW, "call them")
    assert await store.settle(a.id, Saved.BOOKED, NOW, "tell them")
    assert not await store.settle(a.id, Saved.NOT_BOOKED, NOW)
    assert a.id not in [x.id for x in await store.unresolved(a.patient_id)]


async def test_booked_and_not_told(store: Store) -> None:
    """Told means that they heard "you're booked". Until then they are waiting for a call, for a day at most."""
    heard, missed = attempt(), attempt()
    for a in (heard, missed):
        await store.open(a)
        assert await store.waiting_for_a_call(a.patient_id, NOW)
        await store.settle(a.id, Saved.BOOKED, NOW)
    await store.told(heard.id, NOW)
    assert not await store.waiting_for_a_call(heard.patient_id, NOW)
    assert await store.waiting_for_a_call(missed.patient_id, NOW + timedelta(hours=23))
    assert not await store.waiting_for_a_call(missed.patient_id, NOW + timedelta(hours=25))

    async def untold(before: datetime) -> list[str]:
        return [a.id for a in await store.untold(before) if a.id in (heard.id, missed.id)]

    assert await untold(NOW) == []  # it was only just sent, so give the call a chance
    assert await untold(NOW + timedelta(seconds=1)) == [missed.id]
    await store.add_task(missed.call_id, NOW, "call them", missed.id)
    assert await untold(NOW + timedelta(seconds=1)) == []  # somebody has the job


async def test_nobody_waits_for_a_booking_that_never_was(store: Store) -> None:
    a = attempt()
    await store.open(a)
    await store.settle(a.id, Saved.NOT_BOOKED, NOW, "book by hand")
    assert not await store.waiting_for_a_call(a.patient_id, NOW)
    assert a.id not in [x.id for x in await store.untold(NOW + timedelta(days=1))]


async def test_calls_that_never_ended(store: Store) -> None:
    ended, alive, dead = (str(uuid.uuid4()) for _ in range(3))
    await store.call_started(ended, NOW)
    await store.call_ended(ended, NOW, "booked")
    await store.call_started(dead, NOW)
    await store.call_started(alive, NOW + timedelta(minutes=5))
    assert set(await store.broken_off(NOW + timedelta(minutes=1))) & {ended, alive, dead} == {dead}
    await store.call_ended(dead, NOW, "broke_off")
    assert dead not in await store.broken_off(NOW + timedelta(minutes=1))


async def test_a_call_can_end_without_a_beginning(store: Store) -> None:
    """The database was away when it began."""
    call = str(uuid.uuid4())
    await store.call_ended(call, NOW, "booked")
    assert call not in await store.broken_off(NOW + timedelta(minutes=1))


async def test_fifty_calls_racing_for_one_patient(pg_store: PgStore) -> None:
    patient = next(patients)
    results = await asyncio.gather(
        *(pg_store.open(attempt(patient=patient)) for _ in range(50)), return_exceptions=True
    )
    assert sum(r is None for r in results) == 1
    assert sum(isinstance(r, AlreadyOpen) for r in results) == 49


async def test_a_job_can_be_finished(pg_store: PgStore) -> None:
    """Otherwise somebody who had one bad call could not book for a day, even after the front desk had rung them."""

    async def open_jobs() -> list[str]:
        rows = await pg_store.query("SELECT text FROM staff_task WHERE id = %s AND done_at IS NULL", a.id)
        return [r["text"] for r in rows]

    a = attempt()
    await pg_store.open(a)
    await pg_store.settle(a.id, Saved.UNKNOWN, NOW, "call them")
    assert await pg_store.done(a.id, NOW, NOW)
    assert await open_jobs() == []
    assert await pg_store.waiting_for_a_call(a.patient_id, NOW), "nobody knows yet whether it is booked"
    await pg_store.settle(a.id, Saved.BOOKED, NOW, "it IS booked")
    assert await open_jobs() == ["it IS booked"], "there is news, so there is a job again"
    assert await pg_store.waiting_for_a_call(a.patient_id, NOW)
    assert await pg_store.done(a.id, NOW, NOW)
    assert not await pg_store.waiting_for_a_call(a.patient_id, NOW)


async def test_the_promise_and_the_state_are_saved_together(pg_store: PgStore) -> None:
    a = attempt()
    await pg_store.open(a)
    await pg_store.settle(a.id, Saved.UNKNOWN, NOW, "Call them")
    [task] = await pg_store.query("SELECT text FROM staff_task WHERE id = %s", a.id)
    assert task["text"] == "Call them"
    [found] = await pg_store.unresolved(a.patient_id)
    assert (found.slot, found.state) == (SLOT, Saved.UNKNOWN)
