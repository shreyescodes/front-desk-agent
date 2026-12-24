"""A pretend clinic system. Its own process, its own database, reachable only over HTTP.

It behaves the way real ones do on a bad day. PUT /_switches decides how bad. Everything starting with
an underscore is a control for the demo and the tests; a real system has nothing like it.
"""

import asyncio
import os
from calendar import day_name
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from itertools import pairwise
from typing import Any, Literal
from zoneinfo import ZoneInfo

import psycopg
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, Field, model_validator

from clinic.hours import Range, Special, inside, starts

CLINIC_TZ = ZoneInfo("America/New_York")

SCHEMA = """
CREATE EXTENSION IF NOT EXISTS btree_gist;
CREATE TABLE IF NOT EXISTS doctor (id int PRIMARY KEY, name text NOT NULL);
CREATE TABLE IF NOT EXISTS patient (
  id int PRIMARY KEY, first_name text NOT NULL, last_name text NOT NULL, born date NOT NULL, phone text NOT NULL
);
-- Opening hours are wall-clock times on a weekday (Monday is 0), not instants. Stored in UTC, a 9:00
-- slot would turn into 10:00 when the clocks change on 14 March 2027.
CREATE TABLE IF NOT EXISTS opening (doctor_id int NOT NULL, weekday int NOT NULL, opens time NOT NULL, closes time NOT NULL);
-- Added later. A doctor who has left keeps their past visits, so nobody is ever deleted.
ALTER TABLE doctor ADD COLUMN IF NOT EXISTS visit_minutes int NOT NULL DEFAULT 30 CHECK (visit_minutes BETWEEN 5 AND 240);
ALTER TABLE doctor ADD COLUMN IF NOT EXISTS seeing boolean NOT NULL DEFAULT true;
-- Days that are different, for one doctor or (null) for everyone. Closed, or open longer. No times: all day.
CREATE TABLE IF NOT EXISTS special (
  id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY, doctor_id int, first date NOT NULL, last date NOT NULL CHECK (last >= first),
  closed boolean NOT NULL, opens time, closes time CHECK (closes > opens), why text NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS appointment (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  doctor_id       int NOT NULL,
  patient_id      int NOT NULL,
  starts_at       timestamptz NOT NULL,
  ends_at         timestamptz NOT NULL CHECK (ends_at > starts_at),
  booked_by       text NOT NULL,             -- 'agent' or 'desk'
  overbooked      boolean NOT NULL DEFAULT false,
  idempotency_key text UNIQUE,
  created_at      timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT one_patient_at_a_time EXCLUDE USING gist
    (doctor_id WITH =, tstzrange(starts_at, ends_at, '[)') WITH &&) WHERE (NOT overbooked)
);
"""

# The first time only: hours that the front desk has cleared must not come back at the next start.
SEED = """
INSERT INTO opening
  SELECT d, w, t.opens, t.closes FROM (VALUES (1), (2)) doc(d), generate_series(0, 4) w,
         (VALUES (time '09:00', time '12:00'), (time '13:30', time '17:00')) t(opens, closes)
  WHERE NOT EXISTS (SELECT 1 FROM doctor);
INSERT INTO doctor SELECT * FROM (VALUES (1, 'Dr. Patel'), (2, 'Dr. Shah')) d
  WHERE NOT EXISTS (SELECT 1 FROM doctor);
INSERT INTO patient VALUES
  (1, 'Maria',  'Lopez',    '1985-03-05', '555-0101'),
  (2, 'James',  'O''Brien', '2001-06-02', '555-0102'),
  (3, 'Priya',  'Raman',    '1990-07-21', '555-0103'),
  (4, 'Wei',    'Chen',     '2010-04-09', '555-0104'),
  (5, 'Maria',  'Lopez',    '1962-11-30', '555-0105'),
  (6, 'Ahmed',  'Hassan',   '1978-01-15', '555-0106'),
  (7, 'Grace',  'Okafor',   '1994-09-12', '555-0107'),
  (8, 'Daniel', 'Kim',      '1969-12-25', '555-0108')
ON CONFLICT DO NOTHING;
"""


class Switches(BaseModel):
    """How the clinic misbehaves when asked to book. Reads keep working unless `down`."""

    fault: Literal["none", "slow", "hangs", "commits_late", "reply_lost", "error_after_commit", "error"] = (
        "none"
    )
    late_by: float = 7.0  # seconds, for slow and commits_late
    idempotency_keys: bool = False
    overbooking: bool = False
    down: bool = False
    patient_id: int | None = None  # only misbehave for this patient, so tests can run side by side


class Wanted(BaseModel):
    patient_id: int
    doctor_id: int
    starts_at: datetime
    ends_at: datetime


class Search(BaseModel):
    name: str
    born: date


class Person(BaseModel):
    first_name: str = "Test"
    last_name: str = "Case"
    born: date = date(1980, 1, 1)


class Hours(BaseModel):
    weekday: int = Field(ge=0, le=6)  # Monday is 0
    opens: time
    closes: time

    @model_validator(mode="after")
    def the_right_way_round(self) -> "Hours":
        if self.opens >= self.closes:
            raise ValueError(f"On {day_name[self.weekday]}, it opens after it closes.")
        return self


class NewDoctor(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    visit_minutes: int = Field(30, ge=5, le=240)


class DoctorNow(NewDoctor):
    seeing: bool = True
    hours: list[Hours] = Field(max_length=50)

    @model_validator(mode="after")
    def no_hour_twice(self) -> "DoctorNow":
        week = sorted((h.weekday, h.opens, h.closes) for h in self.hours)
        for a, b in pairwise(week):
            if a[0] == b[0] and b[1] < a[2]:
                raise ValueError(f"On {day_name[a[0]]}, two sets of hours overlap.")
        return self


class Different(BaseModel):
    """Days that are not like the others."""

    doctor_id: int | None = None  # None: everyone
    first: date
    last: date
    closed: bool = True
    opens: time | None = None  # None: all day, which only a closing can be
    closes: time | None = None
    why: str = Field("", max_length=100)

    @model_validator(mode="after")
    def makes_sense(self) -> "Different":
        times = (self.opens, self.closes)
        if self.last < self.first:
            raise ValueError("The last day is before the first.")
        if None in times and (times != (None, None) or not self.closed):
            raise ValueError("Give both times. Only a closing can be all day.")
        if self.opens and self.closes and self.opens >= self.closes:
            raise ValueError("It begins after it ends.")
        return self


class Newcomer(BaseModel):
    first_name: str = Field(min_length=1, max_length=60)
    last_name: str = Field(min_length=1, max_length=60)
    born: date
    phone: str = Field(pattern=r"^\d{10,15}$")


class Born(BaseModel):
    born: date


class State:
    pool: AsyncConnectionPool
    everyone = Switches()
    one: dict[int, Switches] = {}
    late: set[asyncio.Task[Any]] = set()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    State.pool = AsyncConnectionPool(
        os.environ["CLINIC_DB"],
        min_size=0,
        max_size=20,
        max_idle=60,
        open=False,
        kwargs={"row_factory": dict_row},
    )
    await State.pool.open()
    async with State.pool.connection(timeout=10) as db:
        await db.execute("SELECT pg_advisory_xact_lock(2)")
        await db.execute(SCHEMA)
        await db.execute(SEED)
    yield
    await State.pool.close()


app = FastAPI(title="Pretend clinic system", lifespan=lifespan)


async def rows(sql: str, *args: Any) -> list[dict[str, Any]]:
    async with State.pool.connection() as db:
        return await (await db.execute(sql, args)).fetchall()


def switches_for(patient_id: int | None) -> Switches:
    return State.one.get(patient_id or 0, State.everyone)


def must_be_up(patient_id: int | None = None) -> None:
    if switches_for(patient_id).down:
        raise HTTPException(503, "the clinic system is down")


# --- what a real system offers ------------------------------------------------------------------


@app.get("/doctors")
async def doctors() -> list[dict[str, Any]]:
    must_be_up()
    return await rows("SELECT id, name FROM doctor WHERE seeing ORDER BY id")


@app.get("/capabilities")
async def capabilities() -> dict[str, bool]:
    must_be_up()
    return {"idempotency_keys": State.everyone.idempotency_keys}


@app.post("/patients/search")
async def search(who: Search) -> list[dict[str, Any]]:
    must_be_up()
    letters = "regexp_replace(lower(%s), '[^a-z]', '', 'g')"
    found = await rows(
        f"SELECT id, first_name, last_name, born FROM patient WHERE born = %s AND "
        f"{letters.replace('%s', 'first_name || last_name')} = {letters}",
        who.born, who.name,
    )  # fmt: skip
    for patient in found:
        must_be_up(patient["id"])
    return found


@app.post("/patients/born")
async def born_on(who: Born) -> list[dict[str, Any]]:
    """To see if somebody new is really new."""
    must_be_up()
    return await rows(
        "SELECT id, first_name, last_name, born FROM patient WHERE born = %s ORDER BY id", who.born
    )


@app.post("/patients")
async def register(who: Newcomer) -> dict[str, Any]:
    must_be_up()
    return await write_down(who.first_name, who.last_name, who.born, who.phone)


@app.delete("/patients/{patient_id}")
async def unregister(patient_id: int) -> dict[str, bool]:
    """Only somebody with no visits. For a record made a minute ago, with a mistake in it."""
    must_be_up(patient_id)
    gone = await rows(
        "DELETE FROM patient p WHERE id = %s AND NOT EXISTS (SELECT 1 FROM appointment a WHERE a.patient_id = p.id)"
        " RETURNING id",
        patient_id,
    )
    return {"removed": bool(gone)}


@app.get("/patients")
async def everyone() -> list[dict[str, Any]]:
    """The front desk's list. Any clinic system has one."""
    must_be_up()
    return await rows(
        "SELECT id, first_name, last_name, born, phone FROM patient ORDER BY last_name, first_name, id"
    )


@app.get("/patients/{patient_id}")
async def one_patient(patient_id: int) -> dict[str, Any]:
    must_be_up(patient_id)
    found = await rows("SELECT id, first_name, last_name, born, phone FROM patient WHERE id = %s", patient_id)
    if not found:
        raise HTTPException(404, "no such patient")
    return found[0]


@app.get("/schedule")
async def schedule(start: datetime, end: datetime) -> list[dict[str, Any]]:
    """Every appointment that starts in [start, end), for the front desk."""
    must_be_up()
    return await rows(
        "SELECT a.id, a.doctor_id, d.name AS doctor, a.patient_id, p.first_name, p.last_name, a.starts_at,"
        " a.ends_at, a.booked_by FROM appointment a JOIN doctor d ON d.id = a.doctor_id"
        " JOIN patient p ON p.id = a.patient_id WHERE a.starts_at >= %s AND a.starts_at < %s ORDER BY a.starts_at, d.name",
        start, end,
    )  # fmt: skip


@app.delete("/appointments/{appointment_id}")
async def cancel(appointment_id: int, patient_id: int) -> dict[str, bool]:
    """Only that patient's own appointment. False: there was none like it."""
    must_be_up(patient_id)
    gone = await rows(
        "DELETE FROM appointment WHERE id = %s AND patient_id = %s RETURNING id", appointment_id, patient_id
    )
    return {"cancelled": bool(gone)}


@app.get("/slots")
async def slots(start: datetime, end: datetime, doctor_id: int | None = None) -> list[dict[str, Any]]:
    must_be_up()
    taken = await rows(
        "SELECT doctor_id, starts_at, ends_at FROM appointment WHERE ends_at > %s AND starts_at < %s",
        start,
        end,
    )
    found = []
    first, until = (
        start.astimezone(CLINIC_TZ).date(),
        min(end, start + timedelta(days=31)).astimezone(CLINIC_TZ).date(),
    )
    for who in await calendars(doctor_id):
        visit = timedelta(minutes=who.minutes)
        for day in (first + timedelta(days=n) for n in range((until - first).days + 1)):
            for begins in starts(day, who.usual(day), who.special, who.minutes):
                at = on_the_wall(day, begins)
                clash = any(
                    t["doctor_id"] == who.id and t["starts_at"] < at + visit and t["ends_at"] > at
                    for t in taken
                )
                if start <= at <= end and not clash:
                    found.append({"doctor_id": who.id, "starts_at": at, "ends_at": at + visit})
    return sorted(found, key=lambda s: (s["starts_at"], s["doctor_id"]))


@dataclass(frozen=True)
class Calendar:
    id: int
    minutes: int
    week: list[dict[str, Any]]
    special: list[Special]

    def usual(self, day: date) -> list[Range]:
        return [(h["opens"], h["closes"]) for h in self.week if h["weekday"] == day.weekday()]

    def open_for(self, starts_at: datetime, ends_at: datetime) -> bool:
        begins, ends = starts_at.astimezone(CLINIC_TZ), ends_at.astimezone(CLINIC_TZ)
        return inside(begins.date(), begins.time(), ends.time(), self.usual(begins.date()), self.special)


async def calendars(doctor_id: int | None = None) -> list[Calendar]:
    """Of everyone who is seeing people."""
    who = await rows(
        "SELECT * FROM doctor WHERE seeing AND (%s::int IS NULL OR id = %s)", doctor_id, doctor_id
    )
    week, special = await rows("SELECT * FROM opening"), await rows("SELECT * FROM special")
    return [
        Calendar(
            d["id"],
            d["visit_minutes"],
            [h for h in week if h["doctor_id"] == d["id"]],
            [
                Special(s["first"], s["last"], s["closed"], s["opens"], s["closes"])
                for s in special
                if s["doctor_id"] in (None, d["id"])
            ],
        )
        for d in who
    ]


def on_the_wall(day: date, at: time) -> datetime:
    """A time on the clinic's wall, turned into an instant only at the end."""
    return datetime.combine(day, at, CLINIC_TZ).astimezone(UTC)


# --- who works when. Any clinic's system has a screen for this; ours is on the front desk's dashboard ------


@app.get("/setup")
async def setup() -> dict[str, Any]:
    must_be_up()
    week = await rows("SELECT * FROM opening ORDER BY weekday, opens")
    open_now = {c.id: c for c in await calendars()}
    coming = await rows(
        "SELECT a.id, a.doctor_id, d.name AS doctor, a.patient_id, p.first_name, p.last_name, a.starts_at, a.ends_at,"
        " a.booked_by FROM appointment a JOIN doctor d ON d.id = a.doctor_id JOIN patient p ON p.id = a.patient_id"
        " WHERE a.starts_at > now() ORDER BY a.starts_at"
    )
    return {
        "doctors": [
            d | {"hours": [{k: h[k] for k in ("weekday", "opens", "closes")} for h in week if h["doctor_id"] == d["id"]]}
            for d in await rows("SELECT * FROM doctor ORDER BY id")
        ],
        "special": await rows("SELECT * FROM special ORDER BY first, id"),
        # Booked for a time that is closed now. Nothing here moves or cancels a visit: somebody has to call them.
        "outside": [
            v for v in coming
            if v["doctor_id"] not in open_now or not open_now[v["doctor_id"]].open_for(v["starts_at"], v["ends_at"])
        ],
    }  # fmt: skip


@app.post("/setup/doctors")
async def new_doctor(who: NewDoctor) -> dict[str, Any]:
    must_be_up()
    async with State.pool.connection() as db:
        await db.execute("LOCK TABLE doctor IN EXCLUSIVE MODE")
        await no_namesake(db, who.name, 0)
        sql = "INSERT INTO doctor SELECT coalesce(max(id), 0) + 1, %s, %s FROM doctor RETURNING *"
        made: Any = await (await db.execute(sql, (who.name.strip(), who.visit_minutes))).fetchone()
        return dict(made)


@app.put("/setup/doctors/{doctor_id}")
async def change_doctor(doctor_id: int, now: DoctorNow) -> dict[str, bool]:
    """All of it at once, so that nobody is ever offered half a change."""
    must_be_up()
    async with State.pool.connection() as db:
        await db.execute("LOCK TABLE doctor IN EXCLUSIVE MODE")
        await no_namesake(db, now.name, doctor_id)
        sql = "UPDATE doctor SET name = %s, visit_minutes = %s, seeing = %s WHERE id = %s RETURNING id"
        done = await db.execute(sql, (now.name.strip(), now.visit_minutes, now.seeing, doctor_id))
        if not await done.fetchone():
            raise HTTPException(404, "There is no such doctor.")
        await db.execute("DELETE FROM opening WHERE doctor_id = %s", (doctor_id,))
        for h in now.hours:
            await db.execute(
                "INSERT INTO opening VALUES (%s, %s, %s, %s)", (doctor_id, h.weekday, h.opens, h.closes)
            )
    return {"changed": True}


async def no_namesake(db: Any, name: str, but: int) -> None:
    sql = "SELECT 1 FROM doctor WHERE lower(name) = lower(%s) AND id <> %s"
    if await (await db.execute(sql, (name.strip(), but))).fetchone():
        raise HTTPException(
            409, "Somebody here has that name already. A caller could not say which one they mean."
        )


@app.post("/setup/special")
async def new_special(d: Different) -> dict[str, Any]:
    must_be_up()
    sql = (
        "INSERT INTO special (doctor_id, first, last, closed, opens, closes, why)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *"
    )
    return (await rows(sql, d.doctor_id, d.first, d.last, d.closed, d.opens, d.closes, d.why.strip()))[0]


@app.delete("/setup/special/{special_id}")
async def no_special(special_id: int) -> dict[str, bool]:
    must_be_up()
    return {"removed": bool(await rows("DELETE FROM special WHERE id = %s RETURNING id", special_id))}


@app.get("/appointments")
async def find(
    patient_id: int, doctor_id: int | None = None, starts_at: datetime | None = None
) -> list[dict[str, Any]]:
    must_be_up(patient_id)
    return await rows(
        "SELECT a.id, a.doctor_id, d.name AS doctor, a.patient_id, a.starts_at, a.ends_at, a.booked_by, a.created_at"
        " FROM appointment a JOIN doctor d ON d.id = a.doctor_id WHERE a.patient_id = %s"
        " AND (%s::int IS NULL OR a.doctor_id = %s) AND (%s::timestamptz IS NULL OR a.starts_at = %s) ORDER BY a.id",
        patient_id, doctor_id, doctor_id, starts_at, starts_at,
    )  # fmt: skip


@app.post("/appointments")
async def book(wanted: Wanted, idempotency_key: str | None = Header(None)) -> JSONResponse:
    s = switches_for(wanted.patient_id)
    must_be_up(wanted.patient_id)
    key = idempotency_key if s.idempotency_keys else None
    if s.fault == "hangs":
        await asyncio.sleep(60)
        return JSONResponse({"error": "gateway timeout"}, 504)
    if s.fault == "commits_late":
        job = asyncio.create_task(commit_later(s, wanted, key))
        State.late.add(job)
        job.add_done_callback(State.late.discard)
        await asyncio.sleep(60)
        return JSONResponse({"error": "gateway timeout"}, 504)
    if s.fault == "error":
        return JSONResponse({"error": "internal error"}, 500)
    if s.fault == "slow":
        await asyncio.sleep(s.late_by)
    status, body = await commit(wanted, key, "agent", s.overbooking)
    if s.fault == "reply_lost":
        await asyncio.sleep(60)
    if s.fault == "error_after_commit":
        return JSONResponse({"error": "internal error"}, 500)
    return JSONResponse(body, status)


async def commit_later(s: Switches, wanted: Wanted, key: str | None) -> None:
    await asyncio.sleep(s.late_by)
    await commit(wanted, key, "agent", s.overbooking)


async def commit(w: Wanted, key: str | None, by: str, overbooking: bool) -> tuple[int, dict[str, Any]]:
    """Name the conflict column. A bare ON CONFLICT DO NOTHING also swallows "someone else has this slot",
    and then "taken" and "you already did this" look exactly the same."""
    sql = (
        "INSERT INTO appointment (doctor_id, patient_id, starts_at, ends_at, booked_by, overbooked, idempotency_key)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (idempotency_key) DO NOTHING RETURNING id"
    )
    # They may have closed it since we offered it. A person at the desk may still book whenever they like, and a
    # request that comes a second time is about a visit that is there already.
    again = key and await rows("SELECT 1 FROM appointment WHERE idempotency_key = %s", key)
    if (
        by == "agent"
        and not again
        and not any(c.open_for(w.starts_at, w.ends_at) for c in await calendars(w.doctor_id))
    ):
        return 409, {"error": "closed"}
    try:
        made = await rows(sql, w.doctor_id, w.patient_id, w.starts_at, w.ends_at, by, overbooking, key)
    except psycopg.errors.ExclusionViolation:
        return 409, {"error": "slot taken"}
    body = w.model_dump(mode="json")
    if made:
        return 201, body | {"id": made[0]["id"]}
    return 200, body | (await rows("SELECT id FROM appointment WHERE idempotency_key = %s", key))[0]


# --- controls for the demo and the tests --------------------------------------------------------


@app.get("/_switches")
async def get_switches(patient_id: int | None = None) -> Switches:
    return switches_for(patient_id)


@app.put("/_switches")
async def set_switches(s: Switches) -> Switches:
    if s.patient_id is None:
        State.everyone = s
    else:
        State.one[s.patient_id] = s
    return s


@app.post("/_desk")
async def human_desk(wanted: Wanted) -> JSONResponse:
    """A person at the front desk books someone in, without asking us."""
    status, body = await commit(wanted, None, "desk", False)
    return JSONResponse(body, status)


@app.post("/_reset")
async def reset() -> dict[str, str]:
    for job in State.late:
        job.cancel()
    State.everyone, State.one = Switches(), {}
    await rows("DELETE FROM appointment RETURNING id")
    return {"status": "clean"}


@app.post("/_patients")
async def new_patient(who: Person | None = None) -> dict[str, Any]:
    """A fresh made-up patient, so that tests never share one."""
    who = who or Person()
    return await write_down(who.first_name, who.last_name, who.born, "555-0199")


async def write_down(first_name: str, last_name: str, born: date, phone: str) -> dict[str, Any]:
    sql = (
        "INSERT INTO patient SELECT coalesce(max(id), 0) + 1, %s, %s, %s, %s FROM patient"
        " RETURNING id, first_name, last_name, born, phone"
    )
    async with State.pool.connection() as db:
        await db.execute("LOCK TABLE patient IN EXCLUSIVE MODE")
        made: Any = await (await db.execute(sql, (first_name, last_name, born, phone))).fetchone()
        return dict(made)
