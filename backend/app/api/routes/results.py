"""/api results route (module H; SPEC 4.10, IR 3.6.1): the published outcome of a campaign.

One endpoint, role-aware: the lecturer sees everything; a student sees the podium, their
own team's scorecard and (if the lecturer allows it) the ranking order without other
teams' scores; an investor sees the podium, funding and the awards of the teams they
backed - never a rubric or composite score.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import Scope, scoped
from app.schemas.awards import UnscoredTeamsOut
from app.schemas.judging import ResultsOut
from app.services import awards

router = APIRouter(tags=["results"])

ParticipantScope = Annotated[Scope, Depends(scoped("lecturer", "student", "investor"), scope="function")]
LecturerScope = Annotated[Scope, Depends(scoped("lecturer"), scope="function")]


@router.get(
    "/campaigns/{campaign_id}/awards/unscored",
    response_model=UnscoredTeamsOut,
    summary="Teams whose rubric score counts as 0 because the judging run holds no score for them (lecturer)",
)
async def unscored_teams(campaign_id: uuid.UUID, s: LecturerScope) -> UnscoredTeamsOut:
    """B2: shown before publishing, so a 0 in the ranking is never a silent surprise. Each
    entry says why (no proposal, still processing, unreadable, ready only after the run)."""
    return await awards.unscored_teams_view(s, campaign_id)


@router.get(
    "/campaigns/{campaign_id}/results",
    response_model=ResultsOut,
    summary="Published results, shaped for the viewer's role (after publication)",
)
async def campaign_results(campaign_id: uuid.UUID, s: ParticipantScope) -> ResultsOut:
    return await awards.results_view(s, campaign_id)
