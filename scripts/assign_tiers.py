"""Compute rule-based answer tiers (backend/app/tiers.py) into the database.

Usage (repo root):  backend\\.venv\\Scripts\\python.exe scripts\\assign_tiers.py

1. Sets questions.axis from the question's template (TEMPLATE_AXIS in
   generate_questions.py) or, for hand-made questions, from HANDMADE_AXIS below.
   These maps are the source of truth: changes are printed.
2. Rebuilds player_tiers for TIER_VERSION from player_activity and TIER_CUTS
   (lifetime and recency-weighted activity are both stored).
3. Rebuilds answer_features for every question that has an axis.
Never touches question_answers.tier_override. Safe to run any number of times.
"""
import sys
from collections import Counter, defaultdict
from pathlib import Path

import psycopg2

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from app.rollout import FLAT_THRESHOLD, MAX_FLAT  # noqa: E402
from app.tiers import (ACTIVITY_MODE, AXES, TIER_CUTS, TIER_LABELS, TIER_VERSION,  # noqa: E402
                       TIERS, EFFECTIVE_TIER_SQL, compute_answer_features,
                       compute_player_tiers, recent_seasons)
from dbconfig import DB_DSN  # noqa: E402  DATABASE_URL, or the local default
from generate_questions import TEMPLATE_AXIS  # noqa: E402

SHOW_NAMES = 25
FAMOUS_RANK = 100     # top-100 overall counts as famous for the sanity check


# Hand-made questions (no template), by slug. Decided 2026-12-06.
HANDMADE_AXIS = {
    "rcb-century-makers": "batting",
    "ipl-5000-runs": "batting",
    "ipl-150-wickets": "bowling",
    "ipl-final-pom": "overall",
    "ipl-8-sixes-innings": "batting",
    "ipl-5-wicket-haul": "bowling",
    "ipl-golden-ducks": "overall",
}


def sync_axes(cur):
    """Set every question's axis from its template / slug. Returns
    ({(old, new): count}, [questions still without an axis])."""
    changes = Counter()
    for column, mapping in (("template", TEMPLATE_AXIS), ("slug", HANDMADE_AXIS)):
        for value, axis in mapping.items():
            cur.execute(f"UPDATE questions q SET axis = %s FROM questions old "
                        f"WHERE q.question_id = old.question_id AND q.{column} = %s "
                        f"AND q.axis IS DISTINCT FROM %s RETURNING old.axis",
                        (axis, value, axis))
            for (old,) in cur.fetchall():
                changes[(old, axis)] += 1
    cur.execute("SELECT question_id, status, prompt FROM questions WHERE axis IS NULL "
                "ORDER BY question_id")
    return changes, cur.fetchall()


def main():
    conn = psycopg2.connect(DB_DSN)
    with conn:
        with conn.cursor() as cur:
            changes, no_axis = sync_axes(cur)
            tiers = compute_player_tiers(cur)
            n_features = compute_answer_features(cur)
            cur.execute("SELECT COUNT(*) FROM question_answers WHERE tier_override IS NOT NULL")
            overrides = cur.fetchone()[0]
            cur.execute("SELECT o.player_id, COALESCE(p.full_name, p.name), o.axis, o.tier, o.note "
                        "FROM player_tier_override o LEFT JOIN players p USING (player_id) "
                        "ORDER BY 2, o.axis")
            player_overrides = cur.fetchall()
            seasons = recent_seasons(cur)
            cur.execute("SELECT question_id, prompt, expected_single_share FROM questions "
                        "WHERE status = 'approved' AND expected_single_share > %s "
                        "ORDER BY expected_single_share DESC", (FLAT_THRESHOLD,))
            flat = cur.fetchall()
            cur.execute(EFFECTIVE_TIER_SQL + " AND q.status = 'approved'",
                        {"version": TIER_VERSION})
            approved = cur.fetchall()
            cur.execute("SELECT q.question_id, q.prompt FROM questions q "
                        "WHERE q.status = 'approved'")
            prompts = dict(cur.fetchall())
    conn.close()

    print(f"Tier version {TIER_VERSION}; activity {ACTIVITY_MODE}"
          + (f" (recent seasons {', '.join(seasons)})" if ACTIVITY_MODE == "recency" else ""))
    print(f"Axis changed on {sum(changes.values())} question(s)"
          + (": " + ", ".join(f"{old or 'none'} -> {new}: {n}"
                              for (old, new), n in sorted(changes.items(), key=str))
             if changes else "."))
    if no_axis:
        print(f"{len(no_axis)} question(s) have no axis (add them to HANDMADE_AXIS); "
              "their answers get no tier:")
        for qid, status, prompt in no_axis:
            print(f"  {qid:>4} [{status}] {prompt}")

    overall_rank = {r[0]: r[3] for r in tiers["overall"]}
    for axis in AXES:
        rows = tiers[axis]
        counts = Counter(r[4] for r in rows)
        ranked = sum(1 for r in rows if r[3] is not None)
        cuts = TIER_CUTS[axis]
        print(f"\n== {axis}: {ranked} players with activity ranked, "
              f"{len(rows) - ranked} with none (always {TIER_LABELS['legendary']}); "
              f"cuts {cuts}")
        print("   " + "  ".join(f"{t} ({TIER_LABELS[t]}): {counts[t]}" for t in TIERS))
        for t in ("common", "uncommon"):
            names = [f"{r[1]} ({r[2]})" for r in rows if r[4] == t]
            print(f"   {TIER_LABELS[t]} ({t}), first {min(SHOW_NAMES, len(names))} "
                  f"of {len(names)}: " + ", ".join(names[:SHOW_NAMES]))

    mix = Counter(r[8] for r in approved)
    total = sum(mix.values()) or 1
    sources = Counter(r[11] for r in approved)
    print(f"\nPlayer tier overrides ({len(player_overrides)}):")
    for pid, name, axis, tier, note in player_overrides:
        print(f"  {name or pid} ({pid}) {axis}: {TIER_LABELS[tier]} ({tier})"
              + (f"  - {note}" if note else ""))
    print(f"\nanswer_features: {n_features} rows written; question overrides kept: {overrides}")
    print("Tier source of approved answers: "
          + ", ".join(f"{s} {sources[s]}" for s in ("rank", "player_override", "question_override")))
    print("Approved questions, effective tier of every listed answer (not weighted by "
          "how often players give it): " +
          ", ".join(f"{TIER_LABELS[t]} {mix[t] / total:.0%}" for t in TIERS))

    # Sanity check: famous players (top 100 overall) who land in the top tier
    # on a question's axis, e.g. a star batter named in a bowling question.
    odd = defaultdict(list)
    for r in approved:
        qid, key, name, tier, source = r[0], r[1], r[2], r[8], r[11]
        if tier == "legendary" and source == "rank":
            r = overall_rank.get(key)
            if r is not None and r <= FAMOUS_RANK:
                odd[qid].append(f"{name} (#{r} overall)")
    print(f"\nFamous players (top {FAMOUS_RANK} overall) rated {TIER_LABELS['legendary']} "
          f"on the question's axis: {sum(map(len, odd.values()))} answers "
          f"in {len(odd)} approved questions")
    for qid in sorted(odd, key=lambda q: -len(odd[q]))[:15]:
        print(f"  {qid:>4} {prompts[qid][:70]}: {', '.join(odd[qid][:6])}"
              + (f" (+{len(odd[qid]) - 6})" if len(odd[qid]) > 6 else ""))

    print(f"\nFlat approved questions (expected Single share > {FLAT_THRESHOLD:.0%}; "
          f"the rollout allows at most {MAX_FLAT} a day): {len(flat)}")
    for qid, prompt, share in flat:
        print(f"  {qid:>4} {prompt[:80]:80} {share:.0%}")


if __name__ == "__main__":
    main()
