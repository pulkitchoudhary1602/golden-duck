"""Which day an answer counts for, when a day closes, and that the old end-of-day
finalize step is gone. Replaces try_finalize.py.

Usage (repo root):  backend\\.venv\\Scripts\\python.exe scripts\\try_days.py
Reads the database schema only; writes nothing. Exits 1 if any check fails.
"""
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

import psycopg2

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app.auth import ApiError  # noqa: E402
from app.clock import GAME_TZ, today  # noqa: E402
from app.config import DATABASE_URL  # noqa: E402
from app.days import is_closed, resolve_play_date  # noqa: E402

passes = failures = 0


def check(label, ok, extra=""):
    global passes, failures
    passes += bool(ok)
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f"  ({extra})" if extra else ""))


def ist(d, hh, mm):
    return datetime.combine(d, time(hh, mm), GAME_TZ)


def rejected(requested, at, status):
    try:
        resolve_play_date(requested, at=at)
        return False, "accepted"
    except ApiError as e:
        return e.status_code == status, f"{e.status_code} {e.code} {e.error}"


def main():
    d = date(2026, 3, 10)
    nxt = d + timedelta(days=1)

    print("-- which day an answer counts for")
    check("23:59, answering that day's set -> accepted for that day",
          resolve_play_date(d, at=ist(d, 23, 59)) == d)
    check("00:05 next day, answering yesterday's set -> accepted (grace)",
          resolve_play_date(d, at=ist(nxt, 0, 5)) == d)
    check("00:09 next day -> still accepted", resolve_play_date(d, at=ist(nxt, 0, 9)) == d)
    ok, why = rejected(d, ist(nxt, 0, 10), 409)
    check("00:10 next day, answering yesterday's set -> rejected (409)", ok, why)
    try:
        resolve_play_date(d, at=ist(nxt, 0, 11))
        check("00:11 -> rejected with code day_closed", False, "accepted")
    except ApiError as e:
        check("00:11 -> rejected with code day_closed", e.code == "day_closed", e.code)
    ok, why = rejected(d - timedelta(days=1), ist(nxt, 0, 5), 409)
    check("two days ago -> rejected (409)", ok, why)
    ok, why = rejected(nxt, ist(d, 23, 59), 400)
    check("tomorrow's set -> rejected (400)", ok, why)
    check("no play_date (older pages) -> today", resolve_play_date(None) == today())

    print("-- when a day is final (closed)")
    check("not closed at 23:59 the same day", not is_closed(d, at=ist(d, 23, 59)))
    check("not closed at 00:09 next day (grace)", not is_closed(d, at=ist(nxt, 0, 9)))
    check("closed at 00:10 next day", is_closed(d, at=ist(nxt, 0, 10)))
    check("today is never closed", not is_closed(today()))
    check("yesterday is closed after the grace window",
          is_closed(d, at=ist(nxt, 12, 0)))

    print("-- the finalize step is gone")
    main_src = (ROOT / "backend" / "app" / "main.py").read_text(encoding="utf-8")
    check("main.py schedules no finalize job and has no startup catch-up",
          "finalize" not in main_src.lower(), "")
    check("app/finalize.py and scripts/finalize_day.py are deleted",
          not (ROOT / "backend" / "app" / "finalize.py").exists()
          and not (ROOT / "scripts" / "finalize_day.py").exists())
    app_src = "".join(p.read_text(encoding="utf-8")
                      for p in (ROOT / "backend" / "app").glob("*.py"))
    check("no app code mentions final_points or scored_days",
          "final_points" not in app_src and "scored_days" not in app_src)
    with psycopg2.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT to_regclass('public.scored_days'), "
                    "(SELECT COUNT(*) FROM information_schema.columns WHERE table_schema = "
                    "'public' AND table_name = 'submissions' AND column_name = 'final_points')")
        reg, cols = cur.fetchone()
    check("database: scored_days and submissions.final_points are dropped (021)",
          reg is None and cols == 0, f"{reg} {cols}")

    print(f"\n{passes}/{passes + failures} passed. "
          f"{'ALL CHECKS PASSED' if not failures else f'{failures} CHECK(S) FAILED'}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
