"""When somebody can come. The front desk changes it, and the agent offers it from the next question on."""

import uuid
from datetime import date, datetime, time, timedelta
from typing import Any

import httpx
import pytest

from clinic.hours import Special, inside, starts
from core.clinic import HttpClinic, Reply, Slot
from core.when import CLINIC_TZ

MONDAY = date(2027, 1, 11)
MORNING, AFTERNOON = (time(9), time(12)), (time(13, 30), time(17))


def at(*clock: str) -> list[time]:
    return [time.fromisoformat(c) for c in clock]


def off(first: date, last: date, *clock: str) -> Special:
    return Special(first, last, True, *(at(*clock) or (None, None)))


def extra(day: date, *clock: str) -> Special:
    return Special(day, day, False, *at(*clock))


def test_a_day_is_cut_into_visits_that_fit() -> None:
    assert starts(MONDAY, [MORNING], [], 60) == at("09:00", "10:00", "11:00")
    assert starts(MONDAY, [MORNING], [], 45) == at("09:00", "09:45", "10:30", "11:15")
    assert starts(MONDAY, [(time(9), time(9, 40))], [], 30) == at("09:00")


def test_a_day_off_and_an_hour_off() -> None:
    week = off(MONDAY, MONDAY + timedelta(days=6))
    assert starts(MONDAY, [MORNING], [week], 30) == []
    assert starts(MONDAY + timedelta(days=7), [MORNING], [week], 60) == at("09:00", "10:00", "11:00")
    # a meeting from ten to half past also takes the visit that would run into it
    assert starts(MONDAY, [MORNING], [off(MONDAY, MONDAY, "10:00", "10:30")], 60) == at("09:00", "11:00")


def test_extra_hours_join_the_usual_ones() -> None:
    assert starts(MONDAY, [], [extra(MONDAY, "18:00", "19:00")], 30) == at("18:00", "18:30")
    # they overlap: one long opening, and not two that offer 11:30 and 11:45
    assert starts(MONDAY, [MORNING], [extra(MONDAY, "11:15", "13:00")], 60) == at(
        "09:00", "10:00", "11:00", "12:00"
    )
    assert starts(MONDAY, [MORNING], [extra(MONDAY, "18:00", "19:00"), off(MONDAY, MONDAY)], 30) == []


def test_a_visit_is_inside_the_hours_or_it_is_not() -> None:
    assert inside(MONDAY, time(9, 15), time(9, 45), [MORNING], [])
    assert not inside(MONDAY, time(11, 45), time(12, 15), [MORNING], [])
    assert not inside(MONDAY, time(9), time(9, 30), [MORNING], [off(MONDAY, MONDAY)])


# --- the clinic itself, over HTTP ----------------------------------------------------------------


@pytest.fixture
async def http(clinic_url: str) -> Any:
    async with httpx.AsyncClient(base_url=clinic_url, timeout=10) as client:
        yield client


async def new_doctor(http: httpx.AsyncClient, minutes: int = 30, **hours: str) -> dict[str, Any]:
    name = f"Dr. {uuid.uuid4().hex[:8].title()}"
    made = (
        (await http.post("/setup/doctors", json={"name": name, "visit_minutes": minutes}))
        .raise_for_status()
        .json()
    )
    monday = [{"weekday": 0, "opens": "09:00", "closes": "11:00"}]
    body = {"name": name, "visit_minutes": minutes, "seeing": True, "hours": monday}
    (await http.put(f"/setup/doctors/{made['id']}", json=body)).raise_for_status()
    return body | {"id": made["id"]}


async def monday_slots(clinic: HttpClinic, doctor: dict[str, Any]) -> list[Slot]:
    start = datetime.combine(MONDAY, time(), CLINIC_TZ)
    return await clinic.open_slots(start, start + timedelta(days=1), doctor["id"])


async def outside(http: httpx.AsyncClient, doctor: dict[str, Any]) -> list[int]:
    """Whose visits with this doctor are at a time that is closed now. Other tests leave some with other doctors."""
    visits = (await http.get("/setup")).json()["outside"]
    return [v["patient_id"] for v in visits if v["doctor_id"] == doctor["id"]]


def clocks(slots: list[Slot]) -> list[str]:
    return [f"{s.starts_at.astimezone(CLINIC_TZ):%H:%M}" for s in slots]


async def test_a_new_doctor_can_be_booked_at_once(clinic_url: str, http: httpx.AsyncClient) -> None:
    clinic = HttpClinic(clinic_url)
    before = {d.name for d in await clinic.doctors()}
    doctor = await new_doctor(http, minutes=60)
    assert {d.name for d in await clinic.doctors()} - before == {doctor["name"]}  # the bot asks at every call
    slots = await monday_slots(clinic, doctor)
    assert clocks(slots) == ["09:00", "10:00"]
    who = (await http.post("/_patients")).json()["id"]
    assert await clinic.book(who, slots[0], str(uuid.uuid4())) is Reply.BOOKED
    assert clocks(await monday_slots(clinic, doctor)) == ["10:00"]


async def test_a_new_name_is_heard_from_the_next_call_on(clinic_url: str, http: httpx.AsyncClient) -> None:
    clinic, doctor = HttpClinic(clinic_url), await new_doctor(http)
    await clinic.doctors()
    new = doctor | {"name": doctor["name"] + "-Rao"}
    (await http.put(f"/setup/doctors/{doctor['id']}", json=new)).raise_for_status()
    assert new["name"] in {d.name for d in await clinic.doctors()}


async def test_a_time_that_was_closed_meanwhile_is_not_booked(
    clinic_url: str, http: httpx.AsyncClient
) -> None:
    """The agent read it out, the desk closed the day, and the caller said yes. A clean no: they may choose again."""
    clinic, doctor = HttpClinic(clinic_url), await new_doctor(http)
    [first, second, *_] = await monday_slots(clinic, doctor)
    who = (await http.post("/_patients")).json()["id"]
    assert await clinic.book(who, first, str(uuid.uuid4())) is Reply.BOOKED
    day = {
        "doctor_id": doctor["id"],
        "first": str(MONDAY),
        "last": str(MONDAY),
        "closed": True,
        "why": "Training",
    }
    made = (await http.post("/setup/special", json=day)).raise_for_status().json()
    assert await clinic.book(who, second, str(uuid.uuid4())) is Reply.TAKEN
    assert await monday_slots(clinic, doctor) == []
    # and the visit that was there already is still there, for a person to sort out
    assert await outside(http, doctor) == [who]
    assert (await http.delete(f"/setup/special/{made['id']}")).json() == {"removed": True}
    assert await outside(http, doctor) == []
    assert clocks(await monday_slots(clinic, doctor)) == ["09:30", "10:00", "10:30"]


async def test_a_doctor_who_has_left_is_not_offered(clinic_url: str, http: httpx.AsyncClient) -> None:
    clinic, doctor = HttpClinic(clinic_url), await new_doctor(http)
    (await http.put(f"/setup/doctors/{doctor['id']}", json=doctor | {"seeing": False})).raise_for_status()
    assert doctor["name"] not in {d.name for d in await clinic.doctors()}
    assert await monday_slots(clinic, doctor) == []


async def test_two_doctors_cannot_have_one_name(http: httpx.AsyncClient) -> None:
    """The caller could not say which one they mean."""
    doctor = await new_doctor(http)
    same = await http.post("/setup/doctors", json={"name": doctor["name"].upper(), "visit_minutes": 30})
    assert same.status_code == 409


@pytest.mark.parametrize("hours", [
    [{"weekday": 0, "opens": "12:00", "closes": "09:00"}],
    [{"weekday": 7, "opens": "09:00", "closes": "12:00"}],
    [{"weekday": 0, "opens": "09:00", "closes": "12:00"}, {"weekday": 0, "opens": "11:00", "closes": "13:00"}],
])  # fmt: skip
async def test_hours_that_make_no_sense(http: httpx.AsyncClient, hours: list[dict[str, Any]]) -> None:
    doctor = await new_doctor(http)
    assert (
        await http.put(f"/setup/doctors/{doctor['id']}", json=doctor | {"hours": hours})
    ).status_code == 422
