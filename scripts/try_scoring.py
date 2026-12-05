import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app.scoring import rarity_points  # noqa: E402

CASES = [
    (5, 10, 50),      # under minimum sample -> provisional
    (60, 100, 24),    # common answer
    (2, 100, 96),     # rare answer
    (100, 100, 10),   # everyone gave it
    (1, 1000, 100),   # very rare
]

passed = 0
for count, total, expected in CASES:
    got = rarity_points(count, total)
    ok = got == expected
    passed += ok
    print(f"{'PASS' if ok else 'FAIL'}  count={count} total={total} -> {got} (expected {expected})")
print(f"\n{passed}/{len(CASES)} passed")