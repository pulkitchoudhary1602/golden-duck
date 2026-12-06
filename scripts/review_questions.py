import sys
from pathlib import Path

import psycopg2

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from app.tiers import answer_tiers, compact_tiers  # noqa: E402
from dbconfig import DB_DSN  # noqa: E402  DATABASE_URL, or the local default


def main():
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    conn = psycopg2.connect(DB_DSN)
    conn.autocommit = True
    cur = conn.cursor()

    cur.execute(
        "SELECT question_id, prompt, answer_count, difficulty, fame, axis FROM questions "
        "WHERE status = 'draft' ORDER BY template, question_id LIMIT %s", (limit,))
    drafts = cur.fetchall()
    if not drafts:
        print("No drafts to review.")
        conn.close()
        return

    approve_all = False
    for i, (qid, prompt, n, diff, fame, axis) in enumerate(drafts, start=1):
        print(f"\n[{i}/{len(drafts)}] Q{qid} {prompt}")
        print(f"    {n} answers, {diff}, {fame} famous, axis {axis or 'NOT SET'}")
        if axis:     # every answer with its effective tier (override, else the rules)
            print("    " + compact_tiers(answer_tiers(cur, qid)))
        else:
            cur.execute("SELECT display_name FROM question_answers WHERE question_id = %s "
                        "ORDER BY display_name", (qid,))
            print("    (no tiers until the axis is set): "
                  + ", ".join(r[0] for r in cur.fetchall()))

        choice = "a" if approve_all else input(
            "    [a]pprove  [r]eject  [s]kip  [A]pprove rest  [q]uit > ").strip()
        if choice == "A":
            approve_all, choice = True, "a"
        if choice == "a":
            cur.execute("UPDATE questions SET status='approved', is_active=TRUE "
                        "WHERE question_id = %s", (qid,))
        elif choice == "r":
            cur.execute("UPDATE questions SET status='rejected', is_active=FALSE "
                        "WHERE question_id = %s", (qid,))
        elif choice == "q":
            break

    cur.execute("SELECT status, COUNT(*) FROM questions GROUP BY status ORDER BY status")
    print("\nBank:", dict(cur.fetchall()))
    conn.close()


if __name__ == "__main__":
    main()