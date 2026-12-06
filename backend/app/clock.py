from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

GAME_TZ = ZoneInfo("Asia/Kolkata")   # the game's day rolls over at midnight here

LATE_GRACE = timedelta(minutes=10)   # yesterday's set still accepts answers until 00:10
FINALIZE_MARGIN = timedelta(minutes=2)   # let in-flight submits commit before rescoring
FINALIZE_AT = time(0, 30)            # the scheduled finalize job runs at 00:30


def now() -> datetime:
    return datetime.now(GAME_TZ)


def today(at: datetime | None = None) -> date:
    return (at or now()).astimezone(GAME_TZ).date()


def day_closes_at(play_date: date) -> datetime:
    """After this moment no more answers are accepted for play_date."""
    return datetime.combine(play_date + timedelta(days=1), time(0), GAME_TZ) + LATE_GRACE


def can_finalize(play_date: date, at: datetime | None = None) -> bool:
    """True once the day has closed (midnight + grace) plus a small safety margin."""
    return (at or now()) >= day_closes_at(play_date) + FINALIZE_MARGIN


def finalizes_at(play_date: date) -> datetime:
    """When the scheduled job will finalize play_date (shown to players)."""
    return datetime.combine(play_date + timedelta(days=1), FINALIZE_AT, GAME_TZ)
