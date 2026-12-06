"""Check day closing against the real database, on fake past days.

Usage (from the repo root):  backend\\.venv\\Scripts\\python.exe scripts\\try_finalize.py

Points are final at submit (answer tiers), so finalize_day() only fills final_points
for old rows that lack it and records the day in scored_days. This checks that, plus
which day a submission counts for.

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

OLD, NEW = date(1999, 1, 1), date(1999, 1, 2)
failures = passes = 0


def check(label, ok, extra=""):
    global failures, passes
    failures += not ok
    passes += bool(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f"  ({extra})" if extra else ""))


def ist(d, hh, mm):
    return datetime.combine(d, time(hh, mm), GAME_TZ)


def cleanup(cur):
    cur.execute("DELETE FROM submissions WHERE play_date IN (%s, %s)", (OLD, NEW))
    cur.execute("DELETE FROM scored_days WHERE play_date IN (%s, %s)", (OLD, NEW))
    cur.execute("DELETE FROM users WHERE username LIKE 'test\\_fin\\_%%'")


def add(cur, day, qid, rows):
    """rows: (label, points, final_points or None, tier or None). Returns {label: [ids]}."""
    ids = {}
    for i, (label, pts, final, tier) in enumerate(rows):
        cur.execute("INSERT INTO users (username) VALUES (%s) RETURNING user_id",
                    (f"test_fin_{day.day}_{i:03d}",))
        uid = cur.fetchone()[0]
        valid = pts > 0
        cur.execute(
            "INSERT INTO submissions (user_id, play_date, question_id, raw_answer, matched_key, "
            "match_method, is_valid, points, final_points, tier, tier_version, elapsed_ms) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 3000) RETURNING submission_id",
            (uid, day, qid, label, "K" if valid else None, "alias" if valid else "unmatched",
             valid, pts, final, tier, "rules-v1" if tier else None))
        ids.setdefault(label, []).append(cur.fetchone()[0])
    return ids


def finals(cur, ids):
    cur.execute("SELECT submission_id, final_points FROM submissions "
                "WHERE submission_id = ANY(%s)", ([i for v in ids.values() for i in v],))
    return dict(cur.fetchall())


def main():
    conn = psycopg2.connect(DATABASE_URL)
    cur = conn.cursor()
    with conn:
        cleanup(cur)
        cur.execute("SELECT question_id FROM questions ORDER BY question_id LIMIT 1")
        qid = cur.fetchone()[0]
    try:
        # ---- 1. old-style day (rarity era): final_points missing -> copied from points ----
        with conn:
            old = add(cur, OLD, qid, [("old50", 50, None, None)] * 3 + [("old0", 0, None, None)])
        r = finalize_day(conn, OLD)
        f = finals(cur, old)
        check("old rows without final_points get final_points = points",
              r["status"] == "finalized" and r["filled_final_points"] == 4
              and all(f[i] == 50 for i in old["old50"]) and f[old["old0"][0]] == 0, f"{r}")

        # ---- 2. tier-era day: final_points already set at submit -> unchanged ----
        rows = ([("single", 25, 25, "common")] * 5 + [("boundary", 75, 75, "rare")] * 2
                + [("max", 100, 100, "legendary"), ("wrong", 0, 0, None)])
        with conn:
            new = add(cur, NEW, qid, rows)
            before = finals(cur, new)
        r = finalize_day(conn, NEW)
        check("tier-era day: finalize changes no points", r["status"] == "finalized"
              and r["filled_final_points"] == 0 and finals(cur, new) == before, f"{r}")
        cur.execute("SELECT players, submissions FROM scored_days WHERE play_date = %s", (NEW,))
        check("scored_days row written (players, submissions)",
              cur.fetchone() == (len(rows), len(rows)))
        conn.rollback()

        # ---- 3. idempotent ----
        r2 = finalize_day(conn, NEW)
        check("re-run without --force does nothing", r2["status"] == "already", f"{r2}")
        r3 = finalize_day(conn, NEW, force=True)
        check("re-run with --force gives identical points",
              r3["status"] == "finalized" and finals(cur, new) == before, f"{r3}")
        conn.rollback()

        # ---- 4. --force via the CLI after deleting rows: counts follow, points don't move ----
        with conn:
            cur.execute("DELETE FROM submissions WHERE submission_id = ANY(%s)", (new["max"],))
        out = subprocess.run([sys.executable, str(ROOT / "scripts" / "finalize_day.py"),
                              NEW.isoformat(), "--force"], capture_output=True, text=True)
        left = {k: v for k, v in new.items() if k != "max"}
        check("CLI --force after deleting a row keeps the other points",
              "finalized" in out.stdout
              and finals(cur, left) == {i: before[i] for v in left.values() for i in v},
              out.stdout.strip() or out.stderr[-300:])
        cur.execute("SELECT submissions FROM scored_days WHERE play_date = %s", (NEW,))
        check("scored_days count updated after --force", cur.fetchone()[0] == len(rows) - 1)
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
    print(f"\n{passes}/{passes + failures} passed. "
          f"{'ALL CHECKS PASSED' if not failures else f'{failures} CHECK(S) FAILED'}"
          " (test rows removed)")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
