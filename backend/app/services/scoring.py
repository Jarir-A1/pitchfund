"""Composite scoring and award proposals (SPEC 4.10; FR25, FR26, FR29, FR30).

Pure functions only - no database, no I/O - so every rule is unit-tested on its own and a
student can re-do the arithmetic by hand from the numbers on the Awards page.

    effective score   latest lecturer override, else the VERIFIED judge score (FR30);
                      an escalated criterion without an override is MISSING
    R (0-100)         sum(w * s / max) / sum(w) * 100           (rubric score, FR25)
    F                 funding signal in V$ (FR15 rules applied by funding.funding_signal)
    R_norm, F_norm    min-max within the campaign; all equal -> 1.0 if > 0 else 0.0
    graded            C = w_r * R_norm + w_f * F_norm, ranked by C (ties: R, F, code) (FR26)
    separate prize    ranked by R_norm; the funding prize goes to the best-funded team (FR26)

Every number is rounded to the precision it is stored and shown with (R 2 dp, norms and C
4 dp) BEFORE it is used for ranking, so the table on screen always explains the order.
"""

from __future__ import annotations

from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.db.enums import ScoreStatus, ScoringMode

PLACE_AWARDS: tuple[str, ...] = ("1st", "2nd", "3rd")
FUNDING_PRIZE = "funding_prize"
AWARD_ORDER: tuple[str, ...] = (*PLACE_AWARDS, FUNDING_PRIZE)


def round_half_up(value: float, places: int) -> float:
    """Round like a marker does (2.345 -> 2.35), not banker's rounding."""
    quantum = Decimal(1).scaleb(-places)
    return float(Decimal(str(value)).quantize(quantum, rounding=ROUND_HALF_UP))


# =============================================================================
# Criterion and rubric scores
# =============================================================================
def effective_score(status: str, ai_score: Any, overrides: Sequence[Any] = ()) -> float | None:
    """The score that counts for one criterion (FR30).

    `overrides` are the lecturer's new scores in chronological order: the newest wins,
    earlier ones stay in the history. Without an override only a VERIFIED judge score
    counts - an escalated criterion has no score until the lecturer marks it."""
    if overrides:
        return float(overrides[-1])
    if status == ScoreStatus.VERIFIED and ai_score is not None:
        return float(ai_score)
    return None


@dataclass(frozen=True)
class CriterionMark:
    weight: float
    max_score: float
    score: float | None  # effective score; None = missing


def rubric_score(marks: Sequence[CriterionMark]) -> float | None:
    """R = sum(w * s / max) / sum(w) * 100, rounded to 2 dp.

    None when any criterion is missing: an incomplete team cannot be ranked fairly and
    blocks publication until the lecturer marks the escalated criterion (SPEC 4.10)."""
    if not marks or any(m.score is None for m in marks):
        return None
    total_weight = sum(m.weight for m in marks)
    # Confirmed rubrics have weights summing to 1 (FR4); equal weights only guard against
    # a division by zero if every weight were 0.
    weights = [m.weight for m in marks] if total_weight > 0 else [1.0] * len(marks)
    total_weight = sum(weights)
    value = sum(w * (m.score or 0.0) / m.max_score for w, m in zip(weights, marks, strict=True))
    return round_half_up(value / total_weight * 100, 2)


def min_max(values: Mapping[Hashable, float]) -> dict[Hashable, float]:
    """Min-max normalisation within one campaign, rounded to 4 dp.

    When every team has the same value there is no spread to normalise: a shared value
    above zero counts fully (1.0); a shared zero means nobody earned anything (0.0)."""
    if not values:
        return {}
    low, high = min(values.values()), max(values.values())
    if high == low:
        return {key: 1.0 if high > 0 else 0.0 for key in values}
    return {key: round_half_up((value - low) / (high - low), 4) for key, value in values.items()}


# =============================================================================
# Standings and proposed awards
# =============================================================================
@dataclass(frozen=True)
class TeamInput:
    team_id: Hashable
    code: str
    rubric_score: float | None  # None = incomplete (a criterion is missing)
    funding: int


@dataclass(frozen=True)
class Standing:
    team_id: Hashable
    code: str
    rubric_score: float | None
    funding: int
    r_norm: float | None
    f_norm: float
    composite: float | None
    rank: int | None
    award: str | None
    funding_prize_rank: int | None

    @property
    def is_complete(self) -> bool:
        return self.rubric_score is not None


def compute_standings(
    teams: Iterable[TeamInput], *, mode: str, rubric_weight: float, funding_weight: float
) -> list[Standing]:
    """Rank the teams and propose awards (FR26). The result is a PROPOSAL: the lecturer
    confirms or changes every award before anything is published (FR29).

    Only complete teams are normalised, ranked and placed; incomplete teams keep their
    funding figures and are ranked once the lecturer has marked their missing criteria."""
    teams = list(teams)
    complete = [t for t in teams if t.rubric_score is not None]
    r_norm = min_max({t.team_id: float(t.rubric_score) for t in complete})  # type: ignore[arg-type]
    f_norm = min_max({t.team_id: float(t.funding) for t in teams})

    composite: dict[Hashable, float] = {}
    for t in complete:
        if mode == ScoringMode.SEPARATE_PRIZE:
            composite[t.team_id] = r_norm[t.team_id]  # the grade uses the rubric only
        else:
            composite[t.team_id] = round_half_up(rubric_weight * r_norm[t.team_id] + funding_weight * f_norm[t.team_id], 4)

    # C desc, then R desc, then F desc, then team code: a fixed, explainable tie-break.
    ranked = sorted(complete, key=lambda t: (-composite[t.team_id], -float(t.rubric_score), -t.funding, t.code))  # type: ignore[arg-type]
    rank = {t.team_id: i for i, t in enumerate(ranked, start=1)}
    # A team that earned no rubric marks at all (e.g. submitted nothing) is never proposed a place.
    award: dict[Hashable, str] = {}
    for label, t in zip(PLACE_AWARDS, (t for t in ranked if (t.rubric_score or 0) > 0), strict=False):
        award[t.team_id] = label

    prize_rank: dict[Hashable, int] = {}
    if mode == ScoringMode.SEPARATE_PRIZE:
        by_funding = sorted(teams, key=lambda t: (-t.funding, -(t.rubric_score or -1.0), t.code))
        prize_rank = {t.team_id: i for i, t in enumerate(by_funding, start=1)}
        # One award per team (an award row holds one final_award, FR29): a team already on
        # the rubric podium keeps its place and the funding prize goes to the best-funded
        # team without one, so the prize recognises a second team rather than repeating 1st.
        winner = next((t for t in by_funding if t.funding > 0 and t.team_id not in award), None)
        if winner is not None:
            award[winner.team_id] = FUNDING_PRIZE

    standings = [
        Standing(
            team_id=t.team_id,
            code=t.code,
            rubric_score=t.rubric_score,
            funding=t.funding,
            r_norm=r_norm.get(t.team_id),
            f_norm=f_norm[t.team_id],
            composite=composite.get(t.team_id),
            rank=rank.get(t.team_id),
            award=award.get(t.team_id),
            funding_prize_rank=prize_rank.get(t.team_id),
        )
        for t in teams
    ]
    return sorted(standings, key=lambda s: (s.rank is None, s.rank or 0, s.code))


# =============================================================================
# Lecturer decisions
# =============================================================================
def carry_over_awards(
    previous: Mapping[Hashable, tuple[str | None, str | None, bool]], proposed: Mapping[Hashable, str | None]
) -> dict[Hashable, str | None]:
    """Final awards after the proposals were recomputed (e.g. after an override).

    previous[team] = (final_award, old ai_proposed_award, has_note). A row counts as a
    LECTURER DECISION when its final award differs from the old AI proposal or carries a
    note; decisions always win. Every other team follows the new AI proposal, unless a
    lecturer decision already holds that award (an award has one holder)."""
    decided = {
        team: final for team, (final, ai, has_note) in previous.items() if final != ai or has_note
    }
    taken = {award for award in decided.values() if award}
    result: dict[Hashable, str | None] = {}
    for team, ai_award in proposed.items():
        if team in decided:
            result[team] = decided[team]
        else:
            result[team] = ai_award if ai_award not in taken else None
    return result


def final_ranking(rows: Iterable[tuple[Hashable, str | None, int | None, str]]) -> dict[Hashable, int]:
    """Published rank per team from (team_id, final_award, ai_proposed_rank, code).

    The lecturer's place awards fix ranks 1-3 (FR29: humans decide the result); everyone
    else keeps the AI order, then team code. The funding prize does not change a rank."""
    def key(row: tuple[Hashable, str | None, int | None, str]) -> tuple[int, int, str]:
        _, award, ai_rank, code = row
        place = PLACE_AWARDS.index(award) if award in PLACE_AWARDS else len(PLACE_AWARDS)
        return place, ai_rank if ai_rank is not None else 10**9, code

    return {row[0]: i for i, row in enumerate(sorted(rows, key=key), start=1)}


__all__ = [
    "AWARD_ORDER",
    "FUNDING_PRIZE",
    "PLACE_AWARDS",
    "CriterionMark",
    "Standing",
    "TeamInput",
    "carry_over_awards",
    "compute_standings",
    "effective_score",
    "final_ranking",
    "min_max",
    "round_half_up",
    "rubric_score",
]
