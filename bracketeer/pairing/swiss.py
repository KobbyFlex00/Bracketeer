import random
from collections import Counter

MAX_SEARCH_NODES = 200_000


def pick_bye(ranked_ids: list, had_bye: set):
    """Lowest-ranked player who has not had a bye yet (or the lowest-ranked overall)."""
    for pid in reversed(ranked_ids):
        if pid not in had_bye:
            return pid
    return ranked_ids[-1]


def swiss_pairs(ranked_ids: list, played: Counter, had_bye: set) -> list[tuple]:
    """Swiss pairing on a ranked list (best first).

    Pairs top-down with each player's nearest-ranked unplayed opponent, backtracking when a
    choice leaves the rest unpairable. Only if no repeat-free pairing exists does it fall back
    to a greedy pairing that picks the least-played opponent.
    """
    ids = list(ranked_ids)
    if len(ids) % 2:
        # Bye candidates in order of preference: lowest-ranked without a bye first, then everyone else from the
        # bottom. Take the first one that leaves the rest pairable without a rematch.
        candidates = [p for p in reversed(ids) if p not in had_bye] + [p for p in reversed(ids) if p in had_bye]
        for bye in candidates:
            rest = [p for p in ids if p != bye]
            found = _repeat_free(rest, played)
            if found is not None:
                return found + [(bye, None)]
        bye = candidates[0]
        return _least_repeats([p for p in ids if p != bye], played) + [(bye, None)]
    if not ids:
        return []
    found = _repeat_free(ids, played)
    return found if found is not None else _least_repeats(ids, played)


def _repeat_free(ids: list, played: Counter):
    """Top-down pairing with each player's nearest-ranked unplayed opponent, backtracking; None if none found."""

    def met(a, b):
        return played.get(frozenset((a, b)), 0)

    nodes = 0

    def solve(remaining):
        nonlocal nodes
        if not remaining:
            return []
        nodes += 1
        if nodes > MAX_SEARCH_NODES:
            return None
        head, rest = remaining[0], remaining[1:]
        for i, opp in enumerate(rest):
            if met(head, opp):
                continue
            tail = solve(rest[:i] + rest[i + 1:])
            if tail is not None:
                return [(head, opp)] + tail
        return None

    return solve(ids)


def _least_repeats(ids: list, played: Counter) -> list[tuple]:
    """Greedy fallback when no repeat-free pairing exists: each player takes the least-played nearest opponent."""
    found, pool = [], list(ids)
    while pool:
        head = pool.pop(0)
        opp = min(pool, key=lambda o: (played.get(frozenset((head, o)), 0), pool.index(o)))
        pool.remove(opp)
        found.append((head, opp))
    return found


def random_pairs(ids: list, played: Counter, had_bye: set, rng=None) -> list[tuple]:
    """Random pairing with no repeats while that is possible; the bye goes to a random player who hasn't had one."""
    order = list(ids)
    (rng or random.SystemRandom()).shuffle(order)
    return swiss_pairs(order, played, had_bye)


def koh_pairs(ranked_ids: list) -> list[tuple]:
    """King of the Hill: 1v2, 3v4 ... regardless of history; bottom player gets the bye."""
    ids = list(ranked_ids)
    pairs = []
    if len(ids) % 2:
        pairs.append((ids.pop(), None))
    return [(ids[i], ids[i + 1]) for i in range(0, len(ids), 2)] + pairs
