"""Recompute questions' accepted answers from their stored sql_query, e.g. after new
deliveries are loaded or a question's SQL is fixed. Dry run unless --yes.

Usage (repo root):
    backend\\.venv\\Scripts\\python.exe scripts\\refresh_answers.py              # hand-made questions
    backend\\.venv\\Scripts\\python.exe scripts\\refresh_answers.py 4 7          # these question ids
    backend\\.venv\\Scripts\\python.exe scripts\\refresh_answers.py 4 --yes

Prints answers added and removed per question. With --yes, in one transaction:
inserts new answers, deletes removed ones, keeps tier_override on answers that stay,
updates questions.answer_count, and recomputes answer_features and
expected_single_share for the changed questions.
Note: daily sets already played keep their submissions; a removed answer only stops
being accepted from now on.
"""
import argparse
import sys
from pathlib import Path

import psycopg2

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from app.tiers import compute_answer_features  # noqa: E402
from dbconfig import DB_DSN  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="*", type=int, help="question ids (default: hand-made ones)")
    ap.add_argument("--yes", action="store_true", help="write the changes")
    args = ap.parse_args()

    conn = psycopg2.connect(DB_DSN)
    changed = []
    with conn:
        with conn.cursor() as cur:
            if args.ids:
                cur.execute("SELECT question_id, slug, status, sql_query FROM questions "
                            "WHERE question_id = ANY(%s) ORDER BY 1", (args.ids,))
            else:
                cur.execute("SELECT question_id, slug, status, sql_query FROM questions "
                            "WHERE template IS NULL ORDER BY 1")
            for qid, slug, status, sql in cur.fetchall():
                if not sql:
                    print(f"Q{qid} {slug}: no sql_query, skipped")
                    continue
                cur.execute(sql)
                fresh = {k: n for k, n in cur.fetchall()}
                cur.execute("SELECT answer_key, display_name FROM question_answers "
                            "WHERE question_id = %s", (qid,))
                stored = dict(cur.fetchall())
                added = sorted(set(fresh) - set(stored), key=lambda k: fresh[k])
                removed = sorted(set(stored) - set(fresh), key=lambda k: stored[k])
                line = f"Q{qid} {slug} ({status}): {len(stored)} -> {len(fresh)} answers"
                if not (added or removed):
                    print(line + ", unchanged")
                    continue
                print(line)
                if added:
                    print("   + " + ", ".join(fresh[k] for k in added))
                if removed:
                    print("   - " + ", ".join(stored[k] for k in removed))
                changed.append(qid)
                if args.yes:
                    for k in added:
                        cur.execute("INSERT INTO question_answers (question_id, answer_key, "
                                    "display_name) VALUES (%s, %s, %s)", (qid, k, fresh[k]))
                    if removed:
                        cur.execute("DELETE FROM question_answers WHERE question_id = %s "
                                    "AND answer_key = ANY(%s)", (qid, removed))
                    cur.execute("UPDATE questions SET answer_count = %s WHERE question_id = %s",
                                (len(fresh), qid))
            if args.yes and changed:
                compute_answer_features(cur, changed)
            if not args.yes:
                conn.rollback()
    conn.close()
    if not changed:
        print("Nothing to change.")
    elif args.yes:
        print(f"Updated {len(changed)} question(s) and their answer_features.")
    else:
        print(f"Dry run: {len(changed)} question(s) would change. Re-run with --yes.")


if __name__ == "__main__":
    main()
