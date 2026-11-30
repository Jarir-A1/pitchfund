"""API shapes for the AI Judge, awards and published results (module H; SPEC 4.9, 4.10).

Privacy is decided by the services, not by these models: an investor's results payload
simply never fills a score field (SPEC 4.5: "Investors never receive rubric/composite
scores in any payload"), and a student's scorecard omits the lecturer-only review data
(failure log, flags, override reasons).
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.db.enums import OverrideReason
from app.schemas.awards import UnscoredTeam

AwardLabel = Literal["1st", "2nd", "3rd", "funding_prize"]
OverrideCategory = Literal[
    "evidence_misread", "too_harsh", "too_lenient", "quote_not_supportive", "escalated_manual_mark", "other"
]
assert set(OverrideCategory.__args__) == {r.value for r in OverrideReason}  # type: ignore[attr-defined]

# NUL and other control characters cannot be stored in PostgreSQL text (NUL) or have no
# place in a note; refuse them as a form error instead of a 500 (regression found in phase 1).
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clean_text(value: Any) -> Any:
    if isinstance(value, str):
        if _CONTROL.search(value):
            raise ValueError("Remove the hidden control characters from this text.")
        return value.strip()
    return value


# =============================================================================
# Judge runs
# =============================================================================
class ExcludedTeam(BaseModel):
    """A team the run could not judge, and why (FR22): it gets no criterion scores."""

    team_id: uuid.UUID
    team_code: str
    team_name: str
    reason: str = Field(
        description="no_submission | no_proposal | proposal_failed | proposal_processing (study runs only)."
    )
    message: str = Field(description="Plain-English explanation for the lecturer.")


class JudgeRunOut(BaseModel):
    """One judging run with everything needed to reproduce it (NFR13) and its progress."""

    id: uuid.UUID
    campaign_id: uuid.UUID
    purpose: str
    condition_label: str | None
    run_index: int
    study_id: uuid.UUID | None
    status: str
    status_label: str
    status_message: str | None
    error: str | None
    provider: str
    model_name: str
    model_family: str
    prompt_version: str
    temperature: float | None = Field(description="Temperature requested for this run (None = provider default).")
    temperature_applied: bool = Field(description="False when the model ignores temperature (reasoning models).")
    effort: str | None
    embedding_model: str
    retrieval_params: dict[str, Any]
    random_seed: int = Field(description="Seed of the randomised submission and criterion order (NFR5).")
    submission_order: list[str]
    total_tasks: int
    completed_tasks: int
    verified_count: int
    escalated_count: int
    first_attempt_pass: int
    total_attempts: int
    input_tokens: int
    output_tokens: int
    progress: float = Field(description="completed_tasks / total_tasks, 0..1.")
    is_stale: bool = Field(description="True when investing was reopened after this run (its scores are out of date).")
    is_active: bool
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    excluded_teams: list[ExcludedTeam] = Field(
        default_factory=list,
        description="Active teams this run did not judge (no processed proposal), with the reason (FR22).",
    )
    models_used: list[str] = Field(
        default_factory=list,
        description="Models that actually answered, most used first (NFR13; a fallback model shows here). "
        "Filled when the run completes.",
    )


class TrustChecks(BaseModel):
    """Evidence-gate statistics of the run the proposals come from (FR23, FR24)."""

    run_id: uuid.UUID
    first_attempt_pass_rate: float | None = Field(
        description="Share of criteria whose first answer passed the evidence gate, 0..1."
    )
    verified: int
    escalated: int
    unresolved_escalations: int = Field(description="Escalated criteria the lecturer has not marked yet.")
    citations_checked: int = Field(
        description="Quotations re-checked character for character by the database (two per verified score)."
    )
    total_attempts: int


class ProposalRow(BaseModel):
    """One team's line in the awards table (an Award row plus review facts)."""

    award_id: uuid.UUID
    team_id: uuid.UUID
    team_name: str
    team_code: str
    judge_run_id: uuid.UUID | None
    scoring_mode: str
    rubric_score: float | None = Field(description="R, 0-100. None while a criterion is unmarked.")
    funding_total: int = Field(description="Funding signal F in V$ (FR15 rules applied).")
    r_norm: float | None
    f_norm: float | None
    composite_score: float | None = Field(description="Graded: wr*R_norm + wf*F_norm. Separate prize: R_norm.")
    ai_proposed_rank: int | None
    ai_proposed_award: AwardLabel | None
    funding_prize_rank: int | None
    final_rank: int | None
    final_award: AwardLabel | None
    adjustment_note: str | None
    is_complete: bool
    no_submission: bool = Field(description="The team had no processed proposal when the run started (R = 0).")
    escalations: int = Field(description="Escalated criteria without a lecturer mark.")
    confirmed_at: datetime | None
    published_at: datetime | None


class JudgingOverview(BaseModel):
    """The lecturer's judging page: runs, the proposals table and the trust checks."""

    campaign_id: uuid.UUID
    campaign_status: str
    scoring_mode: str
    rubric_weight: float
    funding_weight: float
    ai_judge_label: str
    ai_warnings: list[str]
    blocked_reason: str | None = Field(description="Why the Judge may not run at all (NFR3), if so.")
    can_start_run: bool
    start_problem: str | None = Field(description="Why a new official run cannot start right now, if so.")
    runs: list[JudgeRunOut] = Field(description="Official runs, latest first.")
    proposals_run_id: uuid.UUID | None
    proposals: list[ProposalRow]
    trust: TrustChecks | None
    can_publish: bool
    publish_problems: list[str]
    unscored_teams: list[UnscoredTeam] = Field(
        default_factory=list,
        description="Teams with no score in the proposals' run (their rubric score counts as 0), with the reason. "
        "Informational: it does not block publishing.",
    )


# =============================================================================
# Scorecards and overrides
# =============================================================================
class ContextSnippet(BaseModel):
    """About 300 characters of the proposal around the quotation, so the lecturer (or the
    team) can check that the quote is not taken out of context (FR23)."""

    text: str
    source_start: int = Field(description="Offset of `text` inside the proposal text.")
    quote_start: int = Field(description="Offset of the quotation inside `text`.")
    quote_end: int


class FailureEntry(BaseModel):
    attempt: int | None
    reason: str | None
    message: str


class OverrideOut(BaseModel):
    id: uuid.UUID
    previous_score: float | None
    new_score: float
    reason_category: str
    reason_text: str | None = Field(description="Shown to the lecturer only.")
    created_by_name: str | None
    created_at: datetime


class ScorecardCriterion(BaseModel):
    score_id: uuid.UUID | None
    criterion_id: uuid.UUID
    code: str
    title: str
    max_score: float
    weight: float
    status: Literal["verified", "escalated", "not_scored"]
    ai_score: float | None
    effective_score: float | None = Field(description="Latest override, else the verified score (FR30).")
    overridden: bool
    rubric_quote: str | None
    rubric_char_start: int | None
    rubric_char_end: int | None
    proposal_quote: str | None
    char_start: int | None
    char_end: int | None
    context: ContextSnippet | None
    attempts: int
    failure_log: list[FailureEntry]
    flags: list[str]
    overrides: list[OverrideOut]


class Scorecard(BaseModel):
    team_id: uuid.UUID
    team_name: str
    team_code: str
    run_id: uuid.UUID | None
    run_is_stale: bool
    submission_id: uuid.UUID | None
    submission_version: int | None
    rubric_score: float | None
    is_complete: bool
    criteria: list[ScorecardCriterion]


class OverrideRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")

    new_score: float = Field(ge=0, le=1000, description="Between 0 and the criterion's maximum, at most 2 decimals.")
    reason_category: OverrideCategory
    reason_text: str = Field(min_length=3, max_length=2000)

    @field_validator("reason_text", mode="before")
    @classmethod
    def _clean(cls, value: Any) -> Any:
        return _clean_text(value)

    @field_validator("new_score")
    @classmethod
    def _two_decimals(cls, value: float) -> float:
        if abs(round(value, 2) - value) > 1e-9:
            raise ValueError("Use at most two decimal places.")
        return round(value, 2)


# =============================================================================
# Awards
# =============================================================================
class AwardUpdate(BaseModel):
    """PUT replaces both editable fields: send the current note to keep it."""

    model_config = ConfigDict(extra="forbid")

    final_award: AwardLabel | None
    adjustment_note: str | None = Field(default=None, max_length=1000)

    @field_validator("adjustment_note", mode="before")
    @classmethod
    def _clean(cls, value: Any) -> Any:
        value = _clean_text(value)
        return value or None


class PublishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    acknowledge_integrity: bool = Field(
        description="Must be true: the lecturer confirms they have read the integrity report (FR27)."
    )


class ReviseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=1000)

    @field_validator("reason", mode="before")
    @classmethod
    def _clean(cls, value: Any) -> Any:
        return _clean_text(value)


class AwardsOut(BaseModel):
    campaign_id: uuid.UUID
    campaign_status: str
    published_at: datetime | None
    rows: list[ProposalRow]
    unscored_teams: list[UnscoredTeam] = Field(
        default_factory=list,
        description="Teams with no score in the proposals' run (rubric score 0), with the reason (informational).",
    )


# =============================================================================
# Published results (role-aware)
# =============================================================================
class PodiumEntry(BaseModel):
    award: AwardLabel
    team_id: uuid.UUID | None = Field(description="None when the team is hidden from this viewer (FR20).")
    display_name: str
    is_own_team: bool
    funding_total: int | None = Field(description="Shown only where funding totals are visible (FR17).")
    rubric_score: float | None = Field(description="Lecturer only.")
    composite_score: float | None = Field(description="Lecturer only.")


class RankingEntry(BaseModel):
    rank: int
    team_id: uuid.UUID
    display_name: str
    is_own_team: bool
    award: AwardLabel | None


class OwnTeamResult(BaseModel):
    team_id: uuid.UUID
    team_name: str
    award: AwardLabel | None
    rank: int | None = Field(description="Shown when the lecturer allows rankings for participants.")
    scorecard: Scorecard | None


class BackedTeamResult(BaseModel):
    team_id: uuid.UUID | None
    display_name: str
    my_investment: int
    award: AwardLabel | None


class FundingEntry(BaseModel):
    team_id: uuid.UUID
    display_name: str
    total: int | None


class ResultsOut(BaseModel):
    campaign_id: uuid.UUID
    campaign_title: str
    status: str
    published_at: datetime | None
    scoring_mode: str
    viewer_role: str
    podium: list[PodiumEntry]
    ranking: list[RankingEntry] | None = Field(description="Ranking order without scores; None when hidden.")
    own_team: OwnTeamResult | None
    backed_teams: list[BackedTeamResult]
    funding: list[FundingEntry] | None = Field(description="Investors: funding per listed team (FR17 rules).")
    funding_note: str | None
    rows: list[ProposalRow] | None = Field(description="Lecturer only: the full awards table.")
