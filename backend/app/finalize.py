"""End-of-day rescoring.

During the day each valid answer gets provisional points from the answer shares
seen so far (submissions.points, never overwritten). Once the day has closed
(midnight IST + LATE_GRACE, plus FINALIZE_MARGIN), finalize_day() recomputes every
valid answer from the day's final shares with the same rarity_points() function and
stores it in submissions.final_points. A row in scored_days marks the day as final.
"""
from collections import Counter
from datetime import date, datetime, timedelta

from psycopg2.extras import execute_values

from app.auth import ApiError
from app.clock import can_finalize, day_closes_at, now, today
from app.scoring import rarity_points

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
    """Compute final points for one day. Never runs before the day has closed.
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

            cur.execute(
                "SELECT submission_id, user_id, question_id, matched_key, is_valid, points "
                "FROM submissions WHERE play_date = %s", (play_date,))
            subs = cur.fetchall()
            if not subs:                  # nobody played: nothing to score, write nothing
                return {"play_date": play_date.isoformat(), "status": "empty"}

            # Final shares: valid answers per (question, answer) and per question.
            per_answer = Counter((q, k) for _, _, q, k, valid, _ in subs if valid)
            per_question = Counter(q for _, _, q, _, valid, _ in subs if valid)

            updates, changed = [], 0
            for sid, _, q, k, valid, provisional in subs:
                final = rarity_points(per_answer[(q, k)], per_question[q]) if valid else 0
                updates.append((sid, final))
                changed += final != provisional
            if updates:
                execute_values(
                    cur,
                    "UPDATE submissions s SET final_points = v.fp "
                    "FROM (VALUES %s) AS v(id, fp) WHERE s.submission_id = v.id",
                    updates, template="(%s::bigint, %s::int)")

            players = len({u for _, u, _, _, _, _ in subs})
            cur.execute(
                "INSERT INTO scored_days (play_date, players, submissions) VALUES (%s, %s, %s) "
                "ON CONFLICT (play_date) DO UPDATE SET finalized_at = now(), "
                "players = EXCLUDED.players, submissions = EXCLUDED.submissions",
                (play_date, players, len(subs)))
    return {"play_date": play_date.isoformat(), "status": "finalized",
            "players": players, "submissions": len(subs), "changed": changed}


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
