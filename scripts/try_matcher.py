import sys
from pathlib import Path

import psycopg2

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app.matcher import PlayerIndex, check_answer  # noqa: E402

from dbconfig import DB_DSN  # noqa: E402  DATABASE_URL, or the local default

CASES = [
    ("Virat Kohli", "valid"),
    ("virat kholi", "valid"),
    ("viraat kohlli", "valid"),
    ("kohli", "valid"),
    ("ab de villiers", "valid"),
    ("abd", "valid"),
    ("Chris Gayle", "valid"),
    ("rajat patidar", "valid"),
    ("will jacks", "valid"),
    ("Rohit Sharma", "wrong"),
    ("MS Dhoni", "wrong"),
    ("sharma", "ambiguous"),
    ("Joe Root", "wrong"),
    ("Lionel Messi", "unmatched"),
    ("Sachin Tendulkar", "wrong"),
    ("virat kohlli rcb", "unmatched"),
    ("rohit", "wrong"),
    ("Ishant Sharma", "wrong"),
    ("Mohit Sharma", "wrong"),
    ("Suresh Raina", "wrong"),
    ("Arjun Tendulkar", "wrong"),
]


def main():
    conn = psycopg2.connect(DB_DSN)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT answer_key FROM question_answers qa "
            "JOIN questions q USING (question_id) WHERE q.slug = 'rcb-century-makers'"
        )
        valid = {r[0] for r in cur.fetchall()}
    conn.close()

    index = PlayerIndex(DB_DSN)
    passed = 0
    for text, expected in CASES:
        r = check_answer(index, valid, text)
        ok = r.status == expected
        passed += ok
        print(f"{'PASS' if ok else 'FAIL'}  {text!r:18} -> {r.status:9} "
              f"({r.method}, {r.score}, {r.name})  expected {expected}")
    print(f"\n{passed}/{len(CASES)} passed")


if __name__ == "__main__":
    main()