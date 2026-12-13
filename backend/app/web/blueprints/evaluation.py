"""/api evaluation-lab routes (IR 3.8; NFR4, NFR13).

Lecturer-only. The evaluation is a set of ordinary judging runs queued for the background
worker, so starting it returns at once (202) and no request ever waits for a language model
(SPEC 3); progress shows on the pulse like any other run. Runs can start while the Judge
may run (locked / review); results stay readable after publication and archiving.
"""

from __future__ import annotations

from flask import Response

from app.core.context import Scope
from app.schemas.evaluation import (
    BlindMarking,
    EvaluationRunRequest,
    EvaluationSummary,
    MarksRequest,
    MarksSaved,
    StudyStarted,
    StudyStopped,
)
from app.services import evaluation as service
from app.web.downloads import attachment
from app.web.params import CampaignPath
from app.web.routing import LECTURER, PFBlueprint

bp = PFBlueprint("evaluation", __name__, tag="evaluation")


@bp.get(
    "/campaigns/<campaign_id>/evaluation", response_model=EvaluationSummary, roles=LECTURER,
    summary="Evaluation lab: the three checks, the run options and progress (lecturer)",
)
async def evaluation_summary(s: Scope, path: CampaignPath) -> EvaluationSummary:
    return await service.summary(s, path.campaign_id)


@bp.post(
    "/campaigns/<campaign_id>/evaluation/runs", response_model=StudyStarted, status_code=202, roles=LECTURER,
    body_optional=True,
    summary="Judge every proposal again with the Quick or Standard preset (lecturer)",
)
async def start_evaluation(s: Scope, path: CampaignPath, body: EvaluationRunRequest) -> StudyStarted:
    """An empty body means the Quick preset."""
    return await service.start_evaluation(s, path.campaign_id, body or EvaluationRunRequest())


@bp.post(
    "/campaigns/<campaign_id>/evaluation/stop", response_model=StudyStopped, roles=LECTURER,
    summary="Stop the running evaluation; finished judgements still count (lecturer)",
)
async def stop_evaluation(s: Scope, path: CampaignPath) -> StudyStopped:
    return await service.stop_evaluation(s, path.campaign_id)


@bp.get(
    "/campaigns/<campaign_id>/evaluation/blind-marking", response_model=BlindMarking, roles=LECTURER,
    summary="Proposals and criteria for blind marking, without any AI score or team name (lecturer)",
)
async def blind_marking(s: Scope, path: CampaignPath) -> BlindMarking:
    return await service.blind_marking(s, path.campaign_id)


@bp.put(
    "/campaigns/<campaign_id>/evaluation/marks", response_model=MarksSaved, roles=LECTURER,
    summary="Save blind marks for the agreement check (lecturer)",
)
async def save_marks(s: Scope, path: CampaignPath, body: MarksRequest) -> MarksSaved:
    return await service.save_marks(s, path.campaign_id, body)


@bp.get(
    "/campaigns/<campaign_id>/evaluation/export.zip", roles=LECTURER,
    summary="Download the evaluation data: summary.json, scores.csv and agreement.csv (lecturer)",
    responses={200: {"content": {"application/zip": {}}, "description": "A zip of summary.json and two CSV files."}},
)
async def export_evaluation(s: Scope, path: CampaignPath) -> Response:
    content, filename = await service.export_zip(s, path.campaign_id)
    return attachment(content, filename, "application/zip")
