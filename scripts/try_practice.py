"""Practice mode checks: set selection, the API (token, rate limit, refresh, short
categories, submit, result), separation from daily play, and the training export.

Usage (repo root, with the API running):
    backend\\.venv\\Scripts\\python.exe scripts\\try_practice.py [base_url]     (default http://127.0.0.1:8000)

Test data, all removed at the end (and at the start, after an interrupted run):
users test_prac_*, their practice sets, submissions and attempts; three temporary
questions (slugs test-practice-*, category t20i, approved for a few seconds so the
short-category path can be exercised); a fake daily set on 1999-01-07.
Exits 1 if any check fails.
"""
import json
import random
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

import psycopg2

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))
from app.config import DATABASE_URL  # noqa: E402
from app.matcher import PlayerIndex  # noqa: E402
from app.practice import (MAX_PER_CATEGORY, RECENT_SETS, SET_SIZE, load_set,  # noqa: E402
                          pick, start_practice)
from app.rollout import MAX_FLAT, MAX_NARROW, MAX_TOPN, NARROW, ORDER, TOPN  # noqa: E402
from app.submit import SubmitError, process_submission  # noqa: E402
from build_training_set import fetch_rows  # noqa: E402

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
DAY = date(1999, 1, 7)
MISS = "zzqxwv"           # an answer that matches no player (logged to match_misses)
passes = failures = 0


def check(label, ok, extra=""):
    global passes, failures
    passes += bool(ok)
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f"  ({extra})" if extra else ""))


def call(method, path, body=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("X-Player-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raw = e.read()
        return e.code, json.loads(raw) if raw else {}


def name():
    return "test_prac_" + secrets.token_hex(3)


# ------------------------------------------------------------------ selection
def fake(n, cat="ipl", tpl=None, flat=None, diff=None, start=0):
    return [dict(qid=start + i, key=f"{tpl or 'k'}{start + i}", tpl=tpl, topic=None,
                 diff=diff or ("easy", "medium", "hard")[i % 3], flat=flat, cat=cat)
            for i in range(n)]


def selection_checks():
    print("-- set selection (rules)")
    rng = random.Random(1)
    cands = (fake(10, tpl="season_runs") + fake(10, tpl="topn_team_runs", start=100)
             + fake(10, flat=0.95, start=200) + fake(20, start=300))
    for trial in range(30):
        got = pick(cands, set(), "ipl", random.Random(trial))
        narrow = sum(c["tpl"] in NARROW for c in got)
        topn = sum(c["tpl"] in TOPN for c in got)
        flat = sum((c["flat"] or 0) > 0.85 for c in got)
        if not (len(got) == SET_SIZE and narrow <= MAX_NARROW and topn <= MAX_TOPN
                and flat <= MAX_FLAT):
            break
    check(f"30 random sets: {SET_SIZE} questions, <= {MAX_NARROW} narrow, <= {MAX_TOPN} "
          f"top-N, <= {MAX_FLAT} flat", len(got) == SET_SIZE and narrow <= MAX_NARROW
          and topn <= MAX_TOPN and flat <= MAX_FLAT, f"{len(got)} {narrow} {topn} {flat}")
    got = pick(cands, set(), "ipl", rng)
    order = [ORDER[c["diff"]] for c in got]
    check("ordered easy to hard", order == sorted(order), f"{order}")
    recent = {c["qid"] for c in cands[:40]}
    got = pick(cands, recent, "ipl", rng)
    check("questions from recent sets are avoided when others exist",
          not ({c["qid"] for c in got} & recent))
    few = fake(10)
    got = pick(few, {c["qid"] for c in few}, "ipl", rng)
    check("if every question is recent, the set is still filled (repeats as last resort)",
          len(got) == SET_SIZE)
    mixed = fake(20, cat="ipl") + fake(20, cat="t20i", start=100) + fake(20, cat="odi", start=200)
    ok = all(max(sum(c["cat"] == k for c in pick(mixed, set(), "all", random.Random(t)))
                 for k in ("ipl", "t20i", "odi")) <= MAX_PER_CATEGORY for t in range(30))
    check(f"category 'all': at most {MAX_PER_CATEGORY} from one category (30 sets)", ok)
    got = pick(fake(4, cat="t20i"), set(), "t20i", rng)
    check("a category with 4 questions gives a set of 4", len(got) == 4)


# ------------------------------------------------------------------ database
def cleanup(cur):
    cur.execute("SELECT user_id FROM users WHERE username LIKE 'test\\_prac\\_%%'")
    ids = [r[0] for r in cur.fetchall()]
    cur.execute("SELECT question_id FROM questions WHERE slug LIKE 'test-practice-%%'")
    qids = [r[0] for r in cur.fetchall()]
    if ids:
        cur.execute("DELETE FROM attempts WHERE user_id = ANY(%s::uuid[])", ([str(i) for i in ids],))
        cur.execute("DELETE FROM submissions WHERE user_id = ANY(%s::uuid[])", ([str(i) for i in ids],))
        cur.execute("DELETE FROM practice_sets WHERE user_id = ANY(%s::uuid[])", ([str(i) for i in ids],))
    for t in ("answer_stats", "daily_sets", "attempts", "submissions", "match_misses"):
        cur.execute(f"DELETE FROM {t} WHERE play_date = %s", (DAY,))
    cur.execute("DELETE FROM match_misses WHERE raw_answer LIKE %s", (MISS + "%",))
    if qids:
        cur.execute("DELETE FROM practice_set_questions WHERE question_id = ANY(%s)", (qids,))
        cur.execute("DELETE FROM questions WHERE question_id = ANY(%s)", (qids,))
    if ids:
        cur.execute("DELETE FROM users WHERE user_id = ANY(%s::uuid[])", ([str(i) for i in ids],))


def answer_for(cur, qid):
    cur.execute("SELECT display_name FROM question_answers WHERE question_id = %s "
                "ORDER BY answer_key LIMIT 1", (qid,))
    return cur.fetchone()[0]


def stats_total(cur):
    cur.execute("SELECT COALESCE(SUM(count), 0), COUNT(*) FROM answer_stats")
    return cur.fetchone()


def api_checks(conn, cur):
    print("-- API: categories, token, rate limit, refresh")
    s, b = call("GET", "/practice/categories")
    cats = {c["key"]: c for c in b.get("categories", [])}
    check("/practice/categories lists ipl, t20i, odi, test, cross and all",
          s == 200 and set(cats) == {"ipl", "t20i", "odi", "test", "cross", "all"}, f"{s}")
    check("IPL is available; T20Is (no questions yet) is not",
          cats.get("ipl", {}).get("available") is True
          and cats.get("t20i", {}).get("available") is False, f"{cats.get('t20i')}")

    user = name()
    s, b = call("POST", "/practice/start", {"username": user, "category": "ipl"})
    token = b.get("player_token")
    check("a new name can start a set and gets its token", s == 200 and bool(token), f"{s} {b}")
    set1 = b
    cur.execute("SELECT category FROM questions WHERE question_id = ANY(%s)",
                ([q["question_id"] for q in b.get("questions", [])],))
    cats_got = {r[0] for r in cur.fetchall()}
    check(f"the set has {SET_SIZE} questions, all IPL",
          len(b.get("questions", [])) == SET_SIZE and cats_got == {"ipl"}, f"{cats_got}")
    check("the set has an id, is not short, and carries the timer",
          isinstance(b.get("practice_set_id"), int) and b.get("short") is False
          and b.get("timer_seconds") == 25)
    s, b = call("POST", "/practice/start", {"username": user, "category": "ipl"}, token)
    check("a second start within 10 s -> 429 with retry_after",
          s == 429 and isinstance(b.get("retry_after"), int), f"{s} {b}")
    s, b = call("POST", "/practice/start", {"username": user, "category": "ipl"})
    check("start without the name's token -> 401", s == 401, f"{s}")
    s, b = call("POST", "/practice/start", {"username": user, "category": "ipl"}, "wrong")
    check("start with a wrong token -> 403", s == 403, f"{s}")
    s, b = call("POST", "/practice/start", {"username": name(), "category": "rugby"})
    check("unknown category -> 400/422", s in (400, 422), f"{s}")

    sid = set1["practice_set_id"]
    q = urllib.parse.quote(user)
    s, b = call("GET", f"/practice/{sid}?username={q}", token=token)
    check("refresh (GET /practice/{id}) returns the same questions in the same order",
          s == 200 and [x["question_id"] for x in b["questions"]]
          == [x["question_id"] for x in set1["questions"]], f"{s}")
    s, _ = call("GET", f"/practice/{sid}?username={q}", token="wrong")
    check("refresh with a wrong token -> 403", s == 403, f"{s}")
    other = name()
    s, b = call("POST", "/practice/start", {"username": other, "category": "ipl"})
    other_token, other_set = b.get("player_token"), b.get("practice_set_id")
    s, _ = call("GET", f"/practice/{sid}?username={urllib.parse.quote(other)}", token=other_token)
    check("another player cannot open this set (404)", s == 404, f"{s}")

    print("-- no repeats from the last 3 sets")
    index = None
    sets = [[x["question_id"] for x in set1["questions"]]]
    for _ in range(4):
        out = start_practice(conn, user, token, "ipl")
        sets.append([x["question_id"] for x in out["questions"]])
    ok = all(not (set(sets[i]) & set().union(*map(set, sets[max(0, i - RECENT_SETS):i])))
             for i in range(1, len(sets)))
    check(f"each of 4 more sets shares no question with the {RECENT_SETS} sets before it",
          ok, f"{[len(s_) for s_ in sets]}")

    print("-- practice answers: submit, separation from daily play")
    before_stats = stats_total(cur)
    conn.rollback()
    qid0 = set1["questions"][0]["question_id"]
    ans = answer_for(cur, qid0)
    conn.rollback()
    body = {"username": user, "question_id": qid0, "answer": ans, "elapsed_ms": 3000,
            "final": False, "mode": "practice", "practice_set_id": sid}
    s, r = call("POST", "/submit", body, token)
    check("practice answer: same response shape (status, points, outcome with tier_label)",
          s == 200 and r.get("status") == "valid" and r.get("points") in (40, 60, 80, 100)
          and {"runs", "tier", "tier_label"} <= set(r.get("outcome", {})), f"{s} {r}")
    s, r2 = call("POST", "/submit", body, token)
    check("answering the same practice question twice -> 409", s == 409, f"{s}")
    s, _ = call("POST", "/submit", {**body, "practice_set_id": None}, token)
    check("practice answer without practice_set_id -> 400", s == 400, f"{s}")
    s, _ = call("POST", "/submit", {**body, "username": other, "question_id":
                                    set1["questions"][1]["question_id"]}, other_token)
    check("answering someone else's practice set -> 404", s == 404, f"{s}")
    s, _ = call("POST", "/submit", {**body, "question_id": set1["questions"][2]["question_id"],
                                    "answer": ans}, None)
    check("practice answer without the token -> 401", s == 401, f"{s}")
    wrong_q = set1["questions"][3]["question_id"]
    s, w = call("POST", "/submit", {**body, "question_id": wrong_q, "answer": "Rashid Khan",
                                    "final": True}, token)
    cur.execute("SELECT mode, play_date, practice_set_id FROM submissions s JOIN users u "
                "USING (user_id) WHERE u.username = %s ORDER BY submission_id", (user,))
    rows = cur.fetchall()
    check("practice submissions are stored with mode practice, the set id, no play_date",
          len(rows) == 2 and all(r_ == ("practice", None, sid) for r_ in rows), f"{rows}")
    check("practice answers leave answer_stats unchanged", stats_total(cur) == before_stats,
          f"{before_stats} -> {stats_total(cur)}")
    cur.execute("SELECT COUNT(*) FROM attempts a JOIN users u USING (user_id) "
                "WHERE u.username = %s AND a.mode <> 'practice'", (user,))
    check("practice attempts are stored with mode practice", cur.fetchone()[0] == 0)
    conn.rollback()
    s, m = call("POST", "/submit", {**body, "question_id": set1["questions"][4]["question_id"],
                                    "answer": MISS + "p"}, token)
    cur.execute("SELECT mode, play_date FROM match_misses WHERE raw_answer = %s", (MISS + "p",))
    miss = cur.fetchall()
    check("a practice answer matching no player is logged in match_misses with mode practice",
          s == 200 and m.get("retry") is True and len(miss) == 1 and miss[0][0] == "practice",
          f"{s} {miss}")
    conn.rollback()
    s, st = call("GET", f"/status?username={q}")
    check("/status (today's daily answers) does not list practice answers",
          s == 200 and qid0 not in st.get("answered_question_ids", []), f"{st}")

    s, res = call("GET", f"/result?username={q}&practice_set_id={sid}", token=token)
    a0 = res.get("answers", [{}])[0]
    check("/result for a practice set: total, per-answer tier, points, accepted answer",
          s == 200 and res.get("mode") == "practice" and res.get("total_points") == r["points"]
          and a0.get("tier_label") and a0.get("points") == r["points"] and a0.get("counted_as"),
          f"{s} {a0}")
    check("/result for a practice set has no percentile or histogram",
          "percentile" not in res and "histogram" not in res and "other_players" not in res)
    s, _ = call("GET", f"/result?username={urllib.parse.quote(other)}&practice_set_id={sid}",
                token=other_token)
    check("/result for someone else's practice set -> 404", s == 404, f"{s}")
    return user, token, sid, other, other_token, other_set


def daily_separation(conn, cur, user, token):
    print("-- the daily percentile ignores practice answers")
    cur.execute("SELECT question_id FROM questions WHERE status = 'approved' AND category = 'ipl' "
                "ORDER BY question_id LIMIT 7")
    qids = [r[0] for r in cur.fetchall()]
    names = [name() for _ in range(3)]
    for pos, qid in enumerate(qids, start=1):
        cur.execute("INSERT INTO daily_sets (play_date, position, question_id) VALUES (%s, %s, %s)",
                    (DAY, pos, qid))
    toks = {}
    for i, n in enumerate(names):
        cur.execute("INSERT INTO users (username) VALUES (%s) RETURNING user_id", (n,))
        uid = cur.fetchone()[0]
        for qid in qids:
            cur.execute("INSERT INTO submissions (user_id, play_date, question_id, raw_answer, "
                        "match_method, is_valid, points) VALUES (%s, %s, %s, 'x', 'alias', true, %s)",
                        (uid, DAY, qid, (40, 60, 80)[i]))     # Single / Double / Boundary
    conn.commit()
    q0 = urllib.parse.quote(names[0])
    s, b = call("GET", f"/result?username={q0}&play_date={DAY}")      # claims, returns token
    toks[names[0]] = b.get("player_token")
    before = (b.get("percentile"), b.get("other_players"), b.get("histogram"), b.get("total_points"))
    # Another player plays a practice set made of exactly that day's questions.
    cur.execute("INSERT INTO practice_sets (user_id, category) SELECT user_id, 'ipl' FROM users "
                "WHERE username = %s RETURNING practice_set_id", (user,))
    psid = cur.fetchone()[0]
    for pos, qid in enumerate(qids, start=1):
        cur.execute("INSERT INTO practice_set_questions VALUES (%s, %s, %s)", (psid, pos, qid))
    conn.commit()
    time.sleep(2.2)                  # let the 2-second submit burst window empty
    codes = []
    for qid in qids:
        ans = answer_for(cur, qid)
        conn.rollback()
        s, _ = call("POST", "/submit", {"username": user, "question_id": qid, "answer": ans,
                                        "elapsed_ms": 2000, "final": True, "mode": "practice",
                                        "practice_set_id": psid}, token)
        codes.append(s)
    answered = codes.count(200)
    s, b = call("GET", f"/result?username={q0}&play_date={DAY}", token=toks[names[0]])
    after = (b.get("percentile"), b.get("other_players"), b.get("histogram"), b.get("total_points"))
    check(f"daily result for {DAY} identical after 7 practice answers to the same questions",
          answered == 7 and before == after and before[1] == 2,
          f"submits {codes}; {before} vs {after}")
    s, b = call("GET", f"/result?username={urllib.parse.quote(user)}&play_date={DAY}", token=token)
    check("the practice player has no daily answers on that day",
          s == 200 and not any(a["answered"] for a in b["answers"]) and b["total_points"] == 0,
          f"{s}")

    print("-- daily play unchanged (same code path, daily mode)")
    index = PlayerIndex(DATABASE_URL)
    stats0 = stats_total(cur)
    conn.rollback()
    r = process_submission(conn, index, user, qids[0], answer_for(cur, qids[0]), 3000, DAY,
                           True, token=token)
    cur.execute("SELECT mode, play_date, practice_set_id FROM submissions s JOIN users u "
                "USING (user_id) WHERE u.username = %s AND s.play_date = %s", (user, DAY))
    row = cur.fetchone()
    check("a daily answer is stored as mode daily with its play_date and counted in answer_stats",
          r["status"] == "valid" and row == ("daily", DAY, None)
          and stats_total(cur)[0] == stats0[0] + 1, f"{row}")
    conn.rollback()
    r = process_submission(conn, index, user, qids[1], MISS + "d", 3000, DAY, False, token=token)
    cur.execute("SELECT mode, play_date FROM match_misses WHERE raw_answer = %s", (MISS + "d",))
    miss = cur.fetchall()
    check("a daily answer matching no player is logged in match_misses with mode daily",
          r.get("retry") is True and miss == [("daily", DAY)], f"{miss}")
    conn.rollback()
    try:
        process_submission(conn, index, user, qids[0], "x", 3000, DAY, True, token=token)
        check("a second daily answer to the same question -> 409", False)
    except SubmitError as e:
        check("a second daily answer to the same question -> 409 (practice doesn't block it)",
              e.status_code == 409)


def short_category(conn, cur):
    print("-- short categories")
    cur.execute("SELECT COUNT(*) FROM questions WHERE status = 'approved' AND category <> 'ipl'")
    check("before the fixtures: no approved non-IPL questions exist (real T20I count 0)",
          cur.fetchone()[0] == 0)
    cur.execute("SELECT question_id FROM questions WHERE question_id IN (2, 3, 5)")
    src = [r[0] for r in cur.fetchall()]
    new = []
    for i, qid in enumerate(src):
        cur.execute(
            "INSERT INTO questions (slug, prompt, answer_type, status, is_active, axis, category, "
            "template, difficulty) SELECT %s, '[test] ' || prompt, 'player', 'approved', true, "
            "axis, 't20i', 'test', difficulty FROM questions WHERE question_id = %s "
            "RETURNING question_id", (f"test-practice-{i}", qid))
        nq = cur.fetchone()[0]
        new.append(nq)
        cur.execute("INSERT INTO question_answers (question_id, answer_key, display_name) "
                    "SELECT %s, answer_key, display_name FROM question_answers "
                    "WHERE question_id = %s", (nq, qid))
    conn.commit()
    try:
        s, b = call("GET", "/practice/categories")
        t = {c["key"]: c for c in b["categories"]}["t20i"]
        check("a category with 3 approved questions: approved 3, not available (greyed out)",
              t["approved"] == 3 and t["available"] is False, f"{t}")
        user = name()
        s, b = call("POST", "/practice/start", {"username": user, "category": "t20i"})
        check("starting it returns the 3 questions that exist and says so",
              s == 200 and b.get("size") == 3 and b.get("short") is True
              and "3" in (b.get("message") or "")
              and sorted(x["question_id"] for x in b["questions"]) == sorted(new),
              f"{s} {b.get('message')}")
        s, b = call("POST", "/practice/start", {"username": name(), "category": "odi"})
        check("a category with no questions -> 404 with a message", s == 404 and "error" in b,
              f"{s} {b}")
        s, b = call("POST", "/practice/start", {"username": name(), "category": "all"})
        cur.execute("SELECT category, COUNT(*) FROM questions WHERE question_id = ANY(%s) "
                    "GROUP BY 1", ([x["question_id"] for x in b.get("questions", [])],))
        mix = dict(cur.fetchall())
        conn.rollback()
        check(f"'all' mixes categories: every T20I question, IPL capped at {MAX_PER_CATEGORY} "
              f"and relaxed by one only to reach {SET_SIZE} (two categories can't fill 7 at 3 each)",
              s == 200 and mix == {"ipl": 4, "t20i": 3}, f"{mix}")
        return new
    finally:
        # Never leave approved test questions around: unapprove now, delete in cleanup.
        cur.execute("UPDATE questions SET status = 'rejected', is_active = false "
                    "WHERE slug LIKE 'test-practice-%%'")
        conn.commit()


def training_checks(conn, cur, qids):
    print("-- training export: first answers only, by mode")
    q = qids[0]
    cur.execute("SELECT answer_key FROM question_answers WHERE question_id = %s "
                "ORDER BY answer_key LIMIT 2", (q,))
    k1, k2 = [r[0] for r in cur.fetchall()]
    users = []
    for i in range(3):
        cur.execute("INSERT INTO users (username) VALUES (%s) RETURNING user_id", (name(),))
        users.append(cur.fetchone()[0])
    sets = {}
    for u in users:
        cur.execute("INSERT INTO practice_sets (user_id, category) VALUES (%s, 't20i') "
                    "RETURNING practice_set_id", (u,))
        sets[u] = cur.fetchone()[0]
        cur.execute("INSERT INTO practice_set_questions VALUES (%s, 1, %s)", (sets[u], q))

    def sub(u, mode, key, minutes):
        cur.execute(
            "INSERT INTO submissions (user_id, play_date, question_id, raw_answer, matched_key, "
            "match_method, is_valid, points, mode, practice_set_id, created_at) "
            "VALUES (%s, %s, %s, 'x', %s, 'alias', %s, 60, %s, %s, now() + %s * interval '1 minute')",
            (u, DAY if mode == "daily" else None, q, key, key is not None,
             mode, sets[u] if mode == "practice" else None, minutes))
    sub(users[0], "daily", k1, 0)       # first: daily k1; later practice k2 ignored
    sub(users[0], "practice", k2, 5)
    sub(users[1], "practice", k2, 0)    # first: practice k2; later daily k1 ignored
    sub(users[1], "daily", k1, 5)
    sub(users[2], "practice", None, 0)  # first: practice wrong; later daily k1 ignored
    sub(users[2], "daily", k1, 5)
    rows = {r[1]: r for r in fetch_rows(cur, []) if r[0] == q}
    conn.rollback()
    r1, r2 = rows.get(k1), rows.get(k2)
    check("each player's first final answer counts once (3 attempted, 2 valid)",
          r1 and r1[7] == 3 and r1[8] == 2, f"{r1}")
    check("first answers by mode: k1 daily 1, k2 practice 1; later answers ignored",
          r1 and r2 and (r1[9], r1[12], r1[13]) == (1, 1, 0) and (r2[9], r2[12], r2[13]) == (1, 0, 1),
          f"{r1} / {r2}")
    check("per-mode totals: daily 1, practice 1 (the wrong first answer counts as attempted only)",
          r1 and (r1[10], r1[11]) == (1, 1), f"{r1}")


def static_checks():
    print("-- nothing else reads practice rows by accident")
    main_src = (ROOT / "backend" / "app" / "main.py").read_text(encoding="utf-8")
    check("/result (daily), percentile, histogram and /status filter mode = 'daily'",
          main_src.count("mode = 'daily'") >= 4, f"{main_src.count(chr(39) + 'daily' + chr(39))}")
    sub_src = (ROOT / "backend" / "app" / "submit.py").read_text(encoding="utf-8")
    check("submit.py writes answer_stats only for daily answers",
          "if is_valid and not practice:" in sub_src)
    clean = (ROOT / "scripts" / "clean_test_data.py").read_text(encoding="utf-8")
    check("clean_test_data rebuilds answer_stats from daily submissions only",
          clean.count("mode = 'daily'") >= 2 and "practice_sets" in clean)
    rep = (ROOT / "scripts" / "tier_report.py").read_text(encoding="utf-8")
    check("tier_report is daily-only unless --mode is given", 'default="daily"' in rep)


def main():
    selection_checks()
    static_checks()
    s, h = call("GET", "/health")
    if s != 200:
        sys.exit(f"API not reachable at {BASE} (status {s}); start it and run again.")
    conn = psycopg2.connect(DATABASE_URL)
    cur = conn.cursor()
    with conn:
        cleanup(cur)
    try:
        user, token, sid, *_ = api_checks(conn, cur)
        conn.rollback()
        daily_separation(conn, cur, user, token)
        conn.rollback()
        new = short_category(conn, cur)
        training_checks(conn, cur, new)
    finally:
        conn.rollback()
        with conn:
            cleanup(cur)
        cur.execute("SELECT (SELECT COUNT(*) FROM questions WHERE slug LIKE 'test-practice-%%'), "
                    "(SELECT COUNT(*) FROM questions WHERE category <> 'ipl'), "
                    "(SELECT COUNT(*) FROM users WHERE username LIKE 'test\\_prac\\_%%'), "
                    "(SELECT COUNT(*) FROM match_misses WHERE raw_answer LIKE %s)", (MISS + "%",))
        left = cur.fetchone()
        conn.close()
    check("after cleanup: no T20I fixture questions, non-IPL questions, test users or "
          "test misses remain", left == (0, 0, 0, 0), f"{left}")
    print(f"\n{passes}/{passes + failures} passed. "
          f"{'ALL CHECKS PASSED' if not failures else f'{failures} CHECK(S) FAILED'}"
          " (test rows removed)")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
