import sys

import psycopg2

from dbconfig import DB_DSN  # noqa: E402  DATABASE_URL, or the local default
SHOW_NAMES = 40   # list at most this many answers per question


def main():
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    conn = psycopg2.connect(DB_DSN)
    conn.autocommit = True
    cur = conn.cursor()

    cur.execute(
        "SELECT question_id, prompt, answer_count, difficulty, fame FROM questions "
        "WHERE status = 'draft' ORDER BY template, question_id LIMIT %s", (limit,))
    drafts = cur.fetchall()
    if not drafts:
        print("No drafts to review.")
        conn.close()
        return

    approve_all = False
    for i, (qid, prompt, n, diff, fame) in enumerate(drafts, start=1):
        cur.execute("SELECT display_name FROM question_answers WHERE question_id = %s "
                    "ORDER BY display_name", (qid,))
        names = [r[0] for r in cur.fetchall()]
        shown = ", ".join(names[:SHOW_NAMES])
        if len(names) > SHOW_NAMES:
            shown += f" ... (+{len(names) - SHOW_NAMES} more)"
        print(f"\n[{i}/{len(drafts)}] {prompt}")
        print(f"    {n} answers, {diff}, {fame} famous: {shown}")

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