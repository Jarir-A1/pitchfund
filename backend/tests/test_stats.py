"""Evaluation-lab statistics (NFR4, NFR5): published examples, hand calculations and scipy."""

from __future__ import annotations

import math

import pytest
from scipy import stats as sp

from app.evaluation import stats

# Shrout & Fleiss (1979), Table 2: six targets rated by four judges.
SHROUT_FLEISS = [
    [9, 2, 5, 8],
    [6, 1, 3, 2],
    [8, 4, 6, 8],
    [7, 1, 2, 6],
    [10, 5, 6, 9],
    [6, 2, 4, 7],
]


@pytest.mark.parametrize(
    ("kind", "expected"),
    [("ICC(1,1)", 0.17), ("ICC(2,1)", 0.29), ("ICC(3,1)", 0.71), ("ICC(1,k)", 0.44), ("ICC(2,k)", 0.62), ("ICC(3,k)", 0.91)],
)
def test_icc_matches_shrout_and_fleiss(kind: str, expected: float) -> None:
    result = stats.icc(SHROUT_FLEISS, kind)
    assert round(result.value, 2) == expected
    assert result.n == 6 and result.note is None


def test_icc_degenerate_inputs_return_none_with_note() -> None:
    assert stats.icc([[3, 3], [3, 3]], "ICC(2,1)").value is None  # no variance
    assert stats.icc([[1, 2]], "ICC(2,1)").note  # one target
    assert stats.icc([[1, 2], [3]], "ICC(2,1)").note  # ragged
    assert stats.icc(SHROUT_FLEISS, "ICC(9,9)").value is None  # unknown form
    partial = stats.icc([*SHROUT_FLEISS, [1, None, 2, 3]], "ICC(3,1)")
    assert round(partial.value, 2) == 0.71 and "1 target" in partial.note


def test_weighted_kappa_matches_hand_calculation() -> None:
    # Observed disagreement 0.1 (two adjacent pairs x 1/4 / 5), expected 0.28 -> 1 - 0.1/0.28 = 9/14.
    a, b = [1, 2, 3, 1, 2], [1, 2, 2, 1, 3]
    assert stats.weighted_kappa(a, b).value == pytest.approx(9 / 14)
    assert stats.weighted_kappa(a, b, weights="linear").value == pytest.approx(0.5)
    labels = ["Poor", "Good", "Excellent"]
    as_labels = stats.weighted_kappa([labels[i - 1] for i in a], [labels[i - 1] for i in b], categories=labels)
    assert as_labels.value == pytest.approx(9 / 14)


def test_weighted_kappa_degenerate_inputs() -> None:
    assert stats.weighted_kappa([1, 2], [1, 2]).value == pytest.approx(1.0)
    assert stats.weighted_kappa([2, 2, 2], [2, 2, 2]).value is None  # a single category: undefined
    assert stats.weighted_kappa([1], [1]).note
    assert stats.weighted_kappa([1, 2], [1]).note
    assert stats.weighted_kappa([1, 5], [1, 2], categories=[1, 2, 3]).note


@pytest.mark.parametrize(
    ("x", "y"),
    [
        ([1, 2, 3, 4, 5, 6, 7, 8], [2, 1, 4, 3, 7, 8, 6, 5]),
        ([10, 20, 20, 30, 40, 40, 50], [3, 1, 2, 2, 5, 4, 4]),  # ties
    ],
)
def test_spearman_and_pearson_match_scipy(x: list[float], y: list[float]) -> None:
    rho, p = stats.spearman(x, y)
    reference = sp.spearmanr(x, y)
    assert rho == pytest.approx(reference.statistic) and p == pytest.approx(reference.pvalue)
    r, p = stats.pearson(x, y)
    reference = sp.pearsonr(x, y)
    assert r == pytest.approx(reference.statistic) and p == pytest.approx(reference.pvalue)


def test_correlation_degenerate_inputs() -> None:
    assert tuple(stats.spearman([1, 2, 3], [4, 4, 4]))[0] is None
    assert stats.pearson([1], [2]).note
    assert stats.spearman([1, 2], [1, 2, 3]).note
    assert stats.pearson([1, 2, 3], [1, 2, 3]).p_value == 0.0


def test_mann_whitney_matches_scipy_asymptotic() -> None:
    x, y = [12, 15, 15, 18, 20, 22, 25], [10, 11, 13, 15, 16, 17]
    u, p = stats.mann_whitney(x, y)
    reference = sp.mannwhitneyu(x, y, alternative="two-sided", method="asymptotic")
    assert u == pytest.approx(reference.statistic) and p == pytest.approx(reference.pvalue)
    assert stats.mann_whitney([3, 3], [3, 3]).p_value is None
    assert stats.mann_whitney([], [1]).value is None


def test_cohens_d_hand_calculation() -> None:
    # means 5 and 3, both sample variances 2.5 -> pooled sd sqrt(2.5)
    assert stats.cohens_d([3, 4, 5, 6, 7], [1, 2, 3, 4, 5]).value == pytest.approx(2 / math.sqrt(2.5))
    assert stats.cohens_d([1, 1], [1, 1]).value is None
    assert stats.cohens_d([1], [2, 3]).note


def test_linear_regression_matches_scipy() -> None:
    x, y = [1500, 1800, 2200, 2600, 3000, 3400], [14, 15, 17, 16, 19, 21]
    fit = stats.linear_regression(x, y)
    reference = sp.linregress(x, y)
    assert fit["slope"] == pytest.approx(reference.slope)
    assert fit["intercept"] == pytest.approx(reference.intercept)
    assert fit["r"] == pytest.approx(reference.rvalue) and fit["p"] == pytest.approx(reference.pvalue)
    assert stats.linear_regression([1, 1, 1], [1, 2, 3])["slope"] is None
    flat = stats.linear_regression([1, 2, 3], [5, 5, 5])
    assert flat["slope"] == 0 and flat["r"] is None and flat["note"]


@pytest.mark.parametrize(
    ("kappa", "label"),
    [(-0.1, "poor"), (0.1, "slight"), (0.3, "fair"), (0.5, "moderate"), (0.7, "substantial"), (0.9, "almost perfect"), (None, "not available")],
)
def test_landis_koch_labels(kappa: float | None, label: str) -> None:
    assert stats.landis_koch(kappa) == label


def test_summarise_and_band_check() -> None:
    summary = stats.summarise([4, 1, 3, 2, None, float("nan")])
    assert summary["n"] == 4 and summary["mean"] == 2.5 and summary["median"] == 2.5
    assert summary["sd"] == pytest.approx(math.sqrt(5 / 3)) and summary["q1"] == 1.75
    assert stats.summarise([])["mean"] is None and stats.summarise([7])["sd"] is None
    assert not stats.exceeds_one_band([15, 18, 20], band_width=5)
    assert stats.exceeds_one_band([14, 21, None], band_width=5)
    assert not stats.exceeds_one_band([20], band_width=5)


def test_no_function_returns_nan() -> None:
    results = [
        stats.icc([[1, 1], [1, 1]], "ICC(1,1)").value,
        stats.weighted_kappa([1, 1], [1, 1]).value,
        *stats.spearman([1, 1, 1], [1, 2, 3]),
        stats.cohens_d([2, 2], [2, 2]).value,
        *stats.linear_regression([], []).values(),
    ]
    assert not any(isinstance(value, float) and math.isnan(value) for value in results)
