"""What the clinic's system sends back is not to be trusted either. Only a row that is exactly the booking
we asked about means "booked". All of these were found by a fresh review: the pretend clinic is too polite."""

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest

from core.clinic import ClinicDown, Doctor, HttpClinic, Reply, Slot

START = datetime(2027, 1, 12, 15, 0, tzinfo=UTC)
SLOT = Slot(Doctor(1, "Dr. Patel"), START, START + timedelta(minutes=30))
OURS = {"id": 9, "patient_id": 1, "doctor_id": 1, "starts_at": "2027-01-12T10:00:00-05:00"}


def clinic(answer: Callable[[httpx.Request], httpx.Response], timeout: float = 5.0) -> HttpClinic:
    clinic = HttpClinic("http://clinic.test", timeout)
    clinic._http = httpx.AsyncClient(base_url="http://clinic.test", transport=httpx.MockTransport(answer))
    return clinic


def always(body: Any, status: int = 200) -> HttpClinic:
    return clinic(lambda _: httpx.Response(status, json=body))


async def test_the_booking_we_asked_about_counts() -> None:
    assert await always([OURS]).has_booking(1, SLOT)
    assert not await always([]).has_booking(1, SLOT)


@pytest.mark.parametrize(
    "row",
    [
        OURS | {"starts_at": "2027-01-13T15:00:00Z"},
        OURS | {"doctor_id": 2},
        OURS | {"patient_id": 2},
    ],
)
async def test_somebody_elses_booking_does_not(row: dict[str, Any]) -> None:
    assert not await always([row]).has_booking(1, SLOT)


@pytest.mark.parametrize(
    "body", [{"error": "temporarily unavailable"}, {"appointments": []}, [{}], "ok", None, [None]]
)
async def test_an_answer_we_cannot_read_is_no_answer(body: Any) -> None:
    broken = always(body)
    for question in (
        broken.has_booking(1, SLOT),
        broken.find_patients("Maria Lopez", date(1985, 3, 5)),
        broken.open_slots(START, START + timedelta(days=1), None),
        broken.doctors(),
    ):
        with pytest.raises(ClinicDown):
            await question
    assert await broken.book(1, SLOT, "k") is Reply.UNSURE
    assert not await broken.honours_keys()


async def test_a_doctor_who_joined_this_morning() -> None:
    """The bot asked for the doctors when it started. Somebody new must not break the search."""
    doctors = [{"id": 1, "name": "Dr. Patel"}]

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/doctors":
            return httpx.Response(200, json=doctors)
        slot = {"doctor_id": 3, "starts_at": START.isoformat(), "ends_at": START.isoformat()}
        return httpx.Response(200, json=[slot])

    c = clinic(answer)
    await c.doctors()
    doctors.append({"id": 3, "name": "Dr. Novak"})
    [slot] = await c.open_slots(START, START + timedelta(days=1), None)
    assert slot.doctor.name == "Dr. Novak"


async def test_five_seconds_means_five_seconds() -> None:
    """A reply that trickles in never trips the timeout for a single read."""

    class Trickle(httpx.AsyncByteStream):
        async def __aiter__(self) -> Any:
            for byte in json.dumps([OURS]).encode() * 100:
                await asyncio.sleep(0.05)
                yield bytes([byte])

    slow = clinic(lambda _: httpx.Response(201, stream=Trickle()), timeout=0.2)
    async with asyncio.timeout(1):
        assert await slow.book(1, SLOT, "k") is Reply.UNSURE
        with pytest.raises(ClinicDown):
            await slow.has_booking(1, SLOT)
