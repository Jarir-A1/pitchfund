"""/api/campaigns/{id}/investors: invite, list and remove external investors (module B, FR20)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import Scope, scoped
from app.schemas.investors import InvestorInviteRequest, InvestorInviteResult, InvestorList, InvestorRow
from app.services import investors as service
from app.services.access import load_campaign, require_lecturer

router = APIRouter(tags=["investors"])

# scope="function": commit before the response is sent (see routes/campaigns.py).
LecturerScope = Annotated[Scope, Depends(scoped("lecturer"), scope="function")]


@router.get(
    "/campaigns/{campaign_id}/investors",
    response_model=InvestorList,
    summary="List invited investors and their wallet usage",
)
async def list_investors(campaign_id: uuid.UUID, s: LecturerScope) -> InvestorList:
    campaign = await load_campaign(s, campaign_id)
    require_lecturer(s, campaign)
    return await service.list_investors(s, campaign)


@router.post(
    "/campaigns/{campaign_id}/investors",
    response_model=InvestorInviteResult,
    status_code=201,
    summary="Invite an external investor",
)
async def invite_investor(campaign_id: uuid.UUID, body: InvestorInviteRequest, s: LecturerScope) -> InvestorInviteResult:
    """Requires external investors to be switched on for the campaign (409 INVESTORS_DISABLED)."""
    return await service.invite_investor(s, campaign_id, body)


@router.delete(
    "/campaigns/{campaign_id}/investors/{user_id}",
    response_model=InvestorRow,
    summary="Remove an investor (their investments stay)",
)
async def remove_investor(campaign_id: uuid.UUID, user_id: uuid.UUID, s: LecturerScope) -> InvestorRow:
    campaign = await load_campaign(s, campaign_id)
    return await service.remove_investor(s, campaign, user_id)
