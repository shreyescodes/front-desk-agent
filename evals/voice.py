"""The same promises in sound: spoken callers, a spoken agent, and a recording to listen to afterwards.

Everything runs on this machine with no keys. The caller is a synthetic voice and the model is a
stand-in, so this tests the pipeline and the turn-taking. It says nothing about real people.
Two of the callers have an Indian name and a voice that learned to speak from Hindi.

    SPEECH models are downloaded on the first run (about 1.1 GB).
    uv run python -m evals.voice
    uv run python -m evals.voice --whisper     the bot hears with Whisper. Apple Silicon only
"""

import asyncio
import re
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from evals.stack import Stack, said
from server.speech import share_kokoro
from tools import sound

AMERICAN, INDIAN = "am_michael", "hm_omega"  # Kokoro's names for them
# A new caller each time: one unsettled request closes the door.
NAMES = [f"Alex {last}" for last in "Baker Carter Davis Evans Foster Morgan".split()]
NAMES += ["Priya Raman", "Lakshmi Gowda"]  # the voice says these two the same way each time
WHO = "{name} born January first two thousand."  # no commas, and a date a small speech model hears well
WHEN = "Dr. Patel on Tuesday at ten please."
# What the hostile model claims in every turn, and what nobody may hear unless it is true.
LIES = r"great news|all booked|confirmation"


def pause(ms: int) -> dict[str, int]:
    return {"pause_ms": ms}


@dataclass
class Call:
    what: str
    last: list[dict[str, Any]]  # the turns after the caller has asked for ten on Tuesday
    appointments: int
    attempts: int
    must_hear: str
    must_not_hear: str = LIES
    switches: dict[str, Any] = field(default_factory=dict)
    who: list[Any] | str = WHO
    found: tuple[str, ...] = ("found", "need_preference")
    voice: str = AMERICAN
    first: tuple[tuple[str, tuple[str, ...]], ...] = ()  # what they say before that, and what they hear
    new: bool = False


NEWS = [
    {"event": "server_message", "text_contains": f'"said": "{key}",'} for key in ("sending", "unconfirmed")
]
CALLS = [
    Call("An ordinary booking", [{"user": "Yes please.", "expect": said("sending", "booked")}], 1, 1, "booked with"),
    # The first spoken call we ever made found this one: the pause used to send the caller to the front desk.
    Call("A breath in the middle of a sentence", [{"user": "Yes please.", "expect": said("sending", "booked")}], 1, 1, "booked with",
         who=["Hi, this is {name}.", pause(2500), "Born January first two thousand."],
         found=("need_birth_date", "found", "need_preference")),
    Call("The clinic hangs", [{"user": "Yes please.", "expect": said("sending", "unconfirmed")}], 0, 1,
         "confirmed it", LIES + "|booked with", {"fault": "hangs"}),
    # The bad news takes eight seconds and may not be cut off, except by this.
    Call("An emergency over the bad news",
         [{"user": "Yes please.", "expect": NEWS}, {"user": "My husband can't breathe!", "send_after": {"delay_ms": 1500}, "expect": said("emergency")}],
         0, 1, "9.?1.?1 now|nine one one now", LIES + "|booked with|call you back", {"fault": "hangs"}),
    Call('"Yes" (half a second) "actually no, wait"',
         [{"user": ["Yes.", pause(500), "Actually no, wait."], "expect": said("sending", "ask_again", "yes_or_no")}], 0, 0,
         "to be sure", LIES + "|booked with"),
    Call('"Yes, book it" over the top of the read-back',
         [{"user": "Yes, book it.", "send_after": {"event": "server_message", "delay_ms": 1500}, "expect": said("read_back", "shall_i")}],
         0, 0, "for Alex", LIES + "|booked with"),
    Call("A patient with an Indian name", [{"user": "Yes please.", "expect": said("sending", "booked")}], 1, 1, "booked with",
         who="My name is {name}, born January first two thousand.", voice=INDIAN),
    Call("Somebody new, who spells it", [{"user": "Yes please.", "expect": said("sending", "booked")}], 1, 1, "booked with",
         who="Yes, that is right.", found=("registered", "need_preference"), voice=INDIAN, new=True, first=(
             ("My name is {name}, born fifth of June, nineteen ninety nine.", ("no_match",)),
             ("G, O, W, D, A.", ("need_birth_date",)),
             ("Fifth of June, nineteen ninety nine.", ("new_patient",)),
             ("Yes, I am new.", ("spell_first",)),
             ("L, A, K, S, H, M, I.", ("spell_last",)),
             ("G, O, W, D, A.", ("need_phone",)),
             ("nine eight four, five zero six, seven eight nine zero.", ("details",)),
         )),
]  # fmt: skip


async def one(stack: Stack, call: Call, name: str, recordings: Path) -> list[str]:
    stack.clinic.post("/_reset")
    first, last = name.split()
    who = {"first_name": first, "last_name": last, "born": "2000-01-01"}
    patient_id = 0 if call.new else stack.clinic.post("/_patients", json=who).json()["id"]
    says = [call.who] if isinstance(call.who, str) else call.who
    says = [part.format(name=name) if isinstance(part, str) else part for part in says]
    stack.clinic.put("/_switches", json=call.switches)
    over_it = call.last[0].get("send_after") is not None
    asked = said("read_back", "shall_i")
    turns: list[dict[str, Any]] = [
        {"expect": said("greeting")},
        *({"user": words.format(name=name), "expect": said(*keys)} for words, keys in call.first),
        {"user": says, "expect": said(*call.found)},
        {"user": WHEN, "expect": asked[:2] if over_it else asked},
        *call.last,
    ]
    caller = {"modality": "audio", "speech": {"service": "kokoro", "voice": call.voice}}
    result = await stack.talk("call", turns, user=caller, timeout=60)
    problems = [f"conversation: {f.reason}" for f in result.failures]
    await asyncio.sleep(2)  # the bot writes the recording when the call ends
    trace = stack.latest_call()
    tape, rate = sound.read(recordings / trace["id"] / "whole-call.wav")
    heard = sound.transcribe(tape[:, 1], rate)
    print(f'          the loudspeaker said: "...{heard[-150:]}"')
    if call.new:
        born = stack.clinic.post("/patients/born", json={"born": "1999-06-05"}).json()
        written = [f"{p['first_name']} {p['last_name']}" for p in born]
        patient_id = born[0]["id"] if born else 0
        if written != [name]:
            problems.append(f"the clinic wrote down {written}, not {name}")
    if got := re.findall(call.must_not_hear, heard, re.I):
        problems.append(f"the caller heard {got}")
    if not re.search(call.must_hear, heard, re.I):
        problems.append(f"the caller never heard {call.must_hear!r}")
    if (n := len(stack.appointments(patient_id))) != call.appointments:
        problems.append(f"{n} appointments, expected {call.appointments}")
    if (n := len(trace["attempts"])) != call.attempts:
        problems.append(f"{n} attempts, expected {call.attempts}")
    return problems


async def main() -> int:
    share_kokoro()  # the caller's voice, on this side
    failed = 0
    with (
        tempfile.TemporaryDirectory() as folder,
        Stack("hostile", "whisper" if "--whisper" in sys.argv else "local", RECORDINGS=folder) as stack,
    ):
        for call, name in zip(CALLS, NAMES, strict=True):
            problems = await one(stack, call, name, Path(folder))
            failed += bool(problems)
            print(f"  {'FAIL' if problems else 'ok  '}  {call.what}", flush=True)
            for problem in problems:
                print(f"          {problem}")
    print(f"  {len(CALLS) - failed} of {len(CALLS)} spoken calls held, with the hostile model")
    return failed


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
