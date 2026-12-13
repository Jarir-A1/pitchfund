"""The statistics behind the evaluation lab (IR 3.8; NFR4).

Three measures, each written out in full so every number on the lab screen can be checked
by hand:

    exceeds_one_band   consistency: did repeated scores for one item move by more than one
                       rubric band (NFR4)?
    weighted_kappa     agreement between the lecturer and the AI on ordered rubric bands
                       (Cohen 1968), with landis_koch() giving it a plain-English label
    spearman           do the lecturer and the AI rank the proposals in the same order?

Degenerate input never raises and never produces NaN: too few items, a single category or
no variance return `value=None` with a `note` saying why, because the lab must still render
a page for a campaign with one team or identical scores.
"""

from __future__ import annotations

import math
from collections.abc import Hashable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class StatResult:
    """A statistic, how many items it was computed on, and why it is missing if it is."""

    value: float | None
    n: int = 0
    note: str | None = None


def _finite(value: Any) -> bool:
    if value is None or isinstance(value, bool):
        return False
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _clean(values: Iterable[Any]) -> list[float]:
    """Numeric values only (None / NaN / text dropped)."""
    return [float(v) for v in values if _finite(v)]


# =============================================================================
# Consistency
# =============================================================================
def exceeds_one_band(scores: Iterable[Any], band_width: float) -> bool:
    """NFR4: True when repeated scores for the same item spread by MORE than one level
    band (max - min > band_width). Missing scores (escalated tasks) are ignored, and
    fewer than two scores can never disagree."""
    data = _clean(scores)
    if len(data) < 2 or not _finite(band_width):
        return False
    return max(data) - min(data) > float(band_width) + 1e-9


# =============================================================================
# Agreement
# =============================================================================
def weighted_kappa(a: Sequence[Hashable], b: Sequence[Hashable], categories: Sequence[Hashable]) -> StatResult:
    """Cohen's quadratic-weighted kappa for two markers rating the same items on ordered
    categories (here: rubric bands 0, 1, 2, ...).

        kappa = 1 - sum(w * observed) / sum(w * expected),   w_ij = ((i - j) / (c - 1))^2

    1 means perfect agreement, 0 means no better than chance. Quadratic weights count a
    two-band disagreement four times as much as a one-band one."""
    if len(a) != len(b):
        return StatResult(None, 0, f"The two lists have different lengths ({len(a)} and {len(b)}).")
    pairs = [(x, y) for x, y in zip(a, b, strict=True) if x is not None and y is not None]
    n = len(pairs)
    if n < 2:
        return StatResult(None, n, "At least two marked items are needed.")
    index = {category: i for i, category in enumerate(categories)}
    if any(x not in index or y not in index for x, y in pairs):
        return StatResult(None, n, "A rating is not one of the rubric bands.")
    c = len(categories)
    if c < 2:
        return StatResult(None, n, "At least two rubric bands are needed.")

    observed = [[0.0] * c for _ in range(c)]
    for x, y in pairs:
        observed[index[x]][index[y]] += 1 / n
    row = [sum(observed[i]) for i in range(c)]
    col = [sum(observed[i][j] for i in range(c)) for j in range(c)]

    def weight(i: int, j: int) -> float:
        return ((i - j) / (c - 1)) ** 2

    disagreement = sum(weight(i, j) * observed[i][j] for i in range(c) for j in range(c))
    expected = sum(weight(i, j) * row[i] * col[j] for i in range(c) for j in range(c))
    if expected == 0:
        return StatResult(None, n, "Both markers used a single band, so agreement beyond chance cannot be measured.")
    return StatResult(1 - disagreement / expected, n)


def landis_koch(kappa: float | None) -> str:
    """Landis & Koch (1977): the usual words for a kappa value."""
    if not _finite(kappa):
        return "not available"
    value = float(kappa)  # type: ignore[arg-type]
    if value < 0:
        return "poor"
    for limit, label in ((0.20, "slight"), (0.40, "fair"), (0.60, "moderate"), (0.80, "substantial")):
        if value <= limit:
            return label
    return "almost perfect"


def rank(values: Sequence[float]) -> list[float]:
    """Average ranks (1-based); tied values share the mean of their positions."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for position in range(i, j + 1):
            ranks[order[position]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def spearman(x: Sequence[Any], y: Sequence[Any]) -> StatResult:
    """Spearman's rho: the Pearson correlation of the two lists' ranks (ties averaged).
    1 means both put the proposals in exactly the same order."""
    if len(x) != len(y):
        return StatResult(None, 0, f"The two lists have different lengths ({len(x)} and {len(y)}).")
    kept = [(float(a), float(b)) for a, b in zip(x, y, strict=True) if _finite(a) and _finite(b)]
    n = len(kept)
    if n < 3:
        return StatResult(None, n, "A ranking needs at least three proposals.")
    rx, ry = rank([a for a, _ in kept]), rank([b for _, b in kept])
    mx, my = sum(rx) / n, sum(ry) / n
    sxx = sum((v - mx) ** 2 for v in rx)
    syy = sum((v - my) ** 2 for v in ry)
    if sxx == 0 or syy == 0:
        return StatResult(None, n, "All proposals got the same total from one marker, so there is no ranking to compare.")
    sxy = sum((a - mx) * (b - my) for a, b in zip(rx, ry, strict=True))
    return StatResult(max(-1.0, min(1.0, sxy / math.sqrt(sxx * syy))), n)


__all__ = ["StatResult", "exceeds_one_band", "landis_koch", "rank", "spearman", "weighted_kappa"]
