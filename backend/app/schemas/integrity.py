"""API shapes for the lecturer's integrity report (FR27, NFR7, IR Table 17).

The report gathers, in one place, everything a lecturer should look at before confirming
awards: reciprocal investment between teams, the team-to-team money flows behind it,
text that was neutralised during ingestion, Judge quotes that look like keyword stuffing,
wallet completion (FR15) and teams in low-visibility mode (FR20).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class IntegrityTeamRef(BaseModel):
    team_id: uuid.UUID
    name: str
    code: str


class ReciprocityThresholds(BaseModel):
    min_symmetry: float = Field(description="Flag when min(flow)/max(flow) is at least this (SPEC 4.11).")
    min_share: float = Field(
        description="... and the smaller flow is at least this share of the smaller team's total investing."
    )


class ReciprocityPair(BaseModel):
    """Two teams whose members invested in each other (both directions > 0)."""

    team_a: IntegrityTeamRef
    team_b: IntegrityTeamRef
    a_to_b: int = Field(description="Net V$ from team A's members' wallets into team B.")
    b_to_a: int
    a_outgoing: int = Field(description="Everything team A's members invested in other teams.")
    b_outgoing: int
    symmetry: float = Field(description="min(a_to_b, b_to_a) / max(a_to_b, b_to_a), 0..1.")
    share: float = Field(description="min(a_to_b, b_to_a) / min(a_outgoing, b_outgoing), 0..1.")
    flagged: bool
    explanation: str


class FlowNode(BaseModel):
    team_id: uuid.UUID
    name: str
    code: str
    color_index: int
    members: int
    outgoing: int = Field(description="Invested by this team's members in other teams.")
    incoming_total: int
    incoming_from_teams: int = Field(description="From students of other teams.")
    incoming_from_investors: int = Field(description="From external investors (and students outside any team).")
    low_visibility: bool
    flagged: bool = Field(description="Part of at least one flagged reciprocal pair.")


class FlowEdge(BaseModel):
    source_team_id: uuid.UUID
    target_team_id: uuid.UUID
    amount: int
    backers: int = Field(description="Distinct wallets of the source team behind this flow.")
    reciprocal: bool
    flagged: bool


class FlowGraph(BaseModel):
    """Team-to-team money flows: a node-link graph and the same data as a matrix."""

    nodes: list[FlowNode]
    edges: list[FlowEdge]
    matrix: list[list[int]] = Field(
        description="matrix[i][j] = V$ from the members of nodes[i] into nodes[j] (heatmap order = nodes order)."
    )


class ReciprocitySection(BaseModel):
    thresholds: ReciprocityThresholds
    flagged_count: int
    pairs: list[ReciprocityPair] = Field(description="Flagged pairs first, then the strongest other pairs.")
    explanation: str


class SanitisationFlag(BaseModel):
    """A current submission from which text was neutralised or dropped before any model read it (NFR7)."""

    team: IntegrityTeamRef
    submission_id: uuid.UUID
    version_no: int
    injection_spans: int = Field(description="Instruction-like passages replaced by a placeholder.")
    hidden_text_removed: int = Field(description="Characters of hidden text dropped (white, tiny or off-page text).")
    hidden_reasons: list[str] = Field(description="Why hidden text was dropped, e.g. white_text, tiny_text, off_page.")
    patterns: list[str] = Field(description="Injection patterns that matched.")
    samples: list[str] = Field(description="Up to three short excerpts of what was removed.")
    flags: list[str]
    explanation: str


class StuffingFlag(BaseModel):
    """A Judge score from the latest official run whose evidence the gate marked as suspicious."""

    score_id: uuid.UUID
    team: IntegrityTeamRef
    criterion_code: str
    criterion_title: str
    status: str
    score: float | None
    max_score: float
    flags: list[str]
    proposal_quote: str | None = Field(description="Shortened evidence quote.")
    explanation: str


class StuffingSection(BaseModel):
    run_id: uuid.UUID | None = Field(description="Latest completed official Judge run, if any.")
    run_finished_at: datetime | None
    run_is_stale: bool
    flags: list[StuffingFlag]
    explanation: str


class WalletKindStats(BaseModel):
    wallets: int
    active: int
    complete: int
    completion_rate: float
    min_required: int = Field(description="Effective minimum for this kind (capped by teams available, SPEC 4.4).")


class WalletCompletionReport(BaseModel):
    min_distinct_allocations: int
    exclude_incomplete_wallets: bool
    students: WalletKindStats
    investors: WalletKindStats
    excluded_wallets: int = Field(description="Wallets whose money does not count in the funding signal (FR15).")
    excluded_amount: int
    explanation: str


class LowVisibilityTeam(BaseModel):
    team: IntegrityTeamRef
    reason: str | None = Field(description="Reason recorded when the team switched the mode on, if any.")
    changed_at: datetime | None


class IntegrityReport(BaseModel):
    """GET /campaigns/{id}/integrity (lecturer only)."""

    campaign_id: uuid.UUID
    campaign_status: str
    generated_at: datetime
    reciprocity: ReciprocitySection
    graph: FlowGraph
    sanitisation: list[SanitisationFlag]
    stuffing: StuffingSection
    wallets: WalletCompletionReport
    low_visibility_teams: list[LowVisibilityTeam]
    items_to_review: int = Field(description="Flagged pairs + sanitisation flags + stuffing flags.")
    summary: list[str] = Field(description="Plain-English findings, most important first.")
