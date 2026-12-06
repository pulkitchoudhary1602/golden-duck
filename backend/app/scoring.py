"""Points and animation runs for an answer, from its effective tier (app/tiers.py).

Points are fixed at submit time and final: the same answer to the same question
scores the same for every player, whenever they answer. Invalid answers and
timeouts score 0. answer_stats is still counted by submit.py, but scoring never
reads it.
"""
from app.tiers import label

TIER_POINTS = {"common": 25, "uncommon": 50, "rare": 75, "legendary": 100}
TIER_RUNS = {"common": 1, "uncommon": 2, "rare": 4, "legendary": 6}   # animation only


def points_for(tier: str | None) -> int:
    """Points for a valid answer of this tier; 0 for no valid answer (tier None)."""
    return TIER_POINTS[tier] if tier else 0


def outcome_for(tier: str | None) -> dict:
    """The /submit "outcome" block. runs drives the animation (0 = no valid answer);
    share and provisional are kept for older clients and are always None / False."""
    return {"runs": TIER_RUNS[tier] if tier else 0, "tier": tier,
            "tier_label": label(tier), "share": None, "provisional": False}
