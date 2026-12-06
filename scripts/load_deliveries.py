import json
from pathlib import Path

import psycopg2
from psycopg2.extras import execute_values

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data" / "ipl"
from dbconfig import DB_DSN  # noqa: E402  DATABASE_URL, or the local default

INSERT_SQL = (
    "INSERT INTO deliveries (match_id, innings_no, seq, over_no, batter_id, "
    "bowler_id, non_striker_id, runs_batter, runs_extras, runs_total, "
    "extras_type, is_wicket, player_out_id, wicket_kind, is_super_over, "
    "batting_team) VALUES %s"
)


def parse_deliveries(path: Path):
    d = json.loads(path.read_text(encoding="utf-8"))
    people = d["info"].get("registry", {}).get("people", {})
    match_id = int(path.stem)
    rows = []

    for innings_no, inn in enumerate(d.get("innings", []), start=1):
        is_super = bool(inn.get("super_over", False))
        seq = 0
        for over in inn.get("overs", []):
            for dl in over["deliveries"]:
                seq += 1
                runs = dl["runs"]
                extras = dl.get("extras", {})
                wickets = dl.get("wickets", [])
                w = wickets[0] if wickets else None
                rows.append((
                    match_id,
                    innings_no,
                    seq,
                    over["over"],
                    people[dl["batter"]],
                    people[dl["bowler"]],
                    people.get(dl.get("non_striker")),
                    runs["batter"],
                    runs["extras"],
                    runs["total"],
                    ",".join(extras.keys()) if extras else None,
                    w is not None,
                    people.get(w["player_out"]) if w else None,
                    w["kind"] if w else None,
                    is_super,
                    inn["team"],
                ))
    return rows


def main():
    files = sorted(DATA_DIR.glob("*.json"))
    print(f"Found {len(files)} files")

    conn = psycopg2.connect(DB_DSN)
    total = 0
    with conn:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE deliveries")  # makes the script safe to re-run
            for i, f in enumerate(files, start=1):
                rows = parse_deliveries(f)
                execute_values(cur, INSERT_SQL, rows, page_size=2000)
                total += len(rows)
                if i % 200 == 0:
                    print(f"  {i}/{len(files)} files, {total} rows so far")
    conn.close()
    print(f"Done. Inserted {total} deliveries")


if __name__ == "__main__":
    main()