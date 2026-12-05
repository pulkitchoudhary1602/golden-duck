from collections import defaultdict
from dataclasses import dataclass, field

import psycopg2
from rapidfuzz import fuzz, process

from app.normalize import normalize

FUZZY_MIN = 88      # minimum similarity (0-100) to autocorrect
MARGIN = 5          # best player must beat the runner-up by this much
DOMINANCE = 5       # a player with 5x the activity of the rest wins a shared name
MIN_FUZZY_LEN = 4   # don't fuzzy-match very short strings


@dataclass
class Resolution:
    key: str | None          # player_id, or None
    method: str              # 'alias', 'surname', 'surname_initial', 'fuzzy', 'ambiguous', 'unmatched'
    score: float | None = None
    candidates: list = field(default_factory=list)


@dataclass
class Result:
    status: str              # 'valid', 'wrong', 'ambiguous', 'unmatched'
    method: str
    score: float | None
    key: str | None
    name: str | None


class PlayerIndex:
    def __init__(self, dsn: str):
        conn = psycopg2.connect(dsn)
        with conn.cursor() as cur:
            cur.execute("SELECT player_id, name FROM players")
            self.names = dict(cur.fetchall())

            cur.execute(
                "SELECT alias_norm, answer_key FROM aliases WHERE answer_type = 'player'"
            )
            self.alias_to_ids = defaultdict(set)
            for alias, pid in cur.fetchall():
                self.alias_to_ids[alias].add(pid)

            cur.execute(
                "SELECT pid, COUNT(*) FROM ("
                "  SELECT batter_id AS pid FROM deliveries "
                "  UNION ALL SELECT bowler_id FROM deliveries"
                ") x GROUP BY pid"
            )
            self.activity = dict(cur.fetchall())
        conn.close()

        self.surname_to_ids = defaultdict(set)
        for pid, name in self.names.items():
            self.surname_to_ids[normalize(name).split()[-1]].add(pid)

        self.alias_list = list(self.alias_to_ids.keys())

    def _dominant(self, ids):
        """Return the one player who clearly out-plays the rest, else None."""
        ranked = sorted(ids, key=lambda p: self.activity.get(p, 0), reverse=True)
        if len(ranked) == 1:
            return ranked[0]
        top = self.activity.get(ranked[0], 0)
        second = self.activity.get(ranked[1], 0)
        return ranked[0] if top >= DOMINANCE * max(second, 1) else None

    def _surname_initial(self, q: str):
        """'sachin tendulkar' -> SR Tendulkar: same surname, first initial matches."""
        tokens = q.split()
        if len(tokens) < 2:
            return None
        first, surname = tokens[0], tokens[-1]
        matches = []
        for pid in self.surname_to_ids.get(surname, ()):
            parts = normalize(self.names[pid]).split()
            # only names stored as initials + surname, e.g. "sr tendulkar"
            if len(parts) >= 2 and len(parts[0]) <= 3 and parts[0][0] == first[0]:
                matches.append(pid)
        return matches

    def resolve(self, text: str) -> Resolution:
        q = normalize(text)
        if not q:
            return Resolution(None, "unmatched")

        # 1. Exact alias
        ids = self.alias_to_ids.get(q)
        if ids:
            pid = self._dominant(ids)
            if pid:
                return Resolution(pid, "alias", 100.0)
            return Resolution(None, "ambiguous", candidates=sorted(ids))

        # 2. A lone surname shared by several players
        if " " not in q and q in self.surname_to_ids:
            ids = self.surname_to_ids[q]
            pid = self._dominant(ids)
            if pid:
                return Resolution(pid, "surname", 100.0)
            return Resolution(None, "ambiguous", candidates=sorted(ids))

        # 2b. "First Last" typed, Cricsheet has "FL Last"
        cands = self._surname_initial(q)
        if cands:
            pid = self._dominant(cands)
            if pid:
                return Resolution(pid, "surname_initial", 95.0)
            return Resolution(None, "ambiguous", candidates=sorted(cands))

        # 3. Fuzzy match against every alias, best score per player
        if len(q) >= MIN_FUZZY_LEN:
            hits = process.extract(
                q, self.alias_list, scorer=fuzz.token_sort_ratio, limit=15
            )
            best = {}
            for alias, score, _ in hits:
                for pid in self.alias_to_ids[alias]:
                    if score > best.get(pid, 0):
                        best[pid] = score
            ranked = sorted(best.items(), key=lambda kv: kv[1], reverse=True)
            if ranked and ranked[0][1] >= FUZZY_MIN:
                if len(ranked) == 1 or ranked[0][1] - ranked[1][1] >= MARGIN:
                    return Resolution(ranked[0][0], "fuzzy", float(ranked[0][1]))
                return Resolution(
                    None, "ambiguous", candidates=[p for p, _ in ranked[:3]]
                )

        return Resolution(None, "unmatched")


def check_answer(index: PlayerIndex, valid_keys: set, text: str) -> Result:
    r = index.resolve(text)
    if r.key is None:
        return Result(r.method, r.method, r.score, None, None)
    status = "valid" if r.key in valid_keys else "wrong"
    return Result(status, r.method, r.score, r.key, index.names[r.key])