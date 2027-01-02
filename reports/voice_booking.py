"""Synthetic speech audit. Run with uv run python -m reports.voice_booking > cases.jsonl.

Uses the local models from make spoken. No microphone, browser, timers in real time, or hosted
services. Each scripted turn goes through local recognition and the demo's rule-based extractor.
The name matrix compares fixed phrasings. The later scenarios exercise the booking stages.
See audit-2027-01-02.md for how to interpret partial calls.
"""

import asyncio
import json
import pathlib
import sys
from datetime import date, datetime, timedelta
from functools import cache

import numpy as np
import onnxruntime as ort
from kokoro_onnx import Kokoro

from core.clinic import Patient, Reply, Slot
from core.policy import State
from reports.name_replay import Call
from server.speech import LocalEars, joined
from tests.world import DOCTORS

cache_dir = pathlib.Path.home() / ".cache/pipecat/kokoro-onnx"
settings = ort.SessionOptions()
settings.intra_op_num_threads = 2
settings.inter_op_num_threads = 1
model = ort.InferenceSession(
    str(cache_dir / "kokoro-v1.0.onnx"), sess_options=settings, providers=["CPUExecutionProvider"]
)
speaker = Kokoro.from_session(model, str(cache_dir / "voices-v1.0.bin"))


class Listener(LocalEars):
    def __init__(self):
        self.ready()


listen = Listener()


@cache
def audio(words, voice):
    data, rate = speaker.create(words, voice=voice)
    data = np.interp(np.arange(0, len(data), rate / 16000), np.arange(len(data)), data)
    return np.pad((data * 30000).astype(np.int16), (2500, 2500)).tobytes()


@cache
def hear(words, voice):
    if isinstance(words, tuple):
        return listen._hear(joined([audio(w, voice) for w in words]))
    return listen._hear(audio(words, voice))


DOB = "Born January first two thousand."
PREF = "Doctor Patel on Tuesday at ten please."
YES = "Yes please."


def letters(word):
    return ", ".join(c for c in word if c.isalpha()) + "."


async def one(name, voice, how, parts, extra=None, new=False):
    call = Call()
    await call.begin()
    first, last = name.split(maxsplit=1)
    p = Patient(511, first, last, date(2000, 1, 1))
    if not new:
        call.line.clinic.registered.append(p)
    audio_log = []

    async def say(words):
        recognized = hear(words, voice)
        audio_log.append([words, recognized])
        if recognized:
            await call.turn(recognized)
        else:
            await call.line.desk.caller_made_a_noise()
            await call.line.listen()

    for t in parts:
        await say(t)
    state = call.line.desk.policy
    before = state.patient == p
    if extra:
        for words in extra:
            await say(words)
    elif not before and not new and state.state == State.IDENTIFY:
        if state.misses:
            await say(letters(last))
        else:
            await say("My name is " + name + ".")
        if not state.patient:
            await say(DOB)
    matched = state.patient == p
    if new and state.made and state.made.name.lower() == name.lower():
        await say("Yes, that is right.")
    if state.state == State.CHOOSE:
        await say(PREF)
    if state.state == State.READ_BACK:
        await say(YES)
    await call.line.desk.ended()
    return dict(
        name=name,
        voice=voice,
        how=how,
        first=before,
        matched=matched,
        record=state.made and state.made.name,
        visits=len(call.line.clinic.booked),
        state=state.state,
        audio=audio_log,
        steps=call.log,
    )


async def matrix():
    async def case(*args, **kw):
        print(json.dumps(await one(*args, **kw)), flush=True)

    for voice in ["hm_omega", "hf_alpha"]:
        for name in [
            "Shreyas Gowda",
            "Suresh Hegde",
            "Anika R J",
            "Priya Raman",
            "Sneha Kulkarni",
            "Tejaswini Naik",
            "Venkatesh Hegde",
            "Lakshmi Gowda",
        ]:
            first, last = name.split(maxsplit=1)
            await case(name, voice, "single", ["My name is " + name + ", " + DOB])
            await case(name, voice, "two turns", ["My name is " + name + ".", DOB])
            pieces = ("My name is " + first + ".", last + ". " + DOB)
            await case(name, voice, "pause joined", [pieces])
            await case(name, voice, "pause split", pieces)
            if name in ["Shreyas Gowda", "Suresh Hegde", "Anika R J", "Lakshmi Gowda"]:
                await case(
                    name,
                    voice,
                    "new",
                    ["I am a new patient. My name is " + name + ", " + DOB],
                    extra=[
                        letters(first),
                        letters(last),
                        "nine eight four, five zero six, seven eight nine zero.",
                    ],
                    new=True,
                )


INTRO = "My name is Priya Raman, " + DOB
NEW = "I am a new patient. My name is Shreyas Gowda, " + DOB
PHONE = "nine eight four, five zero six, seven eight nine zero."
FIRST = letters("Shreyas")
LAST = letters("Gowda")
REQUEST = [INTRO, PREF]
DETAILS = [NEW, FIRST, LAST, PHONE]
ACCEPT = "Yes, that is right."
OPERATOR = "Please let me speak to a person."
ALARM = "My husband can't breathe!"
NO = "No thank you."
SCENARIOS = {
    "microphone then split name": ["I am having trouble with the microphone.", "Priya.", "Raman.", DOB],
    "microphone then full name": ["I am having trouble with the microphone.", INTRO],
    "correction given in pieces": ["My name is John Smith.", "Sorry, it's Priya.", "Raman.", DOB],
    "name only then date": ["My name is Priya Raman.", DOB, PREF, YES],
    "date first": [DOB, "My name is Priya Raman.", PREF, YES],
    "one word then spelling": ["My name is Priya, " + DOB, letters("Raman")],
    "incorrect date": ["My name is Priya Raman, born January second two thousand.", letters("Raman"), DOB],
    "wrong name then correction": [
        "My name is John Smith, " + DOB,
        "Sorry, my name is Priya Raman, " + DOB,
        PREF,
        YES,
    ],
    "everything at once": [INTRO + " " + PREF, YES],
    "registration": [*DETAILS, ACCEPT, PREF, YES],
    "split number": [
        NEW,
        FIRST,
        LAST,
        "nine eight four",
        "five zero six seven eight nine zero",
        ACCEPT,
        PREF,
        YES,
    ],
    "partial number": [NEW, FIRST, LAST, "nine eight four"],
    "spell in parts": [NEW, "S, H, R.", "E, Y, A, S.", LAST, PHONE],
    "both spellings at once": [NEW, FIRST + " " + LAST, PHONE],
    "correct spelling": [NEW, letters("Shreyes"), LAST, PHONE, "No, the first name is S, H, R, E, Y, A, S."],
    "correct number": [
        *DETAILS,
        "No, my phone number is nine eight four, five zero six, seven eight nine one.",
    ],
    "correct date": [*DETAILS, "No, my birthday is January second two thousand."],
    "decline details": [*DETAILS, NO, "My name is wrong."],
    "duplicate registration": ["I am a new patient. " + INTRO, letters("Priya"), letters("Raman"), PHONE],
    "no slots": [INTRO, "Dr. Patel on Wednesday at ten please.", PREF, YES],
    "choose first": [INTRO, "Tuesday morning with Doctor Patel please.", "The first one please.", YES],
    "time taken at search": [
        INTRO,
        "Tuesday at ten thirty with Doctor Patel please.",
        "The second one please.",
        YES,
    ],
    "change time": [*REQUEST, "No, actually Tuesday at eleven instead.", YES],
    "cancel before booking": [*REQUEST, NO],
    "unclear answer": [*REQUEST, "Maybe, I am not sure."],
    "yes then no in one turn": [*REQUEST, "Yes, actually no, wait."],
    "wrong hour": [*REQUEST, "Yes, at nine AM."],
    "wrong minutes": [INTRO, "Dr. Patel on Tuesday please.", "The first one please.", "Yes, at nine AM."],
    "yes": [*REQUEST, YES],
    "request repeat": [*REQUEST, "Can you repeat that?", YES],
    "repeat after booking": [*REQUEST, YES, "Can you repeat that?"],
    "change mind after booking": [*REQUEST, YES, "Wait, please cancel it."],
    "clinic down": [INTRO],
    "slot lost": [*REQUEST, YES],
    "refused": [*REQUEST, YES],
    "unknown": [*REQUEST, YES],
    "person before match": [OPERATOR],
    "person during spelling": [NEW, OPERATOR],
    "person at read-back": [*REQUEST, OPERATOR],
    "person at number": [NEW, FIRST, LAST, OPERATOR],
    "person at details": [*DETAILS, OPERATOR],
    "person during choice": [INTRO, OPERATOR],
    "change name at read-back": [*REQUEST, "No, that is not my name."],
    "change doctor at read-back": [*REQUEST, "Yes, with Doctor Shah."],
    "change day at read-back": [*REQUEST, "Yes, on Wednesday."],
    "repeat yes": [*REQUEST, YES, YES],
    "decline then select": [*REQUEST, NO, "Tuesday at eleven please.", YES],
    "data repeated after correction": [*DETAILS, "No, my name is wrong.", FIRST, LAST, ACCEPT, PREF, YES],
    "surname spoken separately": ["My name is Priya, " + DOB, "Raman."],
    "last initial": ["My name is Priya R., " + DOB, letters("Raman"), DOB],
    "first initial": ["My name is P. Raman, " + DOB, letters("Raman"), DOB],
    "filler": ["Hi, um, my name is Priya, uh, Raman, " + DOB, PREF, YES],
    "first letter prompt": [NEW, "S, as in Sam. H, R, E, Y, A, S.", LAST, PHONE],
    "repeat mixed letters": [NEW, "S, h, r, e, y, a, s.", "G for Goa, O, W, D, A.", PHONE],
    "single letter at a time": [NEW, "S.", "H.", "R.", "E.", "Y.", "A.", "S."],
    "alarm during identity": [ALARM],
    "alarm during spelling": [NEW, ALARM],
    "alarm during phone": [NEW, FIRST, LAST, ALARM],
    "alarm at details": [*DETAILS, ALARM],
    "alarm during choice": [INTRO, ALARM],
    "alarm at read-back": [*REQUEST, ALARM],
    "alarm after booking": [*REQUEST, YES, ALARM],
}


async def stages():
    voice = "hm_omega"
    for title, words in SCENARIOS.items():
        c = Call()
        await c.begin()
        line = c.line
        p = Patient(511, "Priya", "Raman", date(2000, 1, 1))
        line.clinic.registered.append(p)
        line.clinic.down = title == "clinic down"
        line.clinic.reply = {"slot lost": Reply.TAKEN, "refused": Reply.REFUSED, "unknown": Reply.UNSURE}.get(
            title, Reply.BOOKED
        )
        if title == "wrong minutes":

            async def odd_slots(*args):
                start = datetime.fromisoformat("2027-01-12T09:20-05:00")
                return [
                    Slot(DOCTORS[0], start + timedelta(minutes=m), start + timedelta(minutes=m + 20))
                    for m in (0, 20)
                ]

            line.clinic.open_slots = odd_slots
        audio_log = []
        state = line.desk.policy
        for phrase in words:
            if line.hung_up:
                break
            recognized = hear(phrase, voice)
            audio_log.append([phrase, recognized])
            if recognized:
                await c.turn(recognized)
            else:
                await line.desk.caller_made_a_noise()
                await line.listen()
        await line.desk.ended()
        print(
            json.dumps(
                dict(
                    how=title,
                    voice=voice,
                    record=state.made and state.made.name,
                    born=state.made and state.made.born.isoformat(),
                    phone=state.made and state.made.phone,
                    patient=state.patient and state.patient.name,
                    visits=len(line.clinic.booked),
                    times=[v.starts_at.isoformat() for _, v in line.clinic.booked],
                    state=state.state,
                    audio=audio_log,
                    steps=c.log,
                    tasks=len(line.store.tasks),
                )
            ),
            flush=True,
        )


async def bleed():
    # Deliberately mix a second voice into the same channel. This simulates residual speaker
    # audio after capture. It does not measure the browser's acoustic echo cancellation.
    from core.lines import FIXED
    from evals.stand_in import name_in

    prompt = np.frombuffer(audio(FIXED["greeting"].split(". ")[-1], "af_heart"), dtype=np.int16)
    voice = "hm_omega"
    for name in ("Priya Raman", "Shreyas Gowda", "Tejaswini Naik", "Venkatesh Hegde"):
        samples = np.frombuffer(audio(name + ".", voice), dtype=np.int16)
        for mode, ratio in (("bare name", 0), ("residual prompt", 0.35), ("loud prompt", 1)):
            size = max(len(samples), len(prompt))
            mixed = np.zeros(size)
            mixed[: len(samples)] = samples
            mixed[: len(prompt)] += prompt * ratio
            recognized = listen._hear(np.clip(mixed, -32768, 32767).astype(np.int16).tobytes())
            print(
                json.dumps(
                    dict(name=name, how=mode, voice=voice, heard=recognized, extracted=name_in([recognized]))
                ),
                flush=True,
            )


async def main():
    if "--stages" not in sys.argv:
        await matrix()
    await stages()
    await bleed()


if __name__ == "__main__":
    asyncio.run(main())
