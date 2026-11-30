"""/api pitches: browse the campaign's pitches, open a pitch page, read the full proposal
(module D; FR16-FR21).

Who may call: students and external investors taking part in the campaign, and the
lecturer who owns it (SPEC 5, "P,L"). Every payload is shaped for the caller by
services.pitches (anonymised names, hidden totals, low-visibility teams, no leaderboard
while the campaign runs).
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.core.context import Scope
from app.schemas.pitches import FilterKey, PitchBrowse, PitchPage, PitchProposal, SortKey
from app.services import pitches as service
from app.web.params import CampaignPath, TeamPath
from app.web.routing import MEMBER, PFBlueprint

bp = PFBlueprint("pitches", __name__, tag="pitches")


class BrowseQuery(BaseModel):
    sort: SortKey | None = Field(
        None, description="shuffled (default) | name | not_backed_first; funding sorts only when allowed (FR21)."
    )
    q: str | None = Field(None, max_length=100, description="Search the idea, summary and visible name.")
    filter_: FilterKey = Field("all", alias="filter", description="all | backed | not_backed")


@bp.get(
    "/campaigns/<campaign_id>/pitches", response_model=PitchBrowse, roles=MEMBER, summary="Browse the campaign's pitch cards"
)
async def browse_pitches(s: Scope, path: CampaignPath, query: BrowseQuery) -> PitchBrowse:
    """One card per team listed for you, plus your wallet and the campaign's visibility
    rules. A sort you may not use falls back to the fair shuffled order with `sort_note`."""
    return await service.browse_pitches(s, path.campaign_id, sort=query.sort, q=query.q, filter_=query.filter_)


@bp.get("/teams/<team_id>/pitch", response_model=PitchPage, roles=MEMBER, summary="Open a team's pitch page")
async def pitch_page(s: Scope, path: TeamPath) -> PitchPage:
    """Card, members (unless anonymised), video with an embeddable player URL, funding as you
    may see it, named backers when widened (FR18) and your own position on the team."""
    return await service.pitch_page(s, path.team_id)


@bp.get("/teams/<team_id>/proposal", response_model=PitchProposal, roles=MEMBER, summary="Read a team's full proposal")
async def team_proposal(s: Scope, path: TeamPath) -> PitchProposal:
    """The current proposal's normalised text behind the card (FR16). 404 PROPOSAL_NOT_AVAILABLE
    when no processed proposal exists; 409 PROPOSAL_NOT_YET_VISIBLE for other teams before the
    funding window opens (IR 3.4.5)."""
    return await service.proposal_text(s, path.team_id)
