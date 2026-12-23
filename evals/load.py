"""How many calls at once? Real WebRTC calls into the public copy, more of them each time, until it is too many.

The model and the speech services are stand-ins, so this measures our own part: sound in and out, noticing that
somebody has stopped talking, and everything between. The real services add their own time, about half a second.

On Linux our part gets one processor core for itself, like the small machines it is meant for.

    uv run python -m evals.load 1 2 4 8
"""

import asyncio
import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import httpx
import numpy as np

from evals.stack import wait_for
from evals.webcaller import RATE, WebCaller
from server.config import PG
from server.speech import share_kokoro
from tools.db import drop

PORT, MODEL, SPEECH = 3100, 8103, 8105
KEY = "a-key-for-the-load-test"
LOG = Path("reports/runs/load.log")
NTH = (
    "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth"
    " sixteenth seventeenth eighteenth nineteenth twentieth twenty-first twenty-second twenty-third twenty-fourth"
    " twenty-fifth twenty-sixth twenty-seventh twenty-eighth"
).split()
WISHES = [  # no two callers want the same one
    f"{day} at {hour} please."
    for day in ("Tuesday", "Wednesday", "Monday", "Thursday", "Friday")
    for hour in ("nine", "ten", "eleven", "two", "three", "four")
]
STUTTER = 0.1  # seconds between two pieces of sound that should be 0.02 apart


@dataclass
class Told:
    booked: bool = False
    replies: list[float] = field(
        default_factory=list
    )  # seconds from the caller's last sound to the agent's first
    gaps: int = 0
    why_not: str = ""


def speak(text: str) -> np.ndarray:
    """In a synthetic voice, without the silence at the ends, so that we know when it stopped."""
    share_kokoro()
    from pipecat.services.kokoro import tts

    folder = tts.KOKORO_CACHE_DIR
    voice = tts.Kokoro(str(folder / "kokoro-v1.0.onnx"), str(folder / "voices-v1.0.bin"))
    sound, rate = voice.create(text, voice="am_michael")
    loud = np.flatnonzero(np.abs(sound) > 0.02)
    sound = sound[loud[0] : loud[-1]]
    return (np.interp(np.arange(0, len(sound), rate / RATE), np.arange(len(sound)), sound) * 30000).astype(
        np.int16
    )


async def one_call(caller: WebCaller, says: list[np.ndarray]) -> Told:
    told = Told()

    async def turn(sound: np.ndarray, then: str) -> bool:
        """Say it, and wait until the agent has played its answer to the end."""
        await caller.quiet()
        await asyncio.sleep(caller.voice.say(sound))
        await caller.until(lambda: caller.voice.stopped_talking, 5)
        stopped, before = caller.voice.stopped_talking, len(caller.sound)

        def answered() -> float:
            return next((at - stopped for at, loud in caller.sound[before:] if loud), 0.0)

        if await caller.until(answered, 15):
            told.replies.append(answered())
        return await caller.until(lambda: then in caller.said, 15)

    reply = await caller.ring()
    if not reply.is_success:
        told.why_not = reply.text[:100]
        return told
    await caller.until(lambda: "greeting" in caller.said and caller.loud_seconds() > 8, 40)
    for sound, then in zip(says, ("need_preference", "options", "shall_i", "booked"), strict=True):
        if not await turn(sound, then):
            told.why_not = f"never came to {then!r}. The agent said: {', '.join(caller.said)}"
            break
    told.booked = await caller.until(lambda: "booked" in caller.heard, 20)
    times = [at for at, _ in caller.sound]
    told.gaps = sum(b - a > STUTTER for a, b in zip(times, times[1:], strict=False))
    await caller.hang_up()
    return told


async def script(caller: WebCaller, wish: str) -> list[np.ndarray]:
    """What this caller will say, in sound."""
    born = date.fromisoformat(caller.me["born"])
    who = f"Hi, this is {caller.me['name']}, born {born:%B} {NTH[born.day - 1]} {born.year}."
    return [
        await asyncio.to_thread(speak, text) for text in (who, wish, "The first one please.", "Yes please.")
    ]


class Copy:
    """The public copy, with stand-ins, on spare ports and a fresh database."""

    def __enter__(self) -> "Copy":
        LOG.parent.mkdir(parents=True, exist_ok=True)
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))  # `kill` cleans up as well as Ctrl-C does
        for name in ("frontdesk", "clinic"):
            drop(f"{PG}/{name}_load")
        self._log = open(LOG, "wb")
        env = os.environ | {
            "FRONTDESK_DB": f"{PG}/frontdesk_load", "CLINIC_DB": f"{PG}/clinic_load", "DATABASE_URL": PG,
            "GUEST_KEY": KEY, "OWNER_KEY": f"{KEY}-owner", "PORT": str(PORT),
            "OPENAI_BASE_URL": f"http://127.0.0.1:{MODEL}/v1", "OPENAI_MODEL": "careful", "OPENAI_API_KEY": "none",
            "SPEECH": "deepgram", "DEEPGRAM_API_KEY": "none", "DEEPGRAM_URL": f"ws://127.0.0.1:{SPEECH}",
            "MALLOC_ARENA_MAX": "2", "CALLS_AT_ONCE": "100", "CALLS_PER_HOUR": "1000", "DOLLARS_PER_DAY": "1000",
        }  # fmt: skip
        python = [sys.executable, "-m"]
        pin = shutil.which("taskset") and (os.cpu_count() or 1) > 1
        ours, theirs = (["taskset", "-c", "0"], ["taskset", "-c", "1"]) if pin else ([], [])
        if pin:
            os.sched_setaffinity(0, {1})  # type: ignore[attr-defined]
        quiet = ["--log-level", "warning"]
        commands = [
            theirs + python + ["uvicorn", "evals.stand_in:app", "--port", str(MODEL), *quiet],
            theirs + python + ["uvicorn", "evals.stand_in_speech:app", "--port", str(SPEECH), *quiet],
            ours + python + ["tools.serve"],
        ]
        self.running = [
            subprocess.Popen(c, env=env, stdout=self._log, stderr=self._log, start_new_session=True)
            for c in commands
        ]
        wait_for(f"http://127.0.0.1:{PORT}/health", 60)
        while httpx.get(f"http://127.0.0.1:{PORT}/health").status_code != 200:
            time.sleep(0.5)
        self.serve = self.running[-1]
        self.ours = family(self.serve.pid)
        return self

    def __exit__(self, *_: object) -> None:
        for process in reversed(self.running):
            process.terminate()
        for process in self.running:
            process.wait(60)

    def pid_of(self, what: str) -> int:
        return next(p for p in self.ours if what in Path(f"/proc/{p}/cmdline").read_text())


def family(pid: int) -> list[int]:
    out = subprocess.run(["ps", "-e", "-o", "pid=,ppid="], capture_output=True, text=True, check=True).stdout
    parents = [tuple(map(int, line.split())) for line in out.splitlines()]
    return [pid] + [child for child, parent in parents if parent == pid]


def cpu(pids: list[int]) -> float:
    """Seconds of processor time so far."""
    ticks = 0
    for pid in pids:
        parts = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        ticks += int(parts[11]) + int(parts[12])
    return ticks / os.sysconf("SC_CLK_TCK")


def memory(pids: list[int]) -> float:
    """MB, with what the processes share counted once."""
    lines = [
        line
        for pid in pids
        for line in Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines()
        if line.startswith("Pss:")
    ]
    return sum(int(line.split()[1]) for line in lines) / 1024


async def round_of(copy: Copy, n: int, wishes: list[str]) -> str:
    callers = [WebCaller(f"http://127.0.0.1:{PORT}/?key={KEY}") for _ in range(n)]
    says = []
    for caller, wish in zip(callers, wishes, strict=True):
        await caller.open()
        says.append(await script(caller, wish))
    linux, most, began = Path("/proc/self/stat").exists(), 0.0, time.monotonic()
    used = cpu(copy.ours) if linux else 0.0

    async def a_bit_later(i: int) -> Told:
        await asyncio.sleep(i * 0.7)  # nobody presses the button in the same instant
        return await one_call(callers[i], says[i])

    calls = [asyncio.create_task(a_bit_later(i)) for i in range(n)]
    while not all(call.done() for call in calls):
        most = max(most, memory(copy.ours) if linux else 0.0)
        await asyncio.sleep(1)
    busy = (cpu(copy.ours) - used) / (time.monotonic() - began) if linux else 0.0
    told = [await call for call in calls]
    for caller in callers:
        await caller.close()
    for t in told:
        if t.why_not:
            print(f"      {t.why_not}")
    replies = sorted(r for t in told for r in t.replies) or [0.0]
    half, slow = replies[len(replies) // 2], replies[min(len(replies) - 1, int(len(replies) * 0.95))]
    return (
        f"| {n} | {sum(t.booked for t in told)} of {n} | {half:.1f} s | {slow:.1f} s | {sum(t.gaps for t in told)} |"
        f" {busy:.0%} | {most:.0f} MB |"
    )


async def main(sizes: list[int]) -> int:
    print(
        "| Calls at once | Booked | Half of the replies within | 95 in 100 within | Stutters | One core | Memory |"
    )
    print("|---|---|---|---|---|---|---|")
    wishes = iter(WISHES)
    with Copy() as copy:
        for n in sizes:
            print(await round_of(copy, n, [next(wishes) for _ in range(n)]), flush=True)
            await asyncio.sleep(3)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main([int(arg) for arg in sys.argv[1:]] or [1, 2, 4, 8])))
