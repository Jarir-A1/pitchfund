"""/api/campaigns: create, list, view, settings, lifecycle, clone, overview and delete (module B)."""

from __future__ import annotations

from app.core.context import Scope
from app.schemas.campaigns import (
    CampaignCreate,
    CampaignDeleted,
    CampaignDeleteRequest,
    CampaignDeletionPreview,
    CampaignDetail,
    CampaignList,
    CampaignOverview,
    CampaignUpdate,
    CampaignUpdateResult,
    CloneRequest,
    CloneResult,
    TransitionRequest,
    TransitionResult,
)
from app.services import campaigns as service
from app.services import deletion, lifecycle
from app.services.access import load_campaign, require_lecturer, require_participant
from app.web.params import CampaignPath
from app.web.routing import LECTURER, MEMBER, PFBlueprint

bp = PFBlueprint("campaigns", __name__, tag="campaigns")


@bp.get("/campaigns", response_model=CampaignList, roles=MEMBER, summary="List my campaigns")
async def list_campaigns(s: Scope) -> CampaignList:
    """Lecturers: their own campaigns with headline stats. Students and investors: the
    campaigns they take part in, with their team and wallet. Admins have no campaigns."""
    return await service.list_campaigns(s)


@bp.post(
    "/campaigns", response_model=CampaignDetail, status_code=201, roles=LECTURER, summary="Create a campaign (draft)"
)
async def create_campaign(s: Scope, body: CampaignCreate) -> CampaignDetail:
    campaign = await service.create_campaign(s, body)
    return await service.build_detail(s, campaign)


@bp.get("/campaigns/<campaign_id>", response_model=CampaignDetail, roles=MEMBER, summary="Get a campaign (role-aware)")
async def get_campaign(s: Scope, path: CampaignPath) -> CampaignDetail:
    campaign = await require_participant(s, path.campaign_id)
    return await service.build_detail(s, campaign)


@bp.get(
    "/campaigns/<campaign_id>/deletion-preview", response_model=CampaignDeletionPreview, roles=LECTURER,
    summary="What deleting the campaign would remove (owning lecturer)",
)
async def deletion_preview(s: Scope, path: CampaignPath) -> CampaignDeletionPreview:
    return await deletion.deletion_preview(s, path.campaign_id)


@bp.delete(
    "/campaigns/<campaign_id>", response_model=CampaignDeleted, roles=LECTURER, body_optional=True,
    summary="Delete a campaign and everything in it (owning lecturer; the audit log keeps a record)",
)
async def delete_campaign(s: Scope, path: CampaignPath, body: CampaignDeleteRequest) -> CampaignDeleted:
    """Any stage. Once the campaign has left draft or has participants, `confirm_title` must
    repeat its title exactly."""
    return await deletion.delete_campaign(s, path.campaign_id, body or CampaignDeleteRequest())


@bp.patch(
    "/campaigns/<campaign_id>", response_model=CampaignUpdateResult, roles=LECTURER, summary="Change campaign settings"
)
async def update_campaign(s: Scope, path: CampaignPath, body: CampaignUpdate) -> CampaignUpdateResult:
    """Every change is audited with its old and new value; after draft a reason is required."""
    change = await service.update_campaign(s, path.campaign_id, body)
    return CampaignUpdateResult(
        campaign=await service.build_detail(s, change.campaign),
        changes=change.changes,
        settings_version=change.campaign.settings_version,
        wallets_updated=change.wallets_updated,
        warnings=change.warnings,
    )


@bp.post(
    "/campaigns/<campaign_id>/transition", response_model=TransitionResult, roles=LECTURER,
    summary="Move the campaign to its next lifecycle state",
)
async def transition_campaign(s: Scope, path: CampaignPath, body: TransitionRequest) -> TransitionResult:
    """draft -> open -> funding -> locked -> review, reopen (locked -> funding) and archive.
    Publishing and revising results happen on the awards endpoints."""
    outcome = await lifecycle.transition(s, path.campaign_id, body.to, body.reason)
    return TransitionResult(
        campaign=await service.build_detail(s, outcome.campaign),
        from_status=outcome.from_status,
        to_status=outcome.to_status,
        warnings=outcome.warnings,
        stale_judge_runs=outcome.stale_judge_runs,
        cancelled_judge_runs=outcome.cancelled_judge_runs,
    )


@bp.post(
    "/campaigns/<campaign_id>/clone", response_model=CloneResult, status_code=201, roles=LECTURER,
    summary="Start a new cohort from this campaign",
)
async def clone_campaign(s: Scope, path: CampaignPath, body: CloneRequest) -> CloneResult:
    campaign, copied = await service.clone_campaign(s, path.campaign_id, body.title)
    return CloneResult(campaign=await service.build_detail(s, campaign), copied=copied)


@bp.get(
    "/campaigns/<campaign_id>/overview", response_model=CampaignOverview, roles=LECTURER,
    summary="Lecturer overview: stats, setup checklist, funding by team and next step",
)
async def campaign_overview(s: Scope, path: CampaignPath) -> CampaignOverview:
    campaign = await load_campaign(s, path.campaign_id)
    require_lecturer(s, campaign)
    return await service.build_overview(s, campaign)
