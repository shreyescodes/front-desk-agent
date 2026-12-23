"""Is a running copy all right? Rings it once, as a visitor would, and says what came back. Run it after a deploy.

    uv run python -m tools.check "https://your-copy.up.railway.app/?key=THE-GUEST-KEY"

It makes one short call, so with the real model and voice it costs about a cent.
"""

import asyncio
import sys
import time

import httpx

from evals.webcaller import WebCaller

GREETING = 5.0  # seconds. It is longer than this, and less means that sound is getting lost


async def check(link: str, silent: bool) -> bool:
    """silent: the copy runs with SPEECH=silent, so there is nothing to hear."""
    ok = True

    def say(right: bool, what: str) -> None:
        nonlocal ok
        ok = ok and right
        print(f"  {'ok  ' if right else 'FAIL'}  {what}", flush=True)

    caller = WebCaller(link)
    health = await caller.http.get("/health")
    say(health.status_code == 200 and all(health.json().values()), f"health: {health.text}")
    if caller.key:
        async with httpx.AsyncClient(base_url=caller.http.base_url) as stranger:
            codes = [(await stranger.get(path)).status_code for path in ("/", "/api/calls", "/?key=wrong")]
        say(codes == [401] * 3, f"without the key: {codes}")
    try:
        await caller.open()
        say(bool(caller.me["name"]), f"with it: you are {caller.me['name']}, born {caller.me['born']}")
        began = time.monotonic()
        reply = await caller.ring()
        if not reply.is_success:
            say(False, f"it did not take the call: {reply.status_code} {reply.text[:200]}")
            return ok
        connected = await caller.until(lambda: caller.connected, 20)
        say(connected, f"the line is open after {time.monotonic() - began:.1f} s")
        say(await caller.until(lambda: "greeting" in caller.said, 10), "it answered")
        if not silent:
            await caller.until(lambda: caller.loud_seconds() > GREETING, 15)
            say(
                caller.loud_seconds() > GREETING,
                f"heard {caller.loud_seconds():.1f} seconds of the greeting",
            )
        await caller.hang_up()
        for _ in range(40):
            await asyncio.sleep(0.5)
            call = (await caller.http.get(f"/api/calls/{caller.call_id}")).json()
            if call.get("ended_at") and call.get("cost_usd") is not None:
                break
        cost = call.get("cost_usd")
        say(bool(call.get("ended_at")), "the call was written down, and it ended")
        say(cost is not None, f"it cost ${cost}")
    finally:
        await caller.close()
    return ok


if __name__ == "__main__":
    links = [arg for arg in sys.argv[1:] if not arg.startswith("--")]
    if len(links) != 1:
        sys.exit(__doc__)
    sys.exit(0 if asyncio.run(check(links[0], "--silent" in sys.argv)) else 1)
