"""The bot's telephone line. Only the back office can ring it: it listens on this machine and nowhere else.

uvicorn server.line:app --port 7860

A stop is polite. It takes no new calls, lets the ones it has finish, and waits for bookings on their way.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from pipecat.runner.types import SmallWebRTCRunnerArguments
from pipecat.transports.smallwebrtc.connection import IceServer, SmallWebRTCConnection
from pydantic import BaseModel

from core.policy import LONGEST_CALL
from server.bot import Office, bot
from server.phone import quiet_logs

log = logging.getLogger("frontdesk.line")
calls: dict[str, asyncio.Task[None]] = {}


class Relay(BaseModel):
    urls: str | list[str]
    username: str | None = None
    credential: str | None = None


class Offer(BaseModel):
    """What a browser sends to start a call, with what the back office adds."""

    sdp: str
    type: str
    call_id: str
    relays: list[Relay] = []


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    quiet_logs()
    await Office.open()  # now, and not while the first caller waits
    yield
    if calls:
        log.info("stopping after %d calls have finished", len(calls))
        await asyncio.wait(calls.values(), timeout=LONGEST_CALL + 30)
    await Office.bookings.all_done(30)


app = FastAPI(title="The bot's line", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/")
async def on_the_line() -> list[str]:
    """The calls that are going on. After a crash this is empty, whatever the database still says."""
    return list(calls)


@app.post("/calls")
async def ring(offer: Offer) -> dict[str, Any]:
    relays = [IceServer(**relay.model_dump()) for relay in offer.relays]
    connection = SmallWebRTCConnection(
        relays, connection_timeout_secs=20
    )  # a browser that vanished while dialling
    await connection.initialize(offer.sdp, offer.type)
    call = asyncio.create_task(answer(connection, offer.call_id))
    calls[offer.call_id] = call
    call.add_done_callback(lambda _: calls.pop(offer.call_id, None))
    reply = connection.get_answer()
    assert reply  # there is one as soon as initialize is done
    return {"sdp": reply["sdp"], "type": reply["type"]}


async def answer(connection: SmallWebRTCConnection, call_id: str) -> None:
    try:
        # The desk has a time limit too, but it starts with "I am ready", and a visitor's program may never say that.
        async with asyncio.timeout(LONGEST_CALL + 60):
            await bot(SmallWebRTCRunnerArguments(webrtc_connection=connection, body={"call_id": call_id}))
    except Exception as problem:  # the back office finds the call that never ended, and tells somebody
        log.error("call %s broke: %s", call_id, type(problem).__name__)
        await connection.disconnect()
