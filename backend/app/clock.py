from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

GAME_TZ = ZoneInfo("Asia/Kolkata")   # the game's day rolls over at midnight here

LATE_GRACE = timedelta(minutes=10)   # yesterday's set still accepts answers until 00:10


def now() -> datetime:
    return datetime.now(GAME_TZ)


def today(at: datetime | None = None) -> date:
    return (at or now()).astimezone(GAME_TZ).date()


def day_closes_at(play_date: date) -> datetime:
    """After this moment no more answers are accepted for play_date."""
    return datetime.combine(play_date + timedelta(days=1), time(0), GAME_TZ) + LATE_GRACE

