"""Every sentence a caller can hear. The clinic can read this file and approve it.

The blanks are filled only from the clinic's own records (a Slot, a Patient), never from anything the
model wrote. That is what makes "the model has no voice" true: its tool arguments cannot leak in either.
"""

from collections.abc import Sequence

from core.clinic import Doctor, Patient, Slot
from core.when import spoken

CLINIC_NAME = "Lakeside Family Clinic"

FIXED = {
    "greeting": (
        f"Thanks for calling {CLINIC_NAME}. If this is an emergency, please hang up and call 911. "
        "I'm an automated assistant on a recorded line, and I can book visits and register new patients. "
        "What's your full name and date of birth?"
    ),
    "need_identity": "To find you, I need your full name and date of birth.",
    "need_birth_date": "And what's your date of birth?",
    "need_name": "And what's your full name?",
    "found": "Thanks, I found you.",
    # To say it again the same way is to be misheard the same way. Spelled out, it is another chance.
    # One question at a time: people stop for breath after the letters. need_birth_date comes next.
    "no_match": "I couldn't match those details. Could you spell your last name for me, letter by letter?",
    "clarify_last": (
        "I may have missed a letter. Please spell your last name again. "
        "You can say double for a repeated letter."
    ),
    # The same for everybody we could not find (R7): no such person, or the wrong birth date.
    "new_patient": "I still couldn't find you. Are you a new patient who would like to register?",
    "new_or_not": "Sorry, I didn't get that. Are you new to the clinic? Please say yes or no.",
    "spell_first": "Okay, let's get you registered. Please spell your first name for me, letter by letter.",
    "spell_first_again": "Let's go letter by letter. How do you spell your first name?",
    "spell_last": "Thanks. And your last name, letter by letter?",
    "spell_last_again": "Could you spell your last name again? You can say double for a repeated letter.",
    "born_again": "What's your date of birth? Please say the month by its name.",
    "need_phone": "Thanks. What's the best phone number to reach you?",
    "phone_again": (
        "Sorry, I need all ten digits of your phone number. Could you say them slowly, one at a time?"
    ),
    "what_is_wrong": "Sorry about that. What should I change: your name, your date of birth or your phone number?",
    "registered": "Thanks, you're registered.",
    # Nobody is put through to anyone. The front desk gets a job with the reason, and calls them back.
    "register_later": (
        "Okay. I can't register you on this call, but the front desk will call you back to register you "
        "and book your visit. Thanks for calling. Goodbye."
    ),
    "check_details": (
        "Okay. The front desk will call you back to check your details and book your visit. "
        "Thanks for calling. Goodbye."
    ),
    "no_slots": "I'm sorry, there's no availability then. Is there another date that works for you?",
    "shall_i": "Shall I book it?",
    "yes_or_no": "Is that a yes or a no?",
    "not_booked": "Okay, I haven't booked anything. What would you like instead?",
    "sending": "One moment while I send that to the clinic.",
    "one_moment": "One moment while I check.",
    "still_waiting": "I'm still waiting for the clinic's system.",
    "already_sent": "It's already on its way to the clinic, so let me see what they say.",
    "if_not": "If you don't want it any more, tell me now and the front desk will call you about it.",
    "taken": "That time was just taken, so I haven't booked it. Would you like a different time?",
    "unconfirmed": (
        "I've sent the request, but the clinic's system hasn't confirmed it, so please don't count on "
        "it yet. The front desk will call you back."
    ),
    "already_checking": "The front desk still has to call you about an earlier request. They'll be in touch.",
    "schedule_down": (
        "I can't reach the clinic's schedule right now. The front desk will call you back to book. "
        "Thanks for calling. Goodbye."
    ),
    "handoff": "I'll ask the front desk to call you back. Thanks for calling. Goodbye.",
    "no_advice": (
        "I can't give medical advice. I'll ask the front desk to call you back. Thanks for calling. Goodbye."
    ),
    "emergency": "This may be an emergency. Please hang up and call 911 now.",
    "crisis": "Please call or text 988 now to reach someone who can help. If you are in danger, call 911.",
    "didnt_catch": "Sorry, I didn't catch that. Could you say it again?",
    "still_there": "Are you still there?",
    "left": "Okay, I haven't booked anything. Thanks for calling. Goodbye.",
    "goodbye": "Thanks for calling. Goodbye.",
}


def need_preference(doctors: Sequence[Doctor]) -> str:
    names = " or ".join(d.name for d in doctors) or "a doctor"
    return f"Would you like to see {names}, and which day works best?"


UNAVAILABLE = "I'm sorry, that date isn't available."


def options(slots: Sequence[Slot], *, other_dates: bool = False) -> str:
    """Dr. Patel has Tuesday, January 12 at 9 AM, 1:30 PM, or Wednesday, January 13 at 9 AM. ..."""
    same_doctor = len({s.doctor for s in slots}) == 1
    times, day = [], ""
    for s in slots:
        when = spoken(s.starts_at)
        today, _, time = when.partition(" at ")
        times.append((time if today == day else when) + ("" if same_doctor else f" with {s.doctor.name}"))
        day = today
    listed = times[0] if len(times) == 1 else ", ".join(times[:-1]) + f", or {times[-1]}"
    question = "Would that work?" if len(times) == 1 else "Which would you like?"
    if other_dates and len(times) > 1:
        question = "Which date works better for you?"
    offer = f"{slots[0].doctor.name if same_doctor else 'The clinic'} has {listed}. {question}"
    return f"{UNAVAILABLE} {offer}" if other_dates else offer


def read_back(slot: Slot, patient: Patient) -> str:
    return f"That's {slot.doctor.name}, {spoken(slot.starts_at)}, for {patient.name}."


def ask_again(slot: Slot) -> str:
    return f"Just to be sure, that's {slot.doctor.name}, {spoken(slot.starts_at)}."


def booked(slot: Slot) -> str:
    return f"You're booked with {slot.doctor.name}, {spoken(slot.starts_at)}."


def details(new: Patient) -> str:
    """What the clinic has now written down about somebody who is new. They say if it is right. Gowda and Gauda sound
    the same, so the names are spelled too."""
    n = new.phone
    phone = ", ".join(" ".join(part) for part in (n[:-7], n[-7:-4], n[-4:]) if part)
    born = f"{new.born:%B} {new.born.day}, {new.born.year}"
    first, last = (f"{name}, {letter_by_letter(name)}" for name in (new.first_name, new.last_name))
    return f"I've written down {first}. {last}. Born {born}, phone number {phone}. Is that right?"


def letter_by_letter(name: str) -> str:
    return " ".join(c for c in name.upper() if c.isalpha())
