"""Answer-tier checks: ranking rules, effective tiers, overrides and the /submit
contract, against the real database.

Usage (repo root):  backend\\.venv\\Scripts\\python.exe scripts\\try_tiers.py

Database checks use two throwaway questions (slugs test-try-tiers-*, status
'rejected' so the rollout never picks them) scheduled on 1999-01-05, users named
test_tier_*, and player overrides with the note 'try_tiers'. All of it is removed at
the end (and at the start, in case an earlier run was interrupted). Real questions,
tiers and overrides are only read. Exits 1 if any check fails.
"""
import re
import sys
from datetime import date
from pathlib import Path

import psycopg2

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app.config import DATABASE_URL  # noqa: E402
from app.matcher import PlayerIndex  # noqa: E402
from app.scoring import TIER_POINTS, points_for  # noqa: E402
from app.submit import process_submission  # noqa: E402
from app.tiers import (EFFECTIVE_TIER_SQL, TIER_LABELS, TIER_VERSION, TIERS,  # noqa: E402
                       compute_answer_features, effective_tier, expected_single_shares,
                       rank_players, tier_for_rank)

DAY = date(1999, 1, 5)
SLUGS = ("test-try-tiers-1", "test-try-tiers-2")
KOHLI, BUMRAH, DHONI = "ba607b88", "462411b3", "4a8a2e3b"
passes = failures = 0


def check(label, ok, extra=""):
    global passes, failures
    passes += bool(ok)
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f"  ({extra})" if extra else ""))


# --------------------------------------------------------------- pure rules
def pure_checks():
    print("-- rank cut-offs, ties, no activity (hand-made example)")
    cuts = (2, 4, 6)
    got = [tier_for_rank(r, cuts) for r in (1, 2, 3, 4, 5, 6, 7, 100, None)]
    want = ["common"] * 2 + ["uncommon"] * 2 + ["rare"] * 2 + ["legendary"] * 3
    check("cuts (2, 4, 6): ranks 1-2 Single, 3-4 Double, 5-6 Boundary, 7+ and None Maximum",
          got == want, f"{got}")

    players = [("p1", "Zed", 100), ("p2", "Bob", 50), ("p3", "amy", 50), ("p4", "Cat", 0),
               ("p5", "Dan", 10), ("p7", "Eve", 10), ("p6", "Eve", 10), ("p8", None, 0)]
    r = rank_players(players)
    check("highest activity is rank 1", r["p1"] == 1)
    check("tie on activity is broken by name, case-insensitive (amy before Bob)",
          (r["p3"], r["p2"]) == (2, 3), f"{r}")
    check("tie on activity and name is broken by player_id (p6 before p7)",
          (r["p5"], r["p6"], r["p7"]) == (4, 5, 6), f"{r}")
    check("no activity -> no rank -> Maximum, even with no name",
          r["p4"] is None and r["p8"] is None and tier_for_rank(r["p4"], cuts) == "legendary")
    check("ranking is stable under input order",
          rank_players(list(reversed(players))) == r)
    tiers = {p: tier_for_rank(k, cuts) for p, k in r.items()}
    check("every player gets exactly one tier", len(tiers) == len(players)
          and all(t in TIERS for t in tiers.values()), f"{tiers}")

    # expected_single_shares: rows shaped like EFFECTIVE_TIER_SQL (r[0] qid, r[4]
    # lifetime, r[8] tier, r[9] recent)
    def row(qid, life, tier, recent):
        return (qid, "k", "n", "overall", life, None, None, None, tier, recent, None, "rank")
    rows = [row(1, 30, "common", 60), row(1, 10, "rare", 40), row(2, 0, "common", 0),
            row(2, 0, "legendary", 0)]
    s = expected_single_shares(rows, "recency")
    check("expected Single share weights answers by recent activity (60/100)",
          abs(s[1] - 0.6) < 1e-9 and abs(s[2] - 0.5) < 1e-9, f"{s}")
    check("lifetime mode weights by lifetime activity (30/40)",
          abs(expected_single_shares(rows, "lifetime")[1] - 0.75) < 1e-9)


def static_checks():
    print("-- scoring never reads answer_stats (source)")
    src = {n: (ROOT / "backend" / "app" / n).read_text(encoding="utf-8")
           for n in ("submit.py", "scoring.py", "tiers.py")}
    reads = re.compile(r"(FROM|JOIN)\s+answer_stats|RETURNING", re.I)
    for name, text in src.items():
        check(f"{name}: no SELECT/JOIN/RETURNING on answer_stats",
              not reads.search(text), reads.search(text).group(0) if reads.search(text) else "")
    check("scoring.py runs no SQL at all", "execute(" not in src["scoring.py"])
    check("submit.py writes answer_stats with a plain upsert only",
          src["submit.py"].count("INSERT INTO answer_stats") == 1
          and not re.search(r"UPDATE\s+answer_stats|DELETE\s+FROM\s+answer_stats",
                            src["submit.py"], re.I))
    check("no rarity scoring left (rarity_points, MIN_SAMPLE)",
          not any(w in t for t in src.values() for w in ("rarity_points", "MIN_SAMPLE")))


# --------------------------------------------------------------- database
def cleanup(cur):
    cur.execute("SELECT question_id FROM questions WHERE slug = ANY(%s)", (list(SLUGS),))
    qids = [r[0] for r in cur.fetchall()]
    for t in ("submissions", "answer_stats", "attempts", "match_misses", "daily_sets"):
        cur.execute(f"DELETE FROM {t} WHERE play_date = %s", (DAY,))
    if qids:
        for t in ("submissions", "answer_stats", "attempts", "daily_sets"):
            cur.execute(f"DELETE FROM {t} WHERE question_id = ANY(%s)", (qids,))
        cur.execute("DELETE FROM questions WHERE question_id = ANY(%s)", (qids,))
    cur.execute("DELETE FROM users WHERE username LIKE 'test\\_tier\\_%%'")
    cur.execute("DELETE FROM player_tier_override WHERE note = 'try_tiers'")


def whole_bank_checks(cur):
    print("-- every valid answer has exactly one effective tier (whole bank)")
    cur.execute("SELECT COUNT(*) FROM questions WHERE status = 'approved' AND axis IS NULL")
    check("every approved question has an axis", cur.fetchone()[0] == 0)
    cur.execute(EFFECTIVE_TIER_SQL, {"version": TIER_VERSION})
    rows = cur.fetchall()
    keys = [(r[0], r[1]) for r in rows]
    cur.execute("SELECT COUNT(*) FROM question_answers qa JOIN questions q USING (question_id) "
                "WHERE q.axis IS NOT NULL")
    n_answers = cur.fetchone()[0]
    check("one effective-tier row per (question, answer)",
          len(keys) == len(set(keys)) == n_answers, f"{len(keys)} rows, {n_answers} answers")
    check("every effective tier is one of the four", all(r[8] in TIERS for r in rows))
    cur.execute("SELECT COUNT(*) FROM question_answers qa JOIN questions q USING (question_id) "
                "LEFT JOIN answer_features f ON f.question_id = qa.question_id "
                "  AND f.answer_key = qa.answer_key AND f.tier_version = %s "
                "WHERE q.status = 'approved' AND f.answer_key IS NULL", (TIER_VERSION,))
    check("every approved answer has answer_features (run assign_tiers.py if not)",
          cur.fetchone()[0] == 0)
    cur.execute("SELECT COUNT(*) FROM answer_features f JOIN question_answers qa "
                "USING (question_id, answer_key) JOIN questions q USING (question_id) "
                "WHERE f.tier_version = %s AND f.tier <> COALESCE(qa.tier_override, "
                "(SELECT tier FROM player_tier_override o WHERE o.player_id = qa.answer_key "
                "AND o.axis = q.axis), (SELECT tier FROM player_tiers t WHERE t.player_id = "
                "qa.answer_key AND t.axis = q.axis AND t.tier_version = %s), 'legendary')",
                (TIER_VERSION, TIER_VERSION))
    check("stored answer_features tiers match the effective tier", cur.fetchone()[0] == 0)
    cur.execute("SELECT COUNT(*) FROM player_tiers WHERE tier_version = %s AND rank IS NULL "
                "AND tier <> 'legendary'", (TIER_VERSION,))
    check("players with no activity on an axis are Maximum there", cur.fetchone()[0] == 0)


def setup_questions(cur):
    ids = []
    for slug, answers in zip(SLUGS, ([KOHLI, BUMRAH, DHONI], [KOHLI, BUMRAH])):
        cur.execute(
            "INSERT INTO questions (slug, prompt, answer_type, status, is_active, axis, template) "
            "VALUES (%s, %s, 'player', 'rejected', false, 'bowling', 'test') "
            "RETURNING question_id", (slug, f"[test] {slug}: name a bowler"))
        qid = cur.fetchone()[0]
        ids.append(qid)
        for key in answers:
            cur.execute("INSERT INTO question_answers (question_id, answer_key, display_name) "
                        "SELECT %s, player_id, name FROM players WHERE player_id = %s", (qid, key))
    for pos, qid in enumerate(ids, start=1):
        cur.execute("INSERT INTO daily_sets (play_date, position, question_id) VALUES (%s, %s, %s)",
                    (DAY, pos, qid))
    return ids


def db_checks(conn, cur):
    whole_bank_checks(cur)
    conn.rollback()

    print("-- effective tier, overrides, submit (test questions on 1999-01-05)")
    with conn:
        q1, q2 = setup_questions(cur)
    tier = lambda q, k: effective_tier(cur, q, k)      # noqa: E731
    check("a famous batter in a bowling question lands in a low tier "
          "(Kohli: batting Single, bowling Boundary or Maximum)",
          tier(q1, KOHLI)[0] in ("rare", "legendary"), f"{tier(q1, KOHLI)}")
    check("a top bowler in a bowling question is Single (Bumrah)",
          tier(q1, BUMRAH) == ("common", "rank"), f"{tier(q1, BUMRAH)}")
    check("a player who never bowled is Maximum on a bowling question (Dhoni)",
          tier(q1, DHONI) == ("legendary", "rank"), f"{tier(q1, DHONI)}")
    conn.rollback()

    with conn:
        cur.execute("UPDATE question_answers SET tier_override = 'common' "
                    "WHERE question_id = %s AND answer_key = %s", (q1, KOHLI))
        cur.execute("INSERT INTO player_tier_override (player_id, axis, tier, note) "
                    "VALUES (%s, 'bowling', 'rare', 'try_tiers'), "
                    "       (%s, 'bowling', 'uncommon', 'try_tiers')", (DHONI, BUMRAH))
        cur.execute("UPDATE question_answers SET tier_override = 'legendary' "
                    "WHERE question_id = %s AND answer_key = %s", (q2, BUMRAH))
    check("question override wins on its own question (Kohli on test question 1 -> Single)",
          tier(q1, KOHLI) == ("common", "question_override"), f"{tier(q1, KOHLI)}")
    check("question override is per question (Kohli on test question 2 unchanged)",
          tier(q2, KOHLI)[0] in ("rare", "legendary") and tier(q2, KOHLI)[1] == "rank",
          f"{tier(q2, KOHLI)}")
    check("player override beats the rank (Dhoni bowling -> Boundary)",
          tier(q1, DHONI) == ("rare", "player_override"), f"{tier(q1, DHONI)}")
    check("player override applies on every question of the axis (Bumrah -> Double on q1)",
          tier(q1, BUMRAH) == ("uncommon", "player_override"), f"{tier(q1, BUMRAH)}")
    check("question override beats the player override (Bumrah on q2 -> Maximum)",
          tier(q2, BUMRAH) == ("legendary", "question_override"), f"{tier(q2, BUMRAH)}")
    with conn:
        compute_answer_features(cur, [q1, q2])
        cur.execute("SELECT question_id, answer_key, tier, tier_source FROM answer_features "
                    "WHERE question_id = ANY(%s)", ([q1, q2],))
        feats = {(r[0], r[1]): (r[2], r[3]) for r in cur.fetchall()}
        cur.execute("SELECT expected_single_share FROM questions WHERE question_id = %s", (q1,))
        share = cur.fetchone()[0]
    check("answer_features records tier and source for each answer",
          feats.get((q1, KOHLI)) == ("common", "question_override")
          and feats.get((q1, DHONI)) == ("rare", "player_override")
          and feats.get((q2, KOHLI), ("", ""))[1] == "rank" and len(feats) == 5, f"{feats}")
    check("expected_single_share is computed for the question", share is not None, f"{share}")

    # ---- submit: same answer -> same points, answer_stats ignored, contract ----
    index = PlayerIndex(DATABASE_URL)
    tokens = {}

    def play(user, qid, answer, elapsed=3000, final=True):
        r = process_submission(conn, index, user, qid, answer, elapsed, DAY, final,
                               token=tokens.get(user))
        tokens.setdefault(user, r.get("player_token"))
        return r

    with conn:   # answer_stats claims everyone gave Dhoni: rarity scoring would react
        cur.execute("INSERT INTO answer_stats (play_date, question_id, answer_key, count) "
                    "VALUES (%s, %s, %s, 999999), (%s, %s, %s, 1)",
                    (DAY, q1, DHONI, DAY, q1, BUMRAH))
    a = play("test_tier_a", q1, "MS Dhoni")
    b = play("test_tier_b", q1, "Dhoni")
    want = points_for("rare")
    check(f"scoring ignores answer_stats (Dhoni scores the Boundary {want} despite 999999 counts)",
          a["points"] == want == 80, f"{a['points']}")
    check("two players giving the same answer get identical points and tier",
          (a["points"], a["outcome"]) == (b["points"], b["outcome"]), f"{a} / {b}")
    with conn:
        cur.execute("UPDATE answer_stats SET count = 1 WHERE play_date = %s AND question_id = %s",
                    (DAY, q1))
    c = play("test_tier_c", q1, "Dhoni")
    check("changing answer_stats between players changes nothing", c["points"] == a["points"])
    cur.execute("SELECT count FROM answer_stats WHERE play_date = %s AND question_id = %s "
                "AND answer_key = %s", (DAY, q1, DHONI))
    check("answer_stats is still counted (1 + the third player = 2)", cur.fetchone()[0] == 2)
    conn.rollback()

    print("-- /submit contract")
    keys = {"status", "retry", "counted_as", "match_method", "points", "outcome"}
    okeys = {"runs", "tier", "tier_label", "share", "provisional"}
    check("valid answer: top-level keys", keys <= set(a), f"{sorted(a)}")
    o = a["outcome"]
    check("valid answer: outcome has runs, tier, tier_label (and old share/provisional)",
          okeys <= set(o) and o["tier"] == "rare" and o["tier_label"] == TIER_LABELS["rare"]
          and o["runs"] == 4 and o["provisional"] is False, f"{o}")
    check("valid answer: status valid, retry false, counted_as set",
          a["status"] == "valid" and a["retry"] is False and a["counted_as"], f"{a}")
    k = play("test_tier_a", q2, "Kohli")
    check(f"Kohli on the bowling question scores {TIER_POINTS['rare']} or "
          f"{TIER_POINTS['legendary']}, not {TIER_POINTS['common']}",
          k["points"] in (TIER_POINTS["rare"], TIER_POINTS["legendary"]), f"{k['points']}")
    w = play("test_tier_d", q1, "Rohit Sharma")
    check("wrong final answer: 0 points, runs 0, tier and tier_label None",
          w["status"] == "wrong" and w["points"] == 0 and w["outcome"]["runs"] == 0
          and w["outcome"]["tier"] is None and w["outcome"]["tier_label"] is None, f"{w}")
    t = play("test_tier_e", q1, "Bumrah", elapsed=40000, final=False)
    check("timeout: 0 points, runs 0, no tier", t["status"] == "timeout" and t["points"] == 0
          and t["outcome"]["tier"] is None, f"{t}")
    r = play("test_tier_f", q1, "Rohit Sharma", final=False)
    check("wrong answer with time left: retry, no outcome", r["retry"] is True
          and r["points"] == 0 and "outcome" not in r, f"{r}")
    cur.execute("SELECT u.username, s.points, s.points, s.tier, s.tier_version "
                "FROM submissions s JOIN users u USING (user_id) WHERE s.play_date = %s", (DAY,))
    subs = {r[0]: r[1:] for r in cur.fetchall()}
    cur.execute("SELECT s.points, s.points, s.tier, s.tier_version FROM submissions s "
                "JOIN users u USING (user_id) WHERE s.play_date = %s AND u.username = "
                "'test_tier_b'", (DAY,))
    check("submission stores the final points, tier and tier_version",
          cur.fetchone() == (want, want, "rare", TIER_VERSION))
    check("invalid and timed-out submissions store no tier",
          subs["test_tier_d"] == (0, 0, None, None) and subs["test_tier_e"] == (0, 0, None, None),
          f"{subs}")
    conn.rollback()


def main():
    pure_checks()
    static_checks()
    conn = psycopg2.connect(DATABASE_URL)
    cur = conn.cursor()
    with conn:
        cleanup(cur)
    try:
        db_checks(conn, cur)
    finally:
        conn.rollback()
        with conn:
            cleanup(cur)
        conn.close()
    print(f"\n{passes}/{passes + failures} passed. "
          f"{'ALL CHECKS PASSED' if not failures else f'{failures} CHECK(S) FAILED'}"
          " (test rows removed)")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
