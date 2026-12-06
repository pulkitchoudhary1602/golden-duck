"""Set (or clear) one player's tier on one axis, for every question on that axis.
A question's own override (set_tier.py) still wins; this wins over the ranking.

Usage (repo root):
    backend\\.venv\\Scripts\\python.exe scripts\\set_player_tier.py "Chris Gayle" batting common --note "household name"
    backend\\.venv\\Scripts\\python.exe scripts\\set_player_tier.py db584dad all Single
    backend\\.venv\\Scripts\\python.exe scripts\\set_player_tier.py "Rinku Singh" overall clear
    backend\\.venv\\Scripts\\python.exe scripts\\set_player_tier.py --list

PLAYER is a player id or a name (short or full; case-insensitive; a unique partial
match also works). When a name matches more than one player, the matches are listed
with their ids and nothing is changed. AXIS is batting, bowling, overall or all.
TIER is an internal key, a display label, or "clear".
The affected questions' answer_features and expected_single_share are refreshed.
"""
import argparse
import sys
from pathlib import Path

import psycopg2

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from app.tiers import AXES, TIER_LABELS, compute_answer_features, label  # noqa: E402
from dbconfig import DB_DSN  # noqa: E402
from set_tier import parse_tier  # noqa: E402


def find_player(cur, text):
    want = text.strip().lower()
    cur.execute("SELECT player_id, name, full_name FROM players")
    rows = cur.fetchall()
    by_id = [r for r in rows if r[0].lower() == want]
    if by_id:
        return by_id[0]
    names = lambda r: [n.lower() for n in r[1:3] if n]      # noqa: E731
    hits = [r for r in rows if want in names(r)] or \
           [r for r in rows if any(want in n for n in names(r))]
    if len(hits) != 1:
        listed = "\n".join(f"  {r[0]}  {r[1]}" + (f" ({r[2]})" if r[2] else "")
                           for r in sorted(hits, key=lambda r: r[1].lower())[:30])
        if len(hits) > 30:
            listed += f"\n  ... and {len(hits) - 30} more"
        sys.exit(f"No player matches {text!r}." if not hits else
                 f"More than one player matches {text!r}; use the player id:\n{listed}")
    return hits[0]


def show_all(cur):
    cur.execute("SELECT o.player_id, COALESCE(p.full_name, p.name), o.axis, o.tier, o.note "
                "FROM player_tier_override o LEFT JOIN players p USING (player_id) "
                "ORDER BY 2, o.axis")
    rows = cur.fetchall()
    print(f"{len(rows)} player tier override(s):")
    for pid, name, axis, tier, note in rows:
        print(f"  {pid}  {name or '?':24} {axis:8} {TIER_LABELS[tier]:9} ({tier})"
              + (f"  {note}" if note else ""))


def main():
    ap = argparse.ArgumentParser(description="Set or clear a player's tier on an axis.")
    ap.add_argument("player", nargs="?")
    ap.add_argument("axis", nargs="?", choices=AXES + ("all",))
    ap.add_argument("tier", nargs="?")
    ap.add_argument("--note", default=None)
    ap.add_argument("--list", action="store_true", help="show all player overrides")
    args = ap.parse_args()

    conn = psycopg2.connect(DB_DSN)
    with conn:
        with conn.cursor() as cur:
            if args.list or not args.player:
                show_all(cur)
                return
            if not (args.axis and args.tier):
                sys.exit("Give PLAYER AXIS TIER (or --list).")
            tier = parse_tier(args.tier)
            pid, name, full = find_player(cur, args.player)
            axes = AXES if args.axis == "all" else (args.axis,)
            for axis in axes:
                cur.execute("SELECT tier FROM player_tier_override WHERE player_id = %s "
                            "AND axis = %s", (pid, axis))
                before = (cur.fetchone() or [None])[0]
                if tier is None:
                    cur.execute("DELETE FROM player_tier_override WHERE player_id = %s "
                                "AND axis = %s", (pid, axis))
                else:
                    cur.execute(
                        "INSERT INTO player_tier_override (player_id, axis, tier, note) "
                        "VALUES (%s, %s, %s, %s) ON CONFLICT (player_id, axis) DO UPDATE "
                        "SET tier = EXCLUDED.tier, note = COALESCE(EXCLUDED.note, "
                        "player_tier_override.note), created_at = now()",
                        (pid, axis, tier, args.note))
                print(f"{full or name} ({pid}) {axis}: {label(before) or '(none)'} -> "
                      f"{label(tier) or '(none, ranked tier)'}")
            cur.execute("SELECT DISTINCT qa.question_id FROM question_answers qa "
                        "JOIN questions q USING (question_id) "
                        "WHERE qa.answer_key = %s AND q.axis = ANY(%s)", (pid, list(axes)))
            qids = [r[0] for r in cur.fetchall()]
            if qids:
                compute_answer_features(cur, qids)
            print(f"Refreshed answer_features for {len(qids)} question(s) with this player.")
    conn.close()


if __name__ == "__main__":
    main()
