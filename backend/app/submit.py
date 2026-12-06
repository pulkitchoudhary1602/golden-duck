from datetime import date

from psycopg2.extras import RealDictCursor

from app.auth import authorize
from app.clock import today
from app.matcher import PlayerIndex, check_answer
from app.scoring import outcome_for, points_for
from app.tiers import TIER_VERSION, effective_tier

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
                       raw_answer: str, elapsed_ms: int, play_date: date | None,
                       final: bool = False, token: str | None = None,
                       mode: str = "daily", practice_set_id: int | None = None):
    """One answer. mode 'daily': play_date is the day's set. mode 'practice':
    practice_set_id is the player's practice set; play_date is ignored and stored as
    NULL, and answer_stats is not touched. Matching, timer and scoring are identical."""
    practice = mode == "practice"
    if practice:
        play_date = None
    elif mode != "daily":
        raise SubmitError(400, "Unknown mode")
    with conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            if practice:
                cur.execute(
                    "SELECT ps.user_id FROM practice_set_questions psq "
                    "JOIN practice_sets ps USING (practice_set_id) "
                    "WHERE psq.practice_set_id = %s AND psq.question_id = %s",
                    (practice_set_id, question_id),
                )
                owner = cur.fetchone()
                if owner is None:
                    raise SubmitError(404, "That question is not in this practice set")
            else:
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

            if practice:
                if str(owner["user_id"]) != str(user_id):     # someone else's set
                    raise SubmitError(404, "That question is not in this practice set")
                cur.execute(
                    "SELECT 1 FROM submissions WHERE mode = 'practice' AND user_id = %s "
                    "AND practice_set_id = %s AND question_id = %s",
                    (user_id, practice_set_id, question_id),
                )
            else:
                cur.execute(
                    "SELECT 1 FROM submissions WHERE mode = 'daily' "
                    "AND user_id = %s AND play_date = %s AND question_id = %s",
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
                        # Alias-review log only (no user, no scoring); practice misses
                        # are logged under the day they happened, with mode practice.
                        cur.execute(
                            "INSERT INTO match_misses (play_date, question_id, raw_answer, "
                            "status, mode) VALUES (%s, %s, %s, %s, %s)",
                            (play_date or today(), question_id, raw_answer[:200], status, mode),
                        )
                    else:
                        cur.execute(
                            "INSERT INTO attempts (user_id, play_date, question_id, "
                            "raw_answer, matched_key, status, mode, practice_set_id) "
                            "VALUES (%s, %s, %s, %s, %s, 'wrong', %s, %s)",
                            (user_id, play_date, question_id, raw_answer[:200], key,
                             mode, practice_set_id if practice else None),
                        )
                    if can_retry:
                        return {"status": "wrong", "retry": True, "counted_as": name,
                                "match_method": method, "points": 0, **_token(new_token)}

            # ---- final answer from here on ----
            # Points come from the answer's effective tier and are final now: the same
            # answer to the same question scores the same for everyone, at any time.
            is_valid = status == "valid"
            tier = None
            if is_valid:
                tier, _source = effective_tier(cur, question_id, key)
            # Daily answer counts are still kept (reports); never read for scoring.
            # Practice answers are not counted there.
            if is_valid and not practice:
                cur.execute(
                    "INSERT INTO answer_stats (play_date, question_id, answer_key, count) "
                    "VALUES (%s, %s, %s, 1) "
                    "ON CONFLICT (play_date, question_id, answer_key) "
                    "DO UPDATE SET count = answer_stats.count + 1",
                    (play_date, question_id, key),
                )
            points = points_for(tier)
            outcome = outcome_for(tier)

            cur.execute(
                "INSERT INTO submissions (user_id, play_date, question_id, raw_answer, "
                "matched_key, match_method, match_score, is_valid, points, "
                "tier, tier_version, elapsed_ms, mode, practice_set_id) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (user_id, play_date, question_id, raw_answer[:200], key,
                 method if status != "timeout" else "unmatched",
                 score, is_valid, points, tier,
                 TIER_VERSION if tier else None, elapsed_ms,
                 mode, practice_set_id if practice else None),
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