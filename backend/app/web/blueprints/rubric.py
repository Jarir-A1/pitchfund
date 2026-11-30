"""/api rubric and brief routes (module F, FR4, FR9, FR10).

Who may call what (SPEC 5):
  lecturer (owner)   upload, edit, re-parse and confirm the rubric; upload the brief
  participants       read the CONFIRMED criteria ("What you are marked on") and the brief
"""

from __future__ import annotations

from app.core.context import CurrentUser, Scope
from app.schemas.rubric import BriefView, CriteriaUpdate, RubricView
from app.services import rubric as service
from app.web.forms import BriefUploadForm, RubricUploadForm, uploaded
from app.web.params import CampaignPath
from app.web.routing import LECTURER, MEMBER, PFBlueprint
from app.web.security import client_ip

bp = PFBlueprint("rubric", __name__, tag="rubric")


@bp.post(
    "/campaigns/<campaign_id>/rubric", response_model=RubricView, roles=LECTURER,
    summary="Upload a marking rubric; returns the parsed criteria for review (lecturer)",
)
async def upload_rubric(s: Scope, path: CampaignPath, form: RubricUploadForm) -> RubricView:
    return await service.upload_rubric(s, path.campaign_id, uploaded(form.file))


@bp.get(
    "/campaigns/<campaign_id>/rubric", response_model=RubricView, roles=MEMBER,
    summary="The rubric: current version for the lecturer, confirmed criteria for participants",
)
async def get_rubric(s: Scope, path: CampaignPath) -> RubricView:
    return await service.rubric_view(s, path.campaign_id)


@bp.put(
    "/campaigns/<campaign_id>/rubric/criteria", response_model=RubricView, roles=LECTURER,
    summary="Replace the parsed criteria before confirming (lecturer)",
)
async def update_criteria(s: Scope, path: CampaignPath, body: CriteriaUpdate) -> RubricView:
    return await service.update_criteria(s, path.campaign_id, body)


@bp.post(
    "/campaigns/<campaign_id>/rubric/reparse", response_model=RubricView, roles=LECTURER, transaction=False,
    summary="Parse the uploaded rubric again with the AI model (heuristics when offline) (lecturer)",
)
async def reparse_rubric(user: CurrentUser, path: CampaignPath) -> RubricView:
    # No request-wide transaction here: the service opens short ones around the model call.
    return await service.reparse_rubric(user, client_ip(), path.campaign_id)


@bp.post(
    "/campaigns/<campaign_id>/rubric/confirm", response_model=RubricView, roles=LECTURER,
    summary="Confirm the criteria: freezes the canonical rubric text and indexes it (lecturer)",
)
async def confirm_rubric(s: Scope, path: CampaignPath) -> RubricView:
    return await service.confirm(s, path.campaign_id)


@bp.post(
    "/campaigns/<campaign_id>/brief", response_model=BriefView, roles=LECTURER,
    summary="Upload a new version of the assignment brief (lecturer)",
)
async def upload_brief(s: Scope, path: CampaignPath, form: BriefUploadForm) -> BriefView:
    return await service.upload_brief(s, path.campaign_id, uploaded(form.file))


@bp.get(
    "/campaigns/<campaign_id>/brief", response_model=BriefView, roles=MEMBER,
    summary="The current assignment brief: text and heading sections",
)
async def get_brief(s: Scope, path: CampaignPath) -> BriefView:
    return await service.brief_view(s, path.campaign_id)
