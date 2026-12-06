"""Preview the next question sets the rollout would pick, without keeping them.

Usage (repo root):  backend\\.venv\\Scripts\\python.exe scripts\\preview_rollout.py [days=3]

Schedules the next N unscheduled days with the real ensure_day() (one after another,
so the cooldown sees the earlier preview days), prints them, then deletes exactly
those days again. Days that were already scheduled are never touched.
"""
import sys
from datetime import timedelta
from pathlib import Path

import psycopg2

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from app.clock import today  # noqa: E402
from app.rollout import FLAT_THRESHOLD, MAX_FLAT, MAX_NARROW, MAX_TOPN, NARROW, TOPN, ensure_day  # noqa: E402
from app.tiers import TIER_LABELS, TIER_VERSION, TIERS  # noqa: E402
from dbconfig import DB_DSN  # noqa: E402


def main():
    n_days = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    conn = psycopg2.connect(DB_DSN)
    cur = conn.cursor()
    cur.execute("SELECT COALESCE(MAX(play_date), %s) FROM daily_sets", (today(),))
    start = max(cur.fetchone()[0] + timedelta(days=1), today())
    conn.rollback()
    days = [start + timedelta(days=i) for i in range(n_days)]
    print(f"Caps: narrow <= {MAX_NARROW}, top-N <= {MAX_TOPN}, flat (expected Single share "
          f"> {FLAT_THRESHOLD:.0%}) <= {MAX_FLAT} per day. Tier counts = answers per tier.")
    try:
        for d in days:
            ensure_day(conn, d)
            cur.execute(
                "SELECT ds.position, q.question_id, COALESCE(q.template, '(hand-made)'), "
                "       q.difficulty, q.axis, q.expected_single_share, q.prompt "
                "FROM daily_sets ds JOIN questions q USING (question_id) "
                "WHERE ds.play_date = %s ORDER BY ds.position", (d,))
            rows = cur.fetchall()
            flat = sum(1 for r in rows if r[5] is not None and r[5] > FLAT_THRESHOLD)
            print(f"\n{d}  (narrow {sum(r[2] in NARROW for r in rows)}, "
                  f"top-N {sum(r[2] in TOPN for r in rows)}, flat {flat})")
            for pos, qid, tpl, diff, axis, share, prompt in rows:
                cur.execute(
                    "SELECT tier, COUNT(*) FROM answer_features WHERE question_id = %s "
                    "AND tier_version = %s GROUP BY 1", (qid, TIER_VERSION))
                counts = dict(cur.fetchall())
                mix = " ".join(f"{TIER_LABELS[t][0]}{counts.get(t, 0)}" for t in TIERS)
                share_txt = f"{share:.0%}" if share is not None else "  ?"
                print(f"  {pos}. Q{qid:<4} {tpl:19} {diff or '-':6} {axis or '-':7} "
                      f"Single~{share_txt:>4} [{mix}]{' FLAT' if share and share > FLAT_THRESHOLD else ''}"
                      f"  {prompt[:60]}")
            conn.rollback()
    finally:
        conn.rollback()
        with conn:
            cur.execute("DELETE FROM daily_sets WHERE play_date = ANY(%s) "
                        "AND NOT EXISTS (SELECT 1 FROM submissions s "
                        "                WHERE s.play_date = daily_sets.play_date)", (days,))
        conn.close()
    print(f"\nPreview days removed again: {', '.join(map(str, days))}")


if __name__ == "__main__":
    main()
