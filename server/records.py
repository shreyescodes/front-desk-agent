"""Our own database again, with the questions that only a copy on the internet asks.

core/store.py holds what a booking needs, and the simulation has a second version of it. Nothing here can change
what a caller is told, so nothing here needs one.
"""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from core.store import Attempt, PgStore

DAY, HOUR = timedelta(days=1), timedelta(hours=1)
OWNER = "owner"  # the visitor of every call the owner makes, from any of their machines
# Lets a visitor see their own calls, and the ones that the owner chose to show.
MAY_SEE = "(%s OR visitor = %s OR shown)"


@dataclass(frozen=True)
class Limits:
    at_once: int
    per_hour: int  # for one visitor
    dollars_per_day: float
    at_worst: float  # dollars, for a call whose cost is not known yet


class Records(PgStore):
    # --- who may call ---

    async def admit(
        self, call_id: str, visitor: str, owner: bool, now: datetime, limits: Limits, on_the_line: list[str]
    ) -> str:
        """Writes the call down and returns "", or says why not. Two people who press at once are counted in turn.

        on_the_line: the calls that the bot says it has. A call of the last seconds may not be among them yet."""
        async with self._db() as db:
            await db.execute("SELECT pg_advisory_xact_lock(3)")
            counted: Any = await (
                await db.execute(
                    "SELECT count(*) FILTER (WHERE ended_at IS NULL AND (id = ANY(%(line)s) OR started_at > %(new)s)) AS now,"
                    " count(*) FILTER (WHERE visitor = %(visitor)s AND started_at > %(hour)s) AS mine,"
                    " coalesce(sum(coalesce(cost_usd, %(worst)s)), 0) AS dollars"
                    " FROM call WHERE started_at > %(day)s",
                    {
                        "line": on_the_line, "new": now - timedelta(seconds=20), "hour": now - HOUR, "day": now - DAY,
                        "visitor": visitor, "worst": limits.at_worst,
                    },
                )
            ).fetchone()  # fmt: skip
            if counted["now"] >= limits.at_once:
                return "The agent is on other calls right now. Try again in a few minutes."
            if float(counted["dollars"]) + limits.at_worst > limits.dollars_per_day:
                return "Today's calls are used up. This demo has a daily limit on what it may cost."
            if not owner and counted["mine"] >= limits.per_hour:
                return f"That was {limits.per_hour} calls in an hour. Try again later."
            await db.execute(
                "INSERT INTO call (id, started_at, visitor) VALUES (%s, %s, %s)", (call_id, now, visitor)
            )
            return ""

    async def never_rang(self, call_id: str) -> None:
        await self._do("DELETE FROM call WHERE id = %s", call_id)

    async def spent(self, call_id: str, used: dict[str, Any], dollars: float | None) -> None:
        await self._do(
            "UPDATE call SET used = %s, cost_usd = %s WHERE id = %s", json.dumps(used), dollars, call_id
        )

    # --- what the page shows ---

    async def calls(self, visitor: str, owner: bool) -> list[dict[str, Any]]:
        return await self.query(
            "SELECT c.id, c.started_at, c.ended_at, c.outcome, c.shown, c.visitor = %s AS mine, a.state AS attempt"
            " FROM call c LEFT JOIN LATERAL"
            " (SELECT state FROM attempt WHERE call_id = c.id ORDER BY sent_at DESC LIMIT 1) a ON true"
            f" WHERE {MAY_SEE} ORDER BY c.started_at DESC LIMIT 50",
            visitor, owner, visitor,
        )  # fmt: skip

    async def call(self, call_id: str, visitor: str, owner: bool) -> dict[str, Any] | None:
        found = await self.query(
            "SELECT id, started_at, ended_at, outcome, shown, cost_usd::float, visitor = %s AS mine"
            f" FROM call WHERE id = %s AND {MAY_SEE}",
            visitor, call_id, owner, visitor,
        )  # fmt: skip
        return found[0] if found else None

    async def job_of(self, task_id: str, visitor: str, owner: bool) -> bool:
        """May they say that this job is done? Only the owner, and whoever made the call."""
        return bool(
            await self.query(
                "SELECT 1 FROM staff_task t JOIN call c ON c.id = t.call_id WHERE t.id = %s AND (%s OR c.visitor = %s)",
                task_id, owner, visitor,
            )
        )  # fmt: skip

    async def show(self, call_id: str, shown: bool) -> None:
        await self._do("UPDATE call SET shown = %s WHERE id = %s", shown, call_id)

    async def numbers(self, since: datetime) -> dict[str, Any]:
        [calls] = await self.query(
            "SELECT count(*) AS calls, avg(cost_usd)::float AS dollars,"
            " count(*) FILTER (WHERE outcome = 'handed_off') AS handed_off,"
            " count(*) FILTER (WHERE outcome = 'broke_off') AS broke_off"
            " FROM call WHERE started_at > %s AND ended_at IS NOT NULL",
            since,
        )
        [bookings] = await self.query(
            "SELECT count(*) FILTER (WHERE state = 'BOOKED') AS booked, count(*) FILTER (WHERE agrees) AS agreed,"
            " count(*) FILTER (WHERE NOT agrees) AS lies FROM attempt WHERE sent_at > %s",
            since,
        )
        [replies] = await self.query(
            "SELECT count(*) AS replies,"
            " percentile_cont(0.5) WITHIN GROUP (ORDER BY (data->>'seconds')::float) AS half,"
            " percentile_cont(0.95) WITHIN GROUP (ORDER BY (data->>'seconds')::float) AS most"
            " FROM call_event WHERE kind = 'latency' AND at > %s",
            since,
        )
        return calls | bookings | replies

    # --- keeping watch ---

    async def told_but_not_checked(self) -> list[Attempt]:
        return await self._attempts("told_at IS NOT NULL AND checked_at IS NULL AND state = 'BOOKED'")

    async def checked(self, attempt_id: str, agrees: bool, now: datetime) -> None:
        await self._do(
            "UPDATE attempt SET agrees = %s, checked_at = %s WHERE id = %s", agrees, now, attempt_id
        )

    async def alert(self, key: str, text: str, now: datetime) -> bool:
        """False if somebody has been told about this already."""
        sql = "INSERT INTO alert (key, at, text) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING"
        return await self._do(sql, key, now, text) == 1

    async def unsent(self) -> list[dict[str, Any]]:
        return await self.query("SELECT key, text FROM alert WHERE sent_at IS NULL ORDER BY at LIMIT 20")

    async def sent(self, key: str, now: datetime) -> None:
        await self._do("UPDATE alert SET sent_at = %s WHERE key = %s", now, key)

    async def anything_open(self) -> bool:
        """Is there a reason to look again soon?"""
        [row] = await self.query(
            "SELECT EXISTS (SELECT 1 FROM call WHERE ended_at IS NULL)"
            " OR EXISTS (SELECT 1 FROM attempt a WHERE state IN ('SENT', 'UNKNOWN')"
            "  OR (state = 'BOOKED' AND told_at IS NOT NULL AND checked_at IS NULL)"
            "  OR (state = 'BOOKED' AND told_at IS NULL AND NOT EXISTS (SELECT 1 FROM staff_task WHERE id = a.id)))"
            " OR EXISTS (SELECT 1 FROM alert WHERE sent_at IS NULL) AS open"
        )
        return bool(row["open"])

    async def forget(self, before: datetime) -> int:
        """What visitors said is not ours to keep. That they called, how it ended and what it cost stays.

        The owner's own calls stay whole, and so do the ones made straight to the bot by the evals."""
        return await self._do(  # fmt: skip
            "DELETE FROM call_event e USING call c WHERE c.id = e.call_id AND e.kind <> 'latency'"
            " AND c.visitor <> %s AND NOT c.shown AND c.started_at < %s",
            OWNER,
            before,
        )
