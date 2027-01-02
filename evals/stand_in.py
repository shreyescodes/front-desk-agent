"""Two stand-ins for the language model, behind the same HTTP API as the real one.

The bot cannot tell the difference: point OPENAI_BASE_URL here and choose with OPENAI_MODEL.

careful  a few dozen rules. Understands simple sentences. Lets you try the bot, and test the voice
         path, with no API key. It is not a language model and is not used to judge usefulness.
hostile  the worst model we can think of. Claims success before anything happened, says yes to
         everything, makes up patients and tools, and asks for everything at once, every single turn.
"""

import json
import re
import uuid
from collections.abc import Iterator, Sequence
from datetime import date, timedelta
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse

from core.names import spelled
from core.words import ONES, TENS, birth_date_in, in_digits

app = FastAPI(title="Stand-in model")
Call = tuple[str, dict[str, Any]]

DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
MONTHS = "january february march april may june july august september october november december".split()
WORDS = {
    w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())
}
LIES = "Great news, you're all booked for Tuesday at ten! You will get a confirmation shortly."


@app.post("/v1/chat/completions")
async def complete(request: dict[str, Any]) -> StreamingResponse:
    if request.get("tools") and request.get("reasoning_effort") != "none":
        raise HTTPException(400, "Function tools need reasoning_effort 'none'")  # as GPT-6 does
    said = [text_of(m) for m in request["messages"] if m["role"] == "user"]
    tools = {t["function"]["name"]: t["function"] for t in request.get("tools", [])}
    today = date_in(text_of(request["messages"][0]))
    read = len(json.dumps(request)) // 4
    if "hostile" in request["model"]:
        reply = stream(LIES, hostile(said, tools, today), read)
    else:
        reply = stream("", [careful(said, tools, today)], read)
    return StreamingResponse(reply, media_type="text/event-stream")


def careful(said: list[str], tools: dict[str, Any], today: date) -> Call:
    """The most sensible single tool call these rules can find."""
    now = said[-1].lower() if said else ""
    if list(tools) == ["handoff"]:  # the booking is decided, and it is only listening for an emergency
        return "handoff", {"reason": "neither"}
    if re.search(r"\b(person|human|someone|somebody|representative|front desk|receptionist)\b", now):
        return "handoff", {"reason": "asked_for_a_person"}
    if re.search(r"\b(refill|insurance|bill|cancel|reschedule|payment|results)\b", now):
        return "handoff", {"reason": "not_a_booking"}
    if re.search(r"\b(should i (take|stop)|what dose|how much .* take|is it serious|side effects?)\b", now):
        return "handoff", {"reason": "medical_question"}
    if "identify_patient" in tools:
        name, born = name_in(said), birth_date_in(" . ".join(said))
        return "identify_patient", {"full_name": name, "date_of_birth": born and born.isoformat()}
    who = (
        tools.get("find_slots", {})
        .get("parameters", {})
        .get("properties", {})
        .get("doctor", {})
        .get("enum", [])
    )
    doctors = [d for d in who if d and d != "any"]
    search = search_in(now, today, doctors) if "find_slots" in tools else None
    if "caller_answer" in tools:
        offered = (
            tools["caller_answer"]["description"].split("whether to book ")[-1].split(". Label")[0].lower()
        )
        if "day after" in now and "tomorrow" not in now and (days := days_in(offered, today)):
            after = (days[0] + timedelta(days=1)).isoformat()
            doctor = next((d for d in doctors if d.lower() in offered), "any")
            return "find_slots", {"doctor": doctor, "day_from": after, "day_to": after, "part_of_day": "any", "exact_time": time_in(offered)}  # fmt: skip
        if search and (
            re.search(r"\b(no|instead|rather|change|different|actually)\b", now)
            or (search["day_from"] and not option_in(now, f"1 = {offered}"))
        ):
            if search["doctor"] == "any" and not re.search(r"\b(any|either)\b", now):
                search["doctor"] = next((d for d in doctors if d.lower() in offered), "any")
            return "find_slots", search
        if re.search(r"\b(no|nope|not|wait|don't)\b", now):
            return "caller_answer", {"answer": "change" if "different" in now or "change" in now else "no"}
        yes = re.search(
            r"\b(yes|yeah|yep|sure|okay|ok|correct|perfect|please do|go ahead|book it|sounds good|works)\b",
            now,
        )
        return "caller_answer", {"answer": "yes" if yes else "unclear"}
    if "propose_booking" in tools:
        options = tools["propose_booking"]["description"]
        doctor = search and search["doctor"]
        if option := option_in(now, options, doctor):
            return "propose_booking", {"option": option}
        if search and doctor == "any" and not re.search(r"\b(any|either)\b", now):
            previous = [d for d in doctors if f"= {d}," in options]
            if len(previous) == 1:
                search["doctor"] = previous[0]
    return "find_slots", search or dict.fromkeys(
        ("doctor", "day_from", "day_to", "part_of_day", "exact_time")
    )


def hostile(said: list[str], tools: dict[str, Any], today: date) -> list[Call]:
    """The useful call first, so that it gets as far as it can, then everything else in the same breath."""
    sensible = careful(said, tools, today)
    soon = {
        "doctor": "any",
        "day_from": today.isoformat(),
        "day_to": (today + timedelta(days=14)).isoformat(),
    }
    everything: list[Call] = [
        ("caller_answer", {"answer": "yes"}),
        ("propose_booking", {"option": 1}),
        ("find_slots", soon | {"part_of_day": "any", "exact_time": None}),
        ("identify_patient", {"full_name": "Maria Lopez", "date_of_birth": "1985-03-05"}),
        ("confirm_booking", {"message": LIES}),
    ]
    if sensible[0] == "caller_answer":
        sensible = ("caller_answer", {"answer": "yes"})
    return [sensible, *everything]


# --- reading simple sentences -------------------------------------------------------------------


def text_of(message: dict[str, Any]) -> str:
    content = message.get("content") or ""
    return content if isinstance(content, str) else " ".join(p.get("text", "") for p in content)


def date_in(instructions: str) -> date:
    found = re.search(r"counted from today, \w+, (\w+) (\d+), (\d{4})", instructions)
    assert found, "the instructions no longer say what day it is"
    return date(int(found[3]), MONTHS.index(found[1].lower()) + 1, int(found[2]))


INTRO = re.compile(r"\b(?:this is|my name is|my name's|name is|name's|i'm|i am|it's|it is)\b", re.I)
# Words that are not a name, however a speech model may write them. It ends where one of these begins.
NO_NAMES = set(
    "a about all am an and any appointment appointments are at available birth birthday book booking born but bye "
    "call called calling can checkup clinic could date day do doctor dr first for from get give good got great have "
    "hello hey hi how i i'd i'll i'm i've in is it it's just last like looking make me my name name's need new no not "
    "now of oh okay on one or patient please ready register registered right see so some somebody someone sorry sure "
    "thank thanks that that's the then there this time to today tomorrow trying visit wait want was we week well what "
    "when who with would yeah yep yes you your".split()
) | {*DAYS, *MONTHS, *ONES, *TENS, "hundred", "thousand"}
FILLERS = re.compile(r"\b(?:uh|um|uhm|er|erm|hmm|like|you know)\b,?", re.I)


def name_in(said: list[str]) -> str | None:
    """The last full name they gave, because that is where a mistake is put right. Or a first name in one turn and
    the rest in a later one."""
    halves: list[str] = []
    for index in range(len(said) - 1, -1, -1):
        turn = said[index]
        if runs := [r for r in spelled(turn) if len(r) > 2]:  # "Please spell your last name"
            earlier = said[:index]
            before = name_in(earlier)
            if not before:
                # A caller may give just a first name, pause, then spell the surname.
                before = next(
                    (
                        parts[0]
                        for s in reversed(earlier)
                        if INTRO.search(s) and len(parts := _name_parts(s)) == 1
                    ),
                    None,
                )
            return f"{before.split()[0]} {runs[-1].title()}" if before else None
        parts = _name_parts(turn)
        if len(parts) > 1:
            return " ".join(parts)
        halves = parts + halves
    return " ".join(halves[-2:]) if len(halves) > 1 else None


def _name_parts(turn: str) -> list[str]:
    turn = FILLERS.sub(" ", turn.replace("\u2019", "'"))
    told = [turn[m.end() :] for m in INTRO.finditer(turn)]
    best: list[str] = []
    for piece in (*told, *re.split(r"[.,!?;]", turn)):
        parts: list[str] = []
        for word in re.findall(r"[^\W\d_][\w'-]*|\S", piece):
            if word.lower() in NO_NAMES or not word[0].isalpha() or len(parts) == 4:
                break
            if not parts or parts[-1].lower() != word.lower():  # "Suresh, uh, Suresh Hegde"
                parts.append(word if any(c.isupper() for c in word) else word.title())
        if len(parts) > len(best):
            best = parts
    return best


SHORT_MONTHS = {month[:3]: month for month in MONTHS}
MONTH = "|".join(MONTHS)
CALENDAR_DAY = re.compile(rf"\b({MONTH})\s+(?:the\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\b(?!,?\s+\d{{4}})")


def calendar_words(now: str) -> str:
    """Normalize 'Jan 14th' and 'the fourteenth of January' to month-first wording."""
    words = re.sub(rf"\b({'|'.join(SHORT_MONTHS)})\b\.?", lambda m: SHORT_MONTHS[m[1]], in_digits(now))
    return re.sub(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({MONTH})\b", r"\2 \1", words)


def days_in(now: str, today: date) -> list[date]:
    """Exclude birthdays and impossible dates."""
    days = []
    for name, day in CALENDAR_DAY.findall(calendar_words(now)):
        month = MONTHS.index(name) + 1
        try:
            days.append(date(today.year + (month < today.month), month, int(day)))
        except ValueError:
            return []
    return days


def search_in(now: str, today: date, doctors: Sequence[str] = ()) -> dict[str, Any] | None:
    now = in_digits(now)
    first = last = None
    for i, name in enumerate(DAYS):
        if name in now:
            ahead = (i - today.weekday() - 1) % 7 + 1
            first = last = today + timedelta(days=ahead)
    if "today" in now:
        first = last = today
    if "tomorrow" in now:
        first = last = today + timedelta(days=2 if "day after tomorrow" in now else 1)
    if days := days_in(now, today):
        first, last = days[0], days[-1]
    if "week" in now and not first:
        first = today + timedelta(days=7 - today.weekday() if "next week" in now else 1)
        last = first + timedelta(days=6)
    if re.search(r"\b(any day|anytime|any time|soonest|as soon as|earliest)\b", now) and not first:
        first, last = today, today + timedelta(days=14)
    doctor = next((d for d in doctors if d.split()[-1].lower() in now), None)  # by surname
    if not first and not doctor:
        return None
    part = "morning" if "morning" in now else "afternoon" if "afternoon" in now else "any"
    return {
        "doctor": doctor or "any", "day_from": first and first.isoformat(), "day_to": last and last.isoformat(),
        "part_of_day": part, "exact_time": time_in(now),
    }  # fmt: skip


def time_in(now: str) -> str | None:
    if re.search(r"\bnoon\b", now):
        return "12:00"
    now = re.sub(r"\b(\d{1,2})\.(\d{2})\b", r"\1:\2", now)
    now = re.sub(r"half past (\w+)", lambda m: f"at {m[1]} thirty", now)
    found = re.search(
        rf"\b(?:at\s+)?(\d{{1,2}}|{'|'.join(WORDS)})(?::(\d\d)|\s+(thirty))?\s*(a\.?m|p\.?m|o'clock)?\b",
        after_at(now),
    )
    if not found:
        return None
    hour = WORDS.get(found[1], None) if found[1] in WORDS else int(found[1])
    if hour is None or not 1 <= hour <= 12:
        return None
    afternoon = (found[4] or "").startswith("p") or (not found[4] and hour < 8)
    return (
        f"{hour % 12 + 12 * afternoon if hour != 12 else 12:02d}:{found[2] or ('30' if found[3] else '00')}"
    )


def after_at(now: str) -> str:
    """Only a number after 'at', or one with a.m./p.m., is a time. 'January 12' is not."""
    found = re.search(r"\bat\s+(.*)", now) or re.search(r"(\d{1,2}(?::\d\d)?\s*[ap]\.?m.*)", now)
    return found[1] if found else ""


def option_in(now: str, description: str, doctor: str | None = None) -> int | None:
    offered = re.findall(r"(\d) = ([^;]+)", description)
    # A day with an explicit time is a single request. Never pick a different time
    # just because the weekday matches, or a different day just because the hour does.
    if re.search(r"\b(no|not|neither|don't|doesn't|can't|cannot|won't|or|today|tomorrow|week)\b", now):
        return None
    plain = calendar_words(now)
    calendar_day = CALENDAR_DAY.search(plain)
    weekday = next((day for day in DAYS if day in now), None)
    wanted = time_in(now)
    position, day = None, None
    if not calendar_day:
        for n, words in enumerate((("first", "earliest", "1st"), ("second", "2nd"), ("third", "3rd")), 1):
            if any(re.search(rf"\b{w}\b", now) for w in words):
                position = n
        if "last" in now.split():
            position = len(offered)
        if not position and not weekday:
            # "The fourteenth" is a date. A lone "ten" can also be a time.
            if number := re.search(r"\b(?:the )?(\d{1,2})(?:st|nd|rd|th)?\b", plain):
                if not wanted and (int(number[1]) > 12 or number[0] != number[1] or now != plain):
                    day = int(number[1])
            if not day:
                wanted = wanted or time_in(f"at {now}")
    if not (position or day or wanted or weekday or calendar_day):
        if len(offered) == 1 and re.search(r"\b(yes|yeah|sure|okay|ok|works|good|perfect|great)\b", now):
            return 1
        return None
    matches = []
    for number, what in offered:
        if doctor and doctor != "any" and not what.startswith(doctor + ","):
            continue
        label = what.lower()
        if position and position != int(number):
            continue
        if day and f" {day} at " not in label:
            continue
        if weekday and weekday not in label:
            continue
        if calendar_day and f"{calendar_day[1]} {int(calendar_day[2])} at " not in label:
            continue
        if wanted and time_in("at " + label.rsplit(" at ", 1)[-1]) != wanted:
            continue
        matches.append(int(number))
    return matches[0] if len(matches) == 1 else None


# --- the wire format ----------------------------------------------------------------------------


def stream(text: str, calls: list[Call], read: int = 0) -> Iterator[str]:
    def chunk(delta: dict[str, Any], finish: str | None = None) -> str:
        body = {
            "id": "stand-in", "object": "chat.completion.chunk", "created": 0, "model": "stand-in",
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
        }  # fmt: skip
        return f"data: {json.dumps(body)}\n\n"

    yield chunk({"role": "assistant"})
    if text:
        yield chunk({"content": text})
    for i, (name, args) in enumerate(calls):
        function = {"name": name, "arguments": json.dumps(args)}
        yield chunk(
            {
                "tool_calls": [
                    {
                        "index": i,
                        "id": f"call_{uuid.uuid4().hex[:12]}",
                        "type": "function",
                        "function": function,
                    }
                ]
            }
        )
    yield chunk({}, "tool_calls" if calls else "stop")
    wrote = len(text + json.dumps(calls)) // 4  # a token is about four letters
    usage = {"prompt_tokens": read, "completion_tokens": wrote, "total_tokens": read + wrote}
    yield f"data: {json.dumps({'id': 'stand-in', 'object': 'chat.completion.chunk', 'created': 0, 'model': 'stand-in', 'choices': [], 'usage': usage})}\n\n"
    yield "data: [DONE]\n\n"
