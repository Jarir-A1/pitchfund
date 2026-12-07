"""/api judging routes (module H; SPEC 4.9, 4.10): judging runs, evidence scorecards,
score overrides and the lecturer's award decisions.

Every route here is for the campaign's lecturer only: judge scores, failure logs and
award proposals are never shown to participants before publication (IR 3.6.1, FR29).
The Judge itself runs in the background worker; these routes only queue, inspect and
control runs, so no request ever waits for a language model (SPEC 3).
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field

from app.core.context import Scope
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
from app.web.params import CampaignPath, CampaignTeamPath, RunPath, ScorePath
from app.web.routing import LECTURER, PFBlueprint

bp = PFBlueprint("judging", __name__, tag="judging")


class ScorecardQuery(BaseModel):
    run_id: uuid.UUID | None = Field(None, description="Defaults to the run behind the current proposals.")


@bp.get(
    "/campaigns/<campaign_id>/judging", response_model=JudgingOverview, roles=LECTURER,
    summary="Judging page: runs, award proposals and evidence-gate trust checks (lecturer)",
)
async def judging_overview(s: Scope, path: CampaignPath) -> JudgingOverview:
    return await service.overview(s, path.campaign_id)


@bp.post(
    "/campaigns/<campaign_id>/judging/runs", response_model=JudgeRunOut, status_code=202, roles=LECTURER,
    summary="Start an official AI Judge run (lecturer; campaign locked or in review)",
)
async def start_run(s: Scope, path: CampaignPath) -> JudgeRunOut:
    """Queues the run and returns at once (202); progress shows on the pulse (`judge_progress`).
    Refused while another official run is active or when the AI settings do not allow the Judge to run."""
    return await service.start_official_run(s, path.campaign_id)


@bp.get("/judge-runs/<run_id>", response_model=JudgeRunOut, roles=LECTURER, summary="One judging run with its progress (lecturer)")
async def get_run(s: Scope, path: RunPath) -> JudgeRunOut:
    return await service.get_run(s, path.run_id)


@bp.post(
    "/judge-runs/<run_id>/retry", response_model=JudgeRunOut, roles=LECTURER,
    summary="Retry a run that waits for the AI provider or failed (lecturer)",
)
async def retry_run(s: Scope, path: RunPath) -> JudgeRunOut:
    return await service.retry_run(s, path.run_id)


@bp.post(
    "/judge-runs/<run_id>/cancel", response_model=JudgeRunOut, roles=LECTURER, summary="Cancel an active judging run (lecturer)"
)
async def cancel_run(s: Scope, path: RunPath) -> JudgeRunOut:
    return await service.cancel_run(s, path.run_id)


@bp.get(
    "/campaigns/<campaign_id>/judging/teams/<team_id>", response_model=Scorecard, roles=LECTURER,
    summary="A team's scorecard: quotes, offsets, context, attempts, flags, overrides (lecturer)",
)
async def team_scorecard(s: Scope, path: CampaignTeamPath, query: ScorecardQuery) -> Scorecard:
    return await awards.lecturer_scorecard(s, path.campaign_id, path.team_id, query.run_id)


@bp.post(
    "/judge-scores/<score_id>/override", response_model=Scorecard, roles=LECTURER,
    summary="Override one criterion score or mark an escalated one (lecturer, review)",
)
async def override_score(s: Scope, path: ScorePath, body: OverrideRequest) -> Scorecard:
    """Returns the team's updated scorecard; the award proposals are recalculated."""
    return await awards.override_score(s, path.score_id, body)


@bp.put(
    "/campaigns/<campaign_id>/awards/<team_id>", response_model=AwardsOut, roles=LECTURER,
    summary="Set a team's final award; moving an award takes it from its holder (lecturer, review)",
)
async def change_award(s: Scope, path: CampaignTeamPath, body: AwardUpdate) -> AwardsOut:
    return await awards.change_award(s, path.campaign_id, path.team_id, body)


@bp.post(
    "/campaigns/<campaign_id>/awards/publish", response_model=AwardsOut, roles=LECTURER,
    summary="Confirm and publish the awards (lecturer; review -> published)",
)
async def publish_awards(s: Scope, path: CampaignPath, body: PublishRequest) -> AwardsOut:
    return await awards.publish_results(s, path.campaign_id, body)


@bp.post(
    "/campaigns/<campaign_id>/awards/revise", response_model=AwardsOut, roles=LECTURER,
    summary="Reopen published results for revision with a reason (lecturer; published -> review)",
)
async def revise_awards(s: Scope, path: CampaignPath, body: ReviseRequest) -> AwardsOut:
    return await awards.revise_results(s, path.campaign_id, body)
