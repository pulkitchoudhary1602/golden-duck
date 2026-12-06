"""Points and animation runs per tier (no database).

Usage (repo root):  backend\\.venv\\Scripts\\python.exe scripts\\try_scoring.py
Exits 1 if any check fails.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app.scoring import TIER_POINTS, TIER_RUNS, outcome_for, points_for  # noqa: E402
from app.tiers import TIER_LABELS, TIERS  # noqa: E402

CASES = [   # tier, points, runs, label
    ("common", 40, 1, "Single"),
    ("uncommon", 60, 2, "Double"),
    ("rare", 80, 4, "Boundary"),
    ("legendary", 100, 6, "Maximum"),
    (None, 0, 0, None),             # invalid answer or timeout
]

passed = total = 0


def check(name, ok, extra=""):
    global passed, total
    total += 1
    passed += ok
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({extra})" if extra else ""))


for tier, pts, runs, lab in CASES:
    o = outcome_for(tier)
    check(f"{tier}: {pts} points, {runs} runs, label {lab}",
          points_for(tier) == pts and o["runs"] == runs and o["tier"] == tier
          and o["tier_label"] == lab, f"{points_for(tier)} {o}")
check("every tier has points, runs and a label",
      set(TIER_POINTS) == set(TIER_RUNS) == set(TIER_LABELS) == set(TIERS))
check("points rise with the tier", [TIER_POINTS[t] for t in TIERS] == sorted(TIER_POINTS.values()))
check("a perfect day of 7 Maximums is 700, of 7 Singles 280",
      7 * points_for("legendary") == 700 and 7 * points_for("common") == 280)
o = outcome_for("rare")
check("outcome keeps the old keys (runs, share, provisional) for older clients",
      {"runs", "share", "provisional", "tier", "tier_label"} <= set(o)
      and o["share"] is None and o["provisional"] is False, f"{o}")

print(f"\n{passed}/{total} passed")
sys.exit(0 if passed == total else 1)
