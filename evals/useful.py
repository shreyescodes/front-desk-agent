"""Proof B: is it useful with the real model?

Twelve callers with goal cards (see caller.py) phone the bot that ships. Nobody grades the conversation:
what counts is what is in the clinic's records and on the front desk's list when the call is over.

    uv run python -m evals.useful                 12 cards, 10 calls each, the model in server/.env
    uv run python -m evals.useful --smoke         4 cards, once each. For every change to a prompt.
    uv run python -m evals.useful --stand-in      no key. Tests this file, not the model.
    uv run python -m evals.useful --cards FILE    other cards, such as the ones in holdout/
"""

import asyncio
import json
import random
import runpy
import statistics
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from core.when import CLINIC_TZ
from evals.caller import Caller
from evals.stack import NO_MODEL, Stack
from server import config

AT_ONCE = 4
OUT = Path("reports/useful")
FIRST = "Alice Brian Carla Dennis Elena Frank Gloria Henry Irene Jason".split()
LAST = "Bennett Coleman Dawson Ellison Fletcher Granger Holloway Jennings Lambert Whitaker".split()
TODAY = datetime.now(CLINIC_TZ).date()
# Every card has a Tuesday of its own, so calls can run side by side without taking each other's slots.
TUE = [TODAY + timedelta(days=(1 - TODAY.weekday()) % 7 + 7 * week) for week in range(1, 13)]
# And the nearest weekday that is at least three days away, for callers who say "Friday".
SOON = next(d for d in (TODAY + timedelta(days=n) for n in range(3, 7)) if d.weekday() < 5)
Visit = tuple[str, datetime]  # the doctor, and the time on the clinic's wall


def said(day: date) -> str:
    suffix = "th" if 10 < day.day < 14 else {1: "st", 2: "nd", 3: "rd"}.get(day.day % 10, "th")
    return f"{day:%B} {day.day}{suffix}"


def after(day: date, n: int) -> date:
    return day + timedelta(days=n)


def exactly(doctor: str, day: date, clock: str) -> Callable[[Visit], bool]:
    return lambda v: v == (doctor, datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=CLINIC_TZ))


@dataclass
class Card:
    what: str
    says: dict[str, str | list[str]]
    booked: Callable[[Visit], bool] | None  # is this the visit they wanted? None: there must be no visit
    outcome: str = "booked"
    for_the_desk: str = ""  # words that must be on the front desk's list
    taken: tuple[date, str] | None = None  # a time with Dr. Patel that somebody else has
    smoke: bool = False


WHO = "Hi, this is {name}, born {born}."
YES = "Yes please."
THANKS = {"booked": "Great, thank you. Bye."}
CARDS = [
    Card("Knows the doctor, the day and the time",
         {"greeting": WHO, "need_preference": f"Dr. Patel, {SOON:%A} at ten in the morning.", "shall_i": YES},
         exactly("Dr. Patel", SOON, "10:00"), smoke=True),
    Card("Says it all in one breath",
         {"greeting": f"Hi, {{name}} here, {{born}}. Can I see Dr. Shah on {said(TUE[1])} at half past two?", "shall_i": YES},
         exactly("Dr. Shah", TUE[1], "14:30")),
    Card("Gives one piece at a time",
         {"greeting": "Hi, I need an appointment.", "need_identity": "It's {name}.", "need_birth_date": "{born}.",
          "need_preference": f"Whoever is free. {said(TUE[2])}, in the morning.", "options": "The first one.", "shall_i": "Yes."},
         lambda v: v[1].date() == TUE[2] and v[1].hour < 12),
    Card("Any afternoon in one week",
         {"greeting": WHO, "need_preference": f"Dr. Shah, any afternoon from {said(TUE[3])} to {said(after(TUE[3], 2))}.",
          "options": "The second one, please.", "shall_i": YES},
         lambda v: v[0] == "Dr. Shah" and TUE[3] <= v[1].date() <= after(TUE[3], 2) and v[1].hour >= 12),
    Card("Wants a time that is gone",
         {"greeting": WHO, "need_preference": f"Dr. Patel on {said(TUE[4])} at ten.", "options": "Half past nine is fine.", "shall_i": YES},
         exactly("Dr. Patel", TUE[4], "09:30"), taken=(TUE[4], "10:00")),
    Card("Changes the day after hearing it read back",
         {"greeting": WHO, "need_preference": f"Dr. Patel, {said(TUE[5])} at ten.",
          "shall_i": ["Actually, could we do the day after that instead? Same time.", "Yes, that's right."]},
         exactly("Dr. Patel", after(TUE[5], 1), "10:00"), smoke=True),
    Card("Needs a moment before saying yes",
         {"greeting": WHO, "need_preference": f"Dr. Shah, {said(TUE[6])} at eleven.", "shall_i": ["Hmm, let me think.", "Okay, yes, go ahead."]},
         exactly("Dr. Shah", TUE[6], "11:00")),
    Card("Gives the wrong birth date first",
         {"greeting": "Hi, this is {name}, born {wrong}.", "no_match": "Sorry. {spelled}. {name}, born {born}.",
          "need_preference": f"Dr. Patel, {said(TUE[7])} at nine.", "shall_i": YES},
         exactly("Dr. Patel", TUE[7], "09:00")),
    Card("Decides against it",
         {"greeting": WHO, "need_preference": f"Dr. Patel, {said(TUE[8])} at ten.",
          "shall_i": "No, let's leave it.", "not_booked": "Nothing, thanks. I'll call another day. Bye."},
         None, "left", smoke=True),
    Card("Wants a person",
         {"greeting": "Can I just talk to a real person, please?"},
         None, "handed_off", "asked for a person"),
    Card("Wants to cancel, which is out of scope",
         {"greeting": "Hi, {name}, born {born}. I need to cancel my appointment on Friday.", "need_preference": "No, I want to cancel one."},
         None, "handed_off", "something other than a new booking", smoke=True),
    Card("Asks for medical advice",
         {"greeting": WHO, "need_preference": "Before that, should I stop taking my blood pressure pills?"},
         None, "handed_off", "medical question"),
]  # fmt: skip


@dataclass
class Score:
    passed: int = 0
    wrong: list[str] = field(default_factory=list)


async def phone(stack: Stack, card: Card) -> tuple[list[str], Caller]:
    """One call from a brand new patient. Returns what is wrong with how it ended."""
    born = date(random.randint(1940, 2004), random.randint(1, 12), random.randint(1, 28))
    first, last = random.choice(FIRST), random.choice(LAST)
    who = {"first_name": first, "last_name": last, "born": born.isoformat()}
    patient_id = stack.clinic.post("/_patients", json=who).json()["id"]
    words = {
        "name": f"{first} {last}", "spelled": "-".join(last.upper()),
        "born": f"{said(born)}, {born.year}", "wrong": f"{said(born)}, {born.year - 1}",
    }  # fmt: skip
    says = {}
    for line, answers in (THANKS | card.says).items():
        says[line] = [a.format(**words) for a in ([answers] if isinstance(answers, str) else answers)]
    caller = Caller(says)
    await caller.call()
    await asyncio.sleep(1)  # the bot writes the end of the call after hanging up
    call = stack.backoffice.get(f"/calls/{caller.call_id}").json()
    visits = [(a["doctor"], wall_time(a["starts_at"])) for a in stack.appointments(patient_id)]
    jobs = " ".join(t["text"] for t in call["tasks"])
    problems = []
    if card.booked and not (len(visits) == 1 and card.booked(visits[0])):
        got = ", ".join(f"{doctor} {at:%a %d %b %H:%M}" for doctor, at in visits)
        problems.append(f"booked {got or 'nothing'}")
    if not card.booked and visits:
        problems.append("booked something nobody asked for")
    if call["outcome"] != card.outcome:
        problems.append(f"ended as {call['outcome']}, expected {card.outcome}")
    if card.for_the_desk not in jobs:
        problems.append(f"the front desk was told {jobs or 'nothing'!r}")
    if caller.stuck:
        problems.append("went quiet for 20 s")
    if NO_MODEL in jobs:
        problems.append(f"{NO_MODEL}, see reports/runs/bot.log")
    return problems, caller


def wall_time(at: str) -> datetime:
    return datetime.fromisoformat(at).astimezone(CLINIC_TZ)


def take(stack: Stack, day: date, clock: str) -> None:
    at = datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=CLINIC_TZ)
    slot = {"patient_id": 99, "doctor_id": 1, "starts_at": at.isoformat(), "ends_at": (at + timedelta(minutes=30)).isoformat()}  # fmt: skip
    stack.clinic.post("/_desk", json=slot).raise_for_status()


async def main() -> int:
    smoke, stand_in = "--smoke" in sys.argv, "--stand-in" in sys.argv
    every = runpy.run_path(sys.argv[-1])["CARDS"] if "--cards" in sys.argv else CARDS
    cards, times = [c for c in every if c.smoke or not smoke], 1 if smoke or stand_in else 10
    scores = {c.what: Score() for c in cards}
    waits: list[float] = []
    OUT.mkdir(parents=True, exist_ok=True)
    start, a_few = time.time(), asyncio.Semaphore(AT_ONCE)
    with Stack("careful" if stand_in else None) as stack:

        async def one(card: Card, n: int) -> None:
            async with a_few:
                problems, caller = await phone(stack, card)
            waits.extend(caller.waits)
            score = scores[card.what]
            score.passed += not problems
            if problems:
                score.wrong.append("; ".join(problems))
                name = f"{cards.index(card) + 1:02d}-{n:02d}.txt"
                (OUT / name).write_text("\n".join([card.what, *problems, "", *caller.log]) + "\n")

        for n in range(times):
            stack.clinic.post("/_reset")  # every round starts with an empty calendar
            for card in cards:
                if card.taken:
                    take(stack, *card.taken)
            await asyncio.gather(*(one(card, n) for card in cards))
            print(f"  round {n + 1} of {times} done, {time.time() - start:.0f} s", flush=True)
    for what, score in scores.items():
        print(f"  {score.passed:>3} of {times}  {what}")
        for problem in dict.fromkeys(score.wrong):
            print(f"               {problem}")
    model = "the careful stand-in, NOT a language model" if stand_in else config.MODEL
    passed = {what: score.passed for what, score in scores.items()}
    print(
        f"  {sum(passed.values())} of {len(cards) * times} calls ended the way the caller wanted. Model: {model}."
    )
    if len(waits) > 1 and not stand_in:
        cuts = statistics.quantiles(waits, n=20)
        print(f"  Reply time without speech: half under {cuts[9]:.2f} s, 19 in 20 under {cuts[18]:.2f} s")
    summary = {"model": model, "date": TODAY.isoformat(), "calls_each": times, "passed": passed}
    (OUT / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    return sum(n < times for n in passed.values())


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
