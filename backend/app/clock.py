from datetime import datetime
from zoneinfo import ZoneInfo

GAME_TZ = ZoneInfo("Asia/Kolkata")   # the game's day rolls over at midnight here


def today():
    return datetime.now(GAME_TZ).date()