"""/api routes: the hint-only Pitch Coach (module G; SPEC 4.8, FR9-FR12, FR28).

Who may call what:
  team members   check a draft, ask a question, read their own history and allowance
                 (asking only while the campaign is open or funding)
  lecturer       per-team usage counts and timestamps, never content (formative privacy, FR6)

A Coach request is a background job (app.services.coach): the two POST endpoints check
access and the hourly limit, reserve the session and answer at once with HTTP 202 and the
session `in_progress`; the browser then polls GET .../coach/sessions/{session_id} until it
is completed, refused or failed. So no web request ever waits for an AI model (CloudFront
allows 60 s, API Gateway 29 s). A question the boundary rules refuse is answered at once
with HTTP 200. The POST views take the signed-in user rather than a request-wide
transaction, because the service opens its own short transactions.
"""

from __future__ import annotations

import uuid

from flask import Response
from pydantic import BaseModel, Field

from app.core.context import CurrentUser, Scope
from app.schemas.coach import (
    AskRequest,
    CoachLimits,
    CoachRequestOut,
    CoachSessionList,
    CoachSessionOut,
    CoachUsage,
    ReviewRequest,
)
from app.services import coach as service
from app.web.params import CampaignPath, TeamPath
from app.web.routing import LECTURER, STUDENT, PFBlueprint, respond
from app.web.security import client_ip

bp = PFBlueprint("coach", __name__, tag="coach")

_ACCEPTED = {202: CoachRequestOut, 200: CoachRequestOut}


class SessionsQuery(BaseModel):
    limit: int = Field(20, ge=1, le=100)
    offset: int = Field(0, ge=0, le=100_000)


class TeamSessionPath(BaseModel):
    team_id: uuid.UUID
    session_id: uuid.UUID


def _accepted(out: CoachRequestOut) -> Response:
    """202 while the worker is still answering; 200 when the answer is already final."""
    return respond(out, CoachRequestOut, 202 if out.status == "in_progress" else 200)


@bp.post(
    "/teams/<team_id>/coach/review", response_model=CoachRequestOut, status_code=202, responses=_ACCEPTED,
    roles=STUDENT, transaction=False, body_optional=True,
    summary="Check my draft: one gap flag per rubric criterion, quoting the rubric (members, FR9). "
    "Answers 202 with the session in_progress; poll the session for the result",
)
async def review(user: CurrentUser, path: TeamPath, body: ReviewRequest) -> Response:
    """Without a body (or without `draft_text`) the Coach reads the team's current proposal."""
    draft_text = body.draft_text if body is not None else None
    return _accepted(await service.review(user, client_ip(), path.team_id, draft_text))


@bp.post(
    "/teams/<team_id>/coach/ask", response_model=CoachRequestOut, status_code=202, responses=_ACCEPTED,
    roles=STUDENT, transaction=False,
    summary="Ask the Coach what a requirement means; prohibited requests are refused with an explanation "
    "(members, FR10, FR28). 202 in_progress, or 200 when the boundary rules refuse at once",
)
async def ask(user: CurrentUser, path: TeamPath, body: AskRequest) -> Response:
    return _accepted(await service.ask(user, client_ip(), path.team_id, body.question))


@bp.get(
    "/teams/<team_id>/coach/sessions/<session_id>", response_model=CoachSessionOut, roles=STUDENT,
    summary="One Coach request of the team: poll it while its status is in_progress (members)",
)
async def session(s: Scope, path: TeamSessionPath) -> CoachSessionOut:
    return await service.get_session(s, path.team_id, path.session_id)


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
