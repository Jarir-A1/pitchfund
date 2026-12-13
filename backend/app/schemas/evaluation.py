"""API shapes for the evaluation lab (IR 3.8; NFR4, NFR13).

The lab answers one question for the lecturer: can the AI Judge be trusted? It runs three
checks and reports each one as a card with a plain verdict:

    consistency  is the same proposal given the same score when it is judged again?
    evidence     are the Judge's scores backed by quotations found word for word?
    agreement    does the Judge agree with the lecturer's own (blind) marks?

Every number comes with what it was measured on, so a cohort of two teams still renders
honestly ("not enough data" rather than a misleading 100%).
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.judging import JudgeRunOut

# NUL and other control characters cannot be stored in PostgreSQL text; refuse them as a
# form error instead of a 500.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

PresetKey = Literal["quick", "standard"]
# pass / fail: measured and judged. not_run: nothing measured yet. running: being measured.
CheckStatus = Literal["pass", "fail", "not_run", "running"]


def _clean_note(value: str | None) -> str | None:
    if value is None:
        return None
    if _CONTROL.search(value):
        raise ValueError("Remove the hidden control characters from this note.")
    return value.strip() or None


# =============================================================================
# Requests
# =============================================================================
class EvaluationRunRequest(BaseModel):
    preset: PresetKey = Field("quick", description="quick: every proposal judged twice; standard: three times.")


class MarkIn(BaseModel):
    submission_id: uuid.UUID
    criterion_id: uuid.UUID
    score: Decimal = Field(ge=0, max_digits=6, decimal_places=2)
    note: str | None = Field(None, max_length=2000)

    _note = field_validator("note")(_clean_note)


class MarksRequest(BaseModel):
    marks: list[MarkIn] = Field(min_length=1, max_length=1000)


# =============================================================================
# Starting and stopping
# =============================================================================
class StudyStarted(BaseModel):
    study_id: uuid.UUID
    runs: list[JudgeRunOut]


class StudyStopped(BaseModel):
    cancelled: int = Field(description="Unfinished runs that were cancelled.")
    kept: int = Field(description="Finished runs of the stopped evaluation; their results stay in the lab.")


# =============================================================================
# The dashboard
# =============================================================================
class PresetOption(BaseModel):
    key: PresetKey
    label: str
    description: str
    judgements: int = Field(description="How many times every proposal is judged, the official run included.")
    new_runs: int = Field(description="Judging runs this preset starts now (the official run may count as one).")
    minutes_low: int
    minutes_high: int


class Progress(BaseModel):
    """The running evaluation."""

    preset: PresetKey | None
    runs_total: int
    runs_done: int
    tasks_total: int
    tasks_done: int
    minutes_left: int
    waiting_for_model: bool = Field(description="The AI provider is busy or rate-limited; the runs resume by themselves.")


class CriterionConsistency(BaseModel):
    code: str
    title: str
    band_width: float = Field(description="One rubric band in points (max score / number of levels).")
    items: int = Field(description="Proposals judged at least twice on this criterion.")
    within_band: int = Field(description="Of those, how many never moved by more than one band.")
    largest_change: float | None = Field(description="The largest score change between judgements, in points.")


class ConsistencyCheck(BaseModel):
    status: CheckStatus
    measured_at: datetime | None
    preset: PresetKey | None
    judgements: int = Field(description="Completed judgements of every proposal that were compared.")
    items: int
    within_band: int
    criteria: list[CriterionConsistency]
    note: str | None


class EvidenceCheck(BaseModel):
    status: CheckStatus
    run_id: uuid.UUID | None
    scores: int = Field(description="Scoring tasks in the latest official run.")
    verified: int = Field(description="Scores whose rubric and proposal quotations were found word for word.")
    escalated: int = Field(description="Tasks without valid evidence, sent to the lecturer to mark by hand.")
    first_try: int = Field(description="Verified on the Judge's first attempt.")
    verified_share: float | None
    note: str | None


class CriterionAgreement(BaseModel):
    code: str
    title: str
    pairs: int
    kappa: float | None
    label: str


class AgreementCheck(BaseModel):
    status: CheckStatus
    marked_items: int = Field(description="Proposal x criterion cells the lecturer has marked.")
    total_items: int
    compared: int = Field(description="Marked cells that also have a verified AI score.")
    kappa: float | None = Field(description="Weighted kappa between the lecturer's and the AI's rubric bands.")
    kappa_label: str = Field(description="Landis and Koch's words for the kappa value, e.g. 'substantial'.")
    mean_difference: float | None = Field(description="Average gap between the two scores, in % of the criterion maximum.")
    ranking: float | None = Field(description="Spearman correlation of the two rankings of the proposals.")
    criteria: list[CriterionAgreement]
    note: str | None


class EvaluationSummary(BaseModel):
    campaign_id: uuid.UUID
    status: str
    can_run: bool
    run_problem: str | None = Field(description="Why the evaluation cannot be started right now, in plain words.")
    presets: list[PresetOption]
    progress: Progress | None
    official_run_id: uuid.UUID | None
    proposals: int
    checks_passed: int
    checks_measured: int
    consistency: ConsistencyCheck
    evidence: EvidenceCheck
    agreement: AgreementCheck


# =============================================================================
# Blind marking (for the agreement check)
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
