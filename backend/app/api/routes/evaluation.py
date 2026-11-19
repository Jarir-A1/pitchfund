"""/api evaluation-lab routes (module I; IR 3.8; NFR4, NFR5, NFR6, NFR13).

Lecturer-only. Studies are ordinary judging runs queued for the background worker, so
starting one returns at once (202) and no request ever waits for a language model
(SPEC 3); progress arrives as `judge_progress` events like any other run. The lab is
available from `locked` onwards: studies run while the Judge may (locked / review),
results stay readable after publication and archiving.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Body, Depends, Query
from fastapi.responses import Response

from app.api.deps import Scope, scoped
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

router = APIRouter(tags=["evaluation"])

# scope="function": the transaction ends before the response is sent (see routes/campaigns.py).
LecturerScope = Annotated[Scope, Depends(scoped("lecturer"), scope="function")]


@router.get(
    "/campaigns/{campaign_id}/evaluation",
    response_model=EvaluationSummary,
    summary="Evaluation lab: every study's results, citation accuracy, agreement and fairness (lecturer)",
)
async def evaluation_summary(campaign_id: uuid.UUID, s: LecturerScope) -> EvaluationSummary:
    return await service.summary(s, campaign_id)


@router.post(
    "/campaigns/{campaign_id}/evaluation/consistency",
    response_model=StudyStarted,
    status_code=202,
    summary="Start a consistency study: repeated runs at temperature 0.0 and 0.7 (lecturer, NFR4)",
)
async def start_consistency(
    campaign_id: uuid.UUID, s: LecturerScope, body: Annotated[ConsistencyRequest | None, Body()] = None
) -> StudyStarted:
    """An empty body means the default of 5 runs per condition."""
    return await service.start_consistency(s, campaign_id, body or ConsistencyRequest())


@router.post(
    "/campaigns/{campaign_id}/evaluation/order-probe",
    response_model=StudyStarted,
    status_code=202,
    summary="Start an order probe: runs with different random submission orders (lecturer, NFR5)",
)
async def start_order_probe(
    campaign_id: uuid.UUID, s: LecturerScope, body: Annotated[OrderProbeRequest | None, Body()] = None
) -> StudyStarted:
    return await service.start_order_probe(s, campaign_id, body or OrderProbeRequest())


@router.post(
    "/campaigns/{campaign_id}/evaluation/length-probe",
    response_model=StudyStarted,
    status_code=202,
    summary="Start a length probe: judge an original, padded and trimmed copy of one proposal (lecturer)",
)
async def start_length_probe(campaign_id: uuid.UUID, body: LengthProbeRequest, s: LecturerScope) -> StudyStarted:
    return await service.start_length_probe(s, campaign_id, body)


@router.get(
    "/campaigns/{campaign_id}/evaluation/citation-sample",
    response_model=CitationSample,
    summary="A seeded random sample of verified citations to audit by hand (lecturer)",
)
async def citation_sample(
    campaign_id: uuid.UUID, s: LecturerScope, size: Annotated[int, Query(ge=1, le=200)] = 50
) -> CitationSample:
    return await service.citation_sample(s, campaign_id, size)


@router.post(
    "/judge-scores/{score_id}/citation-audit",
    response_model=CitationAuditOut,
    summary="Record whether a verified quotation really supports its score (lecturer)",
)
async def audit_citation(score_id: uuid.UUID, body: CitationAuditRequest, s: LecturerScope) -> CitationAuditOut:
    return await service.audit_citation(s, score_id, body)


@router.get(
    "/campaigns/{campaign_id}/evaluation/blind-marking",
    response_model=BlindMarking,
    summary="Proposals and criteria for blind marking, without any AI score or team name (lecturer)",
)
async def blind_marking(campaign_id: uuid.UUID, s: LecturerScope) -> BlindMarking:
    return await service.blind_marking(s, campaign_id)


@router.put(
    "/campaigns/{campaign_id}/evaluation/marks",
    response_model=MarksSaved,
    summary="Save blind marks for the agreement study (lecturer)",
)
async def save_marks(campaign_id: uuid.UUID, body: MarksRequest, s: LecturerScope) -> MarksSaved:
    return await service.save_marks(s, campaign_id, body)


@router.get(
    "/campaigns/{campaign_id}/evaluation/export.zip",
    response_class=Response,
    summary="Download the evaluation data: CSV per study type plus report.json (lecturer)",
    responses={200: {"content": {"application/zip": {}}, "description": "A zip of CSV files and report.json."}},
)
async def export_evaluation(campaign_id: uuid.UUID, s: LecturerScope) -> Response:
    content, filename = await service.export_zip(s, campaign_id)
    return Response(
        content=content,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
