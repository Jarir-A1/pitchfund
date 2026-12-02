"""/api team submission routes (module F, FR7, FR8).

Who may call what (SPEC 5):
  team members      upload the proposal / slides, set the video link, remove a slot
                    (while the campaign is open or funding)
  members, lecturer read the current version and the version history

Files reach the server in one of two ways:
  multipart   POST .../submission/proposal|slides with the file (local storage; small files)
  direct      (S3 storage, decision D10) POST .../submission/<slot>/direct-upload for a signed
              upload form, the browser POSTs the file straight to S3, then
              POST .../submission/<slot>/direct-upload/complete. A file never passes through
              the web server, so the API also fits AWS Lambda's 6 MB request limit.
"""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel

from app.core.context import Scope
from app.schemas.submissions import (
    DirectUploadComplete,
    DirectUploadRequest,
    DirectUploadTicket,
    SubmissionVersion,
    SubmissionView,
    VideoRequest,
)
from app.services import submissions as service
from app.web.forms import ProposalUploadForm, SlidesUploadForm, uploaded
from app.web.params import TeamPath, TeamSlotPath
from app.web.routing import ROOM, STUDENT, PFBlueprint

bp = PFBlueprint("submissions", __name__, tag="submissions")


class TeamFilePath(BaseModel):
    team_id: uuid.UUID
    slot: Literal["proposal", "slides"]


@bp.get(
    "/teams/<team_id>/submission", response_model=SubmissionView, roles=ROOM,
    summary="The team's current submission and its version history (members, lecturer)",
)
async def get_submission(s: Scope, path: TeamPath) -> SubmissionView:
    return await service.submission_view(s, path.team_id)


@bp.post(
    "/teams/<team_id>/submission/proposal", response_model=SubmissionVersion, roles=STUDENT,
    summary="Upload a new proposal (.pdf or .docx); it is processed in the background (members)",
)
async def upload_proposal(s: Scope, path: TeamPath, form: ProposalUploadForm) -> SubmissionVersion:
    return await service.upload_proposal(s, path.team_id, uploaded(form.file))


@bp.post(
    "/teams/<team_id>/submission/slides", response_model=SubmissionVersion, roles=STUDENT,
    summary="Upload new pitch slides (.pdf, .ppt or .pptx) (members)",
)
async def upload_slides(s: Scope, path: TeamPath, form: SlidesUploadForm) -> SubmissionVersion:
    return await service.upload_slides(s, path.team_id, uploaded(form.file))


@bp.post(
    "/teams/<team_id>/submission/<slot>/direct-upload", response_model=DirectUploadTicket, roles=STUDENT,
    summary="Ask to upload the proposal or slides straight to storage; returns a signed upload form "
    "(or direct=false: use the multipart route) (members, D10)",
)
async def direct_upload(s: Scope, path: TeamFilePath, body: DirectUploadRequest) -> DirectUploadTicket:
    return await service.direct_upload_ticket(s, path.team_id, path.slot, body.filename, body.size)


@bp.post(
    "/teams/<team_id>/submission/<slot>/direct-upload/complete", response_model=SubmissionVersion, roles=STUDENT,
    summary="Confirm a direct upload: the file is checked and saved as the new version (members, D10)",
)
async def complete_direct_upload(s: Scope, path: TeamFilePath, body: DirectUploadComplete) -> SubmissionVersion:
    return await service.complete_direct_upload(s, path.team_id, path.slot, body.token)


@bp.put(
    "/teams/<team_id>/submission/video", response_model=SubmissionVersion, roles=STUDENT,
    summary="Set the pitch video link (https only) (members)",
)
async def set_video(s: Scope, path: TeamPath, body: VideoRequest) -> SubmissionVersion:
    return await service.set_video(s, path.team_id, body.url)


@bp.delete(
    "/teams/<team_id>/submission/<slot>", response_model=SubmissionVersion, roles=STUDENT,
    summary="Remove the proposal, slides or video link (creates a new version) (members)",
)
async def clear_slot(s: Scope, path: TeamSlotPath) -> SubmissionVersion:
    return await service.clear_slot(s, path.team_id, path.slot)
