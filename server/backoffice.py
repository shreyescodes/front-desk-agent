"""The back office: finds out what became of unsure bookings, keeps watch, and serves the page.

A separate process on purpose. If the voice bot dies in the middle of a booking, this one finishes the job, and the
page goes on showing what is true. It is also the only one that strangers can reach (server/door.py).
"""

import asyncio
import logging
import random
import uuid
from collections.abc import AsyncIterator, Awaitable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from core.clinic import ClinicDown, HttpClinic
from core.policy import LONGEST_CALL
from core.reconciler import Reconciler
from core.when import Clock
from server import alerts, config
from server.accounts import Accounts
from server.cost import AT_WORST, dollars
from server.dashboards import dashboards
from server.door import PAGE, Visitor, door, remember
from server.records import DAY, HOUR, Limits

log = logging.getLogger("frontdesk.backoffice")
clock = Clock()
store = Accounts(config.FRONTDESK_DB)
clinic = HttpClinic(config.CLINIC_URL, config.CLINIC_TIMEOUT)
http = httpx.AsyncClient(timeout=10)
limits = Limits(
    config.CALLS_AT_ONCE, config.CALLS_PER_HOUR, config.DOLLARS_PER_DAY, dollars(config.MODEL, AT_WORST, True) or 1.0
)  # fmt: skip
RESTARTING = "The agent is restarting. Try again in a minute."
FIRST = "Maria James Grace Daniel Emma David Laura Kevin Julia Peter".split()
LAST = "Lopez Carter Morgan Baker Foster Evans Davis Turner Hughes Collins".split()

work = asyncio.Event()  # somebody called, so there is something to look at
broken_on_purpose: set[int] = set()  # patients whose visitor has broken the clinic, to see what happens


async def keep_looking() -> None:
    reconciler = Reconciler(clinic, store, clock, config.CLINIC_TIMEOUT)
    forgot = datetime.min.replace(tzinfo=UTC)
    while True:
        try:
            await reconciler.look()
            await check_what_was_said()
            await alerts.look(store, clock.now(), config.DOLLARS_PER_DAY, broken_on_purpose)
            await alerts.send(store, http, config.ALERT_URL, clock.now())
            if clock.now() - forgot > HOUR:
                forgot = clock.now()
                await store.forget(forgot - timedelta(days=config.KEEP_DAYS))
            work.clear()  # before looking, or a call that comes in right now would be missed
            if config.REST and not await store.anything_open():
                await work.wait()
        except Exception:
            log.exception("a pass failed, trying again")
        await asyncio.sleep(config.RECONCILE_EVERY)


async def check_what_was_said() -> None:
    """The promise this whole thing is about, checked on every real call and not only in the tests."""
    for attempt in await store.told_but_not_checked():
        try:
            there = await clinic.has_booking(attempt.patient_id, attempt.slot)
        except ClinicDown:
            continue
        await store.checked(attempt.id, there, clock.now())


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    await store.start()
    looking = asyncio.create_task(keep_looking())
    yield
    looking.cancel()
    await store.close()


def who(request: Request) -> Visitor:
    visitor: Visitor = request.state.visitor
    return visitor


Who = Annotated[Visitor, Depends(who)]


async def owner(visitor: Who) -> Visitor:
    if not visitor.owner:
        raise HTTPException(403, "Only the owner of this demo can do that.")
    return visitor


api = APIRouter(prefix="/api")


# --- making a call -------------------------------------------------------------------------------


class Offer(BaseModel):
    sdp: str = Field(max_length=20_000)
    type: str = Field(max_length=10)


@api.get("/me")
async def me(request: Request, response: Response, visitor: Who) -> dict[str, Any]:
    if not visitor.patient_id:
        visitor = await new_patient(visitor)
        remember(response, visitor, request)
    return about(visitor)


@api.post("/me")
async def somebody_else(request: Request, response: Response, visitor: Who) -> dict[str, Any]:
    """Start again as another patient, for instance when the first one is waiting for a call back."""
    visitor = await new_patient(visitor)
    remember(response, visitor, request)
    return about(visitor)


def about(visitor: Visitor) -> dict[str, Any]:
    return {"owner": visitor.owner, "name": visitor.name, "born": visitor.born, "keep_days": config.KEEP_DAYS}


async def new_patient(visitor: Visitor) -> Visitor:
    # Not 1980 and not 2003: "nineteen eighty" and "two thousand three" are the years that get misheard.
    year = random.choice([year for year in range(1951, 2000) if year % 10])
    born = date(year, random.randint(1, 12), random.randint(1, 28))
    first, last = random.choice(FIRST), random.choice(LAST)
    who = {"first_name": first, "last_name": last, "born": born.isoformat()}
    made = await ask_clinic("POST", "/_patients", json=who)
    return replace(visitor, patient_id=made["id"], name=f"{first} {last}", born=born.isoformat())


async def ask_clinic(method: str, path: str, **kwargs: Any) -> Any:
    """The controls of the pretend clinic, which a real one does not have. core/clinic.py is for the rest."""
    try:
        reply = await http.request(method, config.CLINIC_URL + path, **kwargs)
        if reply.status_code in (404, 409, 422):  # it answered, and says what is wrong with the question
            raise HTTPException(reply.status_code, in_words(reply))
        reply.raise_for_status()
        return reply.json()
    except httpx.HTTPError:
        raise HTTPException(503, "The clinic's system is not running.") from None


def in_words(reply: httpx.Response) -> str:
    try:
        detail = reply.json()["detail"]
        return str(detail if isinstance(detail, str) else detail[0]["msg"]).removeprefix("Value error, ")
    except (ValueError, KeyError, IndexError, TypeError):
        return "The clinic's system did not accept that."


@api.get("/relays")
async def relays() -> list[dict[str, Any]]:
    """Where a call can go when the two ends cannot reach each other. The passwords last for one call."""
    if not config.TURN_KEY_ID:
        return []
    try:
        reply = await http.post(
            f"{config.TURN_API}/{config.TURN_KEY_ID}/credentials/generate-ice-servers",
            headers={"Authorization": f"Bearer {config.TURN_KEY_TOKEN}"},
            json={"ttl": LONGEST_CALL + 300},
        )
        reply.raise_for_status()
        return list(reply.json()["iceServers"])
    except (httpx.HTTPError, ValueError, KeyError) as problem:
        text = f"The relay service did not answer ({type(problem).__name__}). Calls will have no sound."
        await store.alert(f"relay:{clock.now():%Y-%m-%d %H}", text, clock.now())
        return []


@api.post("/calls")
async def ring(offer: Offer, visitor: Who) -> dict[str, Any]:
    call_id = str(uuid.uuid4())
    try:
        on_the_line = (await http.get(f"{config.BOT_URL}/")).raise_for_status().json()
    except httpx.HTTPError:
        raise HTTPException(503, RESTARTING) from None
    if why_not := await store.admit(call_id, visitor.id, visitor.owner, clock.now(), limits, on_the_line):
        raise HTTPException(429, why_not)
    work.set()
    ask = offer.model_dump() | {"call_id": call_id, "relays": await relays()}
    try:
        reply = await http.post(f"{config.BOT_URL}/calls", json=ask)
        reply.raise_for_status()
        return dict(reply.json()) | {"call": call_id}
    except httpx.HTTPError as problem:
        log.error("the bot did not take a call: %s", type(problem).__name__)
        await store.never_rang(call_id)
        raise HTTPException(503, RESTARTING) from None


# --- what the page shows -------------------------------------------------------------------------


@api.get("/calls")
async def calls(visitor: Who) -> list[dict[str, Any]]:
    return await store.calls(visitor.id, visitor.owner)


@api.get("/calls/{call_id}")
async def call(call_id: str, visitor: Who) -> dict[str, Any]:
    found = await whole_call(call_id, visitor.id, visitor.owner)
    if not found:
        raise HTTPException(404)
    return found


async def whole_call(call_id: str, visitor: str, owner: bool) -> dict[str, Any] | None:
    """One call as the page shows it: what was said, what was asked of the clinic, and what it holds now."""
    found = await store.call(call_id, visitor, owner)
    if not found:
        return None
    attempts = await store.query("SELECT * FROM attempt WHERE call_id = %s ORDER BY sent_at", call_id)
    return found | {
        "events": await store.query(
            "SELECT id, at, kind, data FROM call_event WHERE call_id = %s ORDER BY id", call_id
        ),
        "attempts": [a | {"clinic_has": await clinic_has(a)} for a in attempts],
        "tasks": await store.query(
            "SELECT * FROM staff_task WHERE call_id = %s ORDER BY updated_at", call_id
        ),
    }


async def clinic_has(attempt: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Asked fresh every time, over HTTP, like everyone else. None means it did not answer."""
    try:
        return list(await clinic.appointments(attempt["patient_id"]))
    except ClinicDown:
        return None


@api.put("/calls/{call_id}/shown")
async def show(call_id: str, on: bool, _: Annotated[Visitor, Depends(owner)]) -> None:
    await store.show(call_id, on)


@api.post("/tasks/{task_id}/done")
async def done(task_id: str, seen: datetime, visitor: Who) -> None:
    if not await store.job_of(task_id, visitor.id, visitor.owner):
        raise HTTPException(404)
    if not await store.done(task_id, seen, clock.now()):
        raise HTTPException(409, "This job has changed since you read it.")
    work.set()


class Fault(BaseModel):
    """How the clinic misbehaves, for this visitor's patient and nobody else."""

    fault: str = "none"
    late_by: float = Field(7.0, ge=0, le=30)
    down: bool = False


@api.get("/clinic")
async def get_fault(visitor: Who) -> dict[str, Any]:
    return dict(await ask_clinic("GET", "/_switches", params={"patient_id": visitor.patient_id}))


@api.put("/clinic")
async def set_fault(fault: Fault, visitor: Who) -> dict[str, Any]:
    if not visitor.patient_id:
        raise HTTPException(409, "Ask who you are first.")
    if fault.down or fault.fault != "none":
        broken_on_purpose.add(visitor.patient_id)
    return dict(
        await ask_clinic("PUT", "/_switches", json=fault.model_dump() | {"patient_id": visitor.patient_id})
    )


@api.get("/numbers")
async def numbers() -> dict[str, Any]:
    return await store.numbers(clock.now() - 7 * DAY)


# --- the outside ---------------------------------------------------------------------------------

app = FastAPI(title="Back office", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.middleware("http")(door)


@app.get("/health")
async def health() -> JSONResponse:
    """For the host, and for whoever watches from outside. A clinic that is down is not ours to restart."""

    async def answers(question: Awaitable[Any]) -> bool:
        try:
            async with asyncio.timeout(3):
                await question
            return True
        except Exception:
            return False

    async def bot() -> None:
        (await http.get(f"{config.BOT_URL}/")).raise_for_status()

    database, agent, clinics = await asyncio.gather(
        answers(store.query("SELECT 1")), answers(bot()), answers(clinic.doctors())
    )
    said = {"database": database, "agent": agent, "clinic": clinics}
    return JSONResponse(said, 200 if database and agent else 503)


app.include_router(api)
app.include_router(dashboards(store, clinic, clock, whole_call, ask_clinic, work.set))
if PAGE.exists():  # `make setup` builds it
    app.mount("/", StaticFiles(directory=PAGE, html=True))
