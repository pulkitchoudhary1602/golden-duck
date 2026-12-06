import psycopg2

from fame import MIN_FAMOUS, difficulty_from, famous_set

from dbconfig import DB_DSN  # noqa: E402  DATABASE_URL, or the local default

conn = psycopg2.connect(DB_DSN)
conn.autocommit = True
cur = conn.cursor()
famous = famous_set(cur)

cur.execute(
    "SELECT q.question_id, q.status, q.slug, array_agg(qa.answer_key) "
    "FROM questions q JOIN question_answers qa USING (question_id) "
    "GROUP BY q.question_id, q.status, q.slug"
)
rejected, flagged, counts = 0, [], {}
for qid, status, slug, keys in cur.fetchall():
    fame = len(set(keys) & famous)
    diff = difficulty_from(fame)
    counts[diff] = counts.get(diff, 0) + 1
    cur.execute("UPDATE questions SET fame = %s, difficulty = %s WHERE question_id = %s",
                (fame, diff, qid))
    if fame < MIN_FAMOUS:
        if status == "draft":
            cur.execute("UPDATE questions SET status='rejected', is_active=FALSE "
                        "WHERE question_id = %s", (qid,))
            rejected += 1
        elif status == "approved":
            flagged.append((slug, fame))

print("difficulty counts:", counts)
print("drafts auto-rejected as too obscure:", rejected)
print("approved questions that look obscure (review them):")
for slug, fame in flagged:
    print(f"   {slug}  (famous answers: {fame})")
conn.close()