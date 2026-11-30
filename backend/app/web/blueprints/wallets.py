"""/api wallets: my wallet, investing, withdrawing, and the lecturer's wallet and ledger
views (module D; FR13-FR15, FR31, NFR2).

Who may call what (SPEC 5):
  participants (student / investor)  GET my wallet, POST an investment, POST a withdrawal
  lecturer (owner)                   GET every wallet, GET the paged ledger, CSV export
Every money movement is pre-checked with a friendly error (services.ledger), re-checked by
the database trigger, written to the hash-chained audit log and counted for the pulse.
"""

from __future__ import annotations

import uuid

from flask import Response
from pydantic import BaseModel, Field

from app.core.context import Scope
from app.schemas.wallets import (
    CampaignWallets,
    EntryKind,
    InvestRequest,
    LedgerActionResult,
    LedgerPage,
    MyWallet,
)
from app.services import ledger as service
from app.web.downloads import attachment
from app.web.params import CampaignPath, EntryPath
from app.web.routing import LECTURER, PARTICIPANT, PFBlueprint

bp = PFBlueprint("wallets", __name__, tag="wallets")

MAX_PAGE = 200
# OFFSET is a BIGINT in PostgreSQL: a larger value cannot be sent at all and used to end
# in a 500 instead of a validation error (found by tests/test_ledger_api.py).
PG_BIGINT_MAX = 2**63 - 1


class LedgerQuery(BaseModel):
    limit: int = Field(50, ge=1, le=MAX_PAGE, description="Entries per page (at most 200).")
    offset: int = Field(0, ge=0, le=PG_BIGINT_MAX, description="Entries to skip (newest first).")
    team_id: uuid.UUID | None = Field(None, description="Only entries into this team.")
    user_id: uuid.UUID | None = Field(None, description="Only entries of this wallet owner.")
    entry_type: EntryKind | None = Field(None, description="INVEST or REVERSAL.")


@bp.get("/campaigns/<campaign_id>/wallet", response_model=MyWallet, roles=PARTICIPANT, summary="My wallet in a campaign")
async def my_wallet(s: Scope, path: CampaignPath) -> MyWallet:
    """Opening balance, invested, balance, holdings with cap room, history (newest first) and
    progress towards the minimum number of distinct teams (FR15)."""
    return await service.my_wallet_view(s, path.campaign_id)


@bp.post(
    "/campaigns/<campaign_id>/investments", response_model=LedgerActionResult, status_code=201, roles=PARTICIPANT,
    summary="Invest virtual dollars in a team",
)
async def invest(s: Scope, path: CampaignPath, body: InvestRequest) -> LedgerActionResult:
    """Appends an INVEST row. Refusals carry a stable code: FUNDING_CLOSED, INVALID_AMOUNT,
    TEAM_NOT_FOUND, SELF_INVESTMENT, WALLET_REVOKED, INVESTORS_DISABLED,
    INSUFFICIENT_BALANCE or CAP_EXCEEDED."""
    return await service.invest(s, path.campaign_id, body.team_id, body.amount)


@bp.post(
    "/investments/<entry_id>/withdraw", response_model=LedgerActionResult, status_code=201, roles=PARTICIPANT,
    summary="Withdraw one of my investments",
)
async def withdraw(s: Scope, path: EntryPath) -> LedgerActionResult:
    """Appends a REVERSAL row mirroring the investment (the ledger is append-only, IR 3.6.3).
    Possible while the campaign is open or funding."""
    return await service.withdraw(s, path.entry_id)


@bp.get(
    "/campaigns/<campaign_id>/wallets", response_model=CampaignWallets, roles=LECTURER, summary="Every wallet (lecturer)"
)
async def campaign_wallets(s: Scope, path: CampaignPath) -> CampaignWallets:
    """Owner, kind, balance, invested, distinct teams and completeness (FR15) of every wallet."""
    return await service.campaign_wallets(s, path.campaign_id)


@bp.get(
    "/campaigns/<campaign_id>/ledger", response_model=LedgerPage, roles=LECTURER, summary="The campaign ledger (lecturer)"
)
async def campaign_ledger(s: Scope, path: CampaignPath, query: LedgerQuery) -> LedgerPage:
    """Every ledger entry with team, owner and actor names, newest first."""
    return await service.ledger_page(
        s, path.campaign_id, limit=query.limit, offset=query.offset, team_id=query.team_id,
        user_id=query.user_id, entry_type=query.entry_type,
    )


@bp.get(
    "/campaigns/<campaign_id>/ledger/export.csv", roles=LECTURER, summary="Download the ledger as CSV (lecturer)",
    responses={200: {"content": {"text/csv": {}}, "description": "Every ledger entry, oldest first."}},
)
async def export_ledger(s: Scope, path: CampaignPath) -> Response:
    """The complete append-only ledger, e.g. as evidence attached to the marking record."""
    filename, content = await service.ledger_csv(s, path.campaign_id)
    return attachment(content.encode("utf-8"), filename, "text/csv; charset=utf-8")
