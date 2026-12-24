"""When a doctor sees people: the usual week, and the days that are different. Times are on the clinic's wall."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

Range = tuple[time, time]


@dataclass(frozen=True)
class Special:
    """Closed, or open longer than usual. No times: all day."""

    first: date
    last: date
    closed: bool
    opens: time | None = None
    closes: time | None = None

    @property
    def range(self) -> Range:
        return self.opens or time.min, self.closes or time.max


def starts(day: date, usual: Iterable[Range], special: Iterable[Special], minutes: int) -> list[time]:
    """Every time a visit can begin and still end before the door closes."""
    opened, shut = _plan(day, usual, special)
    visit, found = timedelta(minutes=minutes), []
    for opens, closes in opened:
        at, until = datetime.combine(day, opens), datetime.combine(day, closes)
        while at + visit <= until:
            if not any(_overlap((at.time(), (at + visit).time()), s) for s in shut):
                found.append(at.time())
            at += visit
    return found


def inside(day: date, begins: time, ends: time, usual: Iterable[Range], special: Iterable[Special]) -> bool:
    opened, shut = _plan(day, usual, special)
    whole = any(opens <= begins and ends <= closes for opens, closes in opened)
    return whole and not any(_overlap((begins, ends), s) for s in shut)


def _plan(day: date, usual: Iterable[Range], special: Iterable[Special]) -> tuple[list[Range], list[Range]]:
    """Open, and closed whatever else it says. Openings that touch are one, so that visits do not overlap."""
    today = [s for s in special if s.first <= day <= s.last]
    opened: list[Range] = []
    for opens, closes in sorted([*usual, *(s.range for s in today if not s.closed)]):
        if opened and opens <= opened[-1][1]:
            opened[-1] = opened[-1][0], max(closes, opened[-1][1])
        else:
            opened.append((opens, closes))
    return opened, [s.range for s in today if s.closed]


def _overlap(a: Range, b: Range) -> bool:
    return a[0] < b[1] and b[0] < a[1]
