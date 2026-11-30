"""/api/campaigns/{id}/investors: invite, list and remove external investors (module B, FR20)."""

from __future__ import annotations

from app.core.context import Scope
from app.schemas.investors import InvestorInviteRequest, InvestorInviteResult, InvestorList, InvestorRow
from app.services import investors as service
from app.services.access import load_campaign, require_lecturer
from app.web.params import CampaignPath, CampaignUserPath
from app.web.routing import LECTURER, PFBlueprint

bp = PFBlueprint("investors", __name__, tag="investors")


@bp.get(
    "/campaigns/<campaign_id>/investors", response_model=InvestorList, roles=LECTURER,
    summary="List invited investors and their wallet usage",
)
async def list_investors(s: Scope, path: CampaignPath) -> InvestorList:
    campaign = await load_campaign(s, path.campaign_id)
    require_lecturer(s, campaign)
    return await service.list_investors(s, campaign)


@bp.post(
    "/campaigns/<campaign_id>/investors", response_model=InvestorInviteResult, status_code=201, roles=LECTURER,
    summary="Invite an external investor",
)
async def invite_investor(s: Scope, path: CampaignPath, body: InvestorInviteRequest) -> InvestorInviteResult:
    """Requires external investors to be switched on for the campaign (409 INVESTORS_DISABLED)."""
    return await service.invite_investor(s, path.campaign_id, body)


@bp.delete(
    "/campaigns/<campaign_id>/investors/<user_id>", response_model=InvestorRow, roles=LECTURER,
    summary="Remove an investor (their investments stay)",
)
async def remove_investor(s: Scope, path: CampaignUserPath) -> InvestorRow:
    campaign = await load_campaign(s, path.campaign_id)
    return await service.remove_investor(s, campaign, path.user_id)
