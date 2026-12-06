import sys
from datetime import date
from pathlib import Path

import psycopg2

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app.clock import today  # noqa: E402
from app.rollout import ensure_day  # noqa: E402

from dbconfig import DB_DSN  # noqa: E402  DATABASE_URL, or the local default

args = [a for a in sys.argv[1:] if not a.startswith("--")]
force = "--force" in sys.argv
play_date = date.fromisoformat(args[0]) if args else today()

conn = psycopg2.connect(DB_DSN)
if force:
    with conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM submissions WHERE play_date = %s", (play_date,))
        if cur.fetchone()[0] > 0:
            print(f"{play_date} already has submissions, refusing to replace its questions.")
            sys.exit(1)
        cur.execute("DELETE FROM daily_sets WHERE play_date = %s", (play_date,))

n = ensure_day(conn, play_date)
print(f"{play_date}: {n} question(s) scheduled" if n else f"{play_date}: already scheduled")
conn.close()
