"""Daily rollout checks, including the per-category cap (MAX_PER_CATEGORY).

Usage (repo root):  backend\\.venv\\Scripts\\python.exe scripts\\try_rollout.py

Runs the real ensure_day() against a fake connection: the candidate query is
answered from the real database (read-only) or from synthetic rows, and the
daily_sets inserts are only recorded. Nothing is written. Exits 1 if any check fails.
"""
import sys
from datetime import date, timedelta
from pathlib import Path

import psycopg2

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app import rollout  # noqa: E402
from app.config import DATABASE_URL  # noqa: E402

passes = failures = 0


def check(label, ok, extra=""):
    global passes, failures
    passes += bool(ok)
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f"  ({extra})" if extra else ""))


class FakeCursor:
    """Answers ensure_day's queries; records the daily_sets inserts."""

    def __init__(self, conn):
        self.conn, self._one, self._all = conn, None, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        if "pg_advisory" in sql:
            return
        if sql.startswith("SELECT COUNT(*) FROM daily_sets"):
            self._one = (0,)                       # the day has no set yet
        elif sql.startswith("SELECT q.question_id"):
            self._all = self.conn.candidates(sql, params)
        elif sql.startswith("INSERT INTO daily_sets"):
            self.conn.picked.append(params[2])
        else:
            raise AssertionError(f"unexpected SQL: {sql[:60]}")

    def fetchone(self):
        return self._one

    def fetchall(self):
        return self._all


class FakeConn:
    def __init__(self, rows=None, real_cur=None):
        self.rows, self.real_cur, self.picked = rows, real_cur, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self):
        return FakeCursor(self)

    def candidates(self, sql, params):
        if self.rows is not None:
            return self.rows
        self.real_cur.execute(sql, params)         # real data, read only
        return self.real_cur.fetchall()


def day(play_date, rows=None, real_cur=None):
    conn = FakeConn(rows, real_cur)
    rollout.ensure_day(conn, play_date)
    return conn.picked


def synthetic(spec):
    """spec: [(category, count, last_used or None)] -> candidate rows."""
    rows, qid = [], 1
    for cat, n, last in spec:
        for i in range(n):
            rows.append((qid, f"syn-{cat}-{i}", None, None, ("easy", "medium", "hard")[i % 3],
                         None, last, cat))
            qid += 1
    return rows


def main():
    conn = psycopg2.connect(DATABASE_URL)
    cur = conn.cursor()
    cur.execute("SELECT category, COUNT(*) FROM questions WHERE status = 'approved' "
                "AND is_active GROUP BY 1")
    cats = dict(cur.fetchall())
    print(f"Approved questions by category: {cats}")

    print("-- real questions (IPL only): the category cap changes nothing")
    start = date(2027, 1, 1)
    dates = [start + timedelta(days=i) for i in range(120)]
    with_cap = [day(d, real_cur=cur) for d in dates]
    saved = rollout.MAX_PER_CATEGORY
    rollout.MAX_PER_CATEGORY = 10 ** 6                # cap off
    try:
        without = [day(d, real_cur=cur) for d in dates]
    finally:
        rollout.MAX_PER_CATEGORY = saved
    check("120 days: identical sets with and without MAX_PER_CATEGORY",
          with_cap == without and all(len(s) == rollout.DAY_SIZE for s in with_cap),
          f"{sum(a != b for a, b in zip(with_cap, without))} days differ")
    check("only IPL is approved (no real T20I/ODI/Test/cross questions)",
          set(cats) == {"ipl"}, f"{cats}")
    conn.rollback()

    print("-- synthetic categories")
    rows = synthetic([("ipl", 30, None), ("t20i", 30, None), ("odi", 30, None),
                      ("test", 30, None)])
    cat_of = {r[0]: r[7] for r in rows}
    worst = 0
    for i in range(60):
        picked = day(start + timedelta(days=i), rows)
        counts = {}
        for q in picked:
            counts[cat_of[q]] = counts.get(cat_of[q], 0) + 1
        worst = max(worst, max(counts.values()))
        if len(picked) != rollout.DAY_SIZE:
            break
    check(f"4 categories, 60 days: 7 questions a day, at most {rollout.MAX_PER_CATEGORY} "
          f"from one category", worst <= rollout.MAX_PER_CATEGORY
          and len(picked) == rollout.DAY_SIZE, f"max per category {worst}")

    rows = synthetic([("ipl", 50, None), ("t20i", 2, None)])
    cat_of = {r[0]: r[7] for r in rows}
    picked = day(start, rows)
    counts = {c: sum(cat_of[q] == c for q in picked) for c in ("ipl", "t20i")}
    check("IPL 50 + T20I 2: cap raised to 5 so the day fills without the last pass "
          "(both T20I, 5 IPL)", len(picked) == 7 and counts == {"ipl": 5, "t20i": 2}
          and rollout.category_cap(["ipl"] * 50 + ["t20i"] * 2) == 5, f"{counts}")
    check("category_cap: IPL only -> 7 (no effect); 4 categories -> 3; 2 large -> 4",
          rollout.category_cap(["ipl"] * 352) == 7
          and rollout.category_cap(["ipl", "t20i", "odi", "test"] * 10) == 3
          and rollout.category_cap(["ipl", "t20i"] * 10) == 4)

    recent = start - timedelta(days=10)          # inside the 90-day cooldown
    rows = synthetic([("ipl", 20, None), ("t20i", 20, recent)])
    cat_of = {r[0]: r[7] for r in rows}
    picked = day(start, rows)
    counts = {c: sum(cat_of[q] == c for q in picked) for c in ("ipl", "t20i")}
    check("the cap outranks the cooldown: fresh IPL 20 + recently used T20I 20 at cap 4 "
          "gives IPL 4, T20I 3 (T20I repeats before a 5th IPL)",
          counts == {"ipl": 4, "t20i": 3}, f"{counts}")

    rows = synthetic([("ipl", 30, None), ("t20i", 30, None), ("odi", 30, None)])
    saved_cap = rollout.MAX_PER_CATEGORY
    rollout.MAX_PER_CATEGORY = 1                  # unreachable with 3 categories
    try:
        n = len(day(start, rows))
    finally:
        rollout.MAX_PER_CATEGORY = saved_cap
    check("the category cap is relaxed in the last pass at the latest (never a short day)",
          n == 7)

    rows = synthetic([("ipl", 40, None)])
    check("a single category fills the day (the cap never leaves a day short)",
          len(day(start, rows)) == 7)
    conn.close()
    print(f"\n{passes}/{passes + failures} passed. "
          f"{'ALL CHECKS PASSED' if not failures else f'{failures} CHECK(S) FAILED'}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
