MIN_SAMPLE = 30          # below this many valid submissions, use a fixed score
PROVISIONAL_POINTS = 50
MIN_POINTS = 10
MAX_POINTS = 100


def rarity_points(answer_count: int, total_valid: int) -> int:
    """Points for one valid answer, given how many players gave it.

    answer_count: valid submissions for this answer (including this player)
    total_valid:  all valid submissions for this question
    """
    if total_valid < MIN_SAMPLE or answer_count <= 0:
        return PROVISIONAL_POINTS
    share = min(answer_count / total_valid, 1.0)
    return round(MIN_POINTS + (MAX_POINTS - MIN_POINTS) * (1 - share) ** 2)

def run_tier(answer_count: int, total_valid: int) -> dict:
    """Map rarity to a shot. Used only by the animation, never for points."""
    if total_valid < MIN_SAMPLE or answer_count <= 0:
        return {"runs": 2, "share": None, "provisional": True}
    share = answer_count / total_valid
    if share >= 0.70:
        runs = 1
    elif share >= 0.40:
        runs = 2
    elif share >= 0.10:
        runs = 4
    else:
        runs = 6
    return {"runs": runs, "share": round(share, 4), "provisional": False}