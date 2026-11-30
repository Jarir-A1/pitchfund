"""/api evaluation-lab routes (module I; IR 3.8; NFR4, NFR5, NFR6, NFR13).

Lecturer-only. Studies are ordinary judging runs queued for the background worker, so
starting one returns at once (202) and no request ever waits for a language model
(SPEC 3); progress shows on the pulse like any other run. The lab is available from
`locked` onwards: studies run while the Judge may (locked / review), results stay
readable after publication and archiving.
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
    ConsistencyRequest,
    EvaluationSummary,
    LengthProbeRequest,
    MarksRequest,
    MarksSaved,
    OrderProbeRequest,
    StudyStarted,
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
    summary="Evaluation lab: every study's results, citation accuracy, agreement and fairness (lecturer)",
)
async def evaluation_summary(s: Scope, path: CampaignPath) -> EvaluationSummary:
    return await service.summary(s, path.campaign_id)


@bp.post(
    "/campaigns/<campaign_id>/evaluation/consistency", response_model=StudyStarted, status_code=202, roles=LECTURER,
    body_optional=True,
    summary="Start a consistency study: repeated runs at temperature 0.0 and 0.7 (lecturer, NFR4)",
)
async def start_consistency(s: Scope, path: CampaignPath, body: ConsistencyRequest) -> StudyStarted:
    """An empty body means the default of 5 runs per condition."""
    return await service.start_consistency(s, path.campaign_id, body or ConsistencyRequest())


@bp.post(
    "/campaigns/<campaign_id>/evaluation/order-probe", response_model=StudyStarted, status_code=202, roles=LECTURER,
    body_optional=True,
    summary="Start an order probe: runs with different random submission orders (lecturer, NFR5)",
)
async def start_order_probe(s: Scope, path: CampaignPath, body: OrderProbeRequest) -> StudyStarted:
    return await service.start_order_probe(s, path.campaign_id, body or OrderProbeRequest())


@bp.post(
    "/campaigns/<campaign_id>/evaluation/length-probe", response_model=StudyStarted, status_code=202, roles=LECTURER,
    summary="Start a length probe: judge an original, padded and trimmed copy of one proposal (lecturer)",
)
async def start_length_probe(s: Scope, path: CampaignPath, body: LengthProbeRequest) -> StudyStarted:
    return await service.start_length_probe(s, path.campaign_id, body)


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
