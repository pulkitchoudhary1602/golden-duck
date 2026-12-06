FAMOUS_TOP = 100     # the N most-played players count as "famous"
MIN_FAMOUS = 3       # a question needs at least this many famous answers


def famous_set(cur, top=FAMOUS_TOP):
    cur.execute(
        "SELECT pid FROM ("
        "  SELECT pid, COUNT(*) AS c FROM ("
        "    SELECT batter_id AS pid FROM deliveries "
        "    UNION ALL SELECT bowler_id FROM deliveries"
        "  ) x GROUP BY pid"
        ") y ORDER BY c DESC LIMIT %s",
        (top,),
    )
    return {r[0] for r in cur.fetchall()}


def difficulty_from(famous_count):
    if famous_count >= 6:
        return "easy"
    if famous_count >= MIN_FAMOUS:
        return "medium"
    return "hard"