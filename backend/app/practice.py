"""Practice mode: on-demand sets of up to 7 approved questions from one category.

A practice set is stored (practice_sets, practice_set_questions) so a refresh shows
the same questions. Answers go through the same matching, timer and tier scoring as
the daily game (app/submit.py) and are stored with mode = 'practice', the set id and
no play_date, so they never count towards a day's results or answer_stats.
"""
import random

from psycopg2.extras import RealDictCursor

from app.auth import ApiError, authorize
from app.rollout import (DAY_SIZE, MAX_PER_CATEGORY, MAX_PER_DIFFICULTY, ORDER, _topic,
                         caps_ok)

CATEGORIES = ("ipl", "t20i", "odi", "test", "cross")
CATEGORY_LABELS = {"ipl": "IPL", "t20i": "T20Is", "odi": "ODIs", "test": "Tests",
                   "cross": "Cross-format", "all": "All"}
SET_SIZE = DAY_SIZE              # 7
RECENT_SETS = 3                  # avoid questions from the player's last 3 sets
# MAX_PER_CATEGORY (3, from app.rollout) applies to category 'all'.
START_LIMITS = (("user", 1, 10),   # one new set per 10 s per player
                ("ip", 30, 60))
NOT_FOUND = "That practice set was not found."


def category_counts(cur) -> dict:
    """{category: approved active questions} for every category, plus 'all'."""
    cur.execute("SELECT category, COUNT(*) FROM questions "
                "WHERE status = 'approved' AND is_active GROUP BY 1")
    counts = {c: 0 for c in CATEGORIES}
    counts.update(dict(cur.fetchall()))
    counts["all"] = sum(counts[c] for c in CATEGORIES)
    return counts


def categories(cur) -> list[dict]:
    counts = category_counts(cur)
    return [{"key": k, "label": CATEGORY_LABELS[k], "approved": counts[k],
             "available": counts[k] >= SET_SIZE} for k in CATEGORIES + ("all",)]


def pick(cands: list[dict], recent: set, category: str, rng: random.Random) -> list[dict]:
    """Choose up to SET_SIZE candidates. Rules, relaxed in this order when there are
    not enough questions: template/topic variety and the difficulty cap, then
    avoiding the player's recent sets, then (last resort) the narrow / top-N / flat
    caps and the per-category cap of 'all'. Ordered easy to hard."""
    cands = list(cands)
    rng.shuffle(cands)
    chosen = []

    def distinct(c):
        if any(c["key"] == x["key"] for x in chosen):
            return False
        return not (c["topic"] and any(c["topic"] == x["topic"] for x in chosen))

    def diff_ok(c):
        return sum(1 for x in chosen if x["diff"] == c["diff"]) < MAX_PER_DIFFICULTY

    def cat_ok(c):
        return category != "all" or \
            sum(1 for x in chosen if x["cat"] == c["cat"]) < MAX_PER_CATEGORY

    for need_variety, need_fresh, need_caps in (
        (True, True, True),
        (False, True, True),
        (False, False, True),
        (False, False, False),
    ):
        for c in cands:
            if len(chosen) >= SET_SIZE:
                break
            if c in chosen:
                continue
            if need_variety and not (distinct(c) and diff_ok(c)):
                continue
            if need_fresh and c["qid"] in recent:
                continue
            if need_caps and not (caps_ok(c, chosen) and cat_ok(c)):
                continue
            chosen.append(c)
    chosen.sort(key=lambda c: (ORDER.get(c["diff"], 1), rng.random()))
    return chosen


def _candidates(cur, category):
    cur.execute(
        "SELECT question_id, slug, template, params, difficulty, expected_single_share, "
        "       category FROM questions "
        "WHERE status = 'approved' AND is_active AND (%s = 'all' OR category = %s)",
        (category, category))
    return [dict(qid=r[0], key=r[2] or r[1], tpl=r[2], topic=_topic(r[3]),
                 diff=r[4] or "medium", flat=r[5], cat=r[6]) for r in cur.fetchall()]


def _recent_questions(cur, user_id) -> set:
    cur.execute(
        "SELECT q.question_id FROM practice_set_questions q WHERE q.practice_set_id IN ("
        "  SELECT practice_set_id FROM practice_sets WHERE user_id = %s "
        "  ORDER BY created_at DESC, practice_set_id DESC LIMIT %s)",
        (user_id, RECENT_SETS))
    return {r[0] for r in cur.fetchall()}


def start_practice(conn, username: str, token: str | None, category: str,
                   limit=None, rng: random.Random | None = None) -> dict:
    """Create a practice set for the player. limit(): the rate-limit check, run after
    the token check so only the name's owner uses up its allowance."""
    if category not in CATEGORIES + ("all",):
        raise ApiError(400, "Unknown category.")
    with conn:
        with conn.cursor() as cur:
            user_id, new_token = authorize(cur, username, token, create=True)
            if limit:
                limit()
            cands = _candidates(cur, category)
            chosen = pick(cands, _recent_questions(cur, user_id), category,
                          rng or random.Random())
            if not chosen:
                raise ApiError(404, f"There are no {CATEGORY_LABELS[category]} questions yet.")
            cur.execute("INSERT INTO practice_sets (user_id, category) VALUES (%s, %s) "
                        "RETURNING practice_set_id", (user_id, category))
            set_id = cur.fetchone()[0]
            for pos, c in enumerate(chosen, start=1):
                cur.execute("INSERT INTO practice_set_questions (practice_set_id, position, "
                            "question_id) VALUES (%s, %s, %s)", (set_id, pos, c["qid"]))
            out = load_set(cur, set_id, user_id, available=len(cands))
    if new_token:
        out["player_token"] = new_token
    return out


def owned_set(cur, set_id: int, user_id):
    """The set's category if it belongs to user_id; 404 otherwise (also for other
    players' sets, so set ids reveal nothing)."""
    cur.execute("SELECT user_id, category FROM practice_sets WHERE practice_set_id = %s",
                (set_id,))
    row = cur.fetchone()
    if row is None:
        raise ApiError(404, NOT_FOUND)
    owner, category = (row["user_id"], row["category"]) if isinstance(row, dict) else row
    if str(owner) != str(user_id):
        raise ApiError(404, NOT_FOUND)
    return category


def load_set(cur, set_id: int, user_id, available: int | None = None) -> dict:
    """The stored set as sent to the page, with the questions already answered."""
    category = owned_set(cur, set_id, user_id)
    cur.execute(
        "SELECT psq.position, q.question_id, q.prompt, q.answer_type, q.category "
        "FROM practice_set_questions psq JOIN questions q USING (question_id) "
        "WHERE psq.practice_set_id = %s ORDER BY psq.position", (set_id,))
    questions = [{"position": r[0], "question_id": r[1], "prompt": r[2],
                  "answer_type": r[3], "category": r[4]} for r in cur.fetchall()]
    cur.execute("SELECT question_id FROM submissions WHERE mode = 'practice' "
                "AND practice_set_id = %s AND user_id = %s", (set_id, user_id))
    answered = [r[0] for r in cur.fetchall()]
    n = len(questions)
    out = {"mode": "practice", "practice_set_id": set_id, "category": category,
           "category_label": CATEGORY_LABELS[category], "questions": questions,
           "answered_question_ids": answered, "size": n, "requested": SET_SIZE,
           "short": n < SET_SIZE, "message": None}
    if n < SET_SIZE:
        out["message"] = (f"Only {n} {CATEGORY_LABELS[category]} question"
                          f"{'' if n == 1 else 's'} so far, so this set has {n}.")
    if available is not None:
        out["available"] = available
    return out


def practice_result(conn, set_id: int, user_id) -> dict:
    """Totals and per-answer details for one practice set. No percentile, histogram
    or comparison with other players."""
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        category = owned_set(cur, set_id, user_id)
        cur.execute(
            "SELECT psq.position, q.prompt, s.raw_answer, s.matched_key, "
            "       COALESCE(p.full_name, p.name) AS counted_as, s.match_method, "
            "       s.is_valid, s.points, s.tier "
            "FROM practice_set_questions psq JOIN questions q USING (question_id) "
            "LEFT JOIN submissions s ON s.mode = 'practice' "
            "     AND s.practice_set_id = psq.practice_set_id "
            "     AND s.question_id = psq.question_id AND s.user_id = %s "
            "LEFT JOIN players p ON p.player_id = s.matched_key "
            "WHERE psq.practice_set_id = %s ORDER BY psq.position", (user_id, set_id))
        rows = cur.fetchall()
    return {"mode": "practice", "practice_set_id": set_id, "category": category,
            "category_label": CATEGORY_LABELS[category], "rows": rows}
