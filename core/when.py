"""Clinic time. Slots are exact instants; anything a person hears is the clinic's wall clock."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

CLINIC_TZ = ZoneInfo("America/New_York")


class Clock:
    """The only place the code asks what time it is, so tests can answer instead."""

    def now(self) -> datetime:
        return datetime.now(UTC)


def spoken(at: datetime) -> str:
    """Tuesday, January 12 at 10 AM"""
    t = at.astimezone(CLINIC_TZ)
    minutes = f":{t.minute:02d}" if t.minute else ""
    return f"{t:%A, %B} {t.day} at {t.hour % 12 or 12}{minutes} {'AM' if t.hour < 12 else 'PM'}"


FURTHEST = timedelta(days=180)  # we never say the year, so nobody could hear that it is the wrong one


def window(day_from: object, day_to: object, now: datetime) -> tuple[datetime, datetime] | None:
    """The model's two dates as a search window. A missing one means "from today" or "for a week".

    None if they make no sense, are all in the past, or are too far away.
    """
    today = now.astimezone(CLINIC_TZ).date()
    try:
        first = max(today, date.fromisoformat(str(day_from))) if day_from else today
        last = date.fromisoformat(str(day_to)) if day_to else first + timedelta(days=7)
        last = min(last, first + timedelta(days=30), today + FURTHEST)
        start = max(datetime.combine(first, time.min, CLINIC_TZ), now + timedelta(hours=1))
        end = datetime.combine(last, time.max, CLINIC_TZ)
        return (start, end) if start < end else None
    except (ValueError, OverflowError):  # 30 February, or the year 9999
        return None
