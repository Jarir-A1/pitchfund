"""/api rubric and brief routes (module F, FR4, FR9, FR10).

Who may call what (SPEC 5):
  lecturer (owner)   upload, edit, re-parse and confirm the rubric; upload the brief
  participants       read the CONFIRMED criteria ("What you are marked on") and the brief
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Request, UploadFile

from app.api.deps import CurrentUser, Scope, client_ip, require_roles, scoped
from app.schemas.rubric import BriefView, CriteriaUpdate, RubricView
from app.services import rubric as service

router = APIRouter(tags=["rubric"])

# scope="function": commit before the response is sent (see routes/campaigns.py).
LecturerScope = Annotated[Scope, Depends(scoped("lecturer"), scope="function")]
ReaderScope = Annotated[Scope, Depends(scoped("lecturer", "student", "investor"), scope="function")]
UploadedFile = Annotated[UploadFile, File(description="The document (.pdf, .docx, .txt or .md).")]


@router.post(
    "/campaigns/{campaign_id}/rubric",
    response_model=RubricView,
    summary="Upload a marking rubric; returns the parsed criteria for review (lecturer)",
)
async def upload_rubric(campaign_id: uuid.UUID, s: LecturerScope, file: UploadedFile) -> RubricView:
    return await service.upload_rubric(s, campaign_id, file)


@router.get(
    "/campaigns/{campaign_id}/rubric",
    response_model=RubricView,
    summary="The rubric: current version for the lecturer, confirmed criteria for participants",
)
async def get_rubric(campaign_id: uuid.UUID, s: ReaderScope) -> RubricView:
    return await service.rubric_view(s, campaign_id)


@router.put(
    "/campaigns/{campaign_id}/rubric/criteria",
    response_model=RubricView,
    summary="Replace the parsed criteria before confirming (lecturer)",
)
async def update_criteria(campaign_id: uuid.UUID, body: CriteriaUpdate, s: LecturerScope) -> RubricView:
    return await service.update_criteria(s, campaign_id, body)


@router.post(
    "/campaigns/{campaign_id}/rubric/reparse",
    response_model=RubricView,
    summary="Parse the uploaded rubric again with the AI model (heuristics when offline) (lecturer)",
)
async def reparse_rubric(
    campaign_id: uuid.UUID, request: Request, user: Annotated[CurrentUser, Depends(require_roles("lecturer"))]
) -> RubricView:
    # No request-wide transaction here: the service opens short ones around the model call.
    return await service.reparse_rubric(user, client_ip(request), campaign_id)


@router.post(
    "/campaigns/{campaign_id}/rubric/confirm",
    response_model=RubricView,
    summary="Confirm the criteria: freezes the canonical rubric text and indexes it (lecturer)",
)
async def confirm_rubric(campaign_id: uuid.UUID, s: LecturerScope) -> RubricView:
    return await service.confirm(s, campaign_id)


@router.post(
    "/campaigns/{campaign_id}/brief",
    response_model=BriefView,
    summary="Upload a new version of the assignment brief (lecturer)",
)
async def upload_brief(campaign_id: uuid.UUID, s: LecturerScope, file: UploadedFile) -> BriefView:
    return await service.upload_brief(s, campaign_id, file)


@router.get(
    "/campaigns/{campaign_id}/brief",
    response_model=BriefView,
    summary="The current assignment brief: text and heading sections",
)
async def get_brief(campaign_id: uuid.UUID, s: ReaderScope) -> BriefView:
    return await service.brief_view(s, campaign_id)
