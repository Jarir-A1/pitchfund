"""Evaluation-lab statistics (NFR4): hand calculations and degenerate input."""

from __future__ import annotations

import math

import pytest

from app.evaluation import stats


def test_weighted_kappa_matches_hand_calculation() -> None:
    # Observed disagreement 0.1 (two adjacent pairs x 1/4 / 5), expected 0.28 -> 1 - 0.1/0.28 = 9/14.
    a, b = [1, 2, 3, 1, 2], [1, 2, 2, 1, 3]
    assert stats.weighted_kappa(a, b, categories=[1, 2, 3]).value == pytest.approx(9 / 14)
    assert stats.weighted_kappa(a, b, categories=[1, 2, 3]).n == 5


def test_weighted_kappa_degenerate_inputs() -> None:
    assert stats.weighted_kappa([1, 2], [1, 2], categories=[1, 2]).value == pytest.approx(1.0)
    assert stats.weighted_kappa([2, 2, 2], [2, 2, 2], categories=[1, 2, 3]).value is None  # a single band used
    assert stats.weighted_kappa([1], [1], categories=[1, 2]).note
    assert stats.weighted_kappa([1, 2], [1], categories=[1, 2]).note
    assert stats.weighted_kappa([1, 5], [1, 2], categories=[1, 2, 3]).note
    assert stats.weighted_kappa([0, 0], [0, 0], categories=[0]).value is None


@pytest.mark.parametrize(
    ("kappa", "label"),
    [(-0.1, "poor"), (0.1, "slight"), (0.3, "fair"), (0.5, "moderate"), (0.7, "substantial"), (0.9, "almost perfect"), (None, "not available")],
)
def test_landis_koch_labels(kappa: float | None, label: str) -> None:
    assert stats.landis_koch(kappa) == label


def test_ranks_average_ties() -> None:
    assert stats.rank([10, 20, 20, 30]) == [1.0, 2.5, 2.5, 4.0]


def test_spearman_hand_calculation() -> None:
    # One swapped pair among four: d^2 sum = 2 -> rho = 1 - 6*2 / (4*15) = 0.8.
    assert stats.spearman([1, 2, 3, 4], [1, 3, 2, 4]).value == pytest.approx(0.8)
    assert stats.spearman([1, 2, 3], [3, 2, 1]).value == pytest.approx(-1.0)
    assert stats.spearman([1, 2, 3, 4], [1, 2, 3, 4]).value == pytest.approx(1.0)


def test_spearman_degenerate_inputs() -> None:
    assert stats.spearman([1, 2, 3], [4, 4, 4]).value is None  # no ranking on one side
    assert stats.spearman([1, 2], [1, 2]).note  # too few proposals
    assert stats.spearman([1, 2], [1, 2, 3]).note
    assert stats.spearman([1, None, 3, 4], [1, 5, 3, 4]).n == 3  # an incomplete pair is dropped


def test_band_check() -> None:
    assert not stats.exceeds_one_band([15, 18, 20], band_width=5)
    assert stats.exceeds_one_band([14, 21, None], band_width=5)
    assert not stats.exceeds_one_band([20], band_width=5)
    assert not stats.exceeds_one_band([10, 20], band_width=float("nan"))


def test_no_function_returns_nan() -> None:
    results = [
        stats.weighted_kappa([1, 1], [1, 1], categories=[1, 2]).value,
        stats.spearman([1, 1, 1], [1, 2, 3]).value,
    ]
    assert not any(isinstance(value, float) and math.isnan(value) for value in results)
