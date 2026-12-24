"""A pretend clinic system. Its own process, its own database, reachable only over HTTP.

It behaves the way real ones do on a bad day. PUT /_switches decides how bad. Everything starting with
an underscore is a control for the demo and the tests; a real system has nothing like it.
"""

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

import psycopg
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel

CLINIC_TZ = ZoneInfo("America/New_York")
VISIT = timedelta(minutes=30)

SCHEMA = """
CREATE EXTENSION IF NOT EXISTS btree_gist;
CREATE TABLE IF NOT EXISTS doctor (id int PRIMARY KEY, name text NOT NULL);
CREATE TABLE IF NOT EXISTS patient (
  id int PRIMARY KEY, first_name text NOT NULL, last_name text NOT NULL, born date NOT NULL, phone text NOT NULL
);
-- Opening hours are wall-clock times on a weekday (Monday is 0), not instants. Stored in UTC, a 9:00
-- slot would turn into 10:00 when the clocks change on 14 March 2027.
CREATE TABLE IF NOT EXISTS opening (doctor_id int NOT NULL, weekday int NOT NULL, opens time NOT NULL, closes time NOT NULL);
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

SEED = """
INSERT INTO doctor VALUES (1, 'Dr. Patel'), (2, 'Dr. Shah') ON CONFLICT DO NOTHING;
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
INSERT INTO opening
  SELECT d, w, t.opens, t.closes FROM (VALUES (1), (2)) doc(d), generate_series(0, 4) w,
         (VALUES (time '09:00', time '12:00'), (time '13:30', time '17:00')) t(opens, closes)
  WHERE NOT EXISTS (SELECT 1 FROM opening);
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
    return await rows("SELECT id, name FROM doctor ORDER BY id")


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
    hours = await rows("SELECT * FROM opening WHERE %s::int IS NULL OR doctor_id = %s", doctor_id, doctor_id)
    taken = await rows(
        "SELECT doctor_id, starts_at, ends_at FROM appointment WHERE ends_at > %s AND starts_at < %s",
        start,
        end,
    )
    found = []
    day, last = (
        start.astimezone(CLINIC_TZ).date(),
        min(end, start + timedelta(days=31)).astimezone(CLINIC_TZ).date(),
    )
    while day <= last:
        for h in (h for h in hours if h["weekday"] == day.weekday()):
            for at in visits(day, h["opens"], h["closes"]):
                clash = any(
                    t["doctor_id"] == h["doctor_id"] and t["starts_at"] < at + VISIT and t["ends_at"] > at
                    for t in taken
                )
                if start <= at <= end and not clash:
                    found.append({"doctor_id": h["doctor_id"], "starts_at": at, "ends_at": at + VISIT})
        day += timedelta(days=1)
    return sorted(found, key=lambda s: (s["starts_at"], s["doctor_id"]))


def visits(day: date, opens: time, closes: time) -> list[datetime]:
    """Every half hour on the clinic's wall, turned into an instant only at the end."""
    at, until = datetime.combine(day, opens), datetime.combine(day, closes)
    out = []
    while at + VISIT <= until:
        out.append(at.replace(tzinfo=CLINIC_TZ).astimezone(UTC))
        at += VISIT
    return out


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
    sql = (
        "INSERT INTO patient SELECT coalesce(max(id), 0) + 1, %s, %s, %s, '555-0199' FROM patient"
        " RETURNING id, first_name, last_name, born"
    )
    async with State.pool.connection() as db:
        await db.execute("LOCK TABLE patient IN EXCLUSIVE MODE")
        made: Any = await (await db.execute(sql, (who.first_name, who.last_name, who.born))).fetchone()
        return dict(made)
