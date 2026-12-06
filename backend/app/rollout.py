import random
from datetime import date

DAY_SIZE = 7
COOLDOWN_DAYS = 90
MAX_PER_DIFFICULTY = 4
ORDER = {"easy": 0, "medium": 1, "hard": 2}

# Season- or innings-specific templates. Casual fans find these harder,
# so a day gets at most MAX_NARROW of them.
NARROW = {
    "five_wkt_vs", "season_hundred", "season_runs", "season_sixes", "season_wickets",
    "topn_season_runs", "topn_season_wickets",
}
MAX_NARROW = 2

# Top-N list questions: at most MAX_TOPN per day, so days don't feel samey.
TOPN = {
    "topn_team_runs", "topn_team_wickets", "topn_season_runs",
    "topn_season_wickets", "topn_sixes_team", "topn_ducks",
}
MAX_TOPN = 2

# Flat questions: nearly every answer would be a Single (expected_single_share, from
# assign_tiers.py, above FLAT_THRESHOLD). At most MAX_FLAT per day.
FLAT_THRESHOLD = 0.85
MAX_FLAT = 1

# Categories (questions.category: ipl, t20i, odi, test, cross): the daily set mixes
# them, at most MAX_PER_CATEGORY from one, relaxed only in the last pass like the
# caps above. When the approved categories cannot fill a day at that cap (one
# category, as today, or a category with very few questions) the cap is raised just
# enough to fill it (category_cap): otherwise the last pass would fill the rest with
# every rule relaxed. So with IPL alone it changes nothing.
# Practice mode's 'all' uses MAX_PER_CATEGORY as is.
MAX_PER_CATEGORY = 3


def category_cap(categories) -> int:
    """Smallest cap >= MAX_PER_CATEGORY with which these candidates' categories can
    fill DAY_SIZE questions (DAY_SIZE at most)."""
    counts = {}
    for c in categories:
        counts[c] = counts.get(c, 0) + 1
    cap = MAX_PER_CATEGORY
    while cap < DAY_SIZE and sum(min(n, cap) for n in counts.values()) < DAY_SIZE:
        cap += 1
    return cap


def _is_flat(c):
    return c["flat"] is not None and c["flat"] > FLAT_THRESHOLD


def caps_ok(c, chosen) -> bool:
    """The narrow / top-N / flat caps for adding candidate c to a set (daily sets and
    practice sets). c and chosen items need "tpl" and "flat"."""
    if c["tpl"] in NARROW and sum(1 for x in chosen if x["tpl"] in NARROW) >= MAX_NARROW:
        return False
    if c["tpl"] in TOPN and sum(1 for x in chosen if x["tpl"] in TOPN) >= MAX_TOPN:
        return False
    if _is_flat(c) and sum(1 for x in chosen if _is_flat(x)) >= MAX_FLAT:
        return False
    return True


def _topic(params):
    if not params:
        return None
    return params.get("team") or params.get("season")


def ensure_day(conn, play_date: date) -> int:
    """Create the day's question set if it doesn't exist yet. Returns how many were
    scheduled (0 if the day already had a set). Safe to call repeatedly or from
    several processes at once."""
    with conn:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))",
                        ("daily-" + play_date.isoformat(),))
            cur.execute("SELECT COUNT(*) FROM daily_sets WHERE play_date = %s",
                        (play_date,))
            if cur.fetchone()[0] > 0:
                return 0

            cur.execute(
                "SELECT q.question_id, q.slug, q.template, q.params, q.difficulty, "
                "  q.expected_single_share, "
                "  (SELECT MAX(ds.play_date) FROM daily_sets ds "
                "   WHERE ds.question_id = q.question_id AND ds.play_date < %s), "
                "  q.category "
                "FROM questions q WHERE q.status = 'approved' AND q.is_active",
                (play_date,),
            )
            cands = [
                dict(qid=r[0], key=r[2] or r[1], tpl=r[2], topic=_topic(r[3]),
                     diff=r[4] or "medium", flat=r[5], last=r[6], cat=r[7] or "ipl")
                for r in cur.fetchall()
            ]
            if not cands:
                return 0

            rng = random.Random(play_date.toordinal())   # same day -> same pick
            rng.shuffle(cands)
            cands.sort(key=lambda c: c["last"] or date.min)  # unused/oldest first

            def cooled(c):
                return c["last"] is None or (play_date - c["last"]).days >= COOLDOWN_DAYS

            chosen = []

            cat_cap = category_cap(c["cat"] for c in cands)

            def narrow_ok(c):
                return caps_ok(c, chosen) and \
                    sum(1 for x in chosen if x["cat"] == c["cat"]) < cat_cap

            def distinct(c):
                if any(c["key"] == x["key"] for x in chosen):
                    return False
                return not (c["topic"] and any(c["topic"] == x["topic"] for x in chosen))

            def diff_ok(c):
                return sum(1 for x in chosen if x["diff"] == c["diff"]) < MAX_PER_DIFFICULTY

            # passes: (cooldown, distinct template/topic, difficulty cap,
            #          narrow/top-N/flat/category caps).
            # Relaxed in this order: difficulty cap, then topic variety, then cooldown,
            # and the narrow/top-N/flat/category caps only as a last resort.
            for need_cool, need_distinct, need_diff, need_narrow in (
                (True, True, True, True),
                (True, True, False, True),
                (True, False, False, True),
                (False, False, False, True),
                (False, False, False, False),
            ):
                for c in cands:
                    if len(chosen) >= DAY_SIZE:
                        break
                    if c in chosen:
                        continue
                    if need_cool and not cooled(c):
                        continue
                    if need_distinct and not distinct(c):
                        continue
                    if need_diff and not diff_ok(c):
                        continue
                    if need_narrow and not narrow_ok(c):
                        continue
                    chosen.append(c)

            chosen.sort(key=lambda c: (ORDER.get(c["diff"], 1), rng.random()))
            for pos, c in enumerate(chosen, start=1):
                cur.execute(
                    "INSERT INTO daily_sets (play_date, position, question_id) "
                    "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                    (play_date, pos, c["qid"]),
                )
            return len(chosen)