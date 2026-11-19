"""/api pitches: browse the campaign's pitches, open a pitch page, read the full proposal
(module D; FR16-FR21).

Who may call: students and external investors taking part in the campaign, and the
lecturer who owns it (SPEC 5, "P,L"). Every payload is shaped for the caller by
services.pitches (anonymised names, hidden totals, low-visibility teams, no leaderboard
while the campaign runs).
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import Scope, scoped
from app.schemas.pitches import FilterKey, PitchBrowse, PitchPage, PitchProposal, SortKey
from app.services import pitches as service

router = APIRouter(tags=["pitches"])

# scope="function": the transaction ends before the response is sent (see routes/campaigns.py).
ViewerScope = Annotated[Scope, Depends(scoped("lecturer", "student", "investor"), scope="function")]


@router.get(
    "/campaigns/{campaign_id}/pitches",
    response_model=PitchBrowse,
    summary="Browse the campaign's pitch cards",
)
async def browse_pitches(
    campaign_id: uuid.UUID,
    s: ViewerScope,
    sort: Annotated[
        SortKey | None,
        Query(description="shuffled (default) | name | not_backed_first; funding sorts only when allowed (FR21)."),
    ] = None,
    q: Annotated[str | None, Query(max_length=100, description="Search the idea, summary and visible name.")] = None,
    filter_: Annotated[FilterKey, Query(alias="filter", description="all | backed | not_backed")] = "all",
) -> PitchBrowse:
    """One card per team listed for you, plus your wallet and the campaign's visibility
    rules. A sort you may not use falls back to the fair shuffled order with `sort_note`."""
    return await service.browse_pitches(s, campaign_id, sort=sort, q=q, filter_=filter_)


@router.get("/teams/{team_id}/pitch", response_model=PitchPage, summary="Open a team's pitch page")
async def pitch_page(team_id: uuid.UUID, s: ViewerScope) -> PitchPage:
    """Card, members (unless anonymised), video with an embeddable player URL, funding as you
    may see it, named backers when widened (FR18) and your own position on the team."""
    return await service.pitch_page(s, team_id)


@router.get("/teams/{team_id}/proposal", response_model=PitchProposal, summary="Read a team's full proposal")
async def team_proposal(team_id: uuid.UUID, s: ViewerScope) -> PitchProposal:
    """The current proposal's normalised text behind the card (FR16). 404 PROPOSAL_NOT_AVAILABLE
    when no processed proposal exists; 409 PROPOSAL_NOT_YET_VISIBLE for other teams before the
    funding window opens (IR 3.4.5)."""
    return await service.proposal_text(s, team_id)
