"""/api team submission routes (module F, FR7, FR8).

Who may call what (SPEC 5):
  team members      upload the proposal / slides, set the video link, remove a slot
                    (while the campaign is open or funding)
  members, lecturer read the current version and the version history
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, UploadFile

from app.api.deps import Scope, scoped
from app.schemas.submissions import SubmissionVersion, SubmissionView, VideoRequest
from app.services import submissions as service

router = APIRouter(tags=["submissions"])

# scope="function": commit before the response is sent (see routes/campaigns.py).
StudentScope = Annotated[Scope, Depends(scoped("student"), scope="function")]
RoomScope = Annotated[Scope, Depends(scoped("lecturer", "student"), scope="function")]
Slot = Literal["proposal", "slides", "video"]


@router.get(
    "/teams/{team_id}/submission",
    response_model=SubmissionView,
    summary="The team's current submission and its version history (members, lecturer)",
)
async def get_submission(team_id: uuid.UUID, s: RoomScope) -> SubmissionView:
    return await service.submission_view(s, team_id)


@router.post(
    "/teams/{team_id}/submission/proposal",
    response_model=SubmissionVersion,
    summary="Upload a new proposal (.pdf or .docx); it is processed in the background (members)",
)
async def upload_proposal(
    team_id: uuid.UUID,
    s: StudentScope,
    file: Annotated[UploadFile, File(description="The proposal (.pdf or .docx).")],
) -> SubmissionVersion:
    return await service.upload_proposal(s, team_id, file)


@router.post(
    "/teams/{team_id}/submission/slides",
    response_model=SubmissionVersion,
    summary="Upload new pitch slides (.pdf, .ppt or .pptx) (members)",
)
async def upload_slides(
    team_id: uuid.UUID,
    s: StudentScope,
    file: Annotated[UploadFile, File(description="The slides (.pdf, .ppt or .pptx).")],
) -> SubmissionVersion:
    return await service.upload_slides(s, team_id, file)


@router.put(
    "/teams/{team_id}/submission/video",
    response_model=SubmissionVersion,
    summary="Set the pitch video link (https only) (members)",
)
async def set_video(team_id: uuid.UUID, body: VideoRequest, s: StudentScope) -> SubmissionVersion:
    return await service.set_video(s, team_id, body.url)


@router.delete(
    "/teams/{team_id}/submission/{slot}",
    response_model=SubmissionVersion,
    summary="Remove the proposal, slides or video link (creates a new version) (members)",
)
async def clear_slot(team_id: uuid.UUID, slot: Slot, s: StudentScope) -> SubmissionVersion:
    return await service.clear_slot(s, team_id, slot)
