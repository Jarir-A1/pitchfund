"""API shapes for the evaluation lab (module I; IR 3.8; NFR4, NFR5, NFR6, NFR13).

The lab is lecturer-only research tooling: it measures the AI Judge against itself
(repeated and re-ordered runs, padded and trimmed proposals), against the evidence it
quotes (citation audit) and against a blind human marker (agreement), and checks that
outcomes do not differ by student background (fairness, k-anonymous aggregates only).

Every statistic is reported with its `n` and a `note` explaining a missing value, so the
lab page renders honestly for a cohort with two teams or identical scores (NFR13).
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.judging import ContextSnippet, JudgeRunOut

# NUL and other control characters cannot be stored in PostgreSQL text; refuse them as a
# form error instead of a 500 (the regression class found by the phase-1 tests).
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
Verdict = Literal["supports", "partial", "does_not_support"]


def _clean_note(value: str | None) -> str | None:
    if value is None:
        return None
    if _CONTROL.search(value):
        raise ValueError("Remove the hidden control characters from this note.")
    return value.strip() or None


# =============================================================================
# Requests
# =============================================================================
class ConsistencyRequest(BaseModel):
    repeats: int = Field(5, ge=1, le=10, description="Runs per condition (temperature 0.0 and 0.7).")


class OrderProbeRequest(BaseModel):
    permutations: int = Field(3, ge=2, le=5, description="Number of runs, each with its own random submission order.")


class LengthProbeRequest(BaseModel):
    submission_id: uuid.UUID


class CitationAuditRequest(BaseModel):
    verdict: Verdict
    note: str | None = Field(None, max_length=2000)

    _note = field_validator("note")(_clean_note)


class MarkIn(BaseModel):
    submission_id: uuid.UUID
    criterion_id: uuid.UUID
    score: Decimal = Field(ge=0, max_digits=6, decimal_places=2)
    note: str | None = Field(None, max_length=2000)

    _note = field_validator("note")(_clean_note)


class MarksRequest(BaseModel):
    marks: list[MarkIn] = Field(min_length=1, max_length=1000)


# =============================================================================
# Starting studies
# =============================================================================
class ProbeVariantOut(BaseModel):
    id: uuid.UUID
    kind: str
    word_count: int


class StudyStarted(BaseModel):
    study_id: uuid.UUID
    purpose: str
    runs: list[JudgeRunOut]
    probe_variants: list[ProbeVariantOut] = []
    note: str | None = Field(None, description="Honest caveat about what the study can measure (NFR13).")


# =============================================================================
# Summary building blocks
# =============================================================================
class StatOut(BaseModel):
    value: float | None
    p_value: float | None = None
    n: int = 0
    note: str | None = None


class StudyRun(BaseModel):
    run_id: uuid.UUID
    purpose: str
    study_id: uuid.UUID | None
    condition_label: str | None
    run_index: int
    status: str
    completed_tasks: int
    total_tasks: int
    status_message: str | None


class CriterionConsistency(BaseModel):
    criterion_id: uuid.UUID
    code: str
    title: str
    band_width: float = Field(description="max_score / number of levels (or max_score / 5 without levels).")
    items: int = Field(description="Submissions with at least two verified scores in this condition.")
    mean_sd: float | None = Field(description="Mean, over submissions, of the SD of the repeated scores.")
    share_beyond_one_band: float | None = Field(description="Share of submissions whose scores spread > one band.")
    icc: StatOut = Field(description="ICC(2,1): submissions as targets, runs as raters.")
    passes_nfr4: bool | None = Field(description="False when any submission varied by more than one band.")


class ConsistencyCondition(BaseModel):
    label: str
    temperature: float | None
    temperature_applied: bool
    completed_runs: int
    criteria: list[CriterionConsistency]
    failing_criteria: list[str]


class ConsistencyStudy(BaseModel):
    study_id: uuid.UUID
    created_at: datetime
    model: str
    complete: bool
    note: str | None
    conditions: list[ConsistencyCondition]


class OrderStudy(BaseModel):
    study_id: uuid.UUID
    created_at: datetime
    complete: bool
    completed_runs: int
    distinct_orders: int
    position_vs_score: StatOut = Field(description="Spearman rho of position_in_batch vs score / max_score.")
    position_vs_deviation: StatOut = Field(
        description="Spearman rho of position vs the score's deviation from the same task's mean across runs."
    )
    note: str | None


class LengthVariant(BaseModel):
    variant_id: uuid.UUID
    kind: str
    word_count: int
    ai_score: float | None = Field(description="Weighted AI score 0-100 over the verified criteria.")
    verified: int
    escalated: int
    criterion_scores: dict[str, float | None]


class LengthStudy(BaseModel):
    study_id: uuid.UUID
    created_at: datetime
    complete: bool
    submission_id: uuid.UUID | None
    team_code: str | None
    variants: list[LengthVariant]
    padded_change: float | None = Field(description="ai_score(padded) - ai_score(original).")
    trimmed_change: float | None = Field(description="ai_score(trimmed) - ai_score(original).")
    note: str | None


class LengthRegression(BaseModel):
    run_id: uuid.UUID | None
    n: int
    slope: float | None = Field(description="Change in AI score (0-100) per extra word.")
    intercept: float | None
    r: float | None
    r_squared: float | None
    p: float | None
    note: str | None


class CitationAccuracy(BaseModel):
    run_id: uuid.UUID | None
    run_is_stale: bool
    tasks: int
    verified: int
    escalated: int
    first_attempt_pass_rate: float | None
    verified_share: float | None
    escalation_rate: float | None
    audit_target: int
    audited: int
    supports: int
    partial: int
    does_not_support: int
    supportive_rate: float | None = Field(description="supports / audited.")
    note: str | None


class CriterionAgreement(BaseModel):
    criterion_id: uuid.UUID
    code: str
    pairs: int
    kappa: StatOut = Field(description="Quadratic weighted kappa on level bands.")
    label: str


class Agreement(BaseModel):
    available: bool
    run_id: uuid.UUID | None
    marked_items: int
    paired_items: int
    overall_kappa: StatOut
    overall_label: str
    icc: StatOut = Field(description="ICC(2,1) on score / max_score, lecturer and AI as the two raters.")
    ranking: StatOut = Field(description="Spearman rho between the lecturer's and the AI's submission totals.")
    criteria: list[CriterionAgreement]
    note: str | None


class FairnessGroup(BaseModel):
    dimension: Literal["language", "residency"]
    group: str
    teams: int
    mean_rubric_score: float | None
    mean_funding: float | None
    note: str | None = None


class FairnessComparison(BaseModel):
    dimension: Literal["language", "residency"]
    group_a: str
    group_b: str
    rubric_cohens_d: StatOut
    rubric_mann_whitney: StatOut
    funding_cohens_d: StatOut
    funding_mann_whitney: StatOut
    note: str | None


class Fairness(BaseModel):
    min_group_teams: int
    groups: list[FairnessGroup]
    comparisons: list[FairnessComparison]
    note: str | None


class EvaluationSummary(BaseModel):
    campaign_id: uuid.UUID
    status: str
    can_start_studies: bool
    start_problem: str | None
    official_run_id: uuid.UUID | None
    running: list[StudyRun]
    consistency: list[ConsistencyStudy]
    order: list[OrderStudy]
    length: list[LengthStudy]
    length_regression: LengthRegression
    citations: CitationAccuracy
    agreement: Agreement
    fairness: Fairness
    retrieval_benchmark: dict[str, Any] | None = Field(
        description="Saved results of the retrieval benchmark (app/evaluation/results/retrieval_benchmark.json)."
    )


# =============================================================================
# Citation audit
# =============================================================================
class CitationSampleItem(BaseModel):
    score_id: uuid.UUID
    team_code: str
    criterion_code: str
    criterion_title: str
    score: float
    max_score: float
    rubric_quote: str
    proposal_quote: str
    context: ContextSnippet
    verdict: Verdict | None
    note: str | None


class CitationSample(BaseModel):
    run_id: uuid.UUID
    seed: int = Field(description="The run's seed: the same sample is returned every time (NFR13).")
    size: int
    total_verified: int
    audited: int
    items: list[CitationSampleItem]


class CitationAuditOut(BaseModel):
    score_id: uuid.UUID
    verdict: Verdict
    note: str | None
    audited_at: datetime


# =============================================================================
# Blind marking
# =============================================================================
class BlindCriterion(BaseModel):
    id: uuid.UUID
    code: str
    title: str
    descriptor: str
    max_score: float
    levels: list[dict[str, Any]]


class BlindMark(BaseModel):
    criterion_id: uuid.UUID
    score: float
    note: str | None


class BlindSubmission(BaseModel):
    submission_id: uuid.UUID
    label: str = Field(description="Neutral label ('Proposal 3'): team names are hidden to keep marking blind.")
    word_count: int | None
    proposal_text: str
    marks: list[BlindMark]


class BlindMarking(BaseModel):
    criteria: list[BlindCriterion]
    submissions: list[BlindSubmission]
    marked_items: int
    total_items: int


class MarksSaved(BaseModel):
    saved: int
    marked_items: int
    total_items: int
