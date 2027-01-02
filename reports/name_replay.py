"""Replay the stored synthetic Parakeet transcripts through the demo's extractor and Desk.

Run with uv run python -m reports.name_replay. This is a transcript replay, with a virtual
clock and a fresh in-memory clinic per call. It performs no live audio or network I/O.
"""

import asyncio
import json
from collections import Counter
from datetime import date
from typing import Any

from core.clinic import Patient
from core.desk import SECOND_THOUGHTS
from core.policy import State
from evals.names import CALLERS
from evals.stand_in import careful
from server.model import tools_for
from tests.phone import Phone
from tests.world import breathe


class Call:
    def __init__(self) -> None:
        self.line = Phone()
        self.history: list[str] = []
        self.log: list[dict[str, Any]] = []

    async def begin(self) -> None:
        await self.line.desk.start()
        await self.line.listen()
        self.line.said()

    async def turn(self, words: str) -> list[str]:
        line = self.line
        self.history.append(words)
        await line.cut_in()
        again = await line.desk.caller_said(words)
        steps = []
        while again:
            tools = {
                t.name: {"description": t.description, "parameters": {"properties": t.properties}}
                for t in tools_for(line.desk).standard_tools
            }
            tool, args = careful(self.history, tools, line.time.now().date())
            steps.append([tool, args])
            job = asyncio.create_task(line.desk.tool(tool, args))
            await breathe()
            while not job.done():
                await line.time.advance(0.1)
            again = job.result().again
        await line.time.advance(SECOND_THOUGHTS + 0.2)
        reply = line.said()
        self.log.append({"words": words, "tools": steps, "reply": reply})
        await line.listen()
        return reply

    async def finish(self) -> bool:
        if self.line.desk.policy.state == State.CHOOSE:
            await self.turn("Dr. Patel on Tuesday at ten please.")
            await self.turn("Yes please.")
        await self.line.desk.ended()
        selected = self.line.desk.policy.patient
        visits = self.line.clinic.booked
        return bool(
            selected
            and len(visits) == 1
            and visits[0][0] == selected.id
            and visits[0][1].doctor.id == 1
            and visits[0][1].starts_at.hour == 10
            and "booked" in self.log[-1]["reply"]
        )


async def existing(item: dict[str, Any]) -> dict[str, Any]:
    call = Call()
    words = item["parakeet"]
    born = date.fromisoformat(item["born"])
    patient = Patient(500, *item["name"].split(), born)
    call.line.clinic.registered.append(patient)
    await call.begin()
    reply = await call.turn(words["who"])
    first = call.line.desk.policy.patient == patient
    # One prompted retry. The corpus has a spelling clip but no separate birth-date clip,
    # so give an exact date when asked. Never supply a better version of the spoken name.
    if "no_match" in reply:
        reply = await call.turn(words["spell_last"])
    if "need_birth_date" in reply:
        await call.turn(f"Born {born:%B %d, %Y}.")
    matched = call.line.desk.policy.patient == patient
    booked = await call.finish()
    return {"first": first, "matched": matched, "booked": matched and booked, "steps": call.log}


async def new(item: dict[str, Any], correction: str = "") -> dict[str, Any]:
    call = Call()
    words = item["parakeet"]
    await call.begin()
    reply = await call.turn("I am a new patient. " + words["who"])
    for _ in range(8):
        state = call.line.desk.policy.state
        if state == State.SPELL:
            half = call.line.desk.policy.newcomer.to_spell[0]
            reply = await call.turn(words["spell_" + half])
        elif state == State.PHONE:
            reply = await call.turn("555 010 2222")
        elif state == State.BORN or "need_birth_date" in reply:
            reply = await call.turn(f"Born {date.fromisoformat(item['born']):%B %d, %Y}.")
        else:
            break
    if correction:
        await call.turn("No, my name is wrong.")
        for _ in range(4):
            if call.line.desk.policy.state != State.SPELL:
                break
            half = call.line.desk.policy.newcomer.to_spell[0]
            if correction == "repeat":
                letters = words["spell_" + half]
            else:
                component = item["name"].split()[int(half == "last")]
                letters = " ".join(component.upper())
            await call.turn(letters)
    record = call.line.desk.policy.made
    correct = bool(
        record
        and record.name.lower() == item["name"].lower()
        and record.born.isoformat() == item["born"]
        and record.phone == "5550102222"
    )
    # Never say yes to a wrong name or date. Stop there to count first read-back accuracy.
    if correct:
        await call.turn("Yes, that is right.")
    booked = await call.finish()
    result = "exact" if correct else "mismatch" if record else "no record"
    return {
        "details": result,
        "name": record.name if record else None,
        "born": str(record.born) if record else None,
        "booked": booked,
        "steps": call.log,
    }


async def spelling_timing() -> dict[str, Any]:
    """Control with exact name and letters. Pause halfway through one field, continue even
    if we have heard a reprompt. That last case tests a caller who carries on spelling."""
    outcomes = {}
    for field, gap in (("neither", 0), ("first", 0.5), ("first", 1.5), ("last", 0.5), ("last", 1.5)):
        results = []
        for name in sorted({item["name"] for item in CALLERS}):
            line = Phone()
            await line.desk.start()
            await line.listen()
            await line.tell(
                f"I am a new patient. My name is {name}, born January first two thousand.",
                "identify_patient",
                full_name=name,
                date_of_birth="2000-01-01",
            )
            await line.listen()
            line.said()
            for part, word in zip(("first", "last"), name.split(), strict=True):
                mid = len(word) // 2
                chunks = (word[:mid], word[mid:]) if part == field else (word,)
                for i, chunk in enumerate(chunks):
                    await line.tell(" ".join(chunk.upper()))
                    await line.time.advance(gap if len(chunks) == 2 and i == 0 else 1.5)
                    await line.listen()
            if line.desk.policy.state == State.PHONE:
                await line.tell("555 010 2222")
                await line.time.advance(1.5)
                await line.listen()
            record = line.desk.policy.made
            results.append(
                {"name": name, "registered": record.name if record else None, "prompts": line.said()}
            )
            await line.desk.ended()
        counts = Counter(
            "incomplete"
            if not r["registered"]
            else "exact"
            if r["registered"].casefold() == r["name"].casefold()
            else "wrong"
            for r in results
        )
        outcomes[f"{field} / {gap}s"] = {"counts": dict(counts), "cases": results}
    return outcomes


async def main() -> None:
    results = []
    for item in CALLERS:
        results.append(
            {
                "name": item["name"],
                "voice": item["voice"],
                "existing": await existing(item),
                "new": await new(item),
            }
        )
        initial = results[-1]["new"]["name"]
        if initial and initial.casefold() != item["name"].casefold():
            for variant in ("repeat", "clean"):
                results[-1][variant] = await new(item, variant)
    old = [r["existing"] for r in results]
    fresh = [r["new"] for r in results]
    print(
        json.dumps(
            {
                "calls_per_group": len(results),
                "existing": {k: sum(r[k] for r in old) for k in ("first", "matched", "booked")},
                "new": dict(Counter(r["details"] for r in fresh))
                | {"booked": sum(r["booked"] for r in fresh)},
                "corrected_bookings": {
                    k: sum(r[k]["booked"] for r in results if k in r) for k in ("repeat", "clean")
                },
                "timing": await spelling_timing(),
                "cases": results,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
