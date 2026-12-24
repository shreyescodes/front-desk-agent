"""The clinic's system, as we see it: five questions a call can ask over HTTP, and what the answers mean.
The dashboards ask four more, and one of them cancels.

It is the only truth about appointments. We hold requests, never appointments.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime
from enum import StrEnum
from typing import Any, Protocol

import httpx


@dataclass(frozen=True)
class Doctor:
    id: int
    name: str


@dataclass(frozen=True)
class Patient:
    id: int
    first_name: str
    last_name: str
    born: date
    phone: str = ""  # only filled in for a record that we have just made

    @property
    def name(self) -> str:
        return f"{self.first_name} {self.last_name}"


@dataclass(frozen=True)
class Slot:
    doctor: Doctor
    starts_at: datetime
    ends_at: datetime


class Reply(StrEnum):
    """What we know after asking the clinic to book. UNSURE is an answer, not an error."""

    BOOKED = "booked"
    TAKEN = "taken"
    REFUSED = "refused"
    UNSURE = "unsure"


class ClinicDown(Exception):
    """We could not get an answer to a question."""


class Clinic(Protocol):
    async def doctors(self) -> list[Doctor]: ...
    async def find_patients(self, name: str, born: date) -> list[Patient]: ...
    async def open_slots(self, start: datetime, end: datetime, doctor_id: int | None) -> list[Slot]: ...
    async def book(self, patient_id: int, slot: Slot, key: str) -> Reply: ...
    async def has_booking(self, patient_id: int, slot: Slot) -> bool: ...
    async def honours_keys(self) -> bool: ...
    async def born_on(self, born: date) -> list[Patient]: ...
    async def register(self, first_name: str, last_name: str, born: date, phone: str) -> Patient: ...
    async def unregister(self, patient_id: int) -> bool: ...


class HttpClinic:
    """The real adapter. A new clinic system means a new one of these, and nothing else changes.

    keys: does this system honour idempotency keys? Normally known per vendor; None means ask it.
    """

    def __init__(self, base_url: str, timeout: float = 5.0, keys: bool | None = None) -> None:
        self._http = httpx.AsyncClient(base_url=base_url, timeout=timeout)
        self._timeout = timeout
        self._doctors: dict[int, Doctor] = {}
        self._keys = keys

    async def close(self) -> None:
        await self._http.aclose()

    async def _ask[T](self, method: str, path: str, read: Callable[[Any], T], **kwargs: Any) -> T:
        """Anything but a complete answer that we can read, in time, is no answer."""
        try:
            async with asyncio.timeout(self._timeout):  # for all of it; httpx only times each read
                reply = await self._http.request(method, path, **kwargs)
            reply.raise_for_status()
            return read(reply.json())
        except (TimeoutError, httpx.HTTPError, ValueError, KeyError, TypeError) as problem:
            raise ClinicDown(type(problem).__name__) from None  # the details may hold a patient's

    async def doctors(self) -> list[Doctor]:
        """Asked at the start of every call: the front desk may have hired somebody, or put a name right."""
        self._doctors = await self._ask("GET", "/doctors", read_doctors)
        return list(self._doctors.values())

    async def find_patients(self, name: str, born: date) -> list[Patient]:
        # POST, not GET: a query string would put the date of birth in every access log on the way.
        wanted = {"name": name, "born": born.isoformat()}
        return await self._ask("POST", "/patients/search", read_patients, json=wanted)

    async def open_slots(self, start: datetime, end: datetime, doctor_id: int | None) -> list[Slot]:
        if not self._doctors:
            await self.doctors()
        params: dict[str, str | int] = {"start": start.isoformat(), "end": end.isoformat()}
        if doctor_id is not None:
            params["doctor_id"] = doctor_id
        times = await self._ask("GET", "/slots", read_times, params=params)
        if any(doctor not in self._doctors for doctor, _, _ in times):  # somebody new since we last asked
            await self.doctors()
        return [Slot(self._doctors[d], starts, ends) for d, starts, ends in times if d in self._doctors]

    async def book(self, patient_id: int, slot: Slot, key: str) -> Reply:
        """201 is the only yes. 409 is a clean no. Silence and 5xx are neither."""
        wanted = {
            "patient_id": patient_id,
            "doctor_id": slot.doctor.id,
            "starts_at": slot.starts_at.isoformat(),
            "ends_at": slot.ends_at.isoformat(),
        }
        try:
            async with asyncio.timeout(self._timeout):
                reply = await self._http.post("/appointments", json=wanted, headers={"Idempotency-Key": key})
            if reply.status_code == 409:
                return Reply.TAKEN
            if reply.status_code in (408, 425, 429):  # somebody on the way gave up, which says nothing
                return Reply.UNSURE
            if 400 <= reply.status_code < 500:
                return Reply.REFUSED
            if reply.status_code not in (200, 201):
                return Reply.UNSURE
            return Reply.BOOKED if is_for(reply.json(), patient_id, slot) else Reply.UNSURE
        except (TimeoutError, httpx.HTTPError, ValueError, KeyError, TypeError):
            return Reply.UNSURE

    async def has_booking(self, patient_id: int, slot: Slot) -> bool:
        params = {
            "patient_id": patient_id,
            "doctor_id": slot.doctor.id,
            "starts_at": slot.starts_at.isoformat(),
        }
        return await self._ask(
            "GET",
            "/appointments",
            lambda body: any([is_for(row, patient_id, slot) for row in rows(body)]),  # a list: read every row
            params=params,
        )

    async def appointments(self, patient_id: int) -> list[Any]:
        return await self._ask("GET", "/appointments", rows, params={"patient_id": patient_id})

    # --- somebody new ---

    async def born_on(self, born: date) -> list[Patient]:
        return await self._ask("POST", "/patients/born", read_patients, json={"born": born.isoformat()})

    async def register(self, first_name: str, last_name: str, born: date, phone: str) -> Patient:
        """What comes back is what the clinic wrote down. No answer: it may have, and it may not (R4)."""
        who = {"first_name": first_name, "last_name": last_name, "born": born.isoformat(), "phone": phone}
        return await self._ask("POST", "/patients", read_new_patient, json=who)

    async def unregister(self, patient_id: int) -> bool:
        """True: the record is gone. False: the clinic keeps it, because there are visits on it."""
        return await self._ask("DELETE", f"/patients/{patient_id}", lambda body: body["removed"] is True)

    # --- for the dashboards (server/dashboards.py). Nothing in a call uses these ---

    async def patient(self, patient_id: int) -> dict[str, Any]:
        return await self._ask("GET", f"/patients/{patient_id}", one_row)

    async def patients(self) -> list[Any]:
        return await self._ask("GET", "/patients", rows)

    async def schedule(self, start: datetime, end: datetime) -> list[Any]:
        return await self._ask(
            "GET", "/schedule", rows, params={"start": start.isoformat(), "end": end.isoformat()}
        )

    async def cancel(self, patient_id: int, appointment_id: int) -> bool:
        """True: the clinic says it is gone. False: it says there was no such appointment of theirs.
        No answer is ClinicDown, which means nobody knows yet (R4)."""
        return await self._ask(
            "DELETE",
            f"/appointments/{appointment_id}",
            lambda body: body["cancelled"] is True,
            params={"patient_id": patient_id},
        )

    async def honours_keys(self) -> bool:
        if self._keys is not None:
            return self._keys
        try:
            return await self._ask("GET", "/capabilities", lambda body: body["idempotency_keys"] is True)
        except ClinicDown:
            return False


def rows(body: Any) -> list[Any]:
    if not isinstance(body, list):  # {"error": "..."} is not an empty list, and not a full one either
        raise TypeError("expected a list")
    return body


def one_row(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict) or "id" not in body:
        raise TypeError("expected one record")
    return body


def is_for(row: Any, patient_id: int, slot: Slot) -> bool:
    """A yes to something else is not a yes."""
    starts_at = datetime.fromisoformat(row["starts_at"])
    return bool(
        row["patient_id"] == patient_id and row["doctor_id"] == slot.doctor.id and starts_at == slot.starts_at
    )


def read_doctors(body: Any) -> dict[int, Doctor]:
    return {d["id"]: Doctor(d["id"], d["name"]) for d in rows(body)}


def read_patients(body: Any) -> list[Patient]:
    return [
        Patient(p["id"], p["first_name"], p["last_name"], date.fromisoformat(p["born"])) for p in rows(body)
    ]


def read_new_patient(body: Any) -> Patient:
    [made] = read_patients([body])
    return replace(made, phone=str(body["phone"]))


def read_times(body: Any) -> list[tuple[int, datetime, datetime]]:
    at = datetime.fromisoformat
    return [(s["doctor_id"], at(s["starts_at"]), at(s["ends_at"])) for s in rows(body)]
