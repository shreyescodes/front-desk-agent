"""Tells somebody when something is wrong, before a caller does.

One thing that went wrong is one message. It is written down first and sent after, so a webhook that is away, or
a restart, delays it and does not lose it.
"""

import logging
from collections.abc import Collection
from datetime import datetime, timedelta

import httpx

from core.booking import describe
from server.records import DAY, Records

log = logging.getLogger("frontdesk.alerts")
TOO_LONG = timedelta(minutes=3)  # for a booking to stay unsettled: the clinic's system is probably down


async def look(store: Records, now: datetime, limit: float, broken_on_purpose: Collection[int]) -> None:
    """broken_on_purpose: patients whose clinic a visitor has just broken, to see what happens."""
    found: list[tuple[str, str]] = []
    for row in await store.query("SELECT id, call_id FROM attempt WHERE agrees IS FALSE"):
        found.append((f"lie:{row['id']}", f"A caller was told they are booked and the clinic has nothing. Call {row['call_id']}."))  # fmt: skip
    for row in await store.query(
        "SELECT id FROM call WHERE outcome = 'broke_off' AND started_at > %s", now - DAY
    ):
        found.append((f"broke_off:{row['id']}", f"The line went dead in the middle of call {row['id']}."))
    for attempt in await store.unresolved():
        if now - attempt.sent_at > TOO_LONG and attempt.patient_id not in broken_on_purpose:
            text = f"The clinic has not settled a booking for 3 minutes: {describe(attempt)}. Is its system down?"
            found.append((f"unsettled:{attempt.id}", text))
    trouble = await store.query(
        "SELECT data->>'service' AS service, to_char(at, 'YYYY-MM-DD HH24') AS hour, count(DISTINCT call_id) AS calls"
        " FROM call_event WHERE kind = 'trouble' AND at > %s GROUP BY 1, 2",
        now - timedelta(hours=2),
    )
    for row in trouble:
        text = f"{row['service']} returned errors. Check its key, its credit and its status page."
        found.append((f"trouble:{row['service']}:{row['hour']}", text))
    [today] = await store.query(
        "SELECT coalesce(sum(cost_usd), 0)::float AS dollars FROM call WHERE started_at > %s", now - DAY
    )
    if today["dollars"] > 0.8 * limit:
        text = f"${today['dollars']:.2f} of ${limit:.2f} spent in 24 hours. Calls stop at the limit."
        found.append((f"money:{now:%Y-%m-%d}", text))
    for key, text in found:
        if await store.alert(key, text, now):
            log.error("ALERT %s", text)


async def send(store: Records, http: httpx.AsyncClient, url: str, now: datetime) -> None:
    for alert in await store.unsent():
        if url:
            words = "content" if "discord" in url else "text"  # Slack and most others say text
            try:
                (await http.post(url, json={words: f"frontdesk-agent: {alert['text']}"})).raise_for_status()
            except httpx.HTTPError as problem:
                log.warning("could not send an alert, trying again: %s", type(problem).__name__)
                return
        await store.sent(alert["key"], now)
