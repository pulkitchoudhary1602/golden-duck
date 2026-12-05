from datetime import date

from psycopg2.extras import RealDictCursor

from app.matcher import PlayerIndex, check_answer
from app.scoring import rarity_points

TIMER_MS = 25_000
GRACE_MS = 2_000


class SubmitError(Exception):
    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        self.detail = detail


def get_or_create_user(cur, username: str):
    cur.execute(
        "INSERT INTO users (username) VALUES (%s) "
        "ON CONFLICT (username) DO UPDATE SET username = EXCLUDED.username "
        "RETURNING user_id",
        (username,),
    )
    return cur.fetchone()["user_id"]


def process_submission(conn, index: PlayerIndex, username: str, question_id: int,
                       raw_answer: str, elapsed_ms: int, play_date: date):
    with conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT 1 FROM daily_sets WHERE play_date = %s AND question_id = %s",
                (play_date, question_id),
            )
            if cur.fetchone() is None:
                raise SubmitError(404, "That question is not in today's set")

            cur.execute(
                "SELECT answer_type FROM questions WHERE question_id = %s", (question_id,)
            )
            answer_type = cur.fetchone()["answer_type"]
            if answer_type != "player":
                raise SubmitError(400, "Only player questions are supported so far")

            cur.execute(
                "SELECT answer_key FROM question_answers WHERE question_id = %s",
                (question_id,),
            )
            valid_keys = {r["answer_key"] for r in cur.fetchall()}

            user_id = get_or_create_user(cur, username)

            cur.execute(
                "SELECT 1 FROM submissions "
                "WHERE user_id = %s AND play_date = %s AND question_id = %s",
                (user_id, play_date, question_id),
            )
            if cur.fetchone() is not None:
                raise SubmitError(409, "You already answered this question")

            timed_out = elapsed_ms > TIMER_MS + GRACE_MS
            if timed_out:
                result = None
                status, method, score, key, name = "timeout", "unmatched", None, None, None
            else:
                result = check_answer(index, valid_keys, raw_answer)
                status, method, score = result.status, result.method, result.score
                key, name = result.key, result.name

            is_valid = status == "valid"
            points = 0

            if is_valid:
                cur.execute(
                    "INSERT INTO answer_stats (play_date, question_id, answer_key, count) "
                    "VALUES (%s, %s, %s, 1) "
                    "ON CONFLICT (play_date, question_id, answer_key) "
                    "DO UPDATE SET count = answer_stats.count + 1 "
                    "RETURNING count",
                    (play_date, question_id, key),
                )
                answer_count = cur.fetchone()["count"]
                cur.execute(
                    "SELECT COALESCE(SUM(count), 0) AS total FROM answer_stats "
                    "WHERE play_date = %s AND question_id = %s",
                    (play_date, question_id),
                )
                total_valid = cur.fetchone()["total"]
                points = rarity_points(answer_count, total_valid)

            cur.execute(
                "INSERT INTO submissions (user_id, play_date, question_id, raw_answer, "
                "matched_key, match_method, match_score, is_valid, points, elapsed_ms) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (user_id, play_date, question_id, raw_answer[:200], key,
                 method if status != "timeout" else "unmatched",
                 score, is_valid, points, elapsed_ms),
            )

    return {
        "status": status,
        "counted_as": name,
        "match_method": method,
        "points": points,
    }