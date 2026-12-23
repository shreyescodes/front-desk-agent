"""The rules of the conversation. No network, no model, no voice: just what is allowed to happen next.

Every method takes one thing that happened and returns the key of the line to say (see lines.py), or
None for nothing. The policy never acts. The desk acts, and only on what the policy returned.

    IDENTIFY -> CHOOSE -> READ_BACK -> AGREED -> WRITING -> BOOKED
                  ^            |          |         |-----> UNCONFIRMED
                  |            |          |         `-----> CHOOSE, only if the slot was taken
                  `------------'<---------'  (second thoughts)
    HANDED_OFF and LEFT can be reached from anywhere except WRITING.
"""

from collections.abc import Sequence
from datetime import datetime, timedelta
from enum import StrEnum

from core.clinic import Patient, Slot
from core.words import agrees, is_farewell, regrets


class State(StrEnum):
    IDENTIFY = "identify"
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


OVER = {State.BOOKED, State.UNCONFIRMED, State.HANDED_OFF, State.LEFT}
MAX_MISSES = 2  # wrong name or date of birth
MAX_ASKS = 3  # "is that a yes or a no?"
MAX_NUDGES = 4  # turns in a row that led nowhere
OFFER_IS_FRESH_FOR = timedelta(minutes=2)
LONGEST_CALL = 360.0  # seconds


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
        self.missing = ""  # which half of their details we last asked for
        self.misses = self.asks = self.nudges = 0
        self.repeated = False

    @property
    def over(self) -> bool:
        return self.state in OVER

    # --- moving forward -----------------------------------------------------------------------

    def still_need(self, *, has_name: bool, has_birth_date: bool) -> str | None:
        """Half an answer is not a wrong answer. Ask for the other half."""
        if self.state is not State.IDENTIFY:
            return self.nothing_useful()
        half = "need_birth_date" if has_name else "need_name" if has_birth_date else "need_identity"
        if half != self.missing:  # they have told us something new, so we are getting somewhere
            self.missing, self.nudges = half, 0
        return self._nudge(half)

    def matched(self, patient: Patient | None) -> str | None:
        """R7: 'no such patient' and 'wrong date of birth' look the same from outside."""
        if self.state is not State.IDENTIFY:
            return None
        if patient is None:
            self.misses += 1
            return "no_match" if self.misses < MAX_MISSES else self.hand_off("after two tries")
        self.patient, self.state, self.nudges = patient, State.CHOOSE, 0
        return "found"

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
        self.heard_at = None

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
            return self._nudge("need_identity")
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

    def _ask(self, line: str) -> str | None:
        """Say what it is about once more. Only a yes that comes after that counts."""
        self.asks, self.heard_at = self.asks + 1, None
        return line if self.asks <= MAX_ASKS else self.hand_off("could not get a clear yes or no")
