"""The rules of the conversation. No network, no model, no voice: just what is allowed to happen next.

Every method takes one thing that happened and returns the key of the line to say (see lines.py), or
None for nothing. The policy never acts. The desk acts, and only on what the policy returned.

    IDENTIFY -> CHOOSE -> READ_BACK -> AGREED -> WRITING -> BOOKED
                  ^            |          |         |-----> UNCONFIRMED
                  |            |          |         `-----> CHOOSE, only if the slot was taken
                  `------------'<---------'  (second thoughts)
    HANDED_OFF and LEFT can be reached from anywhere except WRITING.

    IDENTIFY -> REGISTER -> PHONE -> REGISTERING -> DETAILS -> CHOOSE   (nobody we know, and they say they are new)
    A no, or anything we cannot be sure of, on the way there: HANDED_OFF, and the front desk calls them back.
"""

from collections.abc import Sequence
from datetime import date, datetime, timedelta
from enum import StrEnum

from core.clinic import Patient, Slot
from core.words import agrees, details_right, is_farewell, regrets, wants_to_register


class State(StrEnum):
    IDENTIFY = "identify"
    # In these four the model has no say. Only the caller's own words count.
    REGISTER = "register"  # we could not find them, and asked if they are new
    PHONE = "phone"
    REGISTERING = "registering"  # the clinic is writing them down, or taking them out again
    DETAILS = "details"  # we read out what it wrote down, and asked if that is right
    CHOOSE = "choose"
    READ_BACK = "read_back"
    AGREED = "agreed"  # they said yes; nothing is sent until they have had a moment to add "but..."
    WRITING = "writing"
    BOOKED = "booked"
    UNCONFIRMED = "unconfirmed"
    HANDED_OFF = "handed_off"
    LEFT = "left"  # they said goodbye without booking


class Result(StrEnum):
    """How a booking attempt ended, as far as this call is concerned."""

    BOOKED = "booked"
    TAKEN = "taken"
    REFUSED = "refused"
    UNKNOWN = "unknown"


NEWCOMER = {State.REGISTER, State.PHONE, State.REGISTERING, State.DETAILS}
OVER = {State.BOOKED, State.UNCONFIRMED, State.HANDED_OFF, State.LEFT}
MAX_MISSES = 2  # wrong name or date of birth
MAX_ASKS = 3  # "is that a yes or a no?"
MAX_NUDGES = 4  # turns in a row that led nowhere
MAX_NUMBERS = 2  # tries at a phone number that did not work, and later corrections of one that did
MAX_WHO_ASKS = 5  # "what's your name?", "and your date of birth?", in all, however the halves come and go
OFFER_IS_FRESH_FOR = timedelta(minutes=2)
LONGEST_CALL = 360.0  # seconds
# What the front desk is told. Each one reads on after "Take over from the assistant: a caller we could not match, ".
NEW = "says they are new: register them, then book their visit"
NO_PHONE = "says they are new, but we could not get a phone number: register them, then book their visit"
NO_ANSWER = "says they are new, but the clinic's system did not answer: register them, then book their visit"
TAKEN_OUT = "is new, but we wrote their details down wrong. They are taken out again: register them, then book their visit"
STILL_THERE = (
    "says that their details are wrong, and we could not take them out: put them right, then book their visit"
)
NOT_SURE = "did not say if their details are right: check them, then book their visit"
NOT_FOUND = "says they are a patient, but we could not match them: check their details, then book their visit"
NEITHER = "no match, and we could not tell whether they are new"
NO_DETAILS = "we could not get their name and date of birth"


class Policy:
    def __init__(self) -> None:
        self.state = State.IDENTIFY
        self.patient: Patient | None = None
        self.options: list[Slot] = []
        self.offer: Slot | None = None
        self.heard_at: datetime | None = None  # when the read-back finished playing
        self.urgent: str | None = None
        self.reason = ""  # why we handed off, for the front desk
        self.regret = False  # they said no while the booking was already on its way
        self.says_new = False  # "I'm a new patient", before we asked
        self.newcomer: tuple[str, date] | None = None  # a name and birth date just as the caller said them
        self.made: Patient | None = None  # their record, made on this call. Theirs only once they agree to it
        self.may_be_made = False  # we asked the clinic to, and have not heard if it did
        self.details_heard = False  # to the end, and nothing else since
        self.missing = ""  # which half of their details we last asked for
        self.misses = self.asks = self.nudges = self.who_asks = 0
        self.pieces = self.corrections = 0  # of a phone number
        self.repeated = False

    @property
    def over(self) -> bool:
        return self.state in OVER

    @property
    def at_the_clinic(self) -> bool:
        """A record is being made, or taken out."""
        return self.state is State.REGISTERING

    # --- moving forward -----------------------------------------------------------------------

    def still_need(self, *, has_name: bool, has_birth_date: bool) -> str | None:
        """Half an answer is not a wrong answer. Ask for the other half."""
        if self.state is not State.IDENTIFY:
            return self.nothing_useful()
        half = "need_birth_date" if has_name else "need_name" if has_birth_date else "need_identity"
        if half != self.missing:  # they have told us something new, so we are getting somewhere
            self.missing, self.nudges = half, 0
        return self._ask_who(half)

    def matched(self, patient: Patient | None, as_said: tuple[str, date] | None = None) -> str | None:
        """R7: 'no such patient' and 'wrong date of birth' look the same from outside."""
        if self.state is not State.IDENTIFY:
            return None
        if patient:
            self.patient, self.state, self.nudges = patient, State.CHOOSE, 0
            return "found"
        self.misses, self.newcomer, self.asks = self.misses + 1, as_said, 0
        if self.says_new and as_said:  # they have answered the question already
            self.state = State.PHONE
            return "need_phone"
        if self.misses < MAX_MISSES:
            return "no_match"
        self.state = State.REGISTER
        return "new_patient"

    # --- somebody new -------------------------------------------------------------------------

    def new_or_not(self, words: str) -> str | None:
        """Their answer to "are you a new patient who would like to register?"."""
        if self.state is not State.REGISTER:
            return None
        answer = wants_to_register(words)
        if answer is None:
            return self.nothing_useful()
        if not answer:
            return self.hand_off(NOT_FOUND, "check_details")
        if not self.newcomer:  # what the model made of their name is not what they said
            return self.hand_off(NEW, "register_later")
        self.state, self.asks = State.PHONE, 0
        return "need_phone"

    def registering(self) -> tuple[str, date] | None:
        """They gave a phone number. Whom to write down, once and no more."""
        if self.state is not State.PHONE or not self.newcomer:
            return None
        self.state = State.REGISTERING
        return self.newcomer

    def registered(self, made: Patient) -> str | None:
        self.made = made  # also if they hung up meanwhile: somebody has to know about it
        self.may_be_made, self.asks = False, 0
        if self.state is not State.REGISTERING:
            return None
        self.state = State.DETAILS
        return "details"

    def not_registered(self, reason: str) -> str | None:
        """The same words whatever the reason (R7)."""
        if self.state is not State.REGISTERING:
            return None
        self.state = State.PHONE
        return self.hand_off(reason, "register_later")

    def only_a_piece(self) -> str | None:
        """Digits, but not a whole number. Misheard, or a breath: that deserves more tries than no answer does."""
        if self.state is not State.PHONE:
            return None
        self.pieces += 1
        return "phone_again" if self.pieces <= MAX_NUMBERS else self.nothing_useful()

    def correcting(self) -> bool:
        """The phone number is wrong. The record goes, and another one is made. Not for ever."""
        if self.state is not State.DETAILS or self.corrections >= MAX_NUMBERS:
            return False
        self.corrections, self.state = self.corrections + 1, State.REGISTERING
        return True

    def number_again(self, gone: bool) -> str | None:
        """The record with the wrong number is gone, so there is room for the right one."""
        if self.state is not State.REGISTERING or not gone:
            return self.taken_out(gone)
        self.state, self.made, self.asks, self.pieces = State.PHONE, None, 0, 0
        return "phone_again"

    def details_answered(self, words: str, wrong: bool = False) -> str | None:
        """Right: they are a patient now. Wrong: None, and the state says that the record has to go."""
        if self.state is not State.DETAILS:
            return None
        answer = False if wrong else details_right(words)
        if answer is False:
            self.state = State.REGISTERING
            return None
        if answer is None or not self.details_heard:  # a yes to something they have not heard is not a yes
            return self.nothing_useful()
        self.patient, self.state, self.nudges = self.made, State.CHOOSE, 0
        return "registered"

    def taken_out(self, gone: bool) -> str | None:
        if self.state is not State.REGISTERING:
            return None
        self.state = State.DETAILS
        if gone:
            self.made = None
        return self.hand_off(TAKEN_OUT if gone else STILL_THERE, "check_details")

    def offered(self, slots: Sequence[Slot]) -> str | None:
        """New times to choose from. Asking for other times also withdraws the one we read back."""
        if self.state not in (State.CHOOSE, State.READ_BACK):
            return None
        self.state, self.offer, self.heard_at = State.CHOOSE, None, None
        slots = list(slots)
        # The first, one from the middle and the last say more about a day than its first three half hours.
        self.options = slots if len(slots) <= 3 else [slots[0], slots[len(slots) // 2], slots[-1]]
        if self.options:
            self.nudges = 0
            return "options"
        return self._nudge("no_slots")

    def proposed(self, option: int) -> str | None:
        """The model may only point at a time we offered. It cannot name one of its own."""
        if self.state not in (State.CHOOSE, State.READ_BACK):
            return None
        if not 1 <= option <= len(self.options):
            return self._nudge("options" if self.options else "need_preference")
        self.offer, self.state = self.options[option - 1], State.READ_BACK
        self.heard_at, self.asks, self.nudges = None, 0, 0
        return "read_back"

    def read_back_heard(self, now: datetime) -> None:
        if self.state is State.READ_BACK:
            self.heard_at = now

    def changed_the_subject(self) -> None:
        """We said something else. A yes to "are you still there?" is not a yes to "shall I book it?"."""
        self.heard_at, self.details_heard = None, False

    def answered(self, label: str, words: str, read_back: str, now: datetime) -> str | None:
        """To book, two things must agree: the model's label and the caller's own words."""
        if self.state is not State.READ_BACK:
            return None
        if label in ("no", "change"):
            self.state, self.offer, self.heard_at = State.CHOOSE, None, None
            return "not_booked"
        if self.heard_at is None or now - self.heard_at > OFFER_IS_FRESH_FOR:
            return self._ask(
                "read_back"
            )  # a yes to something they never heard, or heard long ago, is not a yes
        if label == "yes" and agrees(words, read_back):
            self.state = State.AGREED
            return "sending"
        return self._ask("ask_again" if label == "yes" else "read_back")

    def second_thoughts(self) -> None:
        """They started talking again before we sent anything, so we have not sent anything."""
        if self.state is State.AGREED:
            self.state = State.READ_BACK

    def yes_stands(self) -> None:
        """What they added was only "thanks"."""
        if self.state is State.READ_BACK and self.heard_at:
            self.state = State.AGREED

    def sending(self) -> Slot | None:
        if self.state is not State.AGREED:
            return None
        self.state = State.WRITING
        return self.offer

    def wrote(self, result: Result) -> str | None:
        if self.state is not State.WRITING:
            return None
        if self.urgent:
            self.state = State.HANDED_OFF  # they were told to call 911; do not talk over that
            return None
        if result is Result.BOOKED:
            self.state = State.BOOKED
            return "booked"
        if result is Result.TAKEN:  # a clean no: nothing was written, so they may try again
            self.state, self.offer, self.heard_at, self.options = State.CHOOSE, None, None, []
            return "taken"
        if result is Result.REFUSED:
            self.state = State.CHOOSE
            return self.hand_off("the clinic's system refused the booking")
        self.state = State.UNCONFIRMED
        return "unconfirmed"

    # --- getting out --------------------------------------------------------------------------

    def hand_off(self, reason: str, line: str = "handoff") -> str | None:
        if self.over:
            return None
        if self.state is State.WRITING:
            return "still_waiting"  # leaving now would lose track of a booking
        self.state, self.reason = State.HANDED_OFF, reason
        return line

    def leave(self) -> str:
        self.state = State.LEFT
        return "left"

    def stop(self, kind: str) -> str:
        """R8. Works in every state, and one sign is enough."""
        self.urgent, self.reason = kind, kind
        if self.state is not State.WRITING:
            self.state = State.HANDED_OFF
        return kind

    def nothing_useful(self) -> str | None:
        """The model heard the caller but had nothing to do. Ask for whatever this stage needs."""
        if self.state is State.IDENTIFY:
            return self._ask_who("need_identity")
        if self.state is State.REGISTER:
            return self._once_more("new_or_not", NEITHER, "handoff")
        if self.state is State.PHONE:
            return self._once_more("phone_again", NO_PHONE, "register_later")
        if self.state is State.DETAILS:
            return self._once_more("details", NOT_SURE, "check_details")
        if self.state is State.CHOOSE:
            return self._nudge("options" if self.options else "need_preference")
        if self.state is State.READ_BACK:
            return self._ask("read_back")
        return None

    def afterwards(self, words: str, told: bool, ours: str = "") -> str:
        """They are still talking after the call is decided. Nobody leaves without hearing the result."""
        farewell = is_farewell(words, ours)
        if self.state is State.HANDED_OFF:
            return "handoff"
        if self.state is State.LEFT:
            return "goodbye" if farewell else "handoff"
        if not told:
            return str(self.state)
        if self.regret:  # they do not want it, or did not a moment ago. A person can undo it; we cannot.
            return "goodbye" if farewell and not regrets(words) else "handoff"
        if not self.repeated and not farewell:
            self.repeated = True
            return str(self.state)
        return "goodbye" if farewell else "handoff"

    # --- counting -----------------------------------------------------------------------------

    def _nudge(self, line: str) -> str | None:
        self.nudges += 1
        return line if self.nudges < MAX_NUDGES else self.hand_off("we were going round in circles")

    def _ask_who(self, line: str) -> str | None:
        """Each new half resets the count in a row. This one it does not."""
        self.who_asks += 1
        return self._nudge(line) if self.who_asks <= MAX_WHO_ASKS else self.hand_off(NO_DETAILS)

    def _once_more(self, line: str, reason: str, goodbye: str) -> str | None:
        self.asks += 1
        return line if self.asks < 2 else self.hand_off(reason, goodbye)

    def _ask(self, line: str) -> str | None:
        """Say what it is about once more. Only a yes that comes after that counts."""
        self.asks, self.heard_at = self.asks + 1, None
        return line if self.asks <= MAX_ASKS else self.hand_off("could not get a clear yes or no")
