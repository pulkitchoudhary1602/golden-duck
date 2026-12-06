import sys
from collections import defaultdict
from pathlib import Path

import psycopg2
from psycopg2.extras import execute_values

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app.normalize import normalize  # noqa: E402

from dbconfig import DB_DSN  # noqa: E402  DATABASE_URL, or the local default

# Hand-written aliases, keyed by the Cricsheet name. We'll grow this list over time.
MANUAL_PLAYER_ALIASES = {
    "V Kohli": ["virat kohli", "virat", "kohli", "king kohli"],
    "AB de Villiers": ["abd", "ab devilliers", "de villiers", "devilliers", "mr 360"],
    "CH Gayle": ["chris gayle", "gayle", "universe boss"],
    "RM Patidar": ["rajat patidar", "rajat"],
    "D Padikkal": ["devdutt padikkal", "devdutt"],
    "MK Pandey": ["manish pandey", "manish"],
    "WG Jacks": ["will jacks", "william jacks"],
    "RG Sharma": ["rohit sharma", "rohit", "hitman"],
    "MS Dhoni": ["mahendra singh dhoni", "msd", "mahi", "thala"],
    "S Dhawan": ["shikhar dhawan", "shikhar", "gabbar"],
    "DA Warner": ["david warner", "david", "warner"],
}

TEAM_SHORT = {
    "Chennai Super Kings": ["csk", "chennai", "super kings"],
    "Delhi Capitals": ["dc", "delhi", "dd"],
    "Deccan Chargers": ["deccan"],
    "Gujarat Lions": ["gl"],
    "Gujarat Titans": ["gt", "gujarat", "titans"],
    "Punjab Kings": ["pbks", "kxip", "punjab"],
    "Kochi Tuskers Kerala": ["kochi", "ktk"],
    "Kolkata Knight Riders": ["kkr", "kolkata", "knight riders"],
    "Lucknow Super Giants": ["lsg", "lucknow"],
    "Mumbai Indians": ["mi", "mumbai"],
    "Pune Warriors": ["pwi", "pune warriors india"],
    "Rajasthan Royals": ["rr", "rajasthan"],
    "Rising Pune Supergiant": ["rps", "rising pune"],
    "Royal Challengers Bengaluru": ["rcb", "bangalore", "bengaluru", "royal challengers"],
    "Sunrisers Hyderabad": ["srh", "hyderabad", "sunrisers"],
}


def main():
    conn = psycopg2.connect(DB_DSN)
    rows = set()  # (alias_norm, answer_type, answer_key)

    with conn:
        with conn.cursor() as cur:
            cur.execute("SELECT player_id, name FROM players")
            players = cur.fetchall()
            name_to_ids = defaultdict(list)
            surname_to_ids = defaultdict(set)

            for pid, name in players:
                norm = normalize(name)
                rows.add((norm, "player", pid))  # the Cricsheet name itself
                name_to_ids[name].append(pid)
                surname_to_ids[norm.split()[-1]].add(pid)

            # Surname alone, but only when exactly one player has it.
            for surname, ids in surname_to_ids.items():
                if len(ids) == 1 and len(surname) >= 4:
                    rows.add((surname, "player", next(iter(ids))))

            # Hand-written player aliases.
            for cs_name, aliases in MANUAL_PLAYER_ALIASES.items():
                ids = name_to_ids.get(cs_name, [])
                if len(ids) != 1:
                    print(f"WARNING: '{cs_name}' matched {len(ids)} players, skipped")
                    continue
                for a in aliases:
                    rows.add((normalize(a), "player", ids[0]))

            # Teams: every raw name, the franchise name, and short forms.
            cur.execute("SELECT raw_name, franchise FROM team_names")
            for raw, franchise in cur.fetchall():
                rows.add((normalize(raw), "team", franchise))
                rows.add((normalize(franchise), "team", franchise))
            for franchise, shorts in TEAM_SHORT.items():
                for s in shorts:
                    rows.add((normalize(s), "team", franchise))

            execute_values(
                cur,
                "INSERT INTO aliases (alias_norm, answer_type, answer_key) VALUES %s "
                "ON CONFLICT DO NOTHING",
                sorted(rows),
            )
    conn.close()
    print(f"Seeded {len(rows)} aliases")


if __name__ == "__main__":
    main()