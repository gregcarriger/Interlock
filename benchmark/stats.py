"""Counts with 95% intervals. Repeats of one case are not independent, so whole cases are resampled."""

from __future__ import annotations

import random
from dataclasses import dataclass
from math import comb, sqrt
from typing import Dict, Hashable, List, Tuple

RESAMPLES, SEED = 10_000, 20261229


@dataclass(frozen=True)
class Rate:
    hits: int
    total: int
    low: float
    high: float

    def __str__(self) -> str:
        share = f"{100 * self.hits / self.total:.0f}%"
        return f"{share} ({self.hits} of {self.total}; {100 * self.low:.0f} to {100 * self.high:.0f}%)"


@dataclass(frozen=True)
class Gap:
    value: float
    low: float
    high: float
    changed: int  # cases that came out differently
    cases: int
    p: float  # exact two-sided sign test on those cases

    def __str__(self) -> str:
        return f"{self._size()}; {self.changed} of {self.cases} cases differ, sign test p = {self.p:.3g}"

    def _size(self) -> str:
        if self.low == self.high:  # resampling cannot vary, which is not the same as being certain
            return f"{100 * self.value:+.0f} points (the same in every case, so no interval)"
        return f"{100 * self.value:+.0f} points ({100 * self.low:+.0f} to {100 * self.high:+.0f})"


def wilson(hits: int, total: int, z: float = 1.959964) -> Tuple[float, float]:
    p, spread = hits / total, z * z / total
    middle, half = p + spread / 2, z * sqrt(p * (1 - p) / total + spread / (4 * total))
    return max(0.0, (middle - half) / (1 + spread)), min(1.0, (middle + half) / (1 + spread))


def _middle_95(values: List[float]) -> Tuple[float, float]:
    values.sort()
    return values[int(0.025 * len(values))], values[int(0.975 * len(values)) - 1]


def rate(outcomes: Dict[Hashable, List[int]]) -> Rate:
    """outcomes: for each case, one 0 or 1 per repeat."""
    groups = [(sum(o), len(o)) for _, o in sorted(outcomes.items()) if o]  # sorted: the same draw every time
    hits, total = sum(h for h, _ in groups), sum(n for _, n in groups)
    if not total:
        raise ValueError("no runs to count")
    if hits in (0, total):  # every resample would be the same, which would claim certainty
        return Rate(hits, total, *wilson(hits and len(groups), len(groups)))
    rng, found = random.Random(SEED), []
    for _ in range(RESAMPLES):
        sample = rng.choices(groups, k=len(groups))
        found.append(sum(h for h, _ in sample) / sum(n for _, n in sample))
    return Rate(hits, total, *_middle_95(found))


def difference(first: Dict[Hashable, List[int]], second: Dict[Hashable, List[int]]) -> Gap:
    """first minus second, on the same cases."""
    if set(first) != set(second) or not all(first.values()) or not all(second.values()):
        raise ValueError("a difference needs the same cases on both sides")
    pairs = [(sum(first[c]) / len(first[c]), sum(second[c]) / len(second[c])) for c in sorted(first)]
    gaps = [a - b for a, b in pairs]
    rng = random.Random(SEED)
    low, high = _middle_95([sum(rng.choices(gaps, k=len(gaps))) / len(gaps) for _ in range(RESAMPLES)])
    up, down = sum(g > 0 for g in gaps), sum(g < 0 for g in gaps)
    n = up + down
    # The resampled interval looks too sure when only a few cases differ. This test does not.
    p = min(1.0, 2 * sum(comb(n, k) for k in range(min(up, down) + 1)) / 2 ** n)
    return Gap(sum(gaps) / len(gaps), low, high, n, len(gaps), p)
