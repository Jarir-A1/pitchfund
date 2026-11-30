"""API shapes for browsing pitches, the pitch page, the full proposal and live updates
(FR16-FR21).

Every payload is built for ONE viewer: names may be anonymised (FR19), funding figures
are null when the lecturer's visibility setting hides them (FR17), named backers appear
only when widened (FR18), low-visibility teams never reach external investors (FR20) and
no ranked sort is offered while a campaign runs (FR21). Rubric scores never appear here,
so investors can never receive an assessment (IR 3.6.1).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.wallets import WalletSummary

SortKey = Literal["shuffled", "name", "not_backed_first", "most_funded", "least_funded", "most_backers"]
FilterKey = Literal["all", "backed", "not_backed"]


class FundingFigures(BaseModel):
    total: int = Field(description="Net virtual dollars invested in the team.")
    backers: int = Field(description="Wallets with a live investment in the team.")


class PitchSortOption(BaseModel):
    key: SortKey
    label: str


class PitchBrowseCard(BaseModel):
    """One card in the browse grid: the 'one-screen summary' of FR16, shortened."""

    team_id: uuid.UUID
    display_name: str = Field(description="Team name, or 'Team T04' in anonymised mode (FR19).")
    code: str
    anonymised: bool
    idea: str
    summary: str = Field(description="Preview of the pitch summary (at most 280 characters).")
    summary_truncated: bool
    color_index: int
    has_video: bool
    has_proposal: bool = Field(description="A processed proposal exists for this team.")
    funding: FundingFigures | None = Field(description="Null when funding totals are hidden from you (FR17).")
    my_investment: int
    cap_left: int
    at_cap: bool
    is_mine: bool = Field(description="True for the signed-in student's own team.")
    low_visibility: bool | None = Field(description="Only for the lecturer and the team itself (FR20).")


class PitchBrowse(BaseModel):
    """GET /campaigns/{id}/pitches."""

    campaign_id: uuid.UUID
    campaign_title: str
    campaign_status: str
    sort: SortKey = Field(description="The sort actually applied.")
    sort_note: str | None = Field(description="Set when the requested sort was not available to you.")
    sort_options: list[PitchSortOption]
    filter: FilterKey
    q: str | None
    totals_visible: bool
    funding_note: str = Field(description="Plain-English reason why totals are or are not shown.")
    participants_see_totals: bool | None = Field(description="Lecturer only: whether participants see totals now.")
    campaign_total: int | None = Field(description="Sum over the teams listed for you, when totals are visible.")
    investments: int | None = Field(description="Live investments in the campaign, when visible.")
    cap: int
    anonymised: bool = Field(description="Campaign uses the anonymised display mode (FR19).")
    can_invest: bool
    invest_note: str | None
    wallet: WalletSummary | None = Field(description="Null for the lecturer, who has no wallet.")
    total_teams: int = Field(description="Teams listed for you before search and filter.")
    teams: list[PitchBrowseCard]


class PitchMember(BaseModel):
    name: str
    is_lead: bool
    email: str | None = Field(
        description="University email for the lecturer and fellow students; null for external investors (PDPA, NFR11)."
    )


class PitchBacker(BaseModel):
    name: str
    kind: str = Field(description="student or investor")
    amount: int
    last_at: datetime | None = Field(description="When this backer last changed their position.")


class PitchPosition(BaseModel):
    """The viewer's own position on this team (the 'Your position' panel)."""

    invested: int
    cap: int
    cap_left: int
    wallet_left: int
    max_investable: int = Field(description="Largest amount you can invest right now (0 when blocked).")
    can_invest: bool
    reason: str | None = Field(description="Why you cannot invest, in plain English.")
    reason_code: str | None = Field(
        description="FUNDING_CLOSED | NO_WALLET | WALLET_REVOKED | SELF_INVESTMENT | CAP_REACHED | NO_BALANCE"
    )


class PitchPage(BaseModel):
    """GET /teams/{id}/pitch - the full pitch page."""

    team_id: uuid.UUID
    campaign_id: uuid.UUID
    campaign_status: str
    display_name: str
    code: str
    anonymised: bool
    idea: str
    summary: str
    highlights: list[str]
    color_index: int
    members: list[PitchMember] | None = Field(description="Null when names are hidden (anonymised mode).")
    video_url: str | None
    embed_url: str | None = Field(description="Player URL for YouTube or Vimeo links, else null.")
    video_provider: Literal["youtube", "vimeo"] | None
    submission_id: uuid.UUID | None = Field(
        description="Current submission, for file links. Null unless you may download its proposal or slides now."
    )
    slides_available: bool
    proposal_available: bool = Field(description="True when you can open GET /teams/{id}/proposal now.")
    proposal_note: str | None
    proposal_word_count: int | None
    proposal_version: int | None
    totals_visible: bool
    funding_note: str
    funding: FundingFigures | None
    backers_visible: bool
    backers: list[PitchBacker] | None
    is_mine: bool
    low_visibility: bool | None
    position: PitchPosition | None = Field(description="Null for the lecturer.")


class PitchProposal(BaseModel):
    """GET /teams/{id}/proposal - the full proposal behind the card (FR16)."""

    team_id: uuid.UUID
    display_name: str
    code: str
    submission_id: uuid.UUID
    version_no: int
    text: str = Field(description="Normalised, sanitised proposal text (the text the AI Judge reads).")
    word_count: int
    submitted_at: datetime


# --------------------------------------------------------------------------- live updates (SSE)
class LiveHello(BaseModel):
    """`data` of the first event on GET /campaigns/{id}/events (`event: hello`).

    Tells the client which figures this viewer may see, so it can render placeholders
    instead of numbers without another request."""

    campaign_id: uuid.UUID
    campaign_status: str
    role: str
    team_ids: list[uuid.UUID] = Field(description="The viewer's own teams (students).")
    totals_visible: bool = Field(description="FR17: funding totals in `funding` events are visible to you.")
    participants_see_totals: bool | None = Field(description="Lecturer only: what participants see now.")
    funding_note: str
    backers_visible_for: Literal["all", "own_team", "none"] = Field(
        description="FR18: whose named backers you can open (lecturer: all)."
    )
    anonymised: bool = Field(description="FR19: other teams are shown by code.")
    leaderboard_allowed: bool = Field(description="FR21: funding sorts are offered.")
    ping_seconds: int
    server_time: datetime


class LiveFunding(BaseModel):
    """`data` of a `funding` event, after per-viewer filtering.

    Figures are present only when `totals_visible` is true. When the visibility itself
    changes (threshold reached, a team withdrew, ...) `visibility_changed` is true and
    the client should reload the pitch list. A team-less event (team_id null) only
    announces such a change."""

    team_id: uuid.UUID | None
    reason: str | None = Field(description="invest | withdraw | team_removed | ...")
    totals_visible: bool
    visibility_changed: bool
    total: int | None = None
    backers: int | None = None
    investments: int | None = None
    campaign_total: int | None = None
