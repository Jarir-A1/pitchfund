"""/api wallets: my wallet, investing, withdrawing, and the lecturer's wallet and ledger
views (module D; FR13-FR15, FR31, NFR2).

Who may call what (SPEC 5):
  participants (student / investor)  GET my wallet, POST an investment, POST a withdrawal
  lecturer (owner)                   GET every wallet, GET the paged ledger, CSV export
Every money movement is pre-checked with a friendly error (services.ledger), re-checked by
the database trigger, written to the hash-chained audit log and announced on the SSE stream.
"""

from __future__ import annotations

import csv
import io
import re
import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from app.api.deps import Scope, scoped
from app.api.routes.audit import csv_safe
from app.db.models import Campaign
from app.schemas.wallets import (
    CampaignWallets,
    EntryKind,
    InvestRequest,
    LedgerActionResult,
    LedgerPage,
    LedgerRow,
    MyWallet,
)
from app.services import ledger as service

router = APIRouter(tags=["wallets"])

# scope="function": the transaction commits before the response is sent, so the client
# that just invested immediately reads its new balance (see routes/campaigns.py).
ParticipantScope = Annotated[Scope, Depends(scoped("student", "investor"), scope="function")]
LecturerScope = Annotated[Scope, Depends(scoped("lecturer"), scope="function")]
MAX_PAGE = 200
# OFFSET is a BIGINT in PostgreSQL: a larger value cannot be sent at all and used to end
# in a 500 instead of a validation error (found by tests/test_ledger_api.py).
PG_BIGINT_MAX = 2**63 - 1


@router.get("/campaigns/{campaign_id}/wallet", response_model=MyWallet, summary="My wallet in a campaign")
async def my_wallet(campaign_id: uuid.UUID, s: ParticipantScope) -> MyWallet:
    """Opening balance, invested, balance, holdings with cap room, history (newest first) and
    progress towards the minimum number of distinct teams (FR15)."""
    return await service.my_wallet_view(s, campaign_id)


@router.post(
    "/campaigns/{campaign_id}/investments",
    response_model=LedgerActionResult,
    status_code=201,
    summary="Invest virtual dollars in a team",
)
async def invest(campaign_id: uuid.UUID, body: InvestRequest, s: ParticipantScope) -> LedgerActionResult:
    """Appends an INVEST row. Refusals carry a stable code: FUNDING_CLOSED, INVALID_AMOUNT,
    TEAM_NOT_FOUND, SELF_INVESTMENT, WALLET_REVOKED, INVESTORS_DISABLED,
    INSUFFICIENT_BALANCE or CAP_EXCEEDED."""
    return await service.invest(s, campaign_id, body.team_id, body.amount)


@router.post(
    "/investments/{entry_id}/withdraw",
    response_model=LedgerActionResult,
    status_code=201,
    summary="Withdraw one of my investments",
)
async def withdraw(entry_id: uuid.UUID, s: ParticipantScope) -> LedgerActionResult:
    """Appends a REVERSAL row mirroring the investment (the ledger is append-only, IR 3.6.3).
    Possible while the campaign is open or funding."""
    return await service.withdraw(s, entry_id)


@router.get("/campaigns/{campaign_id}/wallets", response_model=CampaignWallets, summary="Every wallet (lecturer)")
async def campaign_wallets(campaign_id: uuid.UUID, s: LecturerScope) -> CampaignWallets:
    """Owner, kind, balance, invested, distinct teams and completeness (FR15) of every wallet."""
    return await service.campaign_wallets(s, campaign_id)


@router.get("/campaigns/{campaign_id}/ledger", response_model=LedgerPage, summary="The campaign ledger (lecturer)")
async def campaign_ledger(
    campaign_id: uuid.UUID,
    s: LecturerScope,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE, description="Entries per page (at most 200).")] = 50,
    offset: Annotated[int, Query(ge=0, le=PG_BIGINT_MAX, description="Entries to skip (newest first).")] = 0,
    team_id: Annotated[uuid.UUID | None, Query(description="Only entries into this team.")] = None,
    user_id: Annotated[uuid.UUID | None, Query(description="Only entries of this wallet owner.")] = None,
    entry_type: Annotated[EntryKind | None, Query(description="INVEST or REVERSAL.")] = None,
) -> LedgerPage:
    """Every ledger entry with team, owner and actor names, newest first."""
    return await service.ledger_page(
        s, campaign_id, limit=limit, offset=offset, team_id=team_id, user_id=user_id, entry_type=entry_type
    )


def _filename(campaign: Campaign) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", campaign.title.lower()).strip("-")[:40] or "campaign"
    return f"pitchfund-ledger-{slug}-{datetime.now(UTC):%Y%m%d}.csv"


def _csv_text(rows: list[LedgerRow]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["id", "created_at", "entry_type", "amount", "team_code", "team_name", "wallet_owner", "owner_kind",
         "reversal_of", "reversed", "written_by", "note"]
    )
    for row in reversed(rows):  # oldest first reads like an account statement
        writer.writerow(
            [
                row.id,
                row.created_at.isoformat(),
                row.entry_type,
                row.amount,
                csv_safe(row.team_code),
                csv_safe(row.team_name),
                csv_safe(row.investor_name),
                row.investor_kind,
                row.reversal_of or "",
                "yes" if row.reversed else "no",
                csv_safe(row.actor_name or ""),
                csv_safe(row.note or ""),
            ]
        )
    return "﻿" + buffer.getvalue()  # BOM: Excel then reads names with accents correctly


@router.get(
    "/campaigns/{campaign_id}/ledger/export.csv",
    response_class=Response,
    summary="Download the ledger as CSV (lecturer)",
    responses={200: {"content": {"text/csv": {}}, "description": "Every ledger entry, oldest first."}},
)
async def export_ledger(campaign_id: uuid.UUID, s: LecturerScope) -> Response:
    """The complete append-only ledger, e.g. as evidence attached to the marking record."""
    campaign, rows = await service.ledger_export(s, campaign_id)
    return Response(
        content=_csv_text(rows),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{_filename(campaign)}"'},
    )
