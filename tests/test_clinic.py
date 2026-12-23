"""The pretend clinic must misbehave exactly as advertised, or the tests that lean on it mean nothing."""

import asyncio
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest

from clinic.app import visits
from core.clinic import HttpClinic, Patient, Reply, Slot
from core.when import CLINIC_TZ, spoken

START = datetime(2027, 1, 11, tzinfo=UTC)


@pytest.fixture
async def http(clinic_url: str) -> Any:
    async with httpx.AsyncClient(base_url=clinic_url, timeout=10) as client:
        yield client


async def patient(http: httpx.AsyncClient) -> int:
    return int((await http.post("/_patients")).json()["id"])


async def free_slots(clinic: HttpClinic, n: int) -> list[Slot]:
    return (await clinic.open_slots(START, START + timedelta(days=30), None))[:n]


async def test_fifty_callers_one_slot(clinic_url: str) -> None:
    clinic = HttpClinic(clinic_url)
    [slot] = await free_slots(clinic, 1)
    replies = await asyncio.gather(*(clinic.book(500 + i, slot, str(uuid.uuid4())) for i in range(50)))
    assert replies.count(Reply.BOOKED) == 1
    assert replies.count(Reply.TAKEN) == 49


async def test_the_same_key_fifty_times_makes_one_appointment(
    clinic_url: str, http: httpx.AsyncClient
) -> None:
    clinic, who, key = HttpClinic(clinic_url), await patient(http), str(uuid.uuid4())
    await http.put("/_switches", json={"idempotency_keys": True, "patient_id": who})
    [slot] = await free_slots(clinic, 1)
    replies = await asyncio.gather(*(clinic.book(who, slot, key) for _ in range(50)))
    assert set(replies) == {Reply.BOOKED}
    assert len((await http.get("/appointments", params={"patient_id": who})).json()) == 1


async def test_somebody_elses_slot_is_taken_not_already_done(
    clinic_url: str, http: httpx.AsyncClient
) -> None:
    """The ON CONFLICT trap: with keys switched on, a taken slot must still say taken."""
    clinic, first, second = HttpClinic(clinic_url), await patient(http), await patient(http)
    for who in (first, second):
        await http.put("/_switches", json={"idempotency_keys": True, "patient_id": who})
    [slot] = await free_slots(clinic, 1)
    assert await clinic.book(first, slot, str(uuid.uuid4())) is Reply.BOOKED
    assert await clinic.book(second, slot, str(uuid.uuid4())) is Reply.TAKEN


async def test_late_means_late(clinic_url: str, http: httpx.AsyncClient) -> None:
    clinic, who = HttpClinic(clinic_url, timeout=0.3), await patient(http)
    await http.put("/_switches", json={"fault": "commits_late", "late_by": 0.8, "patient_id": who})
    [slot] = await free_slots(clinic, 1)
    assert await clinic.book(who, slot, "k") is Reply.UNSURE
    assert not await clinic.has_booking(who, slot)
    await asyncio.sleep(0.8)
    assert await clinic.has_booking(who, slot)


async def test_search_needs_the_right_name_and_birth_date(clinic_url: str) -> None:
    clinic = HttpClinic(clinic_url)
    assert await clinic.find_patients("maria LOPEZ", date(1985, 3, 5)) == [
        Patient(1, "Maria", "Lopez", date(1985, 3, 5))
    ]
    assert await clinic.find_patients("James OBrien", date(2001, 6, 2))
    assert await clinic.find_patients("Maria Lopez", date(1985, 3, 6)) == []


def test_nine_in_the_morning_survives_the_clocks_changing() -> None:
    before, after = (
        visits(day, *hours)[0] for day in (date(2027, 3, 12), date(2027, 3, 15)) for hours in [NINE_TO_TEN]
    )
    assert (after - before) == timedelta(days=3) - timedelta(hours=1)
    assert [t.astimezone(CLINIC_TZ).hour for t in (before, after)] == [9, 9]
    assert spoken(after) == "Monday, March 15 at 9 AM"


NINE_TO_TEN = (datetime(2027, 1, 1, 9).time(), datetime(2027, 1, 1, 10).time())
