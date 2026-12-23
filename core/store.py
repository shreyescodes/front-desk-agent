"""What we write down: calls, booking attempts, jobs for the front desk, and everything that happened.

Two versions with the same behaviour. Memory is for the fuzzer, Postgres is for everything else, and
tests/test_store.py runs the same checks on both.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from core.clinic import Doctor, Slot


class Saved(StrEnum):
    SENT = "SENT"  # about to be sent, or in flight, or the process died in between
    BOOKED = "BOOKED"
    TAKEN = "TAKEN"
    REFUSED = "REFUSED"
    UNKNOWN = "UNKNOWN"  # the caller was told it is not confirmed
    NOT_BOOKED = "NOT_BOOKED"  # we stopped looking; a person has to


UNRESOLVED = (Saved.SENT, Saved.UNKNOWN)
MIGRATIONS = Path(__file__).parent / "migrations"
PATIENCE = 5.0  # seconds to wait for our own database
# Somebody who is booked and does not know it cannot book again until the front desk has had a day to call.
A_CALL_BACK_TAKES = timedelta(days=1)


@dataclass(frozen=True)
class Attempt:
    id: str  # also the idempotency key
    call_id: str
    patient_id: int
    slot: Slot
    sent_at: datetime
    state: Saved = Saved.SENT


class AlreadyOpen(Exception):
    """R5 or R6: this call has had its attempt, or this patient has one that is not settled."""


class Store(Protocol):
    async def call_started(self, call_id: str, at: datetime) -> None: ...
    async def call_ended(self, call_id: str, at: datetime, outcome: str) -> None: ...
    async def note(self, call_id: str, at: datetime, kind: str, data: dict[str, Any]) -> None: ...
    async def open(self, attempt: Attempt) -> None: ...
    async def settle(self, attempt_id: str, state: Saved, at: datetime, task: str | None = None) -> bool: ...
    async def unresolved(self, patient_id: int | None = None) -> list[Attempt]: ...
    async def told(self, attempt_id: str, at: datetime) -> None: ...
    async def waiting_for_a_call(self, patient_id: int, now: datetime) -> bool: ...
    async def untold(self, before: datetime) -> list[Attempt]: ...
    async def broken_off(self, before: datetime) -> list[str]: ...
    async def add_task(
        self, call_id: str, at: datetime, text: str, attempt_id: str | None = None
    ) -> None: ...


class MemoryStore:
    def __init__(self) -> None:
        self.attempts: dict[str, Attempt] = {}
        self.tasks: dict[str, str] = {}  # attempt id (or call id) -> what the front desk should do
        self.calls: dict[str, str | None] = {}
        self.started: dict[str, datetime] = {}
        self.heard: set[str] = set()  # attempts whose caller heard "you're booked" to the end

    async def call_started(self, call_id: str, at: datetime) -> None:
        self.calls.setdefault(call_id, None)  # it may have ended before we could write that it began
        self.started[call_id] = at

    async def call_ended(self, call_id: str, at: datetime, outcome: str) -> None:
        self.calls[call_id] = outcome

    async def note(self, call_id: str, at: datetime, kind: str, data: dict[str, Any]) -> None:
        pass

    async def open(self, attempt: Attempt) -> None:
        same_call = (a for a in self.attempts.values() if a.call_id == attempt.call_id)
        waiting = await MemoryStore.waiting_for_a_call(self, attempt.patient_id, attempt.sent_at)
        if waiting or any(a.state is not Saved.TAKEN for a in same_call):
            raise AlreadyOpen
        self.attempts[attempt.id] = attempt

    async def settle(self, attempt_id: str, state: Saved, at: datetime, task: str | None = None) -> bool:
        a = self.attempts[attempt_id]
        if a.state not in UNRESOLVED:
            return False
        self.attempts[attempt_id] = replace(a, state=state)
        if task:
            self.tasks[attempt_id] = task
        return True

    async def unresolved(self, patient_id: int | None = None) -> list[Attempt]:
        return [
            a for a in self.attempts.values() if a.state in UNRESOLVED and patient_id in (None, a.patient_id)
        ]

    async def told(self, attempt_id: str, at: datetime) -> None:
        self.heard.add(attempt_id)

    async def waiting_for_a_call(self, patient_id: int, now: datetime) -> bool:
        return any(
            a.state in UNRESOLVED
            or (a.state is Saved.BOOKED and a.id not in self.heard and a.sent_at > now - A_CALL_BACK_TAKES)
            for a in self.attempts.values()
            if a.patient_id == patient_id
        )

    async def untold(self, before: datetime) -> list[Attempt]:
        return [
            a
            for a in self.attempts.values()
            if a.state is Saved.BOOKED
            and a.sent_at < before
            and a.id not in self.heard
            and a.id not in self.tasks
        ]

    async def broken_off(self, before: datetime) -> list[str]:
        return [c for c, ended in self.calls.items() if ended is None and self.started[c] < before]

    async def add_task(self, call_id: str, at: datetime, text: str, attempt_id: str | None = None) -> None:
        self.tasks[attempt_id or call_id] = text


# Not settled, or booked and nobody has told them.
WAITING = "state IN ('SENT', 'UNKNOWN') OR (state = 'BOOKED' AND told_at IS NULL AND sent_at > %s)"
SAVE_TASK = """
INSERT INTO staff_task (id, call_id, text, updated_at) VALUES (%s, %s, %s, %s)
ON CONFLICT (id) DO UPDATE SET text = excluded.text, updated_at = excluded.updated_at, done_at = NULL
"""


async def migrate(db: Any) -> None:
    """Run every file in migrations/ that this database has not had yet, in order. All of them, or none."""
    await db.execute("SELECT pg_advisory_xact_lock(1)")  # two processes may start together
    await db.execute(
        "CREATE TABLE IF NOT EXISTS migration (name text PRIMARY KEY, at timestamptz DEFAULT now())"
    )
    had = {row["name"] for row in await (await db.execute("SELECT name FROM migration")).fetchall()}
    for file in sorted(MIGRATIONS.glob("*.sql")):
        if file.name not in had:
            await db.execute(file.read_text())
            await db.execute("INSERT INTO migration (name) VALUES (%s)", (file.name,))


class PgStore:
    def __init__(self, url: str) -> None:
        self._pool = AsyncConnectionPool(
            url, min_size=0, max_size=8, max_idle=60, open=False, kwargs={"row_factory": dict_row}
        )  # nothing stays open when nobody calls, so that a host that charges by the second can put us to sleep

    async def start(self) -> None:
        await self._pool.open()
        async with self._pool.connection(timeout=10) as db:
            await migrate(db)

    @asynccontextmanager
    async def _db(self) -> AsyncIterator[Any]:
        """A frozen database must not freeze a phone call. Whoever asked decides what its silence means."""
        async with asyncio.timeout(PATIENCE), self._pool.connection() as db:
            yield db

    async def close(self) -> None:
        await self._pool.close()

    async def query(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        """Read-only questions from the back office page."""
        async with self._db() as db:
            rows: Any = await (await db.execute(sql, args)).fetchall()
            return list(rows)

    async def _do(self, sql: str, *args: Any) -> int:
        async with self._db() as db:
            return int((await db.execute(sql, args)).rowcount)

    async def call_started(self, call_id: str, at: datetime) -> None:
        # It may have ended before we could write that it began.
        await self._do(
            "INSERT INTO call (id, started_at) VALUES (%s, %s) ON CONFLICT DO NOTHING", call_id, at
        )

    async def call_ended(self, call_id: str, at: datetime, outcome: str) -> None:
        # Not an UPDATE: the row is missing if the database was away when the call began.
        sql = (
            "INSERT INTO call (id, started_at, ended_at, outcome) VALUES (%s, %s, %s, %s)"
            " ON CONFLICT (id) DO UPDATE SET ended_at = excluded.ended_at, outcome = excluded.outcome"
        )
        await self._do(sql, call_id, at, at, outcome)

    async def note(self, call_id: str, at: datetime, kind: str, data: dict[str, Any]) -> None:
        sql = "INSERT INTO call_event (call_id, at, kind, data) VALUES (%s, %s, %s, %s)"
        await self._do(sql, call_id, at, kind, json.dumps(data))

    async def open(self, attempt: Attempt) -> None:
        s = attempt.slot
        try:
            saved = await self._do(
                "INSERT INTO attempt (id, call_id, patient_id, doctor_id, doctor_name, starts_at, ends_at, sent_at)"
                " SELECT %s, %s, %s, %s, %s, %s, %s, %s"
                f" WHERE NOT EXISTS (SELECT 1 FROM attempt WHERE patient_id = %s AND ({WAITING}))",
                attempt.id, attempt.call_id, attempt.patient_id, s.doctor.id, s.doctor.name,
                s.starts_at, s.ends_at, attempt.sent_at,
                attempt.patient_id, attempt.sent_at - A_CALL_BACK_TAKES,
            )  # fmt: skip
            if not saved:
                raise AlreadyOpen
        except psycopg.errors.UniqueViolation as problem:
            raise AlreadyOpen from problem

    async def settle(self, attempt_id: str, state: Saved, at: datetime, task: str | None = None) -> bool:
        """Only an unresolved attempt can change, and a promise to the caller is saved with it or not at all."""
        async with self._db() as db:
            row: Any = await (
                await db.execute(
                    "UPDATE attempt SET state = %s, settled_at = %s"
                    " WHERE id = %s AND state IN ('SENT', 'UNKNOWN') RETURNING call_id",
                    (state.value, at, attempt_id),
                )
            ).fetchone()
            if row and task:
                await db.execute(SAVE_TASK, (attempt_id, row["call_id"], task, at))
            return row is not None

    async def done(self, task_id: str, seen: datetime, at: datetime) -> bool:
        """The front desk has dealt with it. If it was about a booking, the caller knows about it now.

        seen: when the job they read was written. If there is news since then, they have not read that, so
        the job stays open.
        """
        async with self._db() as db:
            finished = await db.execute(
                "UPDATE staff_task SET done_at = %s WHERE id = %s AND updated_at = %s", (at, task_id, seen)
            )
            if not finished.rowcount:
                return False
            await db.execute(
                "UPDATE attempt SET told_at = %s WHERE id = %s AND state = 'BOOKED' AND told_at IS NULL",
                (at, task_id),
            )
            return True

    async def unresolved(self, patient_id: int | None = None) -> list[Attempt]:
        return await self._attempts(
            "state IN ('SENT', 'UNKNOWN') AND (%s::int IS NULL OR patient_id = %s)", patient_id, patient_id
        )

    async def told(self, attempt_id: str, at: datetime) -> None:
        await self._do("UPDATE attempt SET told_at = %s WHERE id = %s", at, attempt_id)

    async def waiting_for_a_call(self, patient_id: int, now: datetime) -> bool:
        since = now - A_CALL_BACK_TAKES
        return bool(await self._attempts(f"patient_id = %s AND ({WAITING})", patient_id, since))

    async def untold(self, before: datetime) -> list[Attempt]:
        return await self._attempts(
            "state = 'BOOKED' AND told_at IS NULL AND sent_at < %s"
            " AND NOT EXISTS (SELECT 1 FROM staff_task WHERE id = attempt.id)",
            before,
        )

    async def broken_off(self, before: datetime) -> list[str]:
        rows = await self.query("SELECT id FROM call WHERE ended_at IS NULL AND started_at < %s", before)
        return [str(r["id"]) for r in rows]

    async def _attempts(self, where: str, *args: Any) -> list[Attempt]:
        rows = await self.query(f"SELECT * FROM attempt WHERE {where} ORDER BY sent_at", *args)
        return [
            Attempt(
                r["id"],
                r["call_id"],
                r["patient_id"],
                Slot(Doctor(r["doctor_id"], r["doctor_name"]), r["starts_at"], r["ends_at"]),
                r["sent_at"],
                Saved(r["state"]),
            )
            for r in rows
        ]

    async def add_task(self, call_id: str, at: datetime, text: str, attempt_id: str | None = None) -> None:
        await self._do(SAVE_TASK, attempt_id or call_id, call_id, text, at)
