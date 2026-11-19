"""/api judging routes (module H; SPEC 4.9, 4.10): judging runs, evidence scorecards,
score overrides and the lecturer's award decisions.

Every route here is for the campaign's lecturer only: judge scores, failure logs and
award proposals are never shown to participants before publication (IR 3.6.1, FR29).
The Judge itself runs in the background worker; these routes only queue, inspect and
control runs, so no request ever waits for a language model (SPEC 3).
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import Scope, scoped
from app.schemas.judging import (
    AwardsOut,
    AwardUpdate,
    JudgeRunOut,
    JudgingOverview,
    OverrideRequest,
    PublishRequest,
    ReviseRequest,
    Scorecard,
)
from app.services import awards
from app.services import judge as service

router = APIRouter(tags=["judging"])

# scope="function": the transaction ends before the response is sent (see routes/campaigns.py).
LecturerScope = Annotated[Scope, Depends(scoped("lecturer"), scope="function")]


@router.get(
    "/campaigns/{campaign_id}/judging",
    response_model=JudgingOverview,
    summary="Judging page: runs, award proposals and evidence-gate trust checks (lecturer)",
)
async def judging_overview(campaign_id: uuid.UUID, s: LecturerScope) -> JudgingOverview:
    return await service.overview(s, campaign_id)


@router.post(
    "/campaigns/{campaign_id}/judging/runs",
    response_model=JudgeRunOut,
    status_code=202,
    summary="Start an official AI Judge run (lecturer; campaign locked or in review)",
)
async def start_run(campaign_id: uuid.UUID, s: LecturerScope) -> JudgeRunOut:
    """Queues the run and returns at once (202); progress arrives as `judge_progress`
    events. Refused while another official run is active or when NFR3 blocks the Judge."""
    return await service.start_official_run(s, campaign_id)


@router.get("/judge-runs/{run_id}", response_model=JudgeRunOut, summary="One judging run with its progress (lecturer)")
async def get_run(run_id: uuid.UUID, s: LecturerScope) -> JudgeRunOut:
    return await service.get_run(s, run_id)


@router.post(
    "/judge-runs/{run_id}/retry",
    response_model=JudgeRunOut,
    summary="Retry a run that waits for the AI provider or failed (lecturer, NFR14)",
)
async def retry_run(run_id: uuid.UUID, s: LecturerScope) -> JudgeRunOut:
    return await service.retry_run(s, run_id)


@router.post("/judge-runs/{run_id}/cancel", response_model=JudgeRunOut, summary="Cancel an active judging run (lecturer)")
async def cancel_run(run_id: uuid.UUID, s: LecturerScope) -> JudgeRunOut:
    return await service.cancel_run(s, run_id)


@router.get(
    "/campaigns/{campaign_id}/judging/teams/{team_id}",
    response_model=Scorecard,
    summary="A team's scorecard: quotes, offsets, context, attempts, flags, overrides (lecturer)",
)
async def team_scorecard(
    campaign_id: uuid.UUID,
    team_id: uuid.UUID,
    s: LecturerScope,
    run_id: Annotated[uuid.UUID | None, Query(description="Defaults to the run behind the current proposals.")] = None,
) -> Scorecard:
    return await awards.lecturer_scorecard(s, campaign_id, team_id, run_id)


@router.post(
    "/judge-scores/{score_id}/override",
    response_model=Scorecard,
    summary="Override one criterion score or mark an escalated one (lecturer, review; FR30)",
)
async def override_score(score_id: uuid.UUID, body: OverrideRequest, s: LecturerScope) -> Scorecard:
    """Returns the team's updated scorecard; the award proposals are recalculated."""
    return await awards.override_score(s, score_id, body)


@router.put(
    "/campaigns/{campaign_id}/awards/{team_id}",
    response_model=AwardsOut,
    summary="Set a team's final award; moving an award takes it from its holder (lecturer, review)",
)
async def change_award(campaign_id: uuid.UUID, team_id: uuid.UUID, body: AwardUpdate, s: LecturerScope) -> AwardsOut:
    return await awards.change_award(s, campaign_id, team_id, body)


@router.post(
    "/campaigns/{campaign_id}/awards/publish",
    response_model=AwardsOut,
    summary="Confirm and publish the awards (lecturer; review -> published; FR29)",
)
async def publish_awards(campaign_id: uuid.UUID, body: PublishRequest, s: LecturerScope) -> AwardsOut:
    return await awards.publish_results(s, campaign_id, body)


@router.post(
    "/campaigns/{campaign_id}/awards/revise",
    response_model=AwardsOut,
    summary="Reopen published results for revision with a reason (lecturer; published -> review)",
)
async def revise_awards(campaign_id: uuid.UUID, body: ReviseRequest, s: LecturerScope) -> AwardsOut:
    return await awards.revise_results(s, campaign_id, body)
