import json
from pathlib import Path

import psycopg2
from psycopg2.extras import execute_values

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data" / "ipl"
from dbconfig import DB_DSN  # noqa: E402  DATABASE_URL, or the local default


def parse_match(path: Path):
    d = json.loads(path.read_text(encoding="utf-8"))
    info = d["info"]
    people = info.get("registry", {}).get("people", {})  # name -> id

    teams = info.get("teams", [None, None])
    outcome = info.get("outcome", {})
    by = outcome.get("by", {})
    toss = info.get("toss", {})

    pom_names = info.get("player_of_match", [])
    pom_id = people.get(pom_names[0]) if pom_names else None

    match = (
        int(path.stem),
        str(info.get("season")),
        info["dates"][0],
        info.get("city"),
        info.get("venue"),
        teams[0],
        teams[1],
        toss.get("winner"),
        toss.get("decision"),
        outcome.get("winner"),  # missing for ties / no results
        by.get("runs"),
        by.get("wickets"),
        pom_id,
    )
    players = [(pid, name) for name, pid in people.items()]
    return match, players


def main():
    files = sorted(DATA_DIR.glob("*.json"))
    print(f"Found {len(files)} files")

    all_players = {}
    all_matches = []
    for f in files:
        match, players = parse_match(f)
        all_matches.append(match)
        for pid, name in players:
            all_players[pid] = name

    conn = psycopg2.connect(DB_DSN)
    with conn:
        with conn.cursor() as cur:
            execute_values(
                cur,
                "INSERT INTO players (player_id, name) VALUES %s "
                "ON CONFLICT (player_id) DO NOTHING",
                list(all_players.items()),
            )
            execute_values(
                cur,
                "INSERT INTO matches (match_id, season, match_date, city, venue, "
                "team1, team2, toss_winner, toss_decision, winner, win_by_runs, "
                "win_by_wickets, player_of_match_id) VALUES %s "
                "ON CONFLICT (match_id) DO NOTHING",
                all_matches,
            )
    conn.close()
    print(f"Players: {len(all_players)}, matches: {len(all_matches)}")


if __name__ == "__main__":
    main()