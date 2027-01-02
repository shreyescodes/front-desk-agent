"""Indian English input for the booking model.

Adapted from Vaani's backend/llm_agent/booking_flow.py (parse_name, parse_day,
parse_time) and backend/stt/deepgram_stt.py at 781ed476b0249c3ba3dbefa688e325e947cf5853.
https://github.com/KathanModh259/vaani
Copyright (c) 2026 Kathan Modh. MIT license, see VAANI-LICENSE.

The clinic keeps the original transcript. Only the model gets these equivalent
English phrases. Vaani's own booking and confirmation actions are not used.
"""

import re
from collections.abc import Mapping

from core.policy import State
from core.words import ONES, urgent
from server.config import speech


def caller_language(env: Mapping[str, str]) -> str:
    """The local demo defaults to Indian English. Honour existing hosted language choices."""
    language = env.get("CALLER_LANGUAGE") or env.get("DEEPGRAM_LANGUAGE")
    if not language:
        return "en-IN" if speech(env) in ("local", "whisper") else "en"
    return "en-IN" if language.lower().replace("_", "-") == "en-in" else language


# Vaani also accepts bare answers. Our desk already handles those and initials.
# Restrict new introductions to the start of an answer ("book for myself" is not one).
_GREETING = r"^(?:(?:hello|hi|hey|namaste|yes|yeah|okay|ok|so|uh|um|er)[,.!\s]+)*"
_PREFIX = re.compile(_GREETING + r"(?:myself|my good name is|call me|(?:mera )?naam(?: hai)?)\b[,:\s]*", re.I)
_SPEAKING = re.compile(_GREETING + r"(?P<name>[a-z][a-z ’'.-]{1,39}?)\s+speaking\b", re.I)
_BOUNDARY = re.compile(r"[,;.!?]|\d|\b(?:born|dob|date of birth|my date of birth|and|speaking|hai)\b", re.I)
_NOT_A_NAME = re.compile(
    r"\b(?:book|appointment|tomorrow|today|monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"morning|afternoon|evening|please|thanks|thank|service|checkup|cleaning|cancel|reschedule|"
    r"yes|no|okay|ok|hello|hi|a|new|patient|back|later|now|again|sorry|wait|hold|what|calling|"
    r"this|is|my|you|i|am|i'm|the|for|to|about|with|at|not)\b",
    re.I,
)


def introduction(words: str) -> str:
    """Keep the exact name, including case and apostrophes, and any following birth date."""
    text = " ".join(words.split())
    if prefix := _PREFIX.match(text):
        rest = text[prefix.end() :]
        if not rest.strip(". ,!…?") and "naam" in prefix[0].lower():
            return "My name is..."
        candidate = _BOUNDARY.split(rest, maxsplit=1)[0].strip()
        tail = re.sub(r"^\s*(?:hai|speaking)\b", "", rest[len(candidate) :], flags=re.I)
    elif match := _SPEAKING.match(text):
        candidate, tail = match["name"], text[match.end() :]
    else:
        return words
    if (
        not re.fullmatch(r"[a-zA-Z][a-zA-Z ’'.-]{1,39}", candidate)
        or len(candidate.split()) > 4
        or _NOT_A_NAME.search(candidate)
    ):
        return words
    return f"My name is {candidate}{tail}"


# Relative days have meaning here only while choosing a future appointment.
_DAYS = {"aaj": "today", "kal": "tomorrow", "parso": "day after tomorrow", "parson": "day after tomorrow"}
_DAY = re.compile(r"\b(?:(dr\.?|doctor)\s+)?(aaj|kal|parso|parson)\b", re.I)
_HOUR = rf"(?:1[0-2]|[1-9]|{'|'.join(ONES[1:13])})"
_BAJE = re.compile(rf"(?<![\d:.])\b(?:at\s+)?({_HOUR})\s+baje\b", re.I)
# Two local voices transcribed "baje" this way. Only accept it after a day and an
# hour, never in isolation or in a doctor's name.
_HEARD_BAJE = re.compile(rf"\b(kal|aaj|parso)\s+({_HOUR})\s+beige?\b", re.I)
_AROUND = re.compile(
    rf"\b(?:around|about|round)\s+({_HOUR})\b(?=\s*(?:[?,!]|\.(?!\d)|$|(?:please|with|[ap]\.?m)\b))",
    re.I,
)


def for_model(words: str, state: State) -> str:
    if state not in (State.IDENTIFY, State.CHOOSE, State.READ_BACK) or urgent(words):
        return words
    if state is State.IDENTIFY:
        return introduction(words)
    when = _HEARD_BAJE.sub(r"\1 \2 baje", words)
    when = _DAY.sub(lambda match: match[0] if match[1] else _DAYS[match[2].lower()], when)
    when = _BAJE.sub(r"at \1", when)
    return _AROUND.sub(r"at \1", when)
