"""/api routes: the hint-only Pitch Coach (module G; SPEC 4.8, FR9-FR12, FR28).

Who may call what:
  team members   check a draft, ask a question, read their own history and allowance
                 (asking only while the campaign is open or funding)
  lecturer       per-team usage counts and timestamps, never content (formative privacy, FR6)

The two Coach endpoints take the signed-in user rather than a request-wide transaction:
the service opens short transactions around the model call, because a provider may take
many seconds and must never hold a database transaction open (SPEC 3).
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.core.context import CurrentUser, Scope
from app.schemas.coach import (
    AskRequest,
    AskResponse,
    CoachLimits,
    CoachSessionList,
    CoachUsage,
    ReviewRequest,
    ReviewResponse,
)
from app.services import coach as service
from app.web.params import CampaignPath, TeamPath
from app.web.routing import LECTURER, STUDENT, PFBlueprint
from app.web.security import client_ip

bp = PFBlueprint("coach", __name__, tag="coach")


class SessionsQuery(BaseModel):
    limit: int = Field(20, ge=1, le=100)
    offset: int = Field(0, ge=0, le=100_000)


@bp.post(
    "/teams/<team_id>/coach/review", response_model=ReviewResponse, roles=STUDENT, transaction=False,
    body_optional=True,
    summary="Check my draft: one gap flag per rubric criterion, quoting the rubric (members, FR9)",
)
async def review(user: CurrentUser, path: TeamPath, body: ReviewRequest) -> ReviewResponse:
    """Without a body (or without `draft_text`) the Coach reads the team's current proposal."""
    draft_text = body.draft_text if body is not None else None
    return await service.review(user, client_ip(), path.team_id, draft_text)


@bp.post(
    "/teams/<team_id>/coach/ask", response_model=AskResponse, roles=STUDENT, transaction=False,
    summary="Ask the Coach what a requirement means; prohibited requests are refused with an explanation (members, FR10, FR28)",
)
async def ask(user: CurrentUser, path: TeamPath, body: AskRequest) -> AskResponse:
    return await service.ask(user, client_ip(), path.team_id, body.question)


@bp.get(
    "/teams/<team_id>/coach/sessions", response_model=CoachSessionList, roles=STUDENT,
    summary="The team's Coach history, newest first, with kept hints only (members)",
)
async def sessions(s: Scope, path: TeamPath, query: SessionsQuery) -> CoachSessionList:
    return await service.session_history(s, path.team_id, limit=query.limit, offset=query.offset)


@bp.get(
    "/teams/<team_id>/coach/limits", response_model=CoachLimits, roles=STUDENT,
    summary="The team's Coach allowance for the rolling hour (members, FR12)",
)
async def limits(s: Scope, path: TeamPath) -> CoachLimits:
    return await service.team_limits(s, path.team_id)


@bp.get(
    "/campaigns/<campaign_id>/coach/usage", response_model=CoachUsage, roles=LECTURER,
    summary="Coach usage per team: counts and timestamps only, never content (lecturer)",
)
async def usage(s: Scope, path: CampaignPath) -> CoachUsage:
    return await service.usage(s, path.campaign_id)
