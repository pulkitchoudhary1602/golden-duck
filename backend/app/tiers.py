"""Answer tiers: rule-based rarity of each valid answer.

Every player gets a tier on each axis (batting, bowling, overall) by ranking all
players on their activity on that axis (balls batted, balls bowled, both), weighted
toward recent seasons (ACTIVITY_MODE). An answer's effective tier is, in order:
  1. question_answers.tier_override   (one answer to one question),
  2. player_tier_override             (one player on one axis, all questions),
  3. the player's ranked tier on the question's axis (player_tiers).
A learned model will replace the rules later, so every tier is stored with a
tier_version, and answer_features keeps the inputs and the source of each tier.

This module is the one place for tier keys, display labels, the version, the
cut-offs and the tier SQL. The app, assign_tiers.py, simulate_tiers.py,
generate_questions.py and the review tools all import from here.
"""
from collections import defaultdict
from datetime import datetime, timezone

from psycopg2.extras import execute_values

TIER_VERSION = "rules-v1"

TIERS = ("common", "uncommon", "rare", "legendary")       # internal keys, easiest first
TIER_LABELS = {                                           # what players see; rename here
    "common": "Single",
    "uncommon": "Double",
    "rare": "Boundary",
    "legendary": "Maximum",
}
AXES = ("batting", "bowling", "overall")
SOURCES = ("rank", "player_override", "question_override")

# Rank cut-offs per axis: rank <= cuts[0] is common, <= cuts[1] uncommon,
# <= cuts[2] rare, anything below (and players with no activity) legendary.
# Fitted by simulate_tiers.py to a 45/30/18/7 mix on recency-weighted activity
# (2026-12-06; simulated mix with overrides 46.9/28.2/17.9/7.0, 13% of days with no
# Boundary or better). The simulation is only a proxy: recalibrate with tier_report.py.
TIER_CUTS = {
    "batting": (12, 32, 69),
    "bowling": (14, 35, 76),
    "overall": (34, 89, 204),
}

# Seasons that have not finished yet: left out of question generation and of the
# recent seasons below (generate_questions.py reads this too). 2026 was checked
# complete on 2026-12-06 (74 matches including the final on 2026-05-31).
UNFINISHED_SEASONS: set[str] = set()

# Which activity ranks players: "lifetime" (all balls) or "recency":
#   activity_recent = lifetime balls + RECENT_BONUS * balls in the last
#                     RECENT_SEASONS completed seasons (per axis).
# Both are stored. Changing any of these changes the rules: bump TIER_VERSION.
ACTIVITY_MODE = "recency"
RECENT_BONUS = 1.0
RECENT_SEASONS = 3


def label(tier: str | None) -> str | None:
    return TIER_LABELS.get(tier) if tier else None


def tier_for_rank(rank: int | None, cuts) -> str:
    """Tier for a 1-based activity rank; None (no activity on the axis) is legendary."""
    if rank is None:
        return "legendary"
    for tier, cut in zip(TIERS, cuts):
        if rank <= cut:
            return tier
    return "legendary"


def rank_players(players):
    """players: iterable of (player_id, name, activity). Returns {player_id: rank}.

    Only players with activity > 0 are ranked (rank 1 = most active); ties are
    broken by name, then player_id, so the order is stable. Players with no
    activity on the axis get rank None. For bowling this means the ranking is
    among players who bowled at all.
    """
    players = list(players)
    active = sorted((p for p in players if p[2] > 0),
                    key=lambda p: (-p[2], (p[1] or "").lower(), p[0]))
    ranks = {pid: i for i, (pid, _, _) in enumerate(active, start=1)}
    return {pid: ranks.get(pid) for pid, _, _ in players}


def recent_seasons(cur, n=RECENT_SEASONS):
    """The last n completed seasons, newest first (ordered by their first match)."""
    cur.execute("SELECT season FROM matches GROUP BY season ORDER BY MIN(match_date) DESC")
    return [s for (s,) in cur.fetchall() if s not in UNFINISHED_SEASONS][:n]


def load_activity(cur, bonus=RECENT_BONUS, n_recent=RECENT_SEASONS):
    """{axis: [(player_id, name, lifetime, recent_weighted), ...]} for every player.
    recent_weighted = lifetime + bonus * balls in the last n_recent completed seasons."""
    seasons = recent_seasons(cur, n_recent)
    cur.execute("SELECT to_regclass('player_season_activity') IS NOT NULL")
    has_seasons = cur.fetchone()[0]
    cur.execute(
        "SELECT p.player_id, COALESCE(p.full_name, p.name), "
        "       COALESCE(a.batting, 0), COALESCE(a.bowling, 0), COALESCE(a.deliveries, 0), "
        + ("COALESCE(r.batting, 0), COALESCE(r.bowling, 0) " if has_seasons else "0, 0 ")
        + "FROM players p LEFT JOIN player_activity a USING (player_id) "
        + ("LEFT JOIN (SELECT player_id, SUM(batting) AS batting, SUM(bowling) AS bowling "
           "  FROM player_season_activity WHERE season = ANY(%s) GROUP BY player_id) r "
           "  USING (player_id)" if has_seasons else ""),
        (seasons,) if has_seasons else None)
    rows = cur.fetchall()
    w = lambda life, recent: int(round(life + bonus * recent))     # noqa: E731
    return {
        "batting": [(pid, n, bat, w(bat, rbat)) for pid, n, bat, _, _, rbat, _ in rows],
        "bowling": [(pid, n, bowl, w(bowl, rbowl)) for pid, n, _, bowl, _, _, rbowl in rows],
        "overall": [(pid, n, tot, w(tot, rbat + rbowl))
                    for pid, n, _, _, tot, rbat, rbowl in rows],
    }


def compute_player_tiers(cur, cuts=None, version=TIER_VERSION, mode=ACTIVITY_MODE):
    """Rebuild player_tiers for one version, ranking on lifetime or recency-weighted
    activity (mode); both activities are stored. Returns
    {axis: [(player_id, name, activity, rank, tier, activity_recent), ...]} by rank."""
    if mode not in ("lifetime", "recency"):
        raise ValueError(f"unknown ACTIVITY_MODE {mode!r}")
    cuts = cuts or TIER_CUTS
    pick = 3 if mode == "recency" else 2
    out = {}
    for axis, players in load_activity(cur).items():
        ranks = rank_players([(p[0], p[1], p[pick]) for p in players])
        rows = [(pid, name, life, ranks[pid], tier_for_rank(ranks[pid], cuts[axis]), recent)
                for pid, name, life, recent in players]
        rows.sort(key=lambda r: (r[3] is None, r[3] or 0, (r[1] or "").lower()))
        out[axis] = rows
    cur.execute("DELETE FROM player_tiers WHERE tier_version = %s", (version,))
    execute_values(
        cur,
        "INSERT INTO player_tiers (player_id, axis, tier, activity, rank, tier_version, "
        "activity_recent) VALUES %s",
        [(pid, axis, tier, act, rank, version, recent)
         for axis, rows in out.items() for pid, _, act, rank, tier, recent in rows],
        page_size=2000)
    return out


# Effective tier of each answer and where it came from. Column order is relied on:
#  0 question_id, 1 answer_key, 2 display_name, 3 axis, 4 activity, 5 rank_in_axis,
#  6 rule_tier, 7 tier_override, 8 tier, 9 activity_recent, 10 player_override, 11 source
EFFECTIVE_TIER_SQL = """
    SELECT qa.question_id, qa.answer_key, qa.display_name, q.axis,
           COALESCE(pt.activity, 0) AS activity, pt.rank AS rank_in_axis,
           pt.tier AS rule_tier, qa.tier_override,
           COALESCE(qa.tier_override, pto.tier, pt.tier, 'legendary') AS tier,
           COALESCE(pt.activity_recent, 0) AS activity_recent,
           pto.tier AS player_override,
           CASE WHEN qa.tier_override IS NOT NULL THEN 'question_override'
                WHEN pto.tier IS NOT NULL THEN 'player_override'
                ELSE 'rank' END AS tier_source
    FROM question_answers qa
    JOIN questions q USING (question_id)
    LEFT JOIN player_tiers pt ON pt.player_id = qa.answer_key
         AND pt.axis = q.axis AND pt.tier_version = %(version)s
    LEFT JOIN player_tier_override pto ON pto.player_id = qa.answer_key AND pto.axis = q.axis
    WHERE q.axis IS NOT NULL"""


def compute_answer_features(cur, question_ids=None, version=TIER_VERSION,
                            mode=ACTIVITY_MODE):
    """Rebuild answer_features (training inputs) and questions.expected_single_share
    for the given questions, or every question that has an axis. Never touches
    tier_override or player_tier_override. Returns rows written."""
    sql = EFFECTIVE_TIER_SQL
    params = {"version": version}
    if question_ids is not None:
        sql += " AND qa.question_id = ANY(%(ids)s)"
        params["ids"] = list(question_ids)
    cur.execute(sql, params)
    rows = cur.fetchall()
    if question_ids is None:
        cur.execute("DELETE FROM answer_features WHERE tier_version = %s", (version,))
    else:
        cur.execute("DELETE FROM answer_features WHERE tier_version = %s "
                    "AND question_id = ANY(%s)", (version, list(question_ids)))
    now = datetime.now(timezone.utc)
    execute_values(
        cur,
        "INSERT INTO answer_features (question_id, answer_key, axis, activity, rank_in_axis, "
        "tier, is_override, tier_version, computed_at, activity_recent, tier_source) VALUES %s",
        [(r[0], r[1], r[3], r[4], r[5], r[8], r[11] != "rank", version, now, r[9], r[11])
         for r in rows],
        page_size=2000)

    shares = expected_single_shares(rows, mode)
    if shares:
        execute_values(
            cur,
            "UPDATE questions q SET expected_single_share = v.share "
            "FROM (VALUES %s) AS v(id, share) WHERE q.question_id = v.id",
            list(shares.items()), template="(%s::int, %s::real)")
    return len(rows)


def expected_single_shares(rows, mode=ACTIVITY_MODE):
    """{question_id: expected share of Single answers} from EFFECTIVE_TIER_SQL rows,
    if players answered in proportion to activity (the same assumption as
    simulate_tiers.py, computed exactly instead of sampled)."""
    weights = defaultdict(list)
    for r in rows:
        w = r[9] if mode == "recency" else r[4]
        weights[r[0]].append((w, r[8]))
    out = {}
    for qid, ws in weights.items():
        total = sum(w for w, _ in ws)
        if total:
            out[qid] = sum(w for w, t in ws if t == "common") / total
        else:      # nobody has activity: every answer equally likely
            out[qid] = sum(1 for _, t in ws if t == "common") / len(ws)
    return out


def effective_tier(cur, question_id, answer_key, version=TIER_VERSION):
    """(tier, source) for one answer at submit time. A question without an axis
    falls back to the overall axis; a player without a tier row is legendary."""
    cur.execute(            # named columns: works with tuple and RealDictCursor (submit.py)
        "SELECT COALESCE(qa.tier_override, pto.tier, pt.tier, 'legendary') AS tier, "
        "       CASE WHEN qa.tier_override IS NOT NULL THEN 'question_override' "
        "            WHEN pto.tier IS NOT NULL THEN 'player_override' ELSE 'rank' END AS source "
        "FROM question_answers qa JOIN questions q USING (question_id) "
        "LEFT JOIN player_tiers pt ON pt.player_id = qa.answer_key "
        "     AND pt.axis = COALESCE(q.axis, 'overall') AND pt.tier_version = %s "
        "LEFT JOIN player_tier_override pto ON pto.player_id = qa.answer_key "
        "     AND pto.axis = COALESCE(q.axis, 'overall') "
        "WHERE qa.question_id = %s AND qa.answer_key = %s",
        (version, question_id, answer_key))
    row = cur.fetchone()
    if row is None:
        return ("legendary", "rank")
    return (row["tier"], row["source"]) if isinstance(row, dict) else (row[0], row[1])


def answer_tiers(cur, question_id, version=TIER_VERSION):
    """[(display_name, tier), ...] for one question, easiest tier first."""
    cur.execute(EFFECTIVE_TIER_SQL + " AND qa.question_id = %(qid)s",
                {"version": version, "qid": question_id})
    rows = [(r[2], r[8]) for r in cur.fetchall()]
    return sorted(rows, key=lambda r: (TIERS.index(r[1]), r[0].lower()))


def compact_tiers(pairs):
    """'Single: A, B; Double: C; Boundary: -; Maximum: D' from [(name, tier), ...]."""
    parts = []
    for t in TIERS:
        names = [n for n, tier in pairs if tier == t]
        parts.append(f"{TIER_LABELS[t]}: {', '.join(names) if names else '-'}")
    return "; ".join(parts)
