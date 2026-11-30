"""/api teams: the lecturer's team table and management, project rooms and pitch cards (module B).

Who may call what (SPEC 5):
  lecturer (owner)  list, form, rename, remove, add/remove members, regenerate join codes
  team members      edit the pitch card, switch low visibility on or off
  both              open the private project room (FR6)
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.core.context import Scope
from app.schemas.teams import (
    JoinCodeOut,
    LowVisibilityOut,
    LowVisibilityRequest,
    MemberAddRequest,
    MemberResult,
    PitchCard,
    PitchUpdate,
    TeamFormRequest,
    TeamFormResult,
    TeamList,
    TeamRemoveResult,
    TeamRenameRequest,
    TeamRoom,
    TeamRow,
)
from app.services import teams as service
from app.services.access import TEAM_EDIT_STATES, load_campaign, require_lecturer
from app.web.params import CampaignPath, TeamPath, TeamUserPath
from app.web.routing import LECTURER, ROOM, STUDENT, PFBlueprint

bp = PFBlueprint("teams", __name__, tag="teams")


class TeamListQuery(BaseModel):
    include_removed: bool = Field(False, description="Also list removed teams.")


@bp.get(
    "/campaigns/<campaign_id>/teams", response_model=TeamList, roles=LECTURER,
    summary="List the campaign's teams (lecturer)",
)
async def list_teams(s: Scope, path: CampaignPath, query: TeamListQuery) -> TeamList:
    campaign = await load_campaign(s, path.campaign_id)
    require_lecturer(s, campaign)
    return TeamList(
        campaign_id=campaign.id,
        status=campaign.status,
        can_edit=campaign.status in TEAM_EDIT_STATES,
        teams=await service.team_rows(s, campaign, include_removed=query.include_removed),
    )


@bp.post(
    "/campaigns/<campaign_id>/teams", response_model=TeamFormResult, status_code=201, roles=LECTURER,
    summary="Form a team from student emails",
)
async def form_team(s: Scope, path: CampaignPath, body: TeamFormRequest) -> TeamFormResult:
    """Creates missing student accounts, gives every member a wallet and sends invitations.
    With the console email backend each invite carries a `dev_link`."""
    team, campaign, invites = await service.form_team(s, path.campaign_id, body)
    return TeamFormResult(team=await service.team_row(s, campaign, team), invites=invites)


@bp.patch("/teams/<team_id>", response_model=TeamRow, roles=LECTURER, summary="Rename a team (lecturer)")
async def rename_team(s: Scope, path: TeamPath, body: TeamRenameRequest) -> TeamRow:
    team, campaign = await service.rename_team(s, path.team_id, body.name)
    return await service.team_row(s, campaign, team)


@bp.delete(
    "/teams/<team_id>", response_model=TeamRemoveResult, roles=LECTURER, summary="Remove a team and refund its backers"
)
async def remove_team(s: Scope, path: TeamPath) -> TeamRemoveResult:
    return await service.remove_team(s, path.team_id)


@bp.post(
    "/teams/<team_id>/members", response_model=MemberResult, status_code=201, roles=LECTURER,
    summary="Add a student to a team",
)
async def add_member(s: Scope, path: TeamPath, body: MemberAddRequest) -> MemberResult:
    team, campaign, invite = await service.add_member(s, path.team_id, body.email)
    return MemberResult(team=await service.team_row(s, campaign, team), invite=invite)


@bp.delete(
    "/teams/<team_id>/members/<user_id>", response_model=MemberResult, roles=LECTURER,
    summary="Remove a student from a team",
)
async def remove_member(s: Scope, path: TeamUserPath) -> MemberResult:
    team, campaign = await service.remove_member(s, path.team_id, path.user_id)
    return MemberResult(team=await service.team_row(s, campaign, team))


@bp.post(
    "/teams/<team_id>/join-code/regenerate", response_model=JoinCodeOut, roles=LECTURER,
    summary="Replace a team's join code",
)
async def regenerate_join_code(s: Scope, path: TeamPath) -> JoinCodeOut:
    team = await service.regenerate_join_code(s, path.team_id)
    return JoinCodeOut(team_id=team.id, join_code=team.join_code)


@bp.get("/teams/<team_id>/room", response_model=TeamRoom, roles=ROOM, summary="Open a team's private project room")
async def team_room(s: Scope, path: TeamPath) -> TeamRoom:
    return await service.team_room(s, path.team_id)


@bp.patch(
    "/teams/<team_id>/pitch", response_model=PitchCard, roles=STUDENT, summary="Edit the team's pitch card (members)"
)
async def update_pitch(s: Scope, path: TeamPath, body: PitchUpdate) -> PitchCard:
    return await service.update_pitch(s, path.team_id, body)


@bp.post(
    "/teams/<team_id>/low-visibility", response_model=LowVisibilityOut, roles=STUDENT,
    summary="Switch low-visibility mode on or off (members)",
)
async def set_low_visibility(s: Scope, path: TeamPath, body: LowVisibilityRequest) -> LowVisibilityOut:
    """FR20: hides the team from external investors' lists. A reason is required to switch it on."""
    return await service.set_low_visibility(s, path.team_id, body)
