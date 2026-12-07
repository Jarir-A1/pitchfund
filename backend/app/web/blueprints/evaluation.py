"""/api evaluation-lab routes (module I; IR 3.8; NFR4, NFR5, NFR6, NFR13).

Lecturer-only. The evaluation is a set of ordinary judging runs queued for the background
worker, so starting it returns at once (202) and no request ever waits for a language model
(SPEC 3); progress shows on the pulse like any other run. Runs can start while the Judge
may run (locked / review); results stay readable after publication and archiving.
"""

from __future__ import annotations

from flask import Response
from pydantic import BaseModel, Field

from app.core.context import Scope
from app.schemas.evaluation import (
    BlindMarking,
    CitationAuditOut,
    CitationAuditRequest,
    CitationSample,
    EvaluationRunRequest,
    EvaluationSummary,
    MarksRequest,
    MarksSaved,
    MoreRunsRequest,
    StudyStarted,
    StudyStopped,
)
from app.services import evaluation as service
from app.web.downloads import attachment
from app.web.params import CampaignPath, ScorePath
from app.web.routing import LECTURER, PFBlueprint

bp = PFBlueprint("evaluation", __name__, tag="evaluation")


class SampleQuery(BaseModel):
    size: int = Field(50, ge=1, le=200)


@bp.get(
    "/campaigns/<campaign_id>/evaluation", response_model=EvaluationSummary, roles=LECTURER,
    summary="Evaluation lab: the run plan, progress and every study's results (lecturer)",
)
async def evaluation_summary(s: Scope, path: CampaignPath) -> EvaluationSummary:
    return await service.summary(s, path.campaign_id)


@bp.post(
    "/campaigns/<campaign_id>/evaluation/runs", response_model=StudyStarted, status_code=202, roles=LECTURER,
    body_optional=True,
    summary="Run the evaluation with the Quick or Standard preset: consistency, order and length studies (lecturer)",
)
async def start_evaluation(s: Scope, path: CampaignPath, body: EvaluationRunRequest) -> StudyStarted:
    """An empty body means the Standard preset."""
    return await service.start_evaluation(s, path.campaign_id, body or EvaluationRunRequest())


@bp.post(
    "/campaigns/<campaign_id>/evaluation/stop", response_model=StudyStopped, roles=LECTURER,
    summary="Stop the running evaluation; finished runs stay in the results (lecturer)",
)
async def stop_evaluation(s: Scope, path: CampaignPath) -> StudyStopped:
    return await service.stop_evaluation(s, path.campaign_id)


@bp.post(
    "/campaigns/<campaign_id>/evaluation/more-runs", response_model=StudyStarted, status_code=202, roles=LECTURER,
    body_optional=True,
    summary="Add consistency runs to the latest evaluation, for example after the AI quota resets (lecturer)",
)
async def add_runs(s: Scope, path: CampaignPath, body: MoreRunsRequest) -> StudyStarted:
    return await service.add_runs(s, path.campaign_id, body or MoreRunsRequest())


@bp.get(
    "/campaigns/<campaign_id>/evaluation/citation-sample", response_model=CitationSample, roles=LECTURER,
    summary="A seeded random sample of verified citations to audit by hand (lecturer)",
)
async def citation_sample(s: Scope, path: CampaignPath, query: SampleQuery) -> CitationSample:
    return await service.citation_sample(s, path.campaign_id, query.size)


@bp.post(
    "/judge-scores/<score_id>/citation-audit", response_model=CitationAuditOut, roles=LECTURER,
    summary="Record whether a verified quotation really supports its score (lecturer)",
)
async def audit_citation(s: Scope, path: ScorePath, body: CitationAuditRequest) -> CitationAuditOut:
    return await service.audit_citation(s, path.score_id, body)


@bp.get(
    "/campaigns/<campaign_id>/evaluation/blind-marking", response_model=BlindMarking, roles=LECTURER,
    summary="Proposals and criteria for blind marking, without any AI score or team name (lecturer)",
)
async def blind_marking(s: Scope, path: CampaignPath) -> BlindMarking:
    return await service.blind_marking(s, path.campaign_id)


@bp.put(
    "/campaigns/<campaign_id>/evaluation/marks", response_model=MarksSaved, roles=LECTURER,
    summary="Save blind marks for the agreement study (lecturer)",
)
async def save_marks(s: Scope, path: CampaignPath, body: MarksRequest) -> MarksSaved:
    return await service.save_marks(s, path.campaign_id, body)


@bp.get(
    "/campaigns/<campaign_id>/evaluation/export.zip", roles=LECTURER,
    summary="Download the evaluation data: CSV per study type plus report.json (lecturer)",
    responses={200: {"content": {"application/zip": {}}, "description": "A zip of CSV files and report.json."}},
)
async def export_evaluation(s: Scope, path: CampaignPath) -> Response:
    content, filename = await service.export_zip(s, path.campaign_id)
    return attachment(content, filename, "application/zip")
