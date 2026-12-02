"""Schemas for the hint-only Pitch Coach (SPEC 4.8; IR 3.7.3; FR9-FR12, FR28, NFR10) - module G.

The Coach never returns proposal wording. Its outputs are gap flags that QUOTE the rubric
and the team's own draft, plus explanations of what a requirement asks for (FR9, FR10).
Hints the output filter withheld are never serialised here: responses carry only their
count, so the UI can say "2 hints were withheld" without showing them (SPEC 4.8).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_DRAFT_CHARS = 30_000    # SPEC 5 / brief: a pasted draft is at most 30,000 characters (~5,000 words)
MAX_QUESTION_CHARS = 800    # one focused question, not a document

BOUNDARY_NOTE = "The Coach will not draft text for you. It quotes the rubric and tells you what is missing."

SessionStatus = Literal["completed", "refused", "failed", "in_progress"]


def _reject_nul(value: str) -> str:
    """PostgreSQL cannot store a NUL character, so it must be a form error, not a 500."""
    if "\x00" in value:
        raise ValueError("Remove the invisible control characters (for example from a copy and paste).")
    return value


# =============================================================================
# Requests
# =============================================================================
class ReviewRequest(BaseModel):
    """'Check my draft' (FR9). Leave draft_text out to check the team's uploaded proposal."""

    model_config = ConfigDict(extra="forbid")

    draft_text: str | None = Field(
        None,
        description=f"Pasted draft text (at most {MAX_DRAFT_CHARS:,} characters). Leave empty to check the "
        "team's current uploaded proposal.",
    )

    @field_validator("draft_text")
    @classmethod
    def _check_draft(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.strip():
            return None  # an empty text box means "check my uploaded proposal"
        if len(value) > MAX_DRAFT_CHARS:
            raise ValueError(
                f"Your pasted draft is too long: keep it under {MAX_DRAFT_CHARS:,} characters (about 5,000 words), "
                "or upload it as your proposal and check that instead."
            )
        return _reject_nul(value)


class AskRequest(BaseModel):
    """'Explain a requirement' (FR10)."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(description=f"One question about the brief or the rubric, 1-{MAX_QUESTION_CHARS} characters.")

    @field_validator("question")
    @classmethod
    def _check_question(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Type a question for the Coach.")
        if len(value) > MAX_QUESTION_CHARS:
            raise ValueError(f"Keep your question under {MAX_QUESTION_CHARS} characters. Ask about one thing at a time.")
        if any(ord(ch) < 32 and ch not in "\n\t" for ch in value) or "\x7f" in value:
            raise ValueError("Remove the invisible control characters (for example from a copy and paste).")
        return value


# =============================================================================
# Building blocks
# =============================================================================
class CoachModelInfo(BaseModel):
    """Which engine produced the answer (NFR13 transparency): a provider model, the
    built-in offline heuristics, or the boundary rules alone (no model was called)."""

    provider: str
    model: str
    label: str
    offline: bool = Field(description="True when no external AI service was used.")


class CoachHintOut(BaseModel):
    """One gap flag (a kept coach_hints row)."""

    id: uuid.UUID
    criterion_code: str
    criterion_title: str
    status: Literal["not_addressed", "thin", "addressed"]
    severity: Literal["high", "medium", "low"]
    rubric_quote: str = Field(description="Copied word for word from this criterion in the confirmed rubric.")
    observation: str = Field(description="What is missing or thin, in the second person. Never drafted text.")
    question: str | None = Field(None, description="A question a marker may ask about this criterion.")
    draft_quote: str | None = Field(None, description="Copied word for word from your draft, where it touches this criterion.")


class RefusalOut(BaseModel):
    """FR28: what was asked, why it is outside the boundary, what the Coach can do instead."""

    category: str
    asked: str
    why: str
    instead: str


class CoachLimits(BaseModel):
    """The team's Coach allowance (FR12): `hourly_limit` requests per rolling hour."""

    available: bool = Field(description="False when the campaign is not open or in funding.")
    reason: str | None = Field(None, description="Why the Coach is unavailable, in plain English.")
    hourly_limit: int
    used: int = Field(description="Requests counted in the last 60 minutes (failed requests are not counted).")
    remaining: int
    window_minutes: int = 60
    resets_at: datetime | None = Field(None, description="When the oldest counted request leaves the window.")
    retry_after_seconds: int = Field(0, description="Seconds until another request is allowed (0 = now).")


# =============================================================================
# Responses
# =============================================================================
class CoachSessionOut(BaseModel):
    """One Coach request: a draft check (mode review) or a question (mode ask), kept hints only.

    The Coach runs as a background job (migration 0005): a new request is `in_progress`
    until the worker has stored the answer, then `completed`, `refused` (FR28) or `failed`
    (the AI service was unavailable: not counted against the hourly limit, FR12)."""

    id: uuid.UUID
    mode: Literal["review", "ask"]
    status: SessionStatus
    created_at: datetime
    # review mode
    source: Literal["proposal", "draft"] | None = Field(
        None, description="review: proposal = the uploaded proposal; draft = pasted text."
    )
    submission_id: uuid.UUID | None = None
    items: list[CoachHintOut] = Field(default_factory=list)
    withheld: int = Field(0, description="review: hints the safety filter blocked; they are not shown (FR11).")
    neutralised_passages: int = Field(
        0, description="Instruction-like passages in the draft that were replaced before the Coach read it (NFR7)."
    )
    # ask mode
    question: str | None = None
    answer: str | None = None
    rubric_quote: str | None = None
    brief_quote: str | None = None
    refused: bool = False
    refusal: RefusalOut | None = None
    refusal_message: str | None = None
    answer_withheld: bool = Field(False, description="ask: the answer broke the Coach's rules and is not shown.")
    withheld_note: str | None = None
    # both
    boundary_note: str = BOUNDARY_NOTE
    error: str | None = Field(None, description="Plain-English reason when status is failed.")
    model: CoachModelInfo
    prompt_version: str
    latency_ms: int | None = Field(None, description="From the request to the stored answer (NFR10).")


class CoachRequestOut(CoachSessionOut):
    """The answer to 'Check my draft' and 'Ask the Coach'. Usually `in_progress` (HTTP 202):
    poll GET /teams/{team_id}/coach/sessions/{id} until the status changes. A question the
    boundary rules refuse is answered at once (`refused`, HTTP 200), without any AI model."""

    limits: CoachLimits


class CoachSessionList(BaseModel):
    sessions: list[CoachSessionOut]
    total: int


class TeamCoachUsage(BaseModel):
    """Counts and times only: never what was asked or answered (formative privacy, FR6)."""

    team_id: uuid.UUID
    team_code: str
    team_name: str
    sessions: int
    reviews: int
    asks: int
    refused: int
    failed: int
    withheld_hints: int
    first_used_at: datetime | None = None
    last_used_at: datetime | None = None


class CoachUsageTotals(BaseModel):
    sessions: int
    reviews: int
    asks: int
    refused: int
    failed: int
    withheld_hints: int


class CoachUsage(BaseModel):
    campaign_id: uuid.UUID
    hourly_limit: int
    totals: CoachUsageTotals
    teams: list[TeamCoachUsage]
    privacy_note: str = (
        "Counts and times only. What a team asked and what the Coach told them stay private to that team."
    )


__all__ = [
    "BOUNDARY_NOTE",
    "MAX_DRAFT_CHARS",
    "MAX_QUESTION_CHARS",
    "AskRequest",
    "CoachHintOut",
    "CoachLimits",
    "CoachModelInfo",
    "CoachRequestOut",
    "CoachSessionList",
    "CoachSessionOut",
    "CoachUsage",
    "CoachUsageTotals",
    "RefusalOut",
    "ReviewRequest",
    "TeamCoachUsage",
]
