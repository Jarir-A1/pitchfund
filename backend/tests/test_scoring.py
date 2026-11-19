"""Module H: composite scoring rules (SPEC 4.10; FR25, FR26, FR30) as pure unit tests."""

from __future__ import annotations

import pytest

from app.services.awards import context_snippet
from app.services.judge import criterion_order, submission_order
from app.services.scoring import (
    CriterionMark,
    TeamInput,
    carry_over_awards,
    compute_standings,
    effective_score,
    final_ranking,
    min_max,
    round_half_up,
    rubric_score,
)


def by_code(standings):
    return {s.code: s for s in standings}


# --------------------------------------------------------------------------- effective score (FR30)
def test_latest_override_wins_over_the_judge_score():
    assert effective_score("verified", 12, [15, 18]) == 18.0


def test_verified_score_counts_without_override():
    assert effective_score("verified", 12.5) == 12.5


def test_escalated_without_override_is_missing():
    assert effective_score("escalated", None) is None
    assert effective_score("escalated", None, [7]) == 7.0


# --------------------------------------------------------------------------- R (0-100)
def test_rubric_score_is_the_weighted_share_of_the_maximum():
    marks = [CriterionMark(0.5, 25, 20), CriterionMark(0.3, 25, 15), CriterionMark(0.2, 50, 30)]
    # (0.5 * 0.8 + 0.3 * 0.6 + 0.2 * 0.6) / 1.0 * 100
    assert rubric_score(marks) == 70.0


def test_rubric_score_is_none_when_a_criterion_is_missing():
    assert rubric_score([CriterionMark(0.5, 10, 10), CriterionMark(0.5, 10, None)]) is None


def test_rounding_is_half_up_like_a_marker():
    assert round_half_up(2.345, 2) == 2.35
    assert round_half_up(0.12345, 4) == 0.1235


# --------------------------------------------------------------------------- min-max
def test_min_max_scales_to_zero_one():
    assert min_max({"a": 40.0, "b": 60.0, "c": 80.0}) == {"a": 0.0, "b": 0.5, "c": 1.0}


@pytest.mark.parametrize(("shared", "expected"), [(55.0, 1.0), (0.0, 0.0)])
def test_min_max_all_equal(shared, expected):
    assert min_max({"a": shared, "b": shared}) == {"a": expected, "b": expected}


# --------------------------------------------------------------------------- graded mode
def test_graded_composite_ranks_and_awards():
    teams = [TeamInput("a", "T01", 80.0, 100), TeamInput("b", "T02", 60.0, 500), TeamInput("c", "T03", 40.0, 0)]
    s = by_code(compute_standings(teams, mode="graded", rubric_weight=0.9, funding_weight=0.1))
    assert (s["T01"].r_norm, s["T01"].f_norm, s["T01"].composite) == (1.0, 0.2, 0.92)
    assert (s["T02"].composite, s["T03"].composite) == (0.55, 0.0)
    assert [(s[c].rank, s[c].award) for c in ("T01", "T02", "T03")] == [(1, "1st"), (2, "2nd"), (3, "3rd")]
    assert all(st.funding_prize_rank is None for st in s.values())


def test_graded_ties_break_on_r_then_f_then_code():
    # Equal composite (0.5 each): the higher rubric score ranks first.
    s = by_code(compute_standings(
        [TeamInput("x", "T02", 80.0, 0), TeamInput("y", "T01", 60.0, 100)], mode="graded", rubric_weight=0.5, funding_weight=0.5
    ))
    assert s["T01"].composite == s["T02"].composite == 0.5
    assert (s["T02"].rank, s["T01"].rank) == (1, 2)
    # Everything equal: the team code decides.
    s = by_code(compute_standings(
        [TeamInput("x", "T02", 70.0, 50), TeamInput("y", "T01", 70.0, 50)], mode="graded", rubric_weight=0.9, funding_weight=0.1
    ))
    assert (s["T01"].rank, s["T02"].rank) == (1, 2)


def test_incomplete_team_is_not_ranked_or_awarded():
    s = by_code(compute_standings(
        [TeamInput("a", "T01", 70.0, 0), TeamInput("b", "T02", None, 300)], mode="graded", rubric_weight=0.9, funding_weight=0.1
    ))
    assert s["T02"].is_complete is False
    assert (s["T02"].rank, s["T02"].award, s["T02"].composite) == (None, None, None)
    assert s["T02"].f_norm == 1.0  # funding is still known
    assert (s["T01"].rank, s["T01"].award) == (1, "1st")


def test_team_without_rubric_marks_gets_no_place():
    s = by_code(compute_standings(
        [TeamInput("a", "T01", 70.0, 0), TeamInput("b", "T02", 0.0, 0)], mode="graded", rubric_weight=0.9, funding_weight=0.1
    ))
    assert (s["T02"].rank, s["T02"].award) == (2, None)


# --------------------------------------------------------------------------- separate prize mode
def test_separate_prize_ranks_by_rubric_and_gives_funding_prize_to_best_funded_unplaced_team():
    teams = [
        TeamInput("a", "T01", 90.0, 50),
        TeamInput("b", "T02", 80.0, 400),
        TeamInput("c", "T03", 70.0, 100),
        TeamInput("d", "T04", 60.0, 300),
    ]
    s = by_code(compute_standings(teams, mode="separate_prize", rubric_weight=0.9, funding_weight=0.1))
    assert [s[c].award for c in ("T01", "T02", "T03")] == ["1st", "2nd", "3rd"]
    assert s["T01"].composite == s["T01"].r_norm == 1.0  # the grade uses the rubric only
    assert [s[c].funding_prize_rank for c in ("T02", "T04", "T03", "T01")] == [1, 2, 3, 4]
    assert s["T04"].award == "funding_prize"  # T02 is best funded but already holds 2nd


# --------------------------------------------------------------------------- lecturer decisions
def test_carry_over_keeps_lecturer_decisions_and_removes_duplicates():
    previous = {
        "a": (None, "1st", False),     # lecturer took 1st away from a
        "b": ("1st", "2nd", False),    # ... and gave it to b
        "c": ("3rd", "3rd", False),    # untouched
    }
    proposed = {"a": "2nd", "b": "3rd", "c": "1st"}  # new AI proposal after an override
    assert carry_over_awards(previous, proposed) == {"a": None, "b": "1st", "c": None}


def test_final_ranking_puts_the_lecturer_places_first():
    rows = [("a", None, 1, "T01"), ("b", "1st", 3, "T02"), ("c", "2nd", 2, "T03"), ("d", None, None, "T04")]
    assert final_ranking(rows) == {"b": 1, "c": 2, "a": 3, "d": 4}


# --------------------------------------------------------------------------- helpers
def test_context_snippet_is_trimmed_to_whole_words():
    text = "alpha " * 40 + "THE QUOTED PASSAGE" + " omega" * 40
    start = text.index("THE")
    end = start + len("THE QUOTED PASSAGE")
    snip = context_snippet(text, start, end, radius=20)
    assert snip.text[snip.quote_start : snip.quote_end] == "THE QUOTED PASSAGE"
    assert text[snip.source_start : snip.source_start + len(snip.text)] == snip.text
    assert snip.text.startswith("alpha") and snip.text.endswith("omega")


def test_random_order_is_reproducible_from_the_seed():
    ids = ["s3", "s1", "s2", "s4"]
    assert submission_order(42, ids) == submission_order(42, list(reversed(ids)))
    assert sorted(submission_order(42, ids)) == sorted(ids)
    assert criterion_order(42, "s1", [1, 2, 3, 4, 5]) == criterion_order(42, "s1", [1, 2, 3, 4, 5])
    orders = {tuple(criterion_order(seed, "s1", list(range(6)))) for seed in range(10)}
    assert len(orders) > 1  # the order really changes between runs
