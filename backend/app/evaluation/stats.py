"""Statistics for the evaluation lab (IR 3.8; NFR4 consistency, NFR5 order effects, FR27).

The lab compares the AI Judge with itself (repeated runs), with re-ordered runs and with
blind human marking. These are the measures it reports:

    weighted_kappa      agreement between two markers on ordinal bands (Cohen 1968)
    icc                 agreement of continuous scores, Shrout & Fleiss (1979) forms
    spearman, pearson   rank / linear association with a two-sided p-value
    mann_whitney        two independent groups (e.g. long vs short proposals)
    cohens_d            size of a difference between two groups
    linear_regression   score against a predictor (e.g. length) with slope p-value
    landis_koch         plain-English label for a kappa (Landis & Koch 1977)
    summarise           n / mean / sd / median / quartiles / min / max
    exceeds_one_band    did repeated scores for one item spread by more than one band?

The formulas are written out (rather than calling a statistics package for the
statistic itself) so each number on the lab screen can be explained and checked by
hand; scipy is used only for the reference distributions behind p-values.

Degenerate input never raises and never produces NaN: fewer than two observations, zero
variance, or unequal lengths return `None` values with a `note` saying why, because the
lab must still render a page for a campaign with one team or identical scores.
"""

from __future__ import annotations

import math
from collections.abc import Hashable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from scipy import stats as _dist

IccKind = Literal["ICC(1,1)", "ICC(2,1)", "ICC(3,1)", "ICC(1,k)", "ICC(2,k)", "ICC(3,k)"]
ICC_KINDS: tuple[str, ...] = ("ICC(1,1)", "ICC(2,1)", "ICC(3,1)", "ICC(1,k)", "ICC(2,k)", "ICC(3,k)")


@dataclass(frozen=True)
class StatResult:
    """A statistic, its two-sided p-value when one applies, and why it is missing if it is.

    Iterating yields (value, p_value), so `rho, p = spearman(x, y)` reads naturally while
    `.note` stays available for the lab screen.
    """

    value: float | None
    p_value: float | None = None
    n: int = 0
    note: str | None = None

    def __iter__(self) -> Iterator[float | None]:
        yield self.value
        yield self.p_value

    def as_dict(self) -> dict[str, Any]:
        return {"value": self.value, "p_value": self.p_value, "n": self.n, "note": self.note}


# =============================================================================
# Helpers
# =============================================================================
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


def _pairs(x: Sequence[Any], y: Sequence[Any]) -> tuple[list[float], list[float]] | str:
    """Complete (x, y) pairs, or a note when the inputs cannot be paired."""
    if len(x) != len(y):
        return f"the two lists have different lengths ({len(x)} and {len(y)})"
    kept = [(float(a), float(b)) for a, b in zip(x, y, strict=True) if _finite(a) and _finite(b)]
    return [a for a, _ in kept], [b for _, b in kept]


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)


def _sum_sq(values: Sequence[float]) -> float:
    centre = _mean(values)
    return sum((v - centre) ** 2 for v in values)


def _clamp(value: float, low: float = -1.0, high: float = 1.0) -> float:
    """Remove floating-point overshoot (r = 1.0000000000000002)."""
    return max(low, min(high, value))


def rank(values: Sequence[float]) -> list[float]:
    """Average ranks (1-based); tied values share the mean of their positions."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        average = (i + j) / 2 + 1
        for position in range(i, j + 1):
            ranks[order[position]] = average
        i = j + 1
    return ranks


def _r_and_p(x: Sequence[float], y: Sequence[float]) -> StatResult:
    """Pearson's r with the two-sided t-test p-value (df = n - 2)."""
    n = len(x)
    if n < 2:
        return StatResult(None, None, n, "At least two paired values are needed.")
    sxx, syy = _sum_sq(x), _sum_sq(y)
    if sxx == 0 or syy == 0:
        return StatResult(None, None, n, "One of the two variables does not vary, so a correlation cannot be computed.")
    mx, my = _mean(x), _mean(y)
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y, strict=True))
    r = _clamp(sxy / math.sqrt(sxx * syy))
    if n < 3:
        return StatResult(r, None, n, "A p-value needs at least three data points.")
    if abs(r) == 1.0:
        return StatResult(r, 0.0, n)
    t = r * math.sqrt((n - 2) / (1 - r * r))
    return StatResult(r, float(2 * _dist.t.sf(abs(t), n - 2)), n)


# =============================================================================
# Agreement
# =============================================================================
def weighted_kappa(
    a: Sequence[Hashable],
    b: Sequence[Hashable],
    categories: Sequence[Hashable] | None = None,
    weights: Literal["quadratic", "linear"] = "quadratic",
) -> StatResult:
    """Cohen's weighted kappa for two markers rating the same items on ordered categories.

    kappa_w = 1 - sum(w * observed) / sum(w * expected), with disagreement weights
    w_ij = (i - j)^2 / (c - 1)^2 (quadratic) or |i - j| / (c - 1) (linear). `categories`
    gives the order (e.g. ["Poor", "Good", "Excellent"]); by default the sorted values.
    """
    if weights not in ("quadratic", "linear"):
        return StatResult(None, None, 0, f"unknown weighting '{weights}' (use quadratic or linear)")
    if len(a) != len(b):
        return StatResult(None, None, 0, f"the two lists have different lengths ({len(a)} and {len(b)})")
    pairs = [(x, y) for x, y in zip(a, b, strict=True) if x is not None and y is not None]
    n = len(pairs)
    if n < 2:
        return StatResult(None, None, n, "At least two rated items are needed.")
    if categories is None:
        try:
            categories = sorted({x for pair in pairs for x in pair})  # type: ignore[type-var]
        except TypeError:
            return StatResult(None, None, n, "the ratings cannot be ordered; pass categories in order")
    index = {category: i for i, category in enumerate(categories)}
    unknown = [x for pair in pairs for x in pair if x not in index]
    if unknown:
        return StatResult(None, None, n, f"rating {unknown[0]!r} is not one of the categories")
    c = len(categories)
    if c < 2:
        return StatResult(None, None, n, "At least two rating categories are needed.")

    observed = [[0.0] * c for _ in range(c)]
    for x, y in pairs:
        observed[index[x]][index[y]] += 1 / n
    row = [sum(observed[i]) for i in range(c)]
    col = [sum(observed[i][j] for i in range(c)) for j in range(c)]

    def weight(i: int, j: int) -> float:
        d = abs(i - j) / (c - 1)
        return d * d if weights == "quadratic" else d

    disagreement = sum(weight(i, j) * observed[i][j] for i in range(c) for j in range(c))
    expected = sum(weight(i, j) * row[i] * col[j] for i in range(c) for j in range(c))
    if expected == 0:
        return StatResult(None, None, n, "Both markers used a single category, so agreement beyond chance cannot be measured.")
    return StatResult(1 - disagreement / expected, None, n)


def icc(matrix: Sequence[Sequence[Any]], kind: str = "ICC(2,1)") -> StatResult:
    """Intraclass correlation, Shrout & Fleiss (1979), for n targets x k judges.

    Rows are targets (e.g. submissions), columns are judges or repeated runs. Rows with a
    missing value are left out (the note says how many). Mean squares:
        BMS between targets, WMS within targets, JMS between judges, EMS residual.
    ICC(1,1) = (BMS-WMS) / (BMS+(k-1)WMS)                  one-way random
    ICC(2,1) = (BMS-EMS) / (BMS+(k-1)EMS+k(JMS-EMS)/n)     two-way random, absolute agreement
    ICC(3,1) = (BMS-EMS) / (BMS+(k-1)EMS)                  two-way mixed, consistency
    ICC(1,k) = (BMS-WMS) / BMS
    ICC(2,k) = (BMS-EMS) / (BMS+(JMS-EMS)/n)               the ",k" forms: reliability of
    ICC(3,k) = (BMS-EMS) / BMS                              the mean of the k judges
    """
    if kind not in ICC_KINDS:
        return StatResult(None, None, 0, f"unknown ICC form '{kind}' (use one of {', '.join(ICC_KINDS)})")
    rows = [list(row) for row in matrix]
    if not rows:
        return StatResult(None, None, 0, "No ratings yet.")
    k = len(rows[0])
    if any(len(row) != k for row in rows):
        return StatResult(None, None, 0, "Every proposal needs the same number of scores.")
    complete = [[float(v) for v in row] for row in rows if all(_finite(v) for v in row)]
    dropped = len(rows) - len(complete)
    note = f"{dropped} target(s) with a missing rating were left out" if dropped else None
    n = len(complete)
    if n < 2 or k < 2:
        return StatResult(None, None, n, "At least two proposals, each scored at least twice, are needed.")

    grand = sum(map(sum, complete)) / (n * k)
    row_means = [sum(row) / k for row in complete]
    col_means = [sum(row[j] for row in complete) / n for j in range(k)]
    ss_total = sum((v - grand) ** 2 for row in complete for v in row)
    ss_rows = k * sum((m - grand) ** 2 for m in row_means)
    ss_cols = n * sum((m - grand) ** 2 for m in col_means)
    bms = ss_rows / (n - 1)
    wms = (ss_total - ss_rows) / (n * (k - 1))
    jms = ss_cols / (k - 1)
    ems = (ss_total - ss_rows - ss_cols) / ((n - 1) * (k - 1))

    numerator_w, numerator_e = bms - wms, bms - ems
    denominators = {
        "ICC(1,1)": (numerator_w, bms + (k - 1) * wms),
        "ICC(2,1)": (numerator_e, bms + (k - 1) * ems + k * (jms - ems) / n),
        "ICC(3,1)": (numerator_e, bms + (k - 1) * ems),
        "ICC(1,k)": (numerator_w, bms),
        "ICC(2,k)": (numerator_e, bms + (jms - ems) / n),
        "ICC(3,k)": (numerator_e, bms),
    }
    numerator, denominator = denominators[kind]
    if denominator == 0 or ss_total == 0:
        return StatResult(None, None, n, "The scores do not vary, so reliability cannot be computed.")
    return StatResult(numerator / denominator, None, n, note)


def landis_koch(kappa: float | None) -> str:
    """Landis & Koch (1977) benchmark for a kappa (also used as a rough guide for ICC)."""
    if not _finite(kappa):
        return "not available"
    value = float(kappa)  # type: ignore[arg-type]
    if value < 0:
        return "poor"
    for limit, label in ((0.20, "slight"), (0.40, "fair"), (0.60, "moderate"), (0.80, "substantial")):
        if value <= limit:
            return label
    return "almost perfect"


# =============================================================================
# Association and group differences
# =============================================================================
def pearson(x: Sequence[Any], y: Sequence[Any]) -> StatResult:
    """Pearson's r and its two-sided p-value (t-test, df = n - 2)."""
    pairs = _pairs(x, y)
    if isinstance(pairs, str):
        return StatResult(None, None, 0, pairs)
    return _r_and_p(*pairs)


def spearman(x: Sequence[Any], y: Sequence[Any]) -> StatResult:
    """Spearman's rho (Pearson's r of average ranks, so ties are handled) and its
    two-sided p-value from the t approximation - the same method scipy uses."""
    pairs = _pairs(x, y)
    if isinstance(pairs, str):
        return StatResult(None, None, 0, pairs)
    xs, ys = pairs
    return _r_and_p(rank(xs), rank(ys))


def mann_whitney(x: Sequence[Any], y: Sequence[Any]) -> StatResult:
    """Mann-Whitney U for x versus y with a two-sided p-value.

    U = R_x - n_x(n_x + 1)/2, where R_x is the sum of x's ranks in the pooled sample.
    The p-value uses the normal approximation with tie and continuity corrections
    (scipy's method="asymptotic"), which is reliable for the group sizes of a cohort.
    """
    xs, ys = _clean(x), _clean(y)
    n1, n2 = len(xs), len(ys)
    if n1 == 0 or n2 == 0:
        return StatResult(None, None, n1 + n2, "Each group needs at least one value.")
    pooled = xs + ys
    ranks = rank(pooled)
    u = sum(ranks[:n1]) - n1 * (n1 + 1) / 2
    n = n1 + n2
    counts: dict[float, int] = {}
    for value in pooled:
        counts[value] = counts.get(value, 0) + 1
    tie_term = sum(t**3 - t for t in counts.values())
    variance = n1 * n2 / 12 * ((n + 1) - tie_term / (n * (n - 1))) if n > 1 else 0.0
    if variance <= 0:
        return StatResult(u, None, n, "every value is the same, so the groups cannot differ")
    z = (abs(u - n1 * n2 / 2) - 0.5) / math.sqrt(variance)
    p = min(1.0, float(2 * _dist.norm.sf(max(z, 0.0))))
    return StatResult(u, p, n)


def cohens_d(x: Sequence[Any], y: Sequence[Any]) -> StatResult:
    """Cohen's d = (mean_x - mean_y) / pooled standard deviation."""
    xs, ys = _clean(x), _clean(y)
    n1, n2 = len(xs), len(ys)
    if n1 < 2 or n2 < 2:
        return StatResult(None, None, n1 + n2, "Each group needs at least two values.")
    pooled = math.sqrt((_sum_sq(xs) + _sum_sq(ys)) / (n1 + n2 - 2))
    if pooled == 0:
        return StatResult(None, None, n1 + n2, "Neither group varies, so the effect size cannot be computed.")
    return StatResult((_mean(xs) - _mean(ys)) / pooled, None, n1 + n2)


def linear_regression(x: Sequence[Any], y: Sequence[Any]) -> dict[str, Any]:
    """Least-squares line y = intercept + slope * x.

    Returns {slope, intercept, r, r_squared, p, n, note}; p tests slope = 0 (two-sided,
    df = n - 2), which is the same test as Pearson's r.
    """
    empty: dict[str, Any] = {"slope": None, "intercept": None, "r": None, "r_squared": None, "p": None, "n": 0}
    pairs = _pairs(x, y)
    if isinstance(pairs, str):
        return {**empty, "note": pairs}
    xs, ys = pairs
    n = len(xs)
    if n < 2:
        return {**empty, "n": n, "note": "At least two data points are needed."}
    sxx = _sum_sq(xs)
    if sxx == 0:
        return {**empty, "n": n, "note": "Length does not vary, so no trend line can be fitted."}
    mx, my = _mean(xs), _mean(ys)
    slope = sum((a - mx) * (b - my) for a, b in zip(xs, ys, strict=True)) / sxx
    intercept = my - slope * mx
    corr = _r_and_p(xs, ys)
    if corr.value is None:  # y does not vary: a flat line fits perfectly, r is undefined
        return {"slope": slope, "intercept": intercept, "r": None, "r_squared": None, "p": None, "n": n, "note": corr.note}
    return {
        "slope": slope,
        "intercept": intercept,
        "r": corr.value,
        "r_squared": corr.value**2,
        "p": corr.p_value,
        "n": n,
        "note": corr.note,
    }


# =============================================================================
# Descriptives and the NFR4 band check
# =============================================================================
def _quantile(sorted_values: Sequence[float], q: float) -> float:
    """Linear interpolation between closest ranks (numpy's default method)."""
    position = (len(sorted_values) - 1) * q
    low = math.floor(position)
    high = min(low + 1, len(sorted_values) - 1)
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (position - low)


def summarise(values: Iterable[Any]) -> dict[str, Any]:
    """n, mean, sample sd, min, q1, median, q3, max of the numeric values (None ignored)."""
    data = sorted(_clean(values))
    n = len(data)
    if n == 0:
        keys = ("mean", "sd", "min", "q1", "median", "q3", "max")
        return {"n": 0, **dict.fromkeys(keys), "note": "No values yet."}
    return {
        "n": n,
        "mean": _mean(data),
        "sd": math.sqrt(_sum_sq(data) / (n - 1)) if n > 1 else None,
        "min": data[0],
        "q1": _quantile(data, 0.25),
        "median": _quantile(data, 0.5),
        "q3": _quantile(data, 0.75),
        "max": data[-1],
        "note": None if n > 1 else "A standard deviation needs at least two values.",
    }


def exceeds_one_band(scores: Iterable[Any], band_width: float) -> bool:
    """NFR4: True when repeated scores for the same item spread by MORE than one level
    band (max - min > band_width). Missing scores (escalated tasks) are ignored, and
    fewer than two scores can never disagree."""
    data = _clean(scores)
    if len(data) < 2 or not _finite(band_width):
        return False
    return max(data) - min(data) > float(band_width) + 1e-9


__all__ = [
    "ICC_KINDS",
    "StatResult",
    "cohens_d",
    "exceeds_one_band",
    "icc",
    "landis_koch",
    "linear_regression",
    "mann_whitney",
    "pearson",
    "rank",
    "spearman",
    "summarise",
    "weighted_kappa",
]
