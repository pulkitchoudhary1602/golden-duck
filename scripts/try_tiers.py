import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app.scoring import run_tier  # noqa: E402

CASES = [
    (5, 10, 2, True),      # under 30 valid answers: provisional
    (80, 100, 1, False),
    (70, 100, 1, False),   # exactly 70% -> 1 run
    (50, 100, 2, False),
    (40, 100, 2, False),   # exactly 40% -> 2 runs
    (35, 100, 4, False),
    (10, 100, 4, False),   # exactly 10% -> 4 runs
    (9, 100, 6, False),
    (1, 30, 6, False),     # smallest non-provisional sample
]

passed = 0
for count, total, runs, prov in CASES:
    got = run_tier(count, total)
    ok = got["runs"] == runs and got["provisional"] == prov
    passed += ok
    print(f"{'PASS' if ok else 'FAIL'}  {count}/{total} -> {got}")
print(f"\n{passed}/{len(CASES)} passed")