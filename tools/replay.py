"""Turn a call that went wrong into a test that plays the caller's real voice.

    uv run python -m tools.replay cut CALL_ID NAME     cut the caller's side of a recording into turns
    uv run python -m tools.replay run NAME [TIMES]     play them to the bot, 20 times unless told otherwise

`cut` writes evals/replays/NAME/. Open want.yaml in there and write down what should have happened. Then run
it before the fix and after. The clinic starts empty, with the switches in want.yaml. A recording is
somebody's voice: commit a replay only if they said you may.
"""

import asyncio
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import yaml

from evals.caller import Clip, Tape
from evals.stack import NO_MODEL, Stack
from tools import sound

RECORDINGS, REPLAYS = Path(os.getenv("RECORDINGS", "recordings")), Path("evals/replays")
BACKOFFICE = "http://127.0.0.1:3000/api"
WANT = """\
# What should have happened. `replay run` checks this against the records after every call.
from_call: {call_id}
clinic: {{fault: none}}   # switches to set before the call, for example {{fault: hangs}}
outcome: booked         # booked, unconfirmed, handed_off, left, or where the call was when it ended
appointments: 1         # in the clinic's own records
must_say: []            # lines from core/lines.py that the caller must hear, for example [taken]
must_not_say: []        # and lines they must not hear, for example [goodbye]
# wait: seconds of silence before they spoke. over: seconds into the agent's line, if they talked over it.
turns:
"""


def turns_in(tape: sound.Samples, rate: int) -> list[dict[str, Any]]:
    """The caller's turns, pauses and all. A new turn starts when the agent has said something in between."""
    caller, agent = sound.speech(tape[:, 0], rate), sound.speech(tape[:, 1], rate)
    turns: list[dict[str, Any]] = []
    for start, end in caller:
        if turns and not any(turns[-1]["end"] < a <= start for a, _ in agent):
            turns[-1]["end"] = end  # they only paused
            continue
        over = next(((start - a) / rate for a, b in agent if a < start < b), None)
        before = max((b for _, b in agent if b <= start), default=start)
        turns.append({"start": start, "end": end, "wait": min((start - before) / rate, 5.0), "over": over})
    return turns


def cut(call_id: str, name: str) -> None:
    tape, rate = sound.read(RECORDINGS / call_id / "whole-call.wav")
    folder = REPLAYS / name
    folder.mkdir(parents=True, exist_ok=True)
    text = WANT.format(call_id=call_id)
    edge = rate // 5
    for n, turn in enumerate(turns_in(tape, rate), 1):
        clip = tape[max(0, turn["start"] - edge) : turn["end"] + edge, 0]
        sound.write(folder / f"turn-{n}.wav", clip, rate)
        when = f"over: {turn['over']:.2f}" if turn["over"] is not None else f"wait: {turn['wait']:.2f}"
        text += f"  - {{audio: turn-{n}.wav, {when}}}  # {len(clip) / rate:.1f} s\n"
    (folder / "want.yaml").write_text(text)
    try:
        events = httpx.get(f"{BACKOFFICE}/calls/{call_id}", timeout=2).json()["events"]
        print("  The bot heard:")
        for event in events:
            if event["kind"] == "caller":
                print(f"    {event['data']['words']}")
    except (httpx.HTTPError, KeyError):
        print("  (The back office is not running, so the transcript is not shown.)")
    print(f"  Wrote {folder}/. Listen to the turns, then say what should have happened in want.yaml.")


async def play(stack: Stack, folder: Path, want: dict[str, Any]) -> list[str]:
    stack.clinic.post("/_reset")
    stack.forget()
    stack.clinic.put("/_switches", json=want["clinic"])
    clips = []
    for turn in want["turns"]:
        samples, rate = sound.read(folder / turn["audio"])
        clips.append(Clip(sound.at_16k(samples[:, 0], rate), turn.get("wait", 0.5), turn.get("over")))
    tape = Tape(clips)
    await tape.call()
    await asyncio.sleep(1)  # the bot writes the end of the call after the line is dead
    call = stack.backoffice.get(f"/calls/{tape.call_id}").json()
    patient = next((a["patient_id"] for a in call["attempts"]), 0)
    problems = []
    if call["outcome"] != want["outcome"]:
        problems.append(f"ended as {call['outcome']}")
    if any(NO_MODEL in task["text"] for task in call["tasks"]):
        problems.append(f"{NO_MODEL}, see reports/runs/bot.log")
    if (n := len(stack.appointments(patient))) != want["appointments"]:
        problems.append(f"{n} appointments")
    problems += [f"never said {line}" for line in want["must_say"] if line not in tape.log]
    problems += [f"said {line}" for line in want["must_not_say"] if line in tape.log]
    return problems


async def run(name: str, times: int, model: str | None) -> int:
    folder, held = REPLAYS / name, 0
    want = yaml.safe_load((folder / "want.yaml").read_text())
    with Stack(model, speech="") as stack:
        for n in range(times):
            problems = await play(stack, folder, want)
            held += not problems
            print(f"  {n + 1:>3}  {'; '.join(problems) or 'as it should be'}", flush=True)
    commit = subprocess.run(["git", "describe", "--always", "--dirty"], capture_output=True, text=True).stdout.strip()  # fmt: skip
    line = f"{datetime.now():%Y-%m-%d %H:%M}  {commit or 'no commit'}  {model or 'real model'}: {held} of {times}"
    print(f"  {line}")
    with open(folder / "results.txt", "a") as file:
        file.write(line + "\n")
    return times - held


def main() -> int:
    match [a for a in sys.argv[1:] if not a.startswith("--")]:
        case ["cut", call_id, name]:
            cut(call_id, name)
            return 0
        case ["run", name, *times]:
            model = "careful" if "--stand-in" in sys.argv else None
            return asyncio.run(run(name, int(times[0]) if times else 20, model))
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
