"""What the language model is told, and the five things it can ask for.

It is an ear, not a mouth: its text is thrown away. The tools on offer change with the state of the call,
and their descriptions carry what it needs to know right now, such as the times on offer.
"""

from datetime import datetime

from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema

from core.desk import Desk
from core.policy import State
from core.when import CLINIC_TZ, spoken

INSTRUCTIONS = """\
You listen to a phone call at a small clinic and turn each thing the caller says into one tool call.
You are never heard: any text you write is thrown away, and fixed lines are spoken for you.

- Call exactly one tool for each thing the caller says.
- Pass on only what the caller said. If they have not said it, pass null. Never guess a name, a date of
  birth, a day or a yes.
- Read numbers and dates the way they are spoken: "March fifth, nineteen eighty five" is 1985-03-05.
- "Next Friday", "tomorrow" and so on are counted from today, {today}, in the clinic's time zone.
- If the caller wants anything other than a new appointment, asks a medical question or asks for a
  person, use handoff.
- If they sound like they need urgent medical help, use handoff with reason "emergency" at once. If they
  may be thinking of hurting themselves, use reason "crisis". When in doubt, do it.
"""


def instructions(now: datetime) -> str:
    return INSTRUCTIONS.format(today=f"{now.astimezone(CLINIC_TZ):%A, %B %d, %Y}")


def tools_for(desk: Desk) -> ToolsSchema:
    policy = desk.policy
    decided = policy.over or policy.state in (State.AGREED, State.WRITING)
    tools = [_handoff(decided)]
    if policy.state is State.IDENTIFY:
        tools.append(_identify())
    if policy.state in (State.CHOOSE, State.READ_BACK):
        tools.append(_find(desk))
        if policy.options:
            tools.append(_propose(desk))
    if policy.state is State.READ_BACK:
        tools.append(_answer(desk))
    return ToolsSchema(standard_tools=tools)


def _identify() -> FunctionSchema:
    return FunctionSchema(
        name="identify_patient",
        description="Look the caller up. Put together what they said over several turns. Pass null for anything "
        "they have not said yet, and they will be asked for it.",
        properties={
            "full_name": {
                "type": ["string", "null"],
                "description": "First and last name. If they spelled it, use the spelling.",
            },
            "date_of_birth": {
                "type": ["string", "null"],
                "description": "YYYY-MM-DD, only with a day, a month and a year",
            },
        },
        required=["full_name", "date_of_birth"],
    )


def _find(desk: Desk) -> FunctionSchema:
    names = [d.name for d in desk.doctors]
    return FunctionSchema(
        name="find_slots",
        description="Search for open times. Also use it when they want something other than what was offered.",
        properties={
            "doctor": {
                "type": ["string", "null"],
                "enum": [*names, "any", None],
                "description": "'any' if they do not mind. null if they have not said.",
            },
            "day_from": {
                "type": ["string", "null"],
                "description": "First acceptable day, YYYY-MM-DD. Today for 'as soon as possible'. null if they have not said.",
            },
            "day_to": {
                "type": ["string", "null"],
                "description": "Last acceptable day, YYYY-MM-DD. Same as day_from for one day. null if open.",
            },
            "part_of_day": {"type": "string", "enum": ["any", "morning", "afternoon"]},
            "exact_time": {
                "type": ["string", "null"],
                "description": "24-hour HH:MM, only if they named a time, such as 'at ten' or 'half past two'",
            },
        },
        required=["doctor", "day_from", "day_to", "part_of_day", "exact_time"],
    )


def _propose(desk: Desk) -> FunctionSchema:
    slots = desk.policy.options
    offered = "; ".join(f"{i} = {s.doctor.name}, {spoken(s.starts_at)}" for i, s in enumerate(slots, 1))
    return FunctionSchema(
        name="propose_booking",
        description=f"They picked one of the times just offered: {offered}.",
        properties={"option": {"type": "integer", "enum": list(range(1, len(slots) + 1))}},
        required=["option"],
    )


def _answer(desk: Desk) -> FunctionSchema:
    offer = desk.policy.offer
    what = f"{offer.doctor.name}, {spoken(offer.starts_at)}" if offer else "the appointment"
    return FunctionSchema(
        name="caller_answer",
        description=f"They were asked whether to book {what}. Label what they said.",
        properties={
            "answer": {
                "type": "string",
                "enum": ["yes", "no", "change", "unclear"],
                "description": "yes: a plain yes to exactly this. no: they do not want it. change: they want a "
                "different time or doctor but did not say which (if they did, use find_slots instead). "
                "unclear: anything else, including a question or a yes with conditions.",
            }
        },
        required=["answer"],
    )


def _handoff(decided: bool) -> FunctionSchema:
    """Once the booking is decided the model is only a second pair of ears for an emergency. It has to call
    something, so it needs a way to say that there is none."""
    alarms = ["emergency", "crisis"]
    reasons = [*alarms, "neither"] if decided else ["asked_for_a_person", "not_a_booking", "medical_question", *alarms]  # fmt: skip
    return FunctionSchema(
        name="handoff",
        description="The booking is already dealt with. Does what they just said sound like an emergency?"
        if decided
        else "Pass the caller to a person at the front desk.",
        properties={"reason": {"type": "string", "enum": reasons}},
        required=["reason"],
    )
