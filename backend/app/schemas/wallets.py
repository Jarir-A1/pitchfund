"""API shapes for wallets, investments and the lecturer's ledger views (FR13-FR15, FR31, NFR2).

Money is always a whole number of virtual dollars ("V$"); the API never sends fractions.
Balances are derived from the append-only ledger (IR 3.6.3), so every figure here is
recomputed from ledger rows on each request.

Class names are unique across app/schemas because the OpenAPI document generates the
frontend's TypeScript types (two models called `TeamFunding` would become an unreadable
`app__schemas__wallets__TeamFunding`).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

EntryKind = Literal["INVEST", "REVERSAL"]
WalletKindName = Literal["student", "investor"]


# --------------------------------------------------------------------------- requests
class InvestRequest(BaseModel):
    """Body of POST /campaigns/{id}/investments."""

    model_config = ConfigDict(
        json_schema_extra={"examples": [{"team_id": "0b7e6a52-2d0b-4b8e-9b55-5f0d2c7a9a11", "amount": 250}]}
    )

    team_id: uuid.UUID = Field(description="The team to back.")
    amount: int = Field(description="Whole virtual dollars to invest. Must be more than 0.")

    @field_validator("amount", mode="before")
    @classmethod
    def _whole_number(cls, value: object) -> object:
        """Accept 250, 250.0 and "250"; refuse fractions and non-numbers with a message a
        student understands. Zero and negative whole numbers pass through on purpose: the
        service refuses them with the stable code INVALID_AMOUNT (SPEC 4.4)."""
        if isinstance(value, bool):  # bool is an int subclass: True must not mean V$1
            raise ValueError("Enter a whole number of virtual dollars, for example 250.")
        if isinstance(value, int):
            return value
        if isinstance(value, float) and value.is_integer():
            return int(value)
        if isinstance(value, str) and value.strip().lstrip("-").isdigit():
            return int(value.strip())
        raise ValueError("Enter a whole number of virtual dollars, for example 250.")


# --------------------------------------------------------------------------- wallet pieces
class WalletSummary(BaseModel):
    """Compact wallet state shown next to the pitch list and after every investment."""

    wallet_id: uuid.UUID
    kind: WalletKindName
    opening: int = Field(description="Opening balance given by the lecturer.")
    invested: int = Field(description="Net virtual dollars currently placed in teams.")
    balance: int = Field(description="Virtual dollars still available to invest.")
    distinct_teams: int = Field(description="Number of different teams currently backed (FR15).")
    min_required: int = Field(description="Distinct teams needed before the wallet counts as complete (FR15).")
    complete: bool = Field(description="True once distinct_teams >= min_required.")
    revoked: bool = Field(description="True when the lecturer withdrew this wallet.")


class WalletHolding(BaseModel):
    """One team the wallet currently backs (net amount > 0)."""

    team_id: uuid.UUID
    display_name: str = Field(description="Team name, or 'Team T04' in anonymised mode (FR19).")
    code: str
    idea: str
    color_index: int
    amount: int = Field(description="Your net investment in this team.")
    cap_left: int = Field(description="How much more you may add before reaching the per-team cap.")
    at_cap: bool
    listed: bool = Field(description="False when the pitch is no longer shown to you (removed or low-visibility).")


class WalletEntry(BaseModel):
    """One ledger row of the signed-in participant (newest first in lists)."""

    id: uuid.UUID
    team_id: uuid.UUID
    display_name: str
    code: str
    idea: str
    entry_type: EntryKind
    amount: int
    created_at: datetime
    reversal_of: uuid.UUID | None = Field(description="For a REVERSAL: the investment it cancels.")
    reversed: bool = Field(description="For an INVEST: true once it has been withdrawn or refunded.")
    can_withdraw: bool = Field(description="True when this investment can be withdrawn right now.")
    note: str | None = Field(description="Set on refunds, e.g. when the lecturer removed the team.")
    listed: bool = Field(description="False when the pitch is no longer shown to you (removed or low-visibility).")


class MyWallet(BaseModel):
    """GET /campaigns/{id}/wallet - the participant's wallet page (FR13-FR15)."""

    wallet_id: uuid.UUID
    campaign_id: uuid.UUID
    campaign_status: str
    kind: WalletKindName
    opening: int
    invested: int
    balance: int
    cap: int = Field(description="Per-team investment cap set by the lecturer (FR3).")
    distinct_teams: int
    min_required: int
    complete: bool
    remaining_to_complete: int = Field(description="More distinct teams to back before the wallet is complete.")
    teams_at_cap: int
    revoked: bool
    can_invest: bool
    invest_note: str | None = Field(description="Why investing is not possible right now, if it is not.")
    holdings: list[WalletHolding]
    entries: list[WalletEntry]


class TeamFundingSnapshot(BaseModel):
    """A team's funding as the CALLER may see it, returned after investing or withdrawing."""

    team_id: uuid.UUID
    display_name: str
    total: int | None = Field(description="Team total, or null when hidden from you (FR17).")
    backers: int | None
    totals_visible: bool
    my_investment: int
    cap_left: int


class LedgerActionResult(BaseModel):
    """Result of an investment or a withdrawal. `entry` is the new ledger row."""

    message: str = Field(description="Plain-English confirmation for a toast.")
    entry: WalletEntry
    wallet: WalletSummary
    team: TeamFundingSnapshot


# --------------------------------------------------------------------------- lecturer views
class CampaignWalletRow(BaseModel):
    """One wallet in the lecturer's wallet table (SPEC 4.4)."""

    wallet_id: uuid.UUID
    user_id: uuid.UUID
    owner_name: str
    email: str
    kind: WalletKindName
    team_id: uuid.UUID | None = Field(description="Student's team in this campaign, if any.")
    team_name: str | None
    opening: int
    invested: int
    balance: int
    distinct_teams: int
    min_required: int
    complete: bool
    revoked: bool
    last_activity_at: datetime | None


class CampaignWalletTotals(BaseModel):
    wallets: int
    active: int = Field(description="Wallets that have not been revoked.")
    complete: int = Field(description="Active wallets that meet the minimum distinct allocations (FR15).")
    completion_rate: float = Field(description="complete / active, 0..1 (0 when there are no active wallets).")
    opening_total: int
    invested_total: int
    balance_total: int


class CampaignWallets(BaseModel):
    """GET /campaigns/{id}/wallets - every wallet of the campaign (lecturer only)."""

    campaign_id: uuid.UUID
    min_distinct_allocations: int
    exclude_incomplete_wallets: bool
    totals: CampaignWalletTotals
    wallets: list[CampaignWalletRow]


class LedgerRow(BaseModel):
    """One ledger entry with names, for the lecturer's ledger table."""

    id: uuid.UUID
    created_at: datetime
    entry_type: EntryKind
    amount: int
    team_id: uuid.UUID
    team_name: str
    team_code: str
    wallet_id: uuid.UUID
    investor_id: uuid.UUID = Field(description="The wallet owner (student or external investor).")
    investor_name: str
    investor_kind: WalletKindName
    reversal_of: uuid.UUID | None
    reversed: bool
    actor_user_id: uuid.UUID | None = Field(description="Who wrote the row (differs from the owner for refunds).")
    actor_name: str | None
    note: str | None


class LedgerPage(BaseModel):
    """GET /campaigns/{id}/ledger - newest first, paged (lecturer only)."""

    items: list[LedgerRow]
    total: int
    limit: int
    offset: int
    has_more: bool
