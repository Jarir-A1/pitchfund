"""/api/campaigns: create, list, view, settings, lifecycle, clone and overview (module B).

Every dependency below uses `scope="function"`: the request transaction then commits when
the handler returns and BEFORE the response is sent, so a client that immediately reads
what it just created always sees it (FastAPI's default would commit after sending).
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import Scope, scoped
from app.schemas.campaigns import (
    CampaignCreate,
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
from app.services import lifecycle
from app.services.access import load_campaign, require_lecturer, require_participant

router = APIRouter(tags=["campaigns"])

LecturerScope = Annotated[Scope, Depends(scoped("lecturer"), scope="function")]
MemberScope = Annotated[Scope, Depends(scoped("lecturer", "student", "investor"), scope="function")]


@router.get("/campaigns", response_model=CampaignList, summary="List my campaigns")
async def list_campaigns(s: MemberScope) -> CampaignList:
    """Lecturers: their own campaigns with headline stats. Students and investors: the
    campaigns they take part in, with their team and wallet. Admins have no campaigns."""
    return await service.list_campaigns(s)


@router.post("/campaigns", response_model=CampaignDetail, status_code=201, summary="Create a campaign (draft)")
async def create_campaign(body: CampaignCreate, s: LecturerScope) -> CampaignDetail:
    campaign = await service.create_campaign(s, body)
    return await service.build_detail(s, campaign)


@router.get("/campaigns/{campaign_id}", response_model=CampaignDetail, summary="Get a campaign (role-aware)")
async def get_campaign(campaign_id: uuid.UUID, s: MemberScope) -> CampaignDetail:
    campaign = await require_participant(s, campaign_id)
    return await service.build_detail(s, campaign)


@router.patch("/campaigns/{campaign_id}", response_model=CampaignUpdateResult, summary="Change campaign settings")
async def update_campaign(campaign_id: uuid.UUID, body: CampaignUpdate, s: LecturerScope) -> CampaignUpdateResult:
    """FR32: every change is audited with its old and new value; after draft a reason is required."""
    change = await service.update_campaign(s, campaign_id, body)
    return CampaignUpdateResult(
        campaign=await service.build_detail(s, change.campaign),
        changes=change.changes,
        settings_version=change.campaign.settings_version,
        wallets_updated=change.wallets_updated,
        warnings=change.warnings,
    )


@router.post(
    "/campaigns/{campaign_id}/transition",
    response_model=TransitionResult,
    summary="Move the campaign to its next lifecycle state",
)
async def transition_campaign(campaign_id: uuid.UUID, body: TransitionRequest, s: LecturerScope) -> TransitionResult:
    """draft -> open -> funding -> locked -> review, reopen (locked -> funding) and archive.
    Publishing and revising results happen on the awards endpoints."""
    outcome = await lifecycle.transition(s, campaign_id, body.to, body.reason)
    return TransitionResult(
        campaign=await service.build_detail(s, outcome.campaign),
        from_status=outcome.from_status,
        to_status=outcome.to_status,
        warnings=outcome.warnings,
        stale_judge_runs=outcome.stale_judge_runs,
        cancelled_judge_runs=outcome.cancelled_judge_runs,
    )


@router.post(
    "/campaigns/{campaign_id}/clone",
    response_model=CloneResult,
    status_code=201,
    summary="Start a new cohort from this campaign",
)
async def clone_campaign(campaign_id: uuid.UUID, body: CloneRequest, s: LecturerScope) -> CloneResult:
    campaign, copied = await service.clone_campaign(s, campaign_id, body.title)
    return CloneResult(campaign=await service.build_detail(s, campaign), copied=copied)


@router.get(
    "/campaigns/{campaign_id}/overview",
    response_model=CampaignOverview,
    summary="Lecturer overview: stats, setup checklist, funding by team and next step",
)
async def campaign_overview(campaign_id: uuid.UUID, s: LecturerScope) -> CampaignOverview:
    campaign = await load_campaign(s, campaign_id)
    require_lecturer(s, campaign)
    return await service.build_overview(s, campaign)
