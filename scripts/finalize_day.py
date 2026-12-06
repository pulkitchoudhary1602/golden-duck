"""Finalize end-of-day scores by hand. The API already does this at 00:30 IST and on
startup; use this for backfills, after deleting test data, or from a cron job.

Usage (from the repo root):
    python scripts\\finalize_day.py                    # every closed day not finalized yet
    python scripts\\finalize_day.py 2026-12-06         # one day (skips if already final)
    python scripts\\finalize_day.py 2026-12-06 --force # recompute a final day again

A day that has not closed yet (midnight IST + 10 min grace + 2 min margin) is
never finalized; it prints status 'open'.
"""
import sys
from datetime import date
from pathlib import Path

import psycopg2

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from app.config import DATABASE_URL  # noqa: E402
from app.finalize import finalize_day, finalize_pending  # noqa: E402


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    force = "--force" in sys.argv
    conn = psycopg2.connect(DATABASE_URL)
    try:
        if args:
            results = [finalize_day(conn, date.fromisoformat(args[0]), force=force)]
        else:
            results = finalize_pending(conn)
        for r in results or [{"status": "nothing to finalize"}]:
            print(r)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
