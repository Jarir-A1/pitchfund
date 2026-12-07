"""Request and response bodies for campaigns, the lifecycle, cloning and the overview (module B).

Validation messages are written for the person filling in the form: every rule that can
be checked on one field lives here (the 422 error then names that field), and rules that
need several fields or the stored campaign (dates in order, weights adding up to 1, locks)
live in services/campaigns.py.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.db.enums import BackerVisibility, CampaignStatus, FundingVisibility, ScoringMode

# Upper bound for any virtual-dollar amount. The columns are 32-bit integers, so an absurd
# value must be refused with a clear message instead of a database overflow error.
MAX_MONEY = 10_000_000
MIN_RETENTION_DAYS = 30
MAX_RETENTION_DAYS = 3650


# --------------------------------------------------------------------------- field rules
def _required_text(message: str) -> Callable[[str], str]:
    def check(value: str) -> str:
        if not value.strip():
            raise ValueError(message)
        return value.strip()

    return check


def _between(low: int, high: int, message: str) -> Callable[[int], int]:
    def check(value: int) -> int:
        if not low <= value <= high:
            raise ValueError(message)
        return value

    return check


def _as_utc(value: datetime) -> datetime:
    """Datetimes without a zone are taken as UTC (the API contract is ISO-8601 UTC)."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _weight(value: Decimal) -> Decimal:
    if not Decimal(0) <= value <= Decimal(1):
        raise ValueError("A weight must be between 0 and 1 (for example 0.9 for 90%).")
    if value.normalize().as_tuple().exponent < -3:  # type: ignore[operator]
        raise ValueError("Use at most three decimal places for a weight (for example 0.875).")
    return value


def _blank_to_none(value: str | None) -> str | None:
    """An empty module code means "no module code" (NULL), not an empty string."""
    return value or None


Title = Annotated[str, Field(max_length=200), AfterValidator(_required_text("Give the campaign a title."))]
ModuleCode = Annotated[str | None, Field(max_length=40), AfterValidator(_blank_to_none)]
Description = Annotated[str, Field(max_length=4000)]
UtcDatetime = Annotated[datetime, AfterValidator(_as_utc)]
Balance = Annotated[
    int,
    AfterValidator(_between(0, MAX_MONEY, f"Opening balances must be between V$0 and V${MAX_MONEY:,}.")),
]
Cap = Annotated[
    int,
    AfterValidator(_between(1, MAX_MONEY, f"The investment cap must be between V$1 and V${MAX_MONEY:,}.")),
]
MinAllocations = Annotated[
    int, AfterValidator(_between(0, 100, "The minimum number of teams to back must be between 0 and 100."))
]
Threshold = Annotated[
    int, AfterValidator(_between(0, 100_000, "The investment threshold must be between 0 and 100,000."))
]
CoachLimit = Annotated[
    int, AfterValidator(_between(1, 1000, "The Coach limit must be between 1 and 1000 requests per hour."))
]
Retention = Annotated[
    int,
    AfterValidator(
        _between(
            MIN_RETENTION_DAYS,
            MAX_RETENTION_DAYS,
            f"Keep data for between {MIN_RETENTION_DAYS} and {MAX_RETENTION_DAYS} days after archiving.",
        )
    ),
]
Weight = Annotated[Decimal, AfterValidator(_weight)]
NoticeText = Annotated[str, Field(max_length=5000)]
Reason = Annotated[str, Field(max_length=500)]


# --------------------------------------------------------------------------- requests
class CampaignCreate(BaseModel):
    """POST /campaigns. Defaults mirror the server defaults of models.Campaign."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: Title
    module_code: ModuleCode = None
    description: Description = ""
    opens_at: UtcDatetime | None = None
    closes_at: UtcDatetime | None = None
    # Funding rules (FR3, FR13-FR15)
    student_opening_balance: Balance = 1000
    investor_opening_balance: Balance = 2000
    investment_cap: Cap = 500
    min_distinct_allocations: MinAllocations = 3
    exclude_incomplete_wallets: bool = True
    # Scoring (FR25, FR26): 0.90 / 0.10 after the survey
    scoring_mode: ScoringMode = ScoringMode.GRADED
    rubric_weight: Weight = Decimal("0.900")
    funding_weight: Weight = Decimal("0.100")
    # Visibility (FR17-FR21)
    funding_visibility: FundingVisibility = FundingVisibility.LIVE
    funding_threshold: Threshold = 10
    backer_visibility: BackerVisibility = BackerVisibility.LECTURER_ONLY
    anonymised_display: bool = False
    external_investors_enabled: bool = False
    show_ranking_to_participants: bool = True
    # Coach (FR12) and data handling (FR33)
    coach_hourly_limit: CoachLimit = 10
    retention_days: Retention = 365
    data_notice: NoticeText | None = Field(
        None, description="Leave empty to use the standard data-handling notice."
    )


class CampaignUpdate(BaseModel):
    """PATCH /campaigns/{id}. Send only the fields that change. `reason` is required once
    the campaign has left draft (every later change is audited with its reason)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: Title | None = None
    module_code: ModuleCode = None
    description: Description | None = None
    opens_at: UtcDatetime | None = None
    closes_at: UtcDatetime | None = None
    student_opening_balance: Balance | None = None
    investor_opening_balance: Balance | None = None
    investment_cap: Cap | None = None
    min_distinct_allocations: MinAllocations | None = None
    exclude_incomplete_wallets: bool | None = None
    scoring_mode: ScoringMode | None = None
    rubric_weight: Weight | None = None
    funding_weight: Weight | None = None
    funding_visibility: FundingVisibility | None = None
    funding_threshold: Threshold | None = None
    backer_visibility: BackerVisibility | None = None
    anonymised_display: bool | None = None
    external_investors_enabled: bool | None = None
    show_ranking_to_participants: bool | None = None
    coach_hourly_limit: CoachLimit | None = None
    retention_days: Retention | None = None
    data_notice: NoticeText | None = None
    reason: Reason | None = None


class TransitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    to: CampaignStatus
    reason: Reason | None = None


class CloneRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: Title


class CampaignDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    confirm_title: str | None = Field(
        None, max_length=200, description="The campaign title, typed to confirm. Required once the campaign has left draft or has participants."
    )


class CampaignDeletionPreview(BaseModel):
    title: str
    status: str
    confirmation_required: bool = Field(description="True when the title must be typed to confirm.")
    teams: int
    students: int
    investors: int
    submissions: int
    investments: int


class CampaignDeleted(BaseModel):
    id: UUID
    title: str
    teams: int
    students: int
    investors: int
    submissions: int
    investments: int
    files: int = Field(description="Uploaded files removed from storage.")


# --------------------------------------------------------------------------- detail
class CampaignViewer(BaseModel):
    """Who is looking at the campaign and what they hold in it."""

    role: str
    is_owner: bool
    team_id: UUID | None = None
    team_name: str | None = None
    team_code: str | None = None
    wallet_id: UUID | None = None
    notice_version: int
    notice_acknowledged: bool


class CampaignTimeline(BaseModel):
    """When the campaign last entered each lifecycle state (full history is in the audit log)."""

    created_at: datetime
    opened_at: datetime | None
    funding_started_at: datetime | None
    locked_at: datetime | None
    review_started_at: datetime | None
    published_at: datetime | None
    archived_at: datetime | None


class TransitionOption(BaseModel):
    """One lifecycle move the lecturer can make from the current state, with the reasons
    it is blocked right now (so the interface can explain a disabled button)."""

    to: CampaignStatus
    label: str
    kind: Literal["advance", "reopen", "archive"]
    allowed: bool
    requires_reason: bool
    problems: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class FieldLock(BaseModel):
    fields: list[str]
    reason: str


class CampaignManage(BaseModel):
    """Lecturer-only part of the campaign detail."""

    funding_threshold: int
    show_ranking_to_participants: bool
    coach_hourly_limit: int
    cloned_from_id: UUID | None
    updated_at: datetime
    reason_required: bool
    locked_fields: list[str]
    locks: list[FieldLock]
    transitions: list[TransitionOption]
    funding_weight_note: str | None = None


class CampaignDetail(BaseModel):
    """GET /campaigns/{id}. Participants receive the rules they play by
    and the data notice; `manage` is present only for the owning lecturer."""

    id: UUID
    title: str
    module_code: str | None
    description: str
    status: CampaignStatus
    status_label: str
    status_description: str
    opens_at: datetime | None
    closes_at: datetime | None
    days_left: int | None
    lecturer_name: str
    student_opening_balance: int
    investor_opening_balance: int
    investment_cap: int
    min_distinct_allocations: int
    exclude_incomplete_wallets: bool
    scoring_mode: ScoringMode
    rubric_weight: float
    funding_weight: float
    funding_visibility: FundingVisibility
    backer_visibility: BackerVisibility
    anonymised_display: bool
    external_investors_enabled: bool
    data_notice: str
    retention_days: int
    settings_version: int
    timeline: CampaignTimeline
    viewer: CampaignViewer
    manage: CampaignManage | None = None


class CampaignUpdateResult(BaseModel):
    campaign: CampaignDetail
    changes: dict[str, list[Any]] = Field(description="field -> [old value, new value]")
    settings_version: int
    wallets_updated: int = 0
    warnings: list[str] = Field(default_factory=list)


class TransitionResult(BaseModel):
    campaign: CampaignDetail
    from_status: CampaignStatus
    to_status: CampaignStatus
    warnings: list[str] = Field(default_factory=list)
    stale_judge_runs: int = 0
    cancelled_judge_runs: int = Field(
        0, description="Queued, running or waiting judging runs cancelled by a reopen or an archive."
    )


class CloneCopied(BaseModel):
    rubric: bool
    criteria: int
    rubric_chunks: int
    brief: bool
    brief_chunks: int
    files: int


class CloneResult(BaseModel):
    campaign: CampaignDetail
    copied: CloneCopied


# --------------------------------------------------------------------------- list
class CampaignStats(BaseModel):
    teams: int
    students: int
    investors: int
    raised: int
    proposals_ready: int
    submissions: int


class CampaignListViewer(BaseModel):
    role: str
    team_id: UUID | None = None
    team_name: str | None = None
    team_code: str | None = None
    wallet_id: UUID | None = None
    balance: int | None = None
    invested: int | None = None
    notice_acknowledged: bool


class CampaignListItem(BaseModel):
    id: UUID
    title: str
    module_code: str | None
    description: str
    status: CampaignStatus
    status_label: str
    opens_at: datetime | None
    closes_at: datetime | None
    days_left: int | None
    lecturer_name: str
    created_at: datetime
    stats: CampaignStats | None = None
    viewer: CampaignListViewer | None = None


class CampaignList(BaseModel):
    campaigns: list[CampaignListItem]


# --------------------------------------------------------------------------- overview
class StepAction(BaseModel):
    label: str
    target: str = Field(description="Where the interface should take the lecturer, e.g. rubric, teams, controls.")


class ChecklistItem(BaseModel):
    key: str
    title: str
    done: bool
    hint: str
    action: StepAction | None = None


class NextStep(BaseModel):
    key: str
    title: str
    text: str
    action: StepAction | None = None


class OverviewStats(BaseModel):
    teams: int
    students: int
    investors: int
    raised: int = Field(description="Net virtual dollars currently invested across all teams.")
    investments: int = Field(description="Investments placed and not withdrawn.")
    proposals_ready: int
    submissions: int
    unspent: int = Field(description="Virtual dollars still unspent in every active wallet.")
    investor_unspent: int = Field(description="Unspent virtual dollars of external investors (the investor pool).")


class TeamFunding(BaseModel):
    """Listed alphabetically with no rank or medal, even for the lecturer."""

    team_id: UUID
    name: str
    code: str
    color_index: int
    low_visibility: bool
    total: int
    backers: int
    investments: int


class KindCompletion(BaseModel):
    total: int
    complete: int


class WalletCompletion(BaseModel):
    total: int
    complete: int
    percent: int
    min_required: int
    students: KindCompletion
    investors: KindCompletion


class CampaignOverview(BaseModel):
    campaign_id: UUID
    title: str
    status: CampaignStatus
    status_label: str
    days_left: int | None
    opens_at: datetime | None
    closes_at: datetime | None
    stats: OverviewStats
    checklist: list[ChecklistItem]
    checklist_done: int
    checklist_total: int
    funding_by_team: list[TeamFunding]
    wallet_completion: WalletCompletion
    next_step: NextStep | None = None
