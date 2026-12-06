"""Remove local test play data. Prints what it would delete; deletes only with --yes.

Usage (from the repo root):
    python scripts\\clean_test_data.py                      # dry run, default test-name pattern
    python scripts\\clean_test_data.py --users pulkit,tush   # add exact usernames
    python scripts\\clean_test_data.py --prefix chatgpt      # add every name starting with this
    python scripts\\clean_test_data.py --all-users           # every user (all local play data)
    python scripts\\clean_test_data.py --misses              # also clear match_misses
    ... add --yes to actually delete

How test data is identified:
  * Users whose name matches TEST_NAME_RE (test*, tester*, tiertest*, user<digits>,
    fake*, bot*, demo*), plus anything named with --users / --prefix, or all users
    with --all-users. Their submissions, attempts and practice sets go with them
    (daily and practice alike).
  * match_misses has no user column, so it cannot be tied to a user: it is only
    cleared (all rows) with --misses or --all-users.
  * answer_stats is derived from valid daily submissions (practice answers are
    never counted there). For every (day, question) that lost a daily submission,
    it is rebuilt from the daily submissions that remain. Points are fixed at submit
    and are never recomputed.

Never touched: players, matches, deliveries, questions, question_answers, aliases,
daily_sets, team_names. Everything runs in one transaction.
"""
import argparse
import re

import psycopg2

from dbconfig import DB_DSN

TEST_NAME_RE = re.compile(r"^(test|tester|tiertest|fake|bot|demo)[\w .-]*$|^user\d+$", re.I)
WRITES = ("attempts", "submissions", "practice_sets", "practice_set_questions", "users",
          "answer_stats", "match_misses")  # nothing else


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--users", default="", help="comma-separated exact usernames to add")
    ap.add_argument("--prefix", action="append", default=[], help="username prefix to add")
    ap.add_argument("--all-users", action="store_true", help="select every user")
    ap.add_argument("--misses", action="store_true", help="also delete all match_misses")
    ap.add_argument("--yes", action="store_true", help="actually delete")
    a = ap.parse_args()
    exact = {u.strip() for u in a.users.split(",") if u.strip()}

    conn = psycopg2.connect(DB_DSN)
    cur = conn.cursor()
    cur.execute(
        "SELECT u.user_id, u.username, "
        "  (SELECT COUNT(*) FROM submissions s WHERE s.user_id = u.user_id), "
        "  (SELECT COUNT(*) FROM attempts a WHERE a.user_id = u.user_id) "
        "FROM users u ORDER BY u.username")
    users = cur.fetchall()

    def why(name):
        if a.all_users:
            return "--all-users"
        if name in exact:
            return "--users"
        for p in a.prefix:
            if name.startswith(p):
                return f"--prefix {p}"
        if TEST_NAME_RE.match(name):
            return "test pattern"
        return None

    picked = [(uid, name, s, t, why(name)) for uid, name, s, t in users if why(name)]
    kept = [(name, s, t) for uid, name, s, t in users if not why(name)]
    ids = [str(p[0]) for p in picked]
    clear_misses = a.misses or a.all_users

    print(f"Database: {DB_DSN.split('@')[-1]}")
    print(f"\nWOULD DELETE {len(picked)} user(s):")
    for _, name, s, t, reason in picked:
        print(f"  {name:24} {s:4} submissions {t:4} attempts   ({reason})")
    print(f"\nKEEPING {len(kept)} user(s) (add with --users / --prefix / --all-users):")
    for name, s, t in kept:
        print(f"  {name:24} {s:4} submissions {t:4} attempts")

    affected = []
    if ids:
        cur.execute("SELECT DISTINCT play_date, question_id FROM submissions "
                    "WHERE user_id = ANY(%s::uuid[]) AND is_valid AND mode = 'daily'", (ids,))
        affected = cur.fetchall()
    cur.execute("SELECT COUNT(*), COUNT(*) FILTER (WHERE mode = 'daily'), "
                "COUNT(*) FILTER (WHERE mode = 'practice') FROM match_misses")
    total_misses, daily_misses, practice_misses = cur.fetchone()
    misses = f"{total_misses} (daily {daily_misses}, practice {practice_misses})"
    print(f"\nTotals: {sum(p[2] for p in picked)} submissions, {sum(p[3] for p in picked)} attempts, "
          f"{len(picked)} users")
    print(f"answer_stats: rebuild {len(affected)} (day, question) pair(s) from remaining submissions")
    print(f"match_misses: {misses} row(s) " + ("WOULD BE DELETED" if clear_misses else
                                              "kept (use --misses to delete)"))

    if not a.yes:
        print("\nDry run: nothing deleted. Re-run with --yes to delete the above.")
        conn.close()
        return

    with conn:                                   # one transaction
        if ids:
            cur.execute("DELETE FROM attempts WHERE user_id = ANY(%s::uuid[])", (ids,))
            cur.execute("DELETE FROM submissions WHERE user_id = ANY(%s::uuid[])", (ids,))
            # practice_set_questions go with their set (ON DELETE CASCADE)
            cur.execute("DELETE FROM practice_sets WHERE user_id = ANY(%s::uuid[])", (ids,))
            cur.execute("DELETE FROM users WHERE user_id = ANY(%s::uuid[])", (ids,))
            for play_date, qid in affected:
                cur.execute("DELETE FROM answer_stats WHERE play_date = %s AND question_id = %s",
                            (play_date, qid))
                cur.execute(
                    "INSERT INTO answer_stats (play_date, question_id, answer_key, count) "
                    "SELECT play_date, question_id, matched_key, COUNT(*) FROM submissions "
                    "WHERE play_date = %s AND question_id = %s AND is_valid AND mode = 'daily' "
                    "GROUP BY play_date, question_id, matched_key", (play_date, qid))
        if clear_misses:
            cur.execute("DELETE FROM match_misses")
    print(f"\nDeleted. Tables written: {', '.join(WRITES)}.")
    conn.close()


if __name__ == "__main__":
    main()
