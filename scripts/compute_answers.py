import psycopg2

DB_DSN = "postgresql://app:app@localhost:5432/goldenduck"


def main():
    conn = psycopg2.connect(DB_DSN)
    with conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT question_id, slug, sql_query FROM questions "
                "WHERE sql_query IS NOT NULL ORDER BY question_id"
            )
            for qid, slug, sql in cur.fetchall():
                cur.execute(sql)
                rows = cur.fetchall()
                cur.execute("DELETE FROM question_answers WHERE question_id = %s", (qid,))
                cur.executemany(
                    "INSERT INTO question_answers (question_id, answer_key, display_name) "
                    "VALUES (%s, %s, %s)",
                    [(qid, key, name) for key, name in rows],
                )
                print(f"{slug}: {len(rows)} valid answers")
    conn.close()


if __name__ == "__main__":
    main()