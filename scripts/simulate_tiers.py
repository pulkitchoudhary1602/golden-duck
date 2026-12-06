"""Simulate how answer tiers would fall for real players, fit TIER_CUTS, and compare
lifetime activity with recency-weighted activity (RECENT_BONUS, RECENT_SEASONS).

Usage (repo root):
    backend\\.venv\\Scripts\\python.exe scripts\\simulate_tiers.py [--players 2000] [--days 2000] [--seed 1]

ASSUMPTION: simulated players answer each question with probability proportional to
the answer's activity on the question's axis (lifetime, or recency-weighted for the
recency run). This is only a PROXY for real behaviour: real players favour stars,
recent players and their own team, and many miss. Use it to pick starting cut-offs,
then recalibrate from real submissions.

Reads players, activity and approved questions that have an axis. Writes nothing:
TIER_CUTS and ACTIVITY_MODE in backend/app/tiers.py only change by hand.
"""
import argparse
import random
import statistics
import sys
from collections import Counter
from pathlib import Path

import psycopg2

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from app.tiers import (AXES, RECENT_BONUS, RECENT_SEASONS, TIER_LABELS, TIERS,  # noqa: E402
                       load_activity, rank_players, recent_seasons, tier_for_rank)
from dbconfig import DB_DSN  # noqa: E402

TARGET = {"common": 0.45, "uncommon": 0.30, "rare": 0.18, "legendary": 0.07}
ASSUMPTION = ("ASSUMPTION: simulated players answer in proportion to each answer's activity "
              "on the question's axis\n(lifetime, or recency-weighted in the recency run). "
              "This is only a proxy for real behaviour;\nrecalibrate from real submissions "
              "once players have played.")
MODES = ("lifetime", "recency")

# Players to show under both activity definitions: (label, player_id).
WATCH = [("Sai Sudharsan", "d5130a30"), ("Jaiswal", "6c19c6e5"), ("Rinku Singh", "0a509d6b"),
         ("Abhishek Sharma", "f29185a1"), ("Shubman Gill", "b4b99816"),
         ("Rashid Khan", "5f547c8b"), ("Narine", "9d430b40"), ("Dhoni", "4a8a2e3b"),
         ("Gayle", "db584dad"), ("AB de Villiers", "c4487b84"), ("Raina", "1dc12ab9"),
         ("Malinga (SL)", "a12e1d51")]


def load(cur):
    """Activity and ranks per mode and axis, approved questions, real daily sets."""
    act, rank, pool = {}, {}, {}
    for axis, players in load_activity(cur).items():
        for i, mode in ((2, "lifetime"), (3, "recency")):
            a = {p[0]: p[i] for p in players}
            r = rank_players([(p[0], p[1], p[i]) for p in players])
            act[(mode, axis)], rank[(mode, axis)] = a, r
            pool[(mode, axis)] = sum(1 for v in r.values() if v is not None)
    # Overrides (question first, then player) fix an answer's tier whatever the cuts.
    cur.execute(
        "SELECT q.question_id, COALESCE(q.template, '(hand-made)'), q.axis, q.prompt, "
        "       qa.answer_key, COALESCE(qa.tier_override, pto.tier) "
        "FROM questions q JOIN question_answers qa USING (question_id) "
        "LEFT JOIN player_tier_override pto ON pto.player_id = qa.answer_key "
        "     AND pto.axis = q.axis "
        "WHERE q.status = 'approved' AND q.axis IS NOT NULL ORDER BY q.question_id")
    base = {}
    for qid, tpl, axis, prompt, key, override in cur.fetchall():
        q = base.setdefault(qid, dict(tpl=tpl, axis=axis, prompt=prompt, answers=[]))
        q["answers"].append(dict(key=key, override=override))
    cur.execute("SELECT play_date, array_agg(question_id) FROM daily_sets GROUP BY 1 ORDER BY 1")
    real_days = [[q for q in ids if q in base] for _, ids in cur.fetchall()]
    return act, rank, pool, base, [d for d in real_days if d]


def questions_for(mode, base, act, rank):
    qs = {}
    for qid, q in base.items():
        a, r = act[(mode, q["axis"])], rank[(mode, q["axis"])]
        qs[qid] = dict(q, answers=[dict(x, act=a.get(x["key"], 0), rank=r.get(x["key"]))
                                   for x in q["answers"]])
    return qs


def tier_of(answer, axis, cuts):
    return answer["override"] or tier_for_rank(answer["rank"], cuts[axis])


def simulate_questions(qs, n, rng):
    """Draw n answers per question; store how often each answer was drawn."""
    for q in qs.values():
        weights = [a["act"] for a in q["answers"]]
        if not sum(weights):
            weights = [1] * len(weights)          # nobody active: uniform
        total, cum = 0, []
        for w in weights:
            total += w
            cum.append(total)
        q["cum"] = cum
        q["drawn"] = Counter(rng.choices(range(len(q["answers"])), cum_weights=cum, k=n))


def mix(qs, cuts, select=lambda q: True):
    c = Counter()
    for q in qs.values():
        if select(q):
            for i, k in q["drawn"].items():
                c[tier_of(q["answers"][i], q["axis"], cuts)] += k
    total = sum(c.values()) or 1
    return {t: c[t] / total for t in TIERS}


def fit_cuts(qs, pool, n, mode):
    """Per axis: rank cut-offs whose simulated cumulative shares come closest to the
    target (45% / 75% / 93% at the three cuts). Overrides are ignored here."""
    targets = [sum(TARGET[t] for t in TIERS[:i + 1]) for i in range(3)]
    fitted = {}
    for axis in AXES:
        axq = [q for q in qs.values() if q["axis"] == axis]
        by_rank = Counter()
        for q in axq:
            for i, k in q["drawn"].items():
                r = q["answers"][i]["rank"]
                if r is not None:
                    by_rank[r] += k
        total = n * max(len(axq), 1)
        cum, best = 0.0, [None, None, None]
        for r in range(1, pool[(mode, axis)] + 1):
            cum += by_rank[r] / total
            for j, tgt in enumerate(targets):
                if best[j] is None or abs(cum - tgt) < best[j][0]:
                    best[j] = (abs(cum - tgt), r)
        r1, r2, r3 = (b[1] for b in best)
        r2 = max(r2, r1 + 1)
        fitted[axis] = (r1, r2, max(r3, r2 + 1))
    return fitted


def day_stats(qs, days, cuts, players, seed):
    """Per simulated player-day: how many answers were Boundary or Maximum."""
    rng = random.Random(seed)
    counts = []
    for day in days:
        per_player = [0] * players
        for qid in day:
            q = qs[qid]
            picks = rng.choices(range(len(q["answers"])), cum_weights=q["cum"], k=players)
            for p, i in enumerate(picks):
                if tier_of(q["answers"][i], q["axis"], cuts) in ("rare", "legendary"):
                    per_player[p] += 1
        counts.extend(per_player)
    counts.sort()
    n = len(counts)
    return dict(mean=statistics.fmean(counts), p10=counts[int(0.10 * (n - 1))],
                p90=counts[int(0.90 * (n - 1))], zero=sum(c == 0 for c in counts) / n,
                five=sum(c >= 5 for c in counts) / n, n=n)


def fmt_mix(m):
    return "  ".join(f"{TIER_LABELS[t]} {m[t]:5.1%}" for t in TIERS)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--players", type=int, default=2000, help="simulated players per question")
    ap.add_argument("--days", type=int, default=2000, help="random 7-question days")
    ap.add_argument("--day-players", type=int, default=100, help="simulated players per day")
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args()

    conn = psycopg2.connect(DB_DSN)
    with conn.cursor() as cur:
        act, rank, pool, base, real_days = load(cur)
        seasons = recent_seasons(cur)
    conn.close()
    if not base:
        sys.exit("No approved questions with an axis. Run assign_tiers.py first.")

    ids = sorted(base)
    day_rng = random.Random(args.seed)
    days = real_days + [day_rng.sample(ids, 7) for _ in range(args.days)]
    print(ASSUMPTION)
    print(f"\n{len(base)} approved questions with an axis "
          + ", ".join(f"{a} {sum(1 for q in base.values() if q['axis'] == a)}" for a in AXES)
          + f"; {args.players} simulated players each; {len(real_days)} real daily sets + "
          f"{args.days} random 7-question days, {args.day_players} players per day.")
    print(f"Recency-weighted activity = lifetime balls + {RECENT_BONUS} x balls in the last "
          f"{RECENT_SEASONS} completed seasons ({', '.join(seasons)}).")
    print("Target mix:  " + fmt_mix(TARGET))

    runs = {}
    for mode in MODES:
        qs = questions_for(mode, base, act, rank)
        simulate_questions(qs, args.players, random.Random(args.seed))
        cuts = fit_cuts(qs, pool, args.players, mode)
        runs[mode] = (qs, cuts)

    print("\n=== Fitted cut-offs (rank; percentile of players with activity on the axis)")
    for mode in MODES:
        print(f"  {mode:9}" + "   ".join(
            f"{a}: " + " / ".join(f"{r} ({r / pool[(mode, a)]:.1%})" for r in runs[mode][1][a])
            for a in AXES))

    for mode in MODES:
        qs, cuts = runs[mode]
        print(f"\n=== {mode.upper()} activity, fitted cuts")
        print(f"  overall mix                 {fmt_mix(mix(qs, cuts))}")
        for a in AXES:
            print(f"    {a:8}                  {fmt_mix(mix(qs, cuts, lambda q, a=a: q['axis'] == a))}")
        s = day_stats(qs, days, cuts, args.day_players, args.seed + 1)
        print(f"  Boundary-or-better per player-day ({s['n']}): mean {s['mean']:.2f}, "
              f"p10 {s['p10']}, p90 {s['p90']}, days with 0: {s['zero']:.1%}, "
              f"days with 5+: {s['five']:.1%}")
        no_single = [qid for qid, q in qs.items()
                     if not any(tier_of(a, q["axis"], cuts) == "common" for a in q["answers"])]
        print(f"  approved questions with no Single answer: {len(no_single)}")

    print("\nAs TIER_CUTS (recency):  " + repr({a: runs["recency"][1][a] for a in AXES}))

    print("\n=== Mix by template (lifetime | recency-weighted)")
    for tpl in sorted({q["tpl"] for q in base.values()}):
        n = sum(1 for q in base.values() if q["tpl"] == tpl)
        cells = [fmt_mix(mix(runs[m][0], runs[m][1], lambda q, t=tpl: q["tpl"] == t))
                 for m in MODES]
        print(f"  {tpl:20} ({n:3})  {cells[0]}  |  {cells[1]}")

    for mode in MODES:
        qs, cuts = runs[mode]
        lop = []
        for qid, q in qs.items():
            m = mix({qid: q}, cuts)
            top = max(TIERS, key=m.get)
            if m[top] > 0.90:
                lop.append((qid, q, top, m[top]))
        print(f"\n=== {mode.upper()}: questions with more than 90% of answers in one tier "
              f"({len(lop)})")
        for qid, q, top, share in sorted(lop, key=lambda x: -x[3]):
            print(f"  {qid:>4} [{q['axis'][:4]}] {q['prompt'][:72]:72} "
                  f"{TIER_LABELS[top]} {share:.0%}")

    print("\n=== Where these players land (rank of players with activity on the axis; tier "
          "under that run's fitted cuts)")
    print("  (rank tiers; player overrides are not applied in this table)")
    print(f"  {'player':16} {'axis':8} {'lifetime act':>12} {'rank':>5} {'tier':9} "
          f"{'recent act':>10} {'rank':>5} {'tier':9}")
    for name, pid in WATCH:
        for a in AXES:
            cells = []
            for mode in MODES:
                r = rank[(mode, a)].get(pid)
                t = TIER_LABELS[tier_for_rank(r, runs[mode][1][a])]
                cells.append(f"{act[(mode, a)].get(pid, 0):>12} {r or '-':>5} {t:9}")
            print(f"  {name if a == 'batting' else '':16} {a:8} {cells[0]} {cells[1][2:]}")
    print("\nNothing was written. To adopt cuts or recency, edit TIER_CUTS / ACTIVITY_MODE in "
          "backend/app/tiers.py (bump TIER_VERSION) and run assign_tiers.py.")
    print(ASSUMPTION)


if __name__ == "__main__":
    main()
