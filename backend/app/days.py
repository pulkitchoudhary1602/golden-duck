"""Which day an answer counts for, and when a day closes.

Points are final at submit (answer tiers), so a day needs no end-of-day step: once
it has closed (midnight IST + LATE_GRACE) no more answers arrive and its results,
percentile included, stop changing. /result reports that as final = true.
"""
from datetime import date, datetime, timedelta

from app.auth import ApiError
from app.clock import day_closes_at, now, today

DAY_CLOSED = "Yesterday's game has closed."


def is_closed(play_date: date, at: datetime | None = None) -> bool:
    """True once no more answers are accepted for play_date."""
    return (at or now()) >= day_closes_at(play_date)


def resolve_play_date(requested: date | None, at: datetime | None = None) -> date:
    """Which day a submission counts for. Today's set is always open; yesterday's
    set stays open until midnight + LATE_GRACE so a question started at 23:59 can
    still be answered. Anything older is closed (409, code day_closed)."""
    at = at or now()
    current = today(at)
    if requested is None or requested == current:
        return current
    if requested > current:
        raise ApiError(400, "That day hasn't started yet.")
    if requested == current - timedelta(days=1) and at < day_closes_at(requested):
        return requested
    raise ApiError(409, DAY_CLOSED, code="day_closed")
