"""Set (or clear) the tier of one answer to one question. Overrides are per
question, never global, and win over the rules. assign_tiers.py never touches them.

Usage (repo root):
    backend\\.venv\\Scripts\\python.exe scripts\\set_tier.py 123 "MS Dhoni" rare
    backend\\.venv\\Scripts\\python.exe scripts\\set_tier.py 123 "MS Dhoni" Boundary
    backend\\.venv\\Scripts\\python.exe scripts\\set_tier.py 123 "MS Dhoni" clear
    backend\\.venv\\Scripts\\python.exe scripts\\set_tier.py 123 4a8a2e3b rare     # by player id

The tier can be an internal key (common, uncommon, rare, legendary), a display label
(Single, Double, Boundary, Maximum) or "clear" to go back to the rules. The player is
a player id (answer_key) or a name matched against the question's answers (display
name, short name or full name; case-insensitive; a unique partial match also works).
When a name matches more than one answer, the matches are listed with their ids and
nothing is changed.
"""
import sys
from pathlib import Path

import psycopg2

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from app.tiers import TIER_LABELS, TIER_VERSION, TIERS, compute_answer_features, label  # noqa: E402
from dbconfig import DB_DSN  # noqa: E402


def parse_tier(text):
    t = text.strip().lower()
    if t in ("clear", "none", "rules"):
        return None
    for key in TIERS:
        if t in (key, TIER_LABELS[key].lower()):
            return key
    sys.exit(f"Unknown tier {text!r}. Use one of: "
             + ", ".join(f"{k} / {TIER_LABELS[k]}" for k in TIERS) + ", or clear.")


def find_answer(cur, qid, name):
    cur.execute(
        "SELECT qa.answer_key, qa.display_name, p.name, p.full_name, qa.tier_override "
        "FROM question_answers qa LEFT JOIN players p ON p.player_id = qa.answer_key "
        "WHERE qa.question_id = %s", (qid,))
    rows = cur.fetchall()
    if not rows:
        sys.exit(f"Question {qid} has no answers (or does not exist).")
    want = name.strip().lower()
    by_id = [r for r in rows if r[0].lower() == want]          # a player id (answer_key)
    if by_id:
        return by_id[0]
    names = lambda r: [n.lower() for n in r[1:4] if n]      # noqa: E731
    exact = [r for r in rows if want in names(r)]
    hits = exact or [r for r in rows if any(want in n for n in names(r))]
    if len(hits) != 1:      # never guess: list the candidates with their ids
        listed = "\n".join(f"  {r[0]}  {r[1]}" + (f" ({r[3]})" if r[3] else "")
                           for r in sorted(hits or rows, key=lambda r: r[1].lower()))
        sys.exit(f"{'No' if not hits else 'More than one'} answer to question {qid} matches "
                 f"{name!r}. Use the player id from this list:\n{listed}")
    return hits[0]


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    qid, name, tier = int(sys.argv[1]), sys.argv[2], parse_tier(sys.argv[3])
    conn = psycopg2.connect(DB_DSN)
    with conn:
        with conn.cursor() as cur:
            cur.execute("SELECT prompt, axis FROM questions WHERE question_id = %s", (qid,))
            q = cur.fetchone()
            if not q:
                sys.exit(f"No question {qid}.")
            key, display, _, _, before = find_answer(cur, qid, name)
            cur.execute("UPDATE question_answers SET tier_override = %s "
                        "WHERE question_id = %s AND answer_key = %s", (tier, qid, key))
            compute_answer_features(cur, [qid])        # keep the training rows in step
            cur.execute("SELECT tier FROM answer_features WHERE question_id = %s "
                        "AND answer_key = %s AND tier_version = %s", (qid, key, TIER_VERSION))
            row = cur.fetchone()
    conn.close()
    print(f"Q{qid}: {q[0]}")
    print(f"  {display}: override {label(before) or '(none)'} -> {label(tier) or '(none)'}"
          + (f"; effective tier now {label(row[0])} ({row[0]})" if row else
             "; the question has no axis yet, so no rule tier"))


if __name__ == "__main__":
    main()
