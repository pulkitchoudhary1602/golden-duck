import json
import sys
from pathlib import Path

import psycopg2
from psycopg2.extras import execute_values

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app.normalize import normalize  # noqa: E402

from dbconfig import DB_DSN  # noqa: E402  DATABASE_URL, or the local default


def main():
    data = json.loads((ROOT / "scripts" / "player_names.json").read_text(encoding="utf-8"))
    rows = set()
    updated = 0
    conn = psycopg2.connect(DB_DSN)
    with conn:
        with conn.cursor() as cur:
            for cs_name, info in data.items():
                cur.execute("SELECT player_id FROM players WHERE name = %s", (cs_name,))
                ids = [r[0] for r in cur.fetchall()]
                if len(ids) != 1:
                    print(f"WARNING: '{cs_name}' matched {len(ids)} players, skipped")
                    continue
                pid = ids[0]
                cur.execute(
                    "UPDATE players SET full_name = %s WHERE player_id = %s",
                    (info["full"], pid),
                )
                for a in [info["full"], *info.get("aliases", [])]:
                    rows.add((normalize(a), "player", pid))
                updated += 1
            if rows:
                execute_values(
                    cur,
                    "INSERT INTO aliases (alias_norm, answer_type, answer_key) VALUES %s "
                    "ON CONFLICT DO NOTHING",
                    sorted(rows),
                )
    conn.close()
    print(f"Updated {updated} players, {len(rows)} aliases")


if __name__ == "__main__":
    main()