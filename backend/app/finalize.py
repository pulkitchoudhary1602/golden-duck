"""Day closing.

Points are final at submit time (answer tiers, app/scoring.py), so closing a day no
longer rescores anything. finalize_day() only:
  - copies points into final_points for any row that lacks it (rows from the old
    rarity scoring that were never finalized; new rows already have final_points),
  - records the day in scored_days (players, submissions).
It still never runs before the day has closed (midnight IST + LATE_GRACE, plus
FINALIZE_MARGIN). /result no longer depends on it: a day is "final" once closed.
"""
from datetime import date, datetime, timedelta

from app.auth import ApiError
from app.clock import can_finalize, day_closes_at, now, today

DAY_CLOSED = "Yesterday's game has closed."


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


def is_final(cur, play_date: date) -> bool:
    cur.execute("SELECT 1 FROM scored_days WHERE play_date = %s", (play_date,))
    return cur.fetchone() is not None


def finalize_day(conn, play_date: date, force: bool = False,
                 at: datetime | None = None) -> dict:
    """Close one day (see the module docstring). Never runs before the day has closed.
    Safe to call repeatedly and from several processes (per-day advisory lock).
    Returns a summary dict; status is 'open', 'already', 'empty' (no submissions,
    nothing written) or 'finalized'."""
    if not can_finalize(play_date, at):
        return {"play_date": play_date.isoformat(), "status": "open"}

    with conn:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))",
                        ("final-" + play_date.isoformat(),))
            if is_final(cur, play_date) and not force:
                return {"play_date": play_date.isoformat(), "status": "already"}

            cur.execute("SELECT COUNT(*), COUNT(DISTINCT user_id) FROM submissions "
                        "WHERE play_date = %s", (play_date,))
            n_subs, players = cur.fetchone()
            if not n_subs:                # nobody played: nothing to record, write nothing
                return {"play_date": play_date.isoformat(), "status": "empty"}

            # Points are final at submit; only old rows can lack final_points.
            cur.execute("UPDATE submissions SET final_points = points "
                        "WHERE play_date = %s AND final_points IS NULL", (play_date,))
            changed = cur.rowcount
            cur.execute(
                "INSERT INTO scored_days (play_date, players, submissions) VALUES (%s, %s, %s) "
                "ON CONFLICT (play_date) DO UPDATE SET finalized_at = now(), "
                "players = EXCLUDED.players, submissions = EXCLUDED.submissions",
                (play_date, players, n_subs))
    return {"play_date": play_date.isoformat(), "status": "finalized",
            "players": players, "submissions": n_subs, "filled_final_points": changed}


def finalize_pending(conn, at: datetime | None = None) -> list[dict]:
    """Finalize every closed day that has submissions but no scored_days row."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT s.play_date FROM submissions s "
            "WHERE NOT EXISTS (SELECT 1 FROM scored_days d WHERE d.play_date = s.play_date) "
            "ORDER BY 1")
        days = [r[0] for r in cur.fetchall()]
    conn.rollback()                       # end the read-only transaction before writing
    return [finalize_day(conn, d, at=at) for d in days if can_finalize(d, at)]
