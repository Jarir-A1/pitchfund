"""Request and response bodies for external investors (FR13, FR20; module B)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.db.enums import InvestorType
from app.schemas.campaigns import MAX_MONEY
from app.schemas.teams import Email, InviteOut


def _no_control_characters(value: str | None) -> str | None:
    """Names, organisations and emails are single lines of text. PostgreSQL cannot store a
    NUL character at all, so without this check such input reached the database and
    failed as a 500 instead of a form error (found by tests/test_investors.py)."""
    if value is not None and any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError("Remove the invisible control characters (for example from a copy and paste).")
    return value


def _full_name(value: str) -> str:
    if not value.strip():
        raise ValueError("Enter the investor's full name.")
    return value.strip()


def _opening(value: int) -> int:
    if not 0 <= value <= MAX_MONEY:
        raise ValueError(f"The opening balance must be between V$0 and V${MAX_MONEY:,}.")
    return value


class InvestorInviteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    full_name: Annotated[str, Field(max_length=200), AfterValidator(_no_control_characters), AfterValidator(_full_name)]
    email: Annotated[Email, AfterValidator(_no_control_characters)]
    investor_type: InvestorType
    organisation: Annotated[str, Field(max_length=200), AfterValidator(_no_control_characters)] | None = None
    opening_balance: Annotated[int, AfterValidator(_opening)] | None = Field(
        None, description="Virtual dollars for this investor; defaults to the campaign's investor opening balance."
    )


class InvestorRow(BaseModel):
    user_id: UUID
    wallet_id: UUID
    full_name: str
    email: str
    investor_type: str | None
    organisation: str | None
    opening_balance: int
    invested: int
    balance: int
    distinct_teams: int
    complete: bool
    activated: bool
    revoked: bool
    revoked_at: datetime | None
    invited_at: datetime


class InvestorList(BaseModel):
    campaign_id: UUID
    enabled: bool
    can_invite: bool
    default_opening_balance: int
    min_required: int
    investors: list[InvestorRow]


class InvestorInviteResult(BaseModel):
    investor: InvestorRow
    invite: InviteOut
    reinstated: bool = False
