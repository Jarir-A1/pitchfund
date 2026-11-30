"""/api team submission routes (module F, FR7, FR8).

Who may call what (SPEC 5):
  team members      upload the proposal / slides, set the video link, remove a slot
                    (while the campaign is open or funding)
  members, lecturer read the current version and the version history
"""

from __future__ import annotations

from app.core.context import Scope
from app.schemas.submissions import SubmissionVersion, SubmissionView, VideoRequest
from app.services import submissions as service
from app.web.forms import ProposalUploadForm, SlidesUploadForm, uploaded
from app.web.params import TeamPath, TeamSlotPath
from app.web.routing import ROOM, STUDENT, PFBlueprint

bp = PFBlueprint("submissions", __name__, tag="submissions")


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
