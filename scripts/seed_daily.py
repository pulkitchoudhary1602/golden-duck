import sys
from datetime import date

import psycopg2

from dbconfig import DB_DSN  # noqa: E402  DATABASE_URL, or the local default


def main():
    play_date = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else date.today()
    conn = psycopg2.connect(DB_DSN)
    with conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT question_id FROM questions WHERE is_active ORDER BY question_id LIMIT 7"
            )
            qids = [r[0] for r in cur.fetchall()]
            cur.execute("DELETE FROM daily_sets WHERE play_date = %s", (play_date,))
            for pos, qid in enumerate(qids, start=1):
                cur.execute(
                    "INSERT INTO daily_sets (play_date, position, question_id) "
                    "VALUES (%s, %s, %s)",
                    (play_date, pos, qid),
                )
    conn.close()
    print(f"{play_date}: {len(qids)} question(s) scheduled")


if __name__ == "__main__":
    main()