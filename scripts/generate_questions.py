import itertools
import re

import psycopg2
from psycopg2.extras import Json

from fame import MIN_FAMOUS, difficulty_from, famous_set

import sys  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from app.practice import CATEGORIES  # noqa: E402
from app.tiers import UNFINISHED_SEASONS, compute_answer_features  # noqa: E402

from dbconfig import DB_DSN  # noqa: E402  DATABASE_URL, or the local default

MIN_ANSWERS = 5          # fewer is too guessable
MAX_ANSWERS = 30         # default cap; broad templates set their own "max"
JACCARD_MAX = 0.85       # skip a question whose answers are nearly identical to another's
EXCLUDE_SEASONS = UNFINISHED_SEASONS   # set in backend/app/tiers.py (one place)

WK = ("d.wicket_kind NOT IN ('run out', 'retired hurt', 'retired out', "
      "'obstructing the field')")

PLAYED_FOR = """
        SELECT x.pid AS answer_key, p.name AS display_name
        FROM (
            SELECT d.batter_id AS pid
            FROM deliveries d
            JOIN matches m ON m.match_id = d.match_id
            JOIN team_names t ON t.raw_name = d.batting_team
            WHERE t.franchise = %(team)s{SEASON}
            UNION
            SELECT d.bowler_id
            FROM deliveries d
            JOIN matches m ON m.match_id = d.match_id
            JOIN team_names t ON t.raw_name =
                 CASE WHEN m.team1 = d.batting_team THEN m.team2 ELSE m.team1 END
            WHERE t.franchise = %(team)s{SEASON}
        ) x
        JOIN players p ON p.player_id = x.pid
        """


def TOPN(inner):
    """Wrap a query returning (pid, val) into "everyone ranked in the top n".
    RANK() keeps ties at the cut-off: if two players share 10th, both count,
    so a top-10 list can have more than 10 answers."""
    return f"""
        SELECT r.pid AS answer_key, p.name AS display_name
        FROM (
            SELECT v.pid, v.val, RANK() OVER (ORDER BY v.val DESC) AS rk
            FROM ({inner}) v
        ) r
        JOIN players p ON p.player_id = r.pid
        WHERE r.rk <= %(n)s
        """


def TOPN_MAX(params):
    """Answer cap for a top-n list: room for ties (top 5 -> 8, 10 -> 14, 15 -> 20)."""
    return params["n"] + 2 + params["n"] // 5


# The bowler's franchise is whichever side is not batting.
BOWLING_TEAM = """
            JOIN matches m ON m.match_id = d.match_id
            JOIN team_names t ON t.raw_name =
                 CASE WHEN m.team1 = d.batting_team THEN m.team2 ELSE m.team1 END"""

# Every template declares the axis its answers are ranked on for answer tiers:
# batting (balls batted), bowling (balls bowled) or overall (both).
TEMPLATES = [
    # ---------- broad: anyone who follows the IPL can name one ----------
    dict(
        name="played_for",
        axis="overall",          # answer tiers rank players on this (backend/app/tiers.py)
        prompt="Name a player who has played for {team} in the IPL.",
        grid={"team": "TEAMS"},
        max=200,
        sql=PLAYED_FOR.replace("{SEASON}", ""),
    ),
    dict(
        name="played_for_season",
        axis="overall",          # answer tiers rank players on this (backend/app/tiers.py)
        prompt="Name a player who played for {team} in the {season} IPL season.",
        grid={"team": "TEAMS", "season": "SEASONS"},
        max=40,
        sql=PLAYED_FOR.replace("{SEASON}", " AND m.season = %(season)s"),
    ),
    dict(
        name="team_runs",
        axis="batting",          # answer tiers rank players on this (backend/app/tiers.py)
        prompt="Name a batter who has scored {n:,} or more IPL runs for {team}.",
        grid={"team": "TEAMS", "n": [500, 1000, 1500, 2000, 3000, 4000]},
        max=60,
        sql="""
        SELECT d.batter_id AS answer_key, p.name AS display_name
        FROM deliveries d
        JOIN team_names t ON t.raw_name = d.batting_team
        JOIN players p ON p.player_id = d.batter_id
        WHERE t.franchise = %(team)s AND NOT d.is_super_over
        GROUP BY d.batter_id, p.name
        HAVING SUM(d.runs_batter) >= %(n)s
        """,
    ),
    dict(
        name="team_wickets",
        axis="bowling",          # answer tiers rank players on this (backend/app/tiers.py)
        prompt="Name a bowler who has taken {n} or more IPL wickets for {team}.",
        grid={"team": "TEAMS", "n": [25, 50, 75, 100]},
        max=40,
        sql="""
        SELECT d.bowler_id AS answer_key, p.name AS display_name
        FROM deliveries d
        JOIN matches m ON m.match_id = d.match_id
        JOIN team_names t ON t.raw_name =
             CASE WHEN m.team1 = d.batting_team THEN m.team2 ELSE m.team1 END
        JOIN players p ON p.player_id = d.bowler_id
        WHERE d.is_wicket AND NOT d.is_super_over AND """ + WK + """
          AND t.franchise = %(team)s
        GROUP BY d.bowler_id, p.name
        HAVING COUNT(*) >= %(n)s
        """,
    ),
    dict(
        name="pom_count",
        axis="overall",          # answer tiers rank players on this (backend/app/tiers.py)
        prompt="Name a player who has won Player of the Match {n} or more times in the IPL.",
        grid={"n": [5, 8, 10, 12, 15]},
        max=60,
        sql="""
        SELECT m.player_of_match_id AS answer_key, p.name AS display_name
        FROM matches m
        JOIN players p ON p.player_id = m.player_of_match_id
        GROUP BY m.player_of_match_id, p.name
        HAVING COUNT(*) >= %(n)s
        """,
    ),
    dict(
        name="team_hundred",
        axis="batting",          # answer tiers rank players on this (backend/app/tiers.py)
        prompt="Name a batter who has scored an IPL century for {team}.",
        grid={"team": "TEAMS"},
        sql="""
        SELECT c.batter_id AS answer_key, p.name AS display_name
        FROM (
            SELECT d.batter_id
            FROM deliveries d
            JOIN team_names t ON t.raw_name = d.batting_team
            WHERE t.franchise = %(team)s AND NOT d.is_super_over
            GROUP BY d.match_id, d.innings_no, d.batter_id
            HAVING SUM(d.runs_batter) >= 100
        ) c
        JOIN players p ON p.player_id = c.batter_id
        GROUP BY c.batter_id, p.name
        """,
    ),
    # ---------- narrow: season- or innings-specific (the rollout caps these) ----------
    dict(
        name="five_wkt_vs",
        axis="bowling",          # answer tiers rank players on this (backend/app/tiers.py)
        prompt="Name a bowler who has taken 5 wickets in an innings against {team}.",
        grid={"team": "TEAMS"},
        sql="""
        SELECT c.bowler_id AS answer_key, p.name AS display_name
        FROM (
            SELECT d.bowler_id
            FROM deliveries d
            JOIN team_names t ON t.raw_name = d.batting_team
            WHERE d.is_wicket AND NOT d.is_super_over AND """ + WK + """
              AND t.franchise = %(team)s
            GROUP BY d.match_id, d.innings_no, d.bowler_id
            HAVING COUNT(*) >= 5
        ) c
        JOIN players p ON p.player_id = c.bowler_id
        GROUP BY c.bowler_id, p.name
        """,
    ),
    dict(
        name="season_hundred",
        axis="batting",          # answer tiers rank players on this (backend/app/tiers.py)
        prompt="Name a batter who scored an IPL century in the {season} season.",
        grid={"season": "SEASONS"},
        sql="""
        SELECT c.batter_id AS answer_key, p.name AS display_name
        FROM (
            SELECT d.batter_id
            FROM deliveries d
            JOIN matches m ON m.match_id = d.match_id
            WHERE m.season = %(season)s AND NOT d.is_super_over
            GROUP BY d.match_id, d.innings_no, d.batter_id
            HAVING SUM(d.runs_batter) >= 100
        ) c
        JOIN players p ON p.player_id = c.batter_id
        GROUP BY c.batter_id, p.name
        """,
    ),
    dict(
        name="season_runs",
        axis="batting",          # answer tiers rank players on this (backend/app/tiers.py)
        prompt="Name a batter who scored {n} or more runs in the {season} IPL season.",
        grid={"season": "SEASONS", "n": [400, 500, 600, 700]},
        sql="""
        SELECT d.batter_id AS answer_key, p.name AS display_name
        FROM deliveries d
        JOIN matches m ON m.match_id = d.match_id
        JOIN players p ON p.player_id = d.batter_id
        WHERE m.season = %(season)s AND NOT d.is_super_over
        GROUP BY d.batter_id, p.name
        HAVING SUM(d.runs_batter) >= %(n)s
        """,
    ),
    dict(
        name="season_sixes",
        axis="batting",          # answer tiers rank players on this (backend/app/tiers.py)
        prompt="Name a batter who hit {n} or more sixes in the {season} IPL season.",
        grid={"season": "SEASONS", "n": [15, 20, 25, 30, 40]},
        sql="""
        SELECT d.batter_id AS answer_key, p.name AS display_name
        FROM deliveries d
        JOIN matches m ON m.match_id = d.match_id
        JOIN players p ON p.player_id = d.batter_id
        WHERE m.season = %(season)s AND NOT d.is_super_over AND d.runs_batter = 6
        GROUP BY d.batter_id, p.name
        HAVING COUNT(*) >= %(n)s
        """,
    ),
    dict(
        name="season_wickets",
        axis="bowling",          # answer tiers rank players on this (backend/app/tiers.py)
        prompt="Name a bowler who took {n} or more wickets in the {season} IPL season.",
        grid={"season": "SEASONS", "n": [15, 20, 25]},
        sql="""
        SELECT d.bowler_id AS answer_key, p.name AS display_name
        FROM deliveries d
        JOIN matches m ON m.match_id = d.match_id
        JOIN players p ON p.player_id = d.bowler_id
        WHERE m.season = %(season)s AND d.is_wicket AND NOT d.is_super_over
          AND """ + WK + """
        GROUP BY d.bowler_id, p.name
        HAVING COUNT(*) >= %(n)s
        """,
    ),
    # ---------- top-n: superlatives turned into lists (the rollout caps these) ----------
    dict(
        name="topn_team_runs",
        axis="overall",          # answer tiers rank players on this (backend/app/tiers.py)
        prompt="Name a player in the top {n} run-scorers for {team} in the IPL.",
        grid={"team": "TEAMS", "n": [5, 10, 15]},
        max=TOPN_MAX,
        sql=TOPN("""
            SELECT d.batter_id AS pid, SUM(d.runs_batter) AS val
            FROM deliveries d
            JOIN team_names t ON t.raw_name = d.batting_team
            WHERE t.franchise = %(team)s AND NOT d.is_super_over
            GROUP BY d.batter_id"""),
    ),
    dict(
        name="topn_team_wickets",
        axis="overall",          # answer tiers rank players on this (backend/app/tiers.py)
        prompt="Name a player in the top {n} wicket-takers for {team} in the IPL.",
        grid={"team": "TEAMS", "n": [5, 10, 15]},
        max=TOPN_MAX,
        sql=TOPN("""
            SELECT d.bowler_id AS pid, COUNT(*) AS val
            FROM deliveries d""" + BOWLING_TEAM + """
            WHERE d.is_wicket AND NOT d.is_super_over AND """ + WK + """
              AND t.franchise = %(team)s
            GROUP BY d.bowler_id"""),
    ),
    dict(
        name="topn_season_runs",
        axis="overall",          # answer tiers rank players on this (backend/app/tiers.py)
        prompt="Name a player in the top {n} run-scorers of the {season} IPL season.",
        grid={"season": "SEASONS", "n": [5, 10]},
        max=TOPN_MAX,
        sql=TOPN("""
            SELECT d.batter_id AS pid, SUM(d.runs_batter) AS val
            FROM deliveries d
            JOIN matches m ON m.match_id = d.match_id
            WHERE m.season = %(season)s AND NOT d.is_super_over
            GROUP BY d.batter_id"""),
    ),
    dict(
        name="topn_season_wickets",
        axis="overall",          # answer tiers rank players on this (backend/app/tiers.py)
        prompt="Name a player in the top {n} wicket-takers of the {season} IPL season.",
        grid={"season": "SEASONS", "n": [5, 10]},
        max=TOPN_MAX,
        sql=TOPN("""
            SELECT d.bowler_id AS pid, COUNT(*) AS val
            FROM deliveries d
            JOIN matches m ON m.match_id = d.match_id
            WHERE m.season = %(season)s AND d.is_wicket AND NOT d.is_super_over
              AND """ + WK + """
            GROUP BY d.bowler_id"""),
    ),
    dict(
        name="topn_sixes_team",
        axis="overall",          # answer tiers rank players on this (backend/app/tiers.py)
        prompt="Name a player in the top {n} six-hitters for {team} in the IPL.",
        grid={"team": "TEAMS", "n": [5, 10]},
        max=TOPN_MAX,
        sql=TOPN("""
            SELECT d.batter_id AS pid, COUNT(*) AS val
            FROM deliveries d
            JOIN team_names t ON t.raw_name = d.batting_team
            WHERE t.franchise = %(team)s AND NOT d.is_super_over AND d.runs_batter = 6
            GROUP BY d.batter_id"""),
    ),
    dict(
        # A duck is any dismissal for 0 in an innings, including a run out
        # without facing a ball. Retired hurt is not a dismissal.
        name="topn_ducks",
        axis="overall",          # answer tiers rank players on this (backend/app/tiers.py)
        prompt="Name a player in the top {n} for most ducks (out for 0) in the IPL.",
        grid={"n": [5, 10, 15]},
        max=TOPN_MAX,
        sql=TOPN("""
            SELECT o.player_out_id AS pid, COUNT(*) AS val
            FROM (
                SELECT DISTINCT d.match_id, d.innings_no, d.player_out_id
                FROM deliveries d
                WHERE d.is_wicket AND NOT d.is_super_over
                  AND d.player_out_id IS NOT NULL
                  AND d.wicket_kind <> 'retired hurt'
            ) o
            LEFT JOIN (
                SELECT d.match_id, d.innings_no, d.batter_id, SUM(d.runs_batter) AS runs
                FROM deliveries d
                WHERE NOT d.is_super_over
                GROUP BY d.match_id, d.innings_no, d.batter_id
            ) s ON s.match_id = o.match_id AND s.innings_no = o.innings_no
               AND s.batter_id = o.player_out_id
            WHERE COALESCE(s.runs, 0) = 0
            GROUP BY o.player_out_id"""),
    ),
]


TEMPLATE_AXIS = {t["name"]: t["axis"] for t in TEMPLATES}

# Practice-mode category of each template's questions (backend/app/practice.py):
# ipl, t20i, odi, test or cross. A template without category= is IPL; every
# template above is built from IPL deliveries.
DEFAULT_CATEGORY = "ipl"
TEMPLATE_CATEGORY = {t["name"]: t.get("category", DEFAULT_CATEGORY) for t in TEMPLATES}
_bad = {n: c for n, c in TEMPLATE_CATEGORY.items() if c not in CATEGORIES}
if _bad:
    raise SystemExit(f"Unknown category in TEMPLATES: {_bad}; allowed {CATEGORIES}")


def make_slug(name, params):
    raw = name + "-" + "-".join(str(v) for v in params.values())
    return re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")


def jaccard(a, b):
    return len(a & b) / len(a | b) if a | b else 0.0


def main():
    conn = psycopg2.connect(DB_DSN)
    conn.autocommit = True
    cur = conn.cursor()

    cur.execute("SELECT DISTINCT franchise FROM team_names ORDER BY 1")
    teams = [r[0] for r in cur.fetchall()]
    cur.execute("SELECT DISTINCT season FROM matches ORDER BY 1")
    seasons = [r[0] for r in cur.fetchall() if r[0] not in EXCLUDE_SEASONS]
    lists = {"TEAMS": teams, "SEASONS": seasons}

    # Cricsheet labels some seasons '2007/08', '2009/10', '2020/21'.
    # Players know them by the year the season started, so show that in prompts.
    cur.execute("SELECT season, EXTRACT(YEAR FROM MIN(match_date))::int "
                "FROM matches GROUP BY season")
    season_year = dict(cur.fetchall())

    famous = famous_set(cur)

    cur.execute("SELECT slug FROM questions")
    known_slugs = {r[0] for r in cur.fetchall()}

    known_sets = []                     # answer sets of every existing question
    cur.execute("SELECT question_id, array_agg(answer_key) FROM question_answers "
                "GROUP BY question_id")
    for _, keys in cur.fetchall():
        known_sets.append(set(keys))

    for t in TEMPLATES:
        keys = list(t["grid"].keys())
        options = [lists[v] if isinstance(v, str) else v for v in t["grid"].values()]
        stats = dict(made=0, exists=0, too_few=0, too_many=0, obscure=0, duplicate=0)

        for combo in itertools.product(*options):
            params = dict(zip(keys, combo))
            slug = make_slug(t["name"], params)
            if slug in known_slugs:
                stats["exists"] += 1
                continue

            cur.execute(t["sql"], params)
            rows = cur.fetchall()
            n = len(rows)
            cap = t.get("max", MAX_ANSWERS)
            if callable(cap):                     # top-n caps depend on n
                cap = cap(params)
            if n < MIN_ANSWERS:
                stats["too_few"] += 1
                continue
            if n > cap:
                stats["too_many"] += 1
                continue

            answer_set = {r[0] for r in rows}
            fame = len(answer_set & famous)
            if fame < MIN_FAMOUS:                 # too obscure for a casual fan
                stats["obscure"] += 1
                continue

            if any(jaccard(answer_set, s) >= JACCARD_MAX for s in known_sets):
                stats["duplicate"] += 1
                continue

            shown = dict(params)                  # what the player reads in the prompt
            if "season" in shown:
                shown["season"] = season_year[shown["season"]]

            stored_sql = cur.mogrify(t["sql"], params).decode()   # standalone SQL
            cur.execute(
                "INSERT INTO questions (slug, prompt, answer_type, sql_query, "
                "is_active, status, template, params, answer_count, difficulty, fame, axis, "
                "category) "
                "VALUES (%s, %s, 'player', %s, FALSE, 'draft', %s, %s, %s, %s, %s, %s, %s) "
                "RETURNING question_id",
                (slug, t["prompt"].format(**shown), stored_sql, t["name"],
                 Json(params), n, difficulty_from(fame), fame, t["axis"],
                 TEMPLATE_CATEGORY[t["name"]]),
            )
            qid = cur.fetchone()[0]
            cur.executemany(
                "INSERT INTO question_answers (question_id, answer_key, display_name) "
                "VALUES (%s, %s, %s)",
                [(qid, r[0], r[1]) for r in rows],
            )
            # Tiers for the new answers (needs player_tiers: run assign_tiers.py first).
            compute_answer_features(cur, [qid])
            known_slugs.add(slug)
            known_sets.append(answer_set)
            stats["made"] += 1

        print(f"{t['name']:20} {stats}")

    conn.close()


if __name__ == "__main__":
    main()