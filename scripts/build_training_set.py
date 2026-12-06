"""Write data/training_set.csv: one row per (question, answer) with the answer's
features and how often real players gave it. Training data for the model that will
replace the tier rules. data/ is git-ignored.

Usage (repo root):
    backend\\.venv\\Scripts\\python.exe scripts\\build_training_set.py [--min-players 30] [--out data\\training_set.csv]

Rules
- Every answer in question_answers gets a row, including answers nobody gave
  (players_gave 0, share 0).
- Only questions where at least --min-players players gave a valid answer are kept.
- Test users (clean_test_data.TEST_NAME_RE) are left out.
- One answer per player per question: if a question ran on several days, the
  player's latest answer counts.
- players_total = players with a valid final answer to the question; so per
  question the shares add up to 1. Wrong answers and timeouts are not counted there.
- players_attempted = every player with a final answer to the question (valid,
  wrong or timed out), so players_total / players_attempted is the success rate.
- Features (axis, activity, rank_in_axis, tier, tier_version) come from
  answer_features for --version (default: the current TIER_VERSION); blank if the
  question has no axis yet.
"""
import argparse
import csv
import sys
from pathlib import Path

import psycopg2

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app.tiers import TIER_VERSION  # noqa: E402
from clean_test_data import TEST_NAME_RE  # noqa: E402
from dbconfig import DB_DSN  # noqa: E402

COLUMNS = ["question_id", "answer_key", "axis", "activity", "rank_in_axis", "tier",
           "tier_version", "players_attempted", "players_total", "players_gave", "share"]

QUERY = """
WITH latest AS (            -- each player's latest final answer per question
    SELECT DISTINCT ON (s.user_id, s.question_id) s.question_id, s.matched_key, s.is_valid
    FROM submissions s
    WHERE s.user_id <> ALL(%(excluded)s::uuid[])
    ORDER BY s.user_id, s.question_id, s.play_date DESC, s.submission_id DESC
),
attempted AS (SELECT question_id, COUNT(*) AS players_attempted FROM latest GROUP BY 1),
valid AS (SELECT question_id, matched_key FROM latest WHERE is_valid),
totals AS (SELECT question_id, COUNT(*) AS players_total FROM valid GROUP BY 1),
gave AS (SELECT question_id, matched_key, COUNT(*) AS players_gave FROM valid GROUP BY 1, 2)
SELECT qa.question_id, qa.answer_key, af.axis, af.activity, af.rank_in_axis, af.tier,
       af.tier_version, at.players_attempted, t.players_total, COALESCE(g.players_gave, 0)
FROM question_answers qa
JOIN totals t USING (question_id)
JOIN attempted at USING (question_id)
LEFT JOIN gave g ON g.question_id = qa.question_id AND g.matched_key = qa.answer_key
LEFT JOIN answer_features af ON af.question_id = qa.question_id
     AND af.answer_key = qa.answer_key AND af.tier_version = %(version)s
WHERE t.players_total >= %(min)s
ORDER BY qa.question_id, qa.answer_key
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-players", type=int, default=30)
    ap.add_argument("--out", default=str(ROOT / "data" / "training_set.csv"))
    ap.add_argument("--version", default=TIER_VERSION)
    args = ap.parse_args()

    conn = psycopg2.connect(DB_DSN)
    with conn.cursor() as cur:
        cur.execute("SELECT user_id, username FROM users")
        excluded = [uid for uid, name in cur.fetchall() if TEST_NAME_RE.match(name)]
        cur.execute(QUERY, {"excluded": excluded, "version": args.version,
                            "min": args.min_players})
        rows = cur.fetchall()
        cur.execute(
            "SELECT COUNT(DISTINCT question_id) FROM submissions "
            "WHERE is_valid AND user_id <> ALL(%s::uuid[])", (excluded,))
        answered = cur.fetchone()[0]
    conn.close()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        for r in rows:
            total, gave = r[8], r[9]
            w.writerow(list(r) + [round(gave / total, 6)])

    kept = len({r[0] for r in rows})
    no_features = sum(1 for r in rows if r[2] is None)
    print(f"Excluded {len(excluded)} test user(s).")
    print(f"Questions with valid answers from real players: {answered}; "
          f"kept (>= {args.min_players} players): {kept}")
    print(f"Wrote {len(rows)} rows to {out}"
          + (f" ({no_features} rows without features: question has no axis)" if no_features else ""))
    if not rows:
        print("No question has enough players yet; the file has only the header.")


if __name__ == "__main__":
    main()
