"""Calibration report: how real players' valid answers fall into tiers, per axis,
next to the target mix. Use it to recalibrate TIER_CUTS once people have played.

Usage (repo root):  backend\\.venv\\Scripts\\python.exe scripts\\tier_report.py [--since 2026-12-01] [--mode daily|practice|all]

Daily answers only by default; practice answers (mode = practice) with --mode.

Counts each player's final valid answers (test users excluded; clean_test_data.py's
TEST_NAME_RE) by the tier stored on the submission and the question's axis. Rows from
before answer tiers (tier NULL) are reported separately and not counted.
Works on an empty or small database: it says how much data there is.
"""
import argparse
import sys
from collections import Counter
from datetime import date
from pathlib import Path

import psycopg2

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from app.tiers import AXES, TIER_LABELS, TIERS  # noqa: E402
from clean_test_data import TEST_NAME_RE  # noqa: E402
from dbconfig import DB_DSN  # noqa: E402

TARGET = {"common": 0.45, "uncommon": 0.30, "rare": 0.18, "legendary": 0.07}
ENOUGH = 300          # below this many valid answers the shares are mostly noise


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", type=date.fromisoformat, default=date(2000, 1, 1))
    ap.add_argument("--mode", choices=("daily", "practice", "all"), default="daily")
    args = ap.parse_args()

    conn = psycopg2.connect(DB_DSN)
    with conn.cursor() as cur:
        cur.execute("SELECT user_id, username FROM users")
        excluded = [u for u, name in cur.fetchall() if TEST_NAME_RE.match(name)]
        cur.execute(
            "SELECT COALESCE(q.axis, '(none)'), s.tier, s.tier_version, COUNT(*), "
            "       COUNT(DISTINCT s.user_id), COUNT(DISTINCT s.play_date) "
            "FROM submissions s JOIN questions q USING (question_id) "
            "WHERE s.is_valid AND s.created_at >= %s AND s.user_id <> ALL(%s::uuid[]) "
            "  AND (%s = 'all' OR s.mode = %s) "
            "GROUP BY 1, 2, 3", (args.since, excluded, args.mode, args.mode))
        rows = cur.fetchall()
        cur.execute(
            "SELECT COUNT(*), COUNT(*) FILTER (WHERE is_valid), COUNT(DISTINCT user_id), "
            "       COUNT(DISTINCT play_date) FROM submissions "
            "WHERE created_at >= %s AND user_id <> ALL(%s::uuid[]) "
            "  AND (%s = 'all' OR mode = %s)", (args.since, excluded, args.mode, args.mode))
        total, valid, players, days = cur.fetchone()
    conn.close()

    print(f"Submissions ({args.mode}) since {args.since}: {total} final answers, {valid} valid, "
          f"{players} players, {days} days ({len(excluded)} test users excluded).")
    if not valid:
        print("No valid answers from real players yet: nothing to calibrate.")
        return

    by_axis = {a: Counter() for a in AXES}
    legacy, versions = 0, Counter()
    for axis, tier, version, n, _, _ in rows:
        if tier is None:
            legacy += n
            continue
        versions[version] += n
        by_axis.setdefault(axis, Counter())[tier] += n
    if legacy:
        print(f"{legacy} valid answers predate answer tiers (no tier stored); not counted.")
    print("Tier versions: " + ", ".join(f"{v} {n}" for v, n in versions.items()))
    counted = sum(sum(c.values()) for c in by_axis.values())
    if counted < ENOUGH:
        print(f"Only {counted} valid answers with a tier: shares below are noisy "
              f"(wait for {ENOUGH}+ before changing TIER_CUTS).")

    head = "".join(f"{TIER_LABELS[t]:>18}" for t in TIERS)
    print(f"\n{'axis':10}{'answers':>8}{head}")
    allc = Counter()
    for axis, c in by_axis.items():
        allc.update(c)
        n = sum(c.values())
        if n:
            cells = "".join(f"{c[t]:>7} {c[t] / n:5.1%} ({TARGET[t]:.0%})" for t in TIERS)
            print(f"{axis:10}{n:>8}{cells}")
    n = sum(allc.values())
    cells = "".join(f"{allc[t]:>7} {allc[t] / n:5.1%} ({TARGET[t]:.0%})" for t in TIERS)
    print(f"{'all':10}{n:>8}{cells}")
    print("\nEach cell: answers, share of valid answers on that axis, (target).")


if __name__ == "__main__":
    main()
