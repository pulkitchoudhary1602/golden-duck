"""Read-only review of the top-n question drafts.

Usage (from scripts/):  python check_topn.py [samples_per_template]

Prints, for each topn_* template, how many questions exist by status and a
few sample prompts with every answer, its stat and its rank, so the lists can
be checked against known cricket facts. Then runs the sanity checks:
no prompt contains "/", and no top-n question has fewer than MIN_FAMOUS
famous answers. Changes nothing in the database.
"""
import random
import sys

import psycopg2

from fame import MIN_FAMOUS, famous_set
from generate_questions import DB_DSN, TEMPLATES

OUTER = "SELECT r.pid AS answer_key, p.name AS display_name"
DETAIL = "SELECT r.pid, COALESCE(p.full_name, p.name), r.val, r.rk"


def main():
    per = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    conn = psycopg2.connect(DB_DSN)
    conn.autocommit = True
    cur = conn.cursor()
    famous = famous_set(cur)
    topn = {t["name"]: t for t in TEMPLATES if t["name"].startswith("topn_")}

    for name, t in topn.items():
        cur.execute("SELECT status, COUNT(*) FROM questions WHERE template = %s "
                    "GROUP BY status ORDER BY status", (name,))
        print(f"\n=== {name}  {dict(cur.fetchall()) or 'no questions'}")
        cur.execute("SELECT question_id, prompt, params, answer_count, fame, difficulty "
                    "FROM questions WHERE template = %s ORDER BY question_id", (name,))
        rows = cur.fetchall()
        for qid, prompt, params, n, fame, diff in random.Random(7).sample(rows, min(per, len(rows))):
            print(f"\n  #{qid} {prompt}\n      {n} answers, {fame} famous, {diff}")
            cur.execute(t["sql"].replace(OUTER, DETAIL) + " ORDER BY r.rk, 2", params)
            for pid, shown, val, rk in cur.fetchall():
                star = "*" if pid in famous else " "
                print(f"      {rk:>3}. {star} {shown:32} {val}")

    print("\n=== checks")
    cur.execute("SELECT COUNT(*) FROM questions WHERE prompt LIKE '%%/%%'")
    print("prompts containing '/':", cur.fetchone()[0])
    cur.execute("SELECT question_id, array_agg(answer_key) FROM question_answers "
                "WHERE question_id IN (SELECT question_id FROM questions "
                "WHERE template LIKE 'topn\\_%%') GROUP BY question_id")
    weak = [qid for qid, keys in cur.fetchall() if len(set(keys) & famous) < MIN_FAMOUS]
    print(f"top-n questions with fewer than {MIN_FAMOUS} famous answers:", weak or "none")
    cur.execute("SELECT COUNT(*) FROM questions WHERE template LIKE 'topn\\_%%' "
                "AND (status <> 'draft' OR is_active)")
    print("top-n questions that are not inactive drafts:", cur.fetchone()[0])
    conn.close()


if __name__ == "__main__":
    main()
