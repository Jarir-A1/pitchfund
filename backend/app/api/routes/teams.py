"""/api teams: the lecturer's team table and management, project rooms and pitch cards (module B).

Who may call what (SPEC 5):
  lecturer (owner)  list, form, rename, remove, add/remove members, regenerate join codes
  team members      edit the pitch card, switch low visibility on or off
  both              open the private project room (FR6)
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import Scope, scoped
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

router = APIRouter(tags=["teams"])

# scope="function": commit before the response is sent (see routes/campaigns.py).
LecturerScope = Annotated[Scope, Depends(scoped("lecturer"), scope="function")]
StudentScope = Annotated[Scope, Depends(scoped("student"), scope="function")]
RoomScope = Annotated[Scope, Depends(scoped("lecturer", "student"), scope="function")]


@router.get("/campaigns/{campaign_id}/teams", response_model=TeamList, summary="List the campaign's teams (lecturer)")
async def list_teams(
    campaign_id: uuid.UUID,
    s: LecturerScope,
    include_removed: Annotated[bool, Query(description="Also list removed teams.")] = False,
) -> TeamList:
    campaign = await load_campaign(s, campaign_id)
    require_lecturer(s, campaign)
    return TeamList(
        campaign_id=campaign.id,
        status=campaign.status,
        can_edit=campaign.status in TEAM_EDIT_STATES,
        teams=await service.team_rows(s, campaign, include_removed=include_removed),
    )


@router.post(
    "/campaigns/{campaign_id}/teams",
    response_model=TeamFormResult,
    status_code=201,
    summary="Form a team from student emails",
)
async def form_team(campaign_id: uuid.UUID, body: TeamFormRequest, s: LecturerScope) -> TeamFormResult:
    """Creates missing student accounts, gives every member a wallet and sends invitations.
    With the console email backend each invite carries a `dev_link`."""
    team, campaign, invites = await service.form_team(s, campaign_id, body)
    return TeamFormResult(team=await service.team_row(s, campaign, team), invites=invites)


@router.patch("/teams/{team_id}", response_model=TeamRow, summary="Rename a team (lecturer)")
async def rename_team(team_id: uuid.UUID, body: TeamRenameRequest, s: LecturerScope) -> TeamRow:
    team, campaign = await service.rename_team(s, team_id, body.name)
    return await service.team_row(s, campaign, team)


@router.delete("/teams/{team_id}", response_model=TeamRemoveResult, summary="Remove a team and refund its backers")
async def remove_team(team_id: uuid.UUID, s: LecturerScope) -> TeamRemoveResult:
    return await service.remove_team(s, team_id)


@router.post(
    "/teams/{team_id}/members", response_model=MemberResult, status_code=201, summary="Add a student to a team"
)
async def add_member(team_id: uuid.UUID, body: MemberAddRequest, s: LecturerScope) -> MemberResult:
    team, campaign, invite = await service.add_member(s, team_id, body.email)
    return MemberResult(team=await service.team_row(s, campaign, team), invite=invite)


@router.delete(
    "/teams/{team_id}/members/{user_id}", response_model=MemberResult, summary="Remove a student from a team"
)
async def remove_member(team_id: uuid.UUID, user_id: uuid.UUID, s: LecturerScope) -> MemberResult:
    team, campaign = await service.remove_member(s, team_id, user_id)
    return MemberResult(team=await service.team_row(s, campaign, team))


@router.post(
    "/teams/{team_id}/join-code/regenerate", response_model=JoinCodeOut, summary="Replace a team's join code"
)
async def regenerate_join_code(team_id: uuid.UUID, s: LecturerScope) -> JoinCodeOut:
    team = await service.regenerate_join_code(s, team_id)
    return JoinCodeOut(team_id=team.id, join_code=team.join_code)


@router.get("/teams/{team_id}/room", response_model=TeamRoom, summary="Open a team's private project room")
async def team_room(team_id: uuid.UUID, s: RoomScope) -> TeamRoom:
    return await service.team_room(s, team_id)


@router.patch("/teams/{team_id}/pitch", response_model=PitchCard, summary="Edit the team's pitch card (members)")
async def update_pitch(team_id: uuid.UUID, body: PitchUpdate, s: StudentScope) -> PitchCard:
    return await service.update_pitch(s, team_id, body)


@router.post(
    "/teams/{team_id}/low-visibility",
    response_model=LowVisibilityOut,
    summary="Switch low-visibility mode on or off (members)",
)
async def set_low_visibility(team_id: uuid.UUID, body: LowVisibilityRequest, s: StudentScope) -> LowVisibilityOut:
    """FR20: hides the team from external investors' lists. A reason is required to switch it on."""
    return await service.set_low_visibility(s, team_id, body)
