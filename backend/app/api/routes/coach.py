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

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from app.api.deps import CurrentUser, Scope, client_ip, require_roles, scoped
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

router = APIRouter(tags=["coach"])

Student = Annotated[CurrentUser, Depends(require_roles("student"))]
# scope="function": commit before the response is sent (see routes/campaigns.py).
StudentScope = Annotated[Scope, Depends(scoped("student"), scope="function")]
LecturerScope = Annotated[Scope, Depends(scoped("lecturer"), scope="function")]


@router.post(
    "/teams/{team_id}/coach/review",
    response_model=ReviewResponse,
    summary="Check my draft: one gap flag per rubric criterion, quoting the rubric (members, FR9)",
)
async def review(
    team_id: uuid.UUID, request: Request, user: Student, body: ReviewRequest | None = None
) -> ReviewResponse:
    draft_text = body.draft_text if body is not None else None
    return await service.review(user, client_ip(request), team_id, draft_text)


@router.post(
    "/teams/{team_id}/coach/ask",
    response_model=AskResponse,
    summary="Ask the Coach what a requirement means; prohibited requests are refused with an explanation (members, FR10, FR28)",
)
async def ask(team_id: uuid.UUID, body: AskRequest, request: Request, user: Student) -> AskResponse:
    return await service.ask(user, client_ip(request), team_id, body.question)


@router.get(
    "/teams/{team_id}/coach/sessions",
    response_model=CoachSessionList,
    summary="The team's Coach history, newest first, with kept hints only (members)",
)
async def sessions(
    team_id: uuid.UUID,
    s: StudentScope,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> CoachSessionList:
    return await service.session_history(s, team_id, limit=limit, offset=offset)


@router.get(
    "/teams/{team_id}/coach/limits",
    response_model=CoachLimits,
    summary="The team's Coach allowance for the rolling hour (members, FR12)",
)
async def limits(team_id: uuid.UUID, s: StudentScope) -> CoachLimits:
    return await service.team_limits(s, team_id)


@router.get(
    "/campaigns/{campaign_id}/coach/usage",
    response_model=CoachUsage,
    summary="Coach usage per team: counts and timestamps only, never content (lecturer)",
)
async def usage(campaign_id: uuid.UUID, s: LecturerScope) -> CoachUsage:
    return await service.usage(s, campaign_id)
