from datetime import date

from psycopg2.extras import RealDictCursor

from app.auth import authorize
from app.matcher import PlayerIndex, check_answer
from app.scoring import rarity_points, run_tier

TIMER_MS = 25_000
GRACE_MS = 2_000


class SubmitError(Exception):
    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        self.detail = detail


def _token(new_token):
    """Response field carrying a freshly issued player token (sent only once)."""
    return {"player_token": new_token} if new_token else {}


def process_submission(conn, index: PlayerIndex, username: str, question_id: int,
                       raw_answer: str, elapsed_ms: int, play_date: date,
                       final: bool = False, token: str | None = None):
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
            if cur.fetchone()["answer_type"] != "player":
                raise SubmitError(400, "Only player questions are supported so far")

            cur.execute(
                "SELECT answer_key FROM question_answers WHERE question_id = %s",
                (question_id,),
            )
            valid_keys = {r["answer_key"] for r in cur.fetchall()}

            # Creates the user if new; claims or checks the name's token (401/403).
            user_id, new_token = authorize(cur, username, token, create=True)

            cur.execute(
                "SELECT 1 FROM submissions "
                "WHERE user_id = %s AND play_date = %s AND question_id = %s",
                (user_id, play_date, question_id),
            )
            if cur.fetchone() is not None:
                raise SubmitError(409, "You already answered this question")

            # The player can keep trying until the timer ends (or the client sends final).
            can_retry = (not final) and elapsed_ms < TIMER_MS
            status, method, score, key, name = "timeout", "unmatched", None, None, None

            if elapsed_ms <= TIMER_MS + GRACE_MS:
                result = check_answer(index, valid_keys, raw_answer)
                status, method, score = result.status, result.method, result.score
                key, name = result.key, result.name

                # Typo or nickname: work out who they meant and count it in one step.
                if status == "unmatched":
                    guess = index.correct(raw_answer)
                    if guess:
                        key, score = guess
                        name = index.display[key]
                        method = "autocorrect"
                        status = "valid" if key in valid_keys else "wrong"

                # Anything that is not a valid answer: log it and let them try again.
                if status != "valid":
                    if status in ("unmatched", "ambiguous"):
                        cur.execute(
                            "INSERT INTO match_misses (play_date, question_id, raw_answer, status) "
                            "VALUES (%s, %s, %s, %s)",
                            (play_date, question_id, raw_answer[:200], status),
                        )
                    else:
                        cur.execute(
                            "INSERT INTO attempts (user_id, play_date, question_id, "
                            "raw_answer, matched_key, status) "
                            "VALUES (%s, %s, %s, %s, %s, 'wrong')",
                            (user_id, play_date, question_id, raw_answer[:200], key),
                        )
                    if can_retry:
                        return {"status": "wrong", "retry": True, "counted_as": name,
                                "match_method": method, "points": 0, **_token(new_token)}

            # ---- final answer from here on ----
            is_valid = status == "valid"
            points = 0

            outcome = {"runs": 0, "share": None, "provisional": False}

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
                outcome = run_tier(answer_count, total_valid)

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
        "retry": False,
        "counted_as": name,
        "match_method": method,
        "points": points,
        "outcome": outcome,
        **_token(new_token),
    }