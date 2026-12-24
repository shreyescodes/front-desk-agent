"""Run many hostile days on every core and say what went wrong, and how much of the dangerous part was reached.

uv run python -m tools.fuzz 100000
uv run python -m tools.fuzz --seed 474      # replay one day
"""

import asyncio
import logging
import os
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

from tests.world import one_day

CHUNK = 500


def some_days(first: int) -> tuple[Counter[str], dict[str, int], Counter[str]]:
    logging.disable(logging.CRITICAL)
    return asyncio.run(_some_days(first))


async def _some_days(first: int) -> tuple[Counter[str], dict[str, int], Counter[str]]:
    wrong: Counter[str] = Counter()
    seeds: dict[str, int] = {}
    seen: Counter[str] = Counter()
    for seed in range(first, first + CHUNK):
        world = await one_day(seed)
        wrong += world.wrong
        for problem in world.wrong:
            seeds.setdefault(problem, seed)
        seen["calls"] += len(world.calls)
        seen["bookings sent"] += len(world.store.attempts)
        seen["clinic went silent or failed"] += world.clinic.trouble
        seen["committed after we gave up waiting"] += world.clinic.late
        seen["bot crashed"] += world.crashes
        seen["new patients registered"] += sum(truth.agreed for _, truth in world.calls)
        for _, truth in world.calls:
            keys = Counter(line.key for line in truth.spoken)
            seen["caller told 'booked'"] += keys["booked"] > 0
            seen["caller told 'not confirmed'"] += keys["unconfirmed"] > 0
    return wrong, seeds, seen


def run(days: int) -> tuple[Counter[str], dict[str, int], Counter[str]]:
    wrong: Counter[str] = Counter()
    seeds: dict[str, int] = {}
    seen: Counter[str] = Counter()
    with ProcessPoolExecutor(os.cpu_count()) as pool:
        for w, s, n in pool.map(some_days, range(0, days, CHUNK)):
            wrong += w
            seen += n
            for problem, seed in s.items():
                seeds.setdefault(problem, seed)
    return wrong, seeds, seen


def main() -> int:
    if "--seed" in sys.argv:
        world = asyncio.run(one_day(int(sys.argv[-1])))
        print(dict(world.wrong) or "nothing went wrong")
        return bool(world.wrong)
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 20_000
    start = time.time()
    wrong, seeds, seen = run(days)
    print(f"{days:,} hostile days in {time.time() - start:.0f} s")
    for what, n in seen.items():
        print(f"  {n:>9,}  {what}")
    for problem, n in wrong.items():
        print(f"  WRONG {n}x: {problem} (first seed {seeds[problem]})")
    print("  no rule was broken" if not wrong else "")
    return bool(wrong)


if __name__ == "__main__":
    sys.exit(main())
