"""The two moments when a public copy could let a caller down: the bot dies, and a new version goes out.

Real calls over WebRTC into tools/serve.py, with stand-ins for the model and the speech. No keys. Two minutes.

    uv run python -m evals.public
"""

import asyncio
import os
import signal
import sys
import time

from evals.load import KEY, PORT, Copy, one_call, script
from evals.webcaller import WebCaller

LINK = f"http://127.0.0.1:{PORT}/?key={KEY}"


async def caller_with(wish: str, fault: dict[str, object] | None = None) -> tuple[WebCaller, list[object]]:
    caller = WebCaller(LINK)
    await caller.open()
    if fault:
        (await caller.http.put("/api/clinic", json=fault)).raise_for_status()
    return caller, await script(caller, wish)


async def the_bot_dies() -> list[str]:
    """kill -9 while the clinic is working on a booking. The caller hears nothing more, so a person has to call."""
    problems = []
    with Copy() as copy:
        caller, says = await caller_with("Tuesday at ten please.", {"fault": "slow", "late_by": 4})
        call = asyncio.create_task(one_call(caller, says))
        if not await caller.until(lambda: "sending" in caller.said, 90):
            return ["the call never got to a booking"]
        await asyncio.sleep(3)  # second thoughts are over, and the request is on its way
        os.kill(copy.pid_of("server.line"), signal.SIGKILL)
        killed = time.monotonic()
        call.cancel()
        other, says = await caller_with("Wednesday at two please.")
        while (
            reply := await other.http.get("/health")
        ).status_code != 200 and time.monotonic() - killed < 60:
            await asyncio.sleep(0.2)
        print(f"        it was back after {time.monotonic() - killed:.0f} seconds")
        if reply.status_code != 200 or not (await one_call(other, says)).booked:
            problems.append("the next caller could not book")
        for _ in range(60):  # an attempt is left alone for a minute, in case the bot is only slow
            trace = (await caller.http.get(f"/api/calls/{caller.call_id}")).json()
            if trace["tasks"]:
                break
            await asyncio.sleep(2)
        if [a["state"] for a in trace["attempts"]] != ["BOOKED"] or not trace["attempts"][0]["clinic_has"]:
            problems.append(f"nobody found out what became of the booking: {trace['attempts']}")
        if not any("IS booked" in task["text"] for task in trace["tasks"]):
            problems.append(f"the front desk was not told: {trace['tasks']}")
        await caller.close()
        await other.close()
    return problems


async def a_new_version_goes_out() -> list[str]:
    """The host asks us to stop in the middle of a call. That caller still gets their booking."""
    problems = []
    with Copy() as copy:
        caller, says = await caller_with("Tuesday at ten please.")
        late, _ = await caller_with("Wednesday at two please.")
        call = asyncio.create_task(one_call(caller, says))
        if not await caller.until(lambda: "need_preference" in caller.said, 60):
            return ["the call never got going"]
        copy.serve.send_signal(signal.SIGTERM)
        await asyncio.sleep(1)
        refused = await late.ring()
        if refused.status_code != 503:
            problems.append(f"a new call was taken while stopping: {refused.status_code}")
        if not (await call).booked:
            problems.append("the caller was cut off")
        code = await asyncio.to_thread(copy.serve.wait, 30)
        if code != 0:
            problems.append(f"it stopped with code {code}")
        await caller.close()
        await late.close()
    return problems


async def main() -> int:
    failed = 0
    for what, check in (
        ("The bot is killed in the middle of a booking", the_bot_dies),
        ("A new version goes out in the middle of a call", a_new_version_goes_out),
    ):
        problems = await check()
        failed += bool(problems)
        print(
            f"  {'FAIL' if problems else 'ok  '}  {what}", *problems, sep="\n          " if problems else " "
        )
    return failed


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
