"""Write data/training_set.csv: one row per (question, answer) with the answer's
features and how often real players gave it, in daily play and in practice.
Training data for the model that will replace the tier rules. data/ is git-ignored.

Usage (repo root):
    backend\\.venv\\Scripts\\python.exe scripts\\build_training_set.py [--min-players 30] [--out data\\training_set.csv]
    backend\\.venv\\Scripts\\python.exe scripts\\build_training_set.py --compare [--compare-min 10]

Rules
- Every answer in question_answers gets a row, including answers nobody gave
  (players_gave 0, share 0).
- One answer per player per question: the player's FIRST final answer, daily and
  practice combined (by time answered). Later answers to the same question, in
  either mode, are ignored: by then the player may have seen the answers.
- The mode of that first answer is recorded through the per-mode columns:
  players_total_daily / _practice and players_gave_daily / _practice, with
  share_daily / share_practice beside the combined share (blank when a mode has no
  valid first answers).
- Only questions where at least --min-players players gave a valid first answer
  (both modes together) are kept.
- Test users (clean_test_data.TEST_NAME_RE) are left out.
- players_total = players whose first answer was valid; per question the shares add
  up to 1. players_attempted = every player with a first final answer (valid, wrong
  or timed out), so players_total / players_attempted is the success rate.
- Features (axis, activity, rank_in_axis, tier, tier_version) come from
  answer_features for --version (default: the current TIER_VERSION); blank if the
  question has no axis yet.
- --compare: for questions with at least --compare-min valid first answers in EACH
  mode, the Spearman rank correlation between the answers' daily and practice
  shares (does practice play pick the same answers as daily play?). Writes no file.
"""
import argparse
import csv
import statistics
import sys
from pathlib import Path

import psycopg2

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app.tiers import TIER_VERSION  # noqa: E402
from clean_test_data import TEST_NAME_RE  # noqa: E402
from dbconfig import DB_DSN  # noqa: E402

COLUMNS = ["question_id", "answer_key", "axis", "activity", "rank_in_axis", "tier",
           "tier_version", "players_attempted", "players_total", "players_gave", "share",
           "players_total_daily", "players_total_practice",
           "players_gave_daily", "players_gave_practice", "share_daily", "share_practice"]

QUERY = """
WITH first AS (             -- each player's first final answer per question, any mode
    SELECT DISTINCT ON (s.user_id, s.question_id)
           s.question_id, s.matched_key, s.is_valid, s.mode
    FROM submissions s
    WHERE s.user_id <> ALL(%(excluded)s::uuid[])
    ORDER BY s.user_id, s.question_id, s.created_at, s.submission_id
),
attempted AS (SELECT question_id, COUNT(*) AS players_attempted FROM first GROUP BY 1),
totals AS (
    SELECT question_id, COUNT(*) AS t,
           COUNT(*) FILTER (WHERE mode = 'daily') AS td,
           COUNT(*) FILTER (WHERE mode = 'practice') AS tp
    FROM first WHERE is_valid GROUP BY 1),
gave AS (
    SELECT question_id, matched_key, COUNT(*) AS g,
           COUNT(*) FILTER (WHERE mode = 'daily') AS gd,
           COUNT(*) FILTER (WHERE mode = 'practice') AS gp
    FROM first WHERE is_valid GROUP BY 1, 2)
SELECT qa.question_id, qa.answer_key, af.axis, af.activity, af.rank_in_axis, af.tier,
       af.tier_version, at.players_attempted, t.t, COALESCE(g.g, 0),
       t.td, t.tp, COALESCE(g.gd, 0), COALESCE(g.gp, 0)
FROM question_answers qa
JOIN totals t USING (question_id)
JOIN attempted at USING (question_id)
LEFT JOIN gave g ON g.question_id = qa.question_id AND g.matched_key = qa.answer_key
LEFT JOIN answer_features af ON af.question_id = qa.question_id
     AND af.answer_key = qa.answer_key AND af.tier_version = %(version)s
ORDER BY qa.question_id, qa.answer_key
"""


def fetch_rows(cur, excluded, version=TIER_VERSION):
    """QUERY rows (question_id, answer_key, axis, activity, rank_in_axis, tier,
    tier_version, attempted, total, gave, total_daily, total_practice, gave_daily,
    gave_practice) for every question with a valid first answer."""
    cur.execute(QUERY, {"excluded": [str(u) for u in excluded], "version": version})
    return cur.fetchall()


def share(gave, total):
    return round(gave / total, 6) if total else None


def to_csv_row(r):
    """DB row -> CSV row in COLUMNS order."""
    (qid, key, axis, act, rank, tier, ver, attempted, t, g, td, tp, gd, gp) = r
    return [qid, key, axis, act, rank, tier, ver, attempted, t, g, share(g, t),
            td, tp, gd, gp, share(gd, td), share(gp, tp)]


def ranks(values):
    """1-based ranks with ties averaged."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    out = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            out[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return out


def spearman(xs, ys):
    """Spearman rank correlation; None when either side has no variation."""
    if len(xs) < 2:
        return None
    rx, ry = ranks(xs), ranks(ys)
    mx, my = statistics.fmean(rx), statistics.fmean(ry)
    sxy = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    sx = sum((a - mx) ** 2 for a in rx) ** 0.5
    sy = sum((b - my) ** 2 for b in ry) ** 0.5
    return sxy / (sx * sy) if sx and sy else None


def compare(rows, minimum):
    by_q = {}
    for r in rows:
        by_q.setdefault(r[0], []).append(r)
    picked = {q: rs for q, rs in by_q.items() if rs[0][10] >= minimum and rs[0][11] >= minimum}
    print(f"Questions with valid first answers in both modes: "
          f"{sum(1 for rs in by_q.values() if rs[0][10] and rs[0][11])}; "
          f"with at least {minimum} in each: {len(picked)}")
    if not picked:
        print("Not enough data to compare daily and practice yet.")
        return []
    results = []
    print(f"\n{'question':>8} {'daily':>6} {'practice':>8} {'answers':>7} {'spearman':>9}")
    for qid in sorted(picked):
        rs = picked[qid]
        td, tp = rs[0][10], rs[0][11]
        rho = spearman([r[12] / td for r in rs], [r[13] / tp for r in rs])
        results.append((qid, rho))
        print(f"{qid:>8} {td:>6} {tp:>8} {len(rs):>7} "
              f"{'n/a' if rho is None else f'{rho:9.3f}':>9}")
    vals = [r for _, r in results if r is not None]
    if vals:
        print(f"\nSpearman over {len(vals)} question(s): mean {statistics.fmean(vals):.3f}, "
              f"median {statistics.median(vals):.3f}, min {min(vals):.3f}")
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-players", type=int, default=30)
    ap.add_argument("--out", default=str(ROOT / "data" / "training_set.csv"))
    ap.add_argument("--version", default=TIER_VERSION)
    ap.add_argument("--compare", action="store_true",
                    help="print daily vs practice rank correlations instead of writing")
    ap.add_argument("--compare-min", type=int, default=10)
    args = ap.parse_args()

    conn = psycopg2.connect(DB_DSN)
    with conn.cursor() as cur:
        cur.execute("SELECT user_id, username FROM users")
        excluded = [uid for uid, name in cur.fetchall() if TEST_NAME_RE.match(name)]
        all_rows = fetch_rows(cur, excluded, args.version)
    conn.close()
    print(f"Excluded {len(excluded)} test user(s).")

    if args.compare:
        compare(all_rows, args.compare_min)
        return

    rows = [r for r in all_rows if r[8] >= args.min_players]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        for r in rows:
            w.writerow(to_csv_row(r))

    answered = len({r[0] for r in all_rows})
    kept = len({r[0] for r in rows})
    no_features = sum(1 for r in rows if r[2] is None)
    print(f"Questions with valid first answers from real players: {answered}; "
          f"kept (>= {args.min_players} players, daily + practice): {kept}")
    print(f"Wrote {len(rows)} rows to {out}"
          + (f" ({no_features} rows without features: question has no axis)" if no_features else ""))
    if not rows:
        print("No question has enough players yet; the file has only the header.")


if __name__ == "__main__":
    main()
