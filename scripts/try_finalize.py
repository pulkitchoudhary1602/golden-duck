"""Check end-of-day rescoring against the real database, on fake past days.

Usage (from the repo root):  python scripts\\try_finalize.py

Writes test rows only for 1999-01-01 / 1999-01-02 and users named test_fin_*, and
removes them again (also at the start, in case an earlier run was interrupted).
Today's data is never touched. Exits 1 if any check fails.
"""
import subprocess
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

import psycopg2

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app.auth import ApiError  # noqa: E402
from app.clock import GAME_TZ, today  # noqa: E402
from app.config import DATABASE_URL  # noqa: E402
from app.finalize import finalize_day, resolve_play_date  # noqa: E402
from app.scoring import MIN_SAMPLE, PROVISIONAL_POINTS, rarity_points  # noqa: E402

SMALL, BIG = date(1999, 1, 1), date(1999, 1, 2)
failures = 0


def check(label, ok, extra=""):
    global failures
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f"  ({extra})" if extra else ""))


def ist(d, hh, mm):
    return datetime.combine(d, time(hh, mm), GAME_TZ)


def cleanup(cur):
    cur.execute("DELETE FROM submissions WHERE play_date IN (%s, %s)", (SMALL, BIG))
    cur.execute("DELETE FROM scored_days WHERE play_date IN (%s, %s)", (SMALL, BIG))
    cur.execute("DELETE FROM users WHERE username LIKE 'test\\_fin\\_%%'")


def add(cur, day, qid, rows):
    """rows: list of (label, matched_key or None, is_valid). Provisional points = 50/0."""
    ids = {}
    for i, (label, key, valid) in enumerate(rows):
        cur.execute("INSERT INTO users (username) VALUES (%s) RETURNING user_id",
                    (f"test_fin_{day.day}_{i:03d}",))
        uid = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO submissions (user_id, play_date, question_id, raw_answer, matched_key, "
            "match_method, is_valid, points, elapsed_ms) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING submission_id",
            (uid, day, qid, label, key, "alias" if key else "unmatched", valid,
             PROVISIONAL_POINTS if valid else 0, 25000 if label == "timeout" else 3000))
        ids.setdefault(label, []).append(cur.fetchone()[0])
    return ids


def finals(cur, ids):
    cur.execute("SELECT submission_id, final_points FROM submissions WHERE submission_id = ANY(%s)",
                ([i for v in ids.values() for i in v],))
    return dict(cur.fetchall())


def main():
    conn = psycopg2.connect(DATABASE_URL)
    cur = conn.cursor()
    with conn:
        cleanup(cur)
        cur.execute("SELECT question_id FROM questions ORDER BY question_id LIMIT 1")
        qid = cur.fetchone()[0]
    try:
        # ---- 1. small day: under MIN_SAMPLE valid answers -> everyone gets 50 ----
        with conn:
            small = add(cur, SMALL, qid, [("common", "K_A", True)] * 7 + [("rare", "K_B", True)] * 2
                        + [("wrong", "K_X", False), ("timeout", None, False)])
        r = finalize_day(conn, SMALL)
        f = finals(cur, small)
        check(f"under {MIN_SAMPLE} valid answers: every valid answer gets {PROVISIONAL_POINTS}",
              r["status"] == "finalized" and
              all(f[i] == PROVISIONAL_POINTS for i in small["common"] + small["rare"]), f"{r}")
        check("invalid and timed-out answers score 0",
              all(f[i] == 0 for i in small["wrong"] + small["timeout"]))

        # ---- 2. big day: 30+ valid answers -> real rarity points ----
        rows = ([("common", "K_A", True)] * 30 + [("mid", "K_B", True)] * 8
                + [("rare", "K_C", True)] * 2 + [("wrong", "K_X", False)] * 2
                + [("timeout", None, False)])
        with conn:
            big = add(cur, BIG, qid, rows)
        r = finalize_day(conn, BIG)
        f = finals(cur, big)
        pa, pb, pc = (f[big[k][0]] for k in ("common", "mid", "rare"))
        check("30+ valid answers: points follow rarity_points on the final shares",
              (pa, pb, pc) == (rarity_points(30, 40), rarity_points(8, 40), rarity_points(2, 40)),
              f"common={pa} mid={pb} rare={pc}")
        check("rare answers score higher (rare > mid > common)", pc > pb > pa, f"{pc} > {pb} > {pa}")
        check("everyone with the same answer gets the same points",
              len({f[i] for i in big["common"]}) == 1)
        check("invalid and timed-out answers score 0 on a big day",
              all(f[i] == 0 for i in big["wrong"] + big["timeout"]))
        cur.execute("SELECT players, submissions FROM scored_days WHERE play_date = %s", (BIG,))
        check("scored_days row written", cur.fetchone() == (len(rows), len(rows)))
        conn.rollback()

        # ---- 3. re-running gives identical results ----
        before = f
        r2 = finalize_day(conn, BIG)
        check("re-run without --force does nothing", r2["status"] == "already", f"{r2}")
        r3 = finalize_day(conn, BIG, force=True)
        check("re-run with --force gives identical points",
              r3["status"] == "finalized" and finals(cur, big) == before)
        conn.rollback()

        # ---- 4. --force after deleting test rows (via the CLI) ----
        with conn:
            cur.execute("DELETE FROM submissions WHERE submission_id = ANY(%s)", (big["rare"],))
        out = subprocess.run([sys.executable, str(ROOT / "scripts" / "finalize_day.py"),
                              BIG.isoformat(), "--force"], capture_output=True, text=True)
        f = finals(cur, {k: v for k, v in big.items() if k != "rare"})
        check("--force after deleting rows recomputes from what is left",
              "finalized" in out.stdout and f[big["common"][0]] == rarity_points(30, 38)
              and f[big["mid"][0]] == rarity_points(8, 38), out.stdout.strip() or out.stderr[-300:])
        cur.execute("SELECT submissions FROM scored_days WHERE play_date = %s", (BIG,))
        check("scored_days count updated after --force", cur.fetchone()[0] == len(rows) - 2)
        conn.rollback()

        # ---- 5. never finalize a day that has not closed ----
        t = today()
        r = finalize_day(conn, t)
        cur.execute("SELECT 1 FROM scored_days WHERE play_date = %s", (t,))
        check("today is never finalized", r["status"] == "open" and cur.fetchone() is None, f"{r}")
        conn.rollback()
        d = date(2026, 3, 10)
        r = finalize_day(conn, d, at=ist(d + timedelta(days=1), 0, 11))
        check("a day is not finalized at 00:11 next day (closes 00:10, +2 min margin)",
              r["status"] == "open", f"{r}")

        empty = date(1999, 1, 3)
        r = finalize_day(conn, empty)
        cur.execute("SELECT 1 FROM scored_days WHERE play_date = %s", (empty,))
        check("a closed day with no answers writes nothing", r["status"] == "empty"
              and cur.fetchone() is None, f"{r}")
        conn.rollback()

        # ---- 6. which day a submission counts for ----
        check("23:59, answering that day's set -> accepted for that day",
              resolve_play_date(d, at=ist(d, 23, 59)) == d)
        check("00:05 next day, answering yesterday's set -> accepted (grace)",
              resolve_play_date(d, at=ist(d + timedelta(days=1), 0, 5)) == d)
        try:
            resolve_play_date(d, at=ist(d + timedelta(days=1), 0, 11))
            check("00:11 next day, answering yesterday's set -> rejected", False, "accepted")
        except ApiError as e:
            check("00:11 next day, answering yesterday's set -> rejected (409 day_closed)",
                  e.status_code == 409 and e.code == "day_closed", f"{e.status_code} {e.error}")
        try:
            resolve_play_date(d - timedelta(days=1), at=ist(d + timedelta(days=1), 0, 5))
            check("two days ago -> rejected", False, "accepted")
        except ApiError as e:
            check("two days ago -> rejected (409)", e.status_code == 409)
        try:
            resolve_play_date(d + timedelta(days=1), at=ist(d, 23, 59))
            check("tomorrow's set -> rejected", False, "accepted")
        except ApiError as e:
            check("tomorrow's set -> rejected (400)", e.status_code == 400)
        check("no play_date (older pages) -> today", resolve_play_date(None) == today())
    finally:
        conn.rollback()
        with conn:
            cleanup(cur)
        conn.close()
    print(f"\n{'ALL CHECKS PASSED' if not failures else f'{failures} CHECK(S) FAILED'}"
          " (test rows removed)")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
