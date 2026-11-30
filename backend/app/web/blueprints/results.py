"""/api results routes (module H; SPEC 4.10, IR 3.6.1): the published outcome of a campaign.

One endpoint, role-aware: the lecturer sees everything; a student sees the podium, their
own team's scorecard and (if the lecturer allows it) the ranking order without other
teams' scores; an investor sees the podium, funding and the awards of the teams they
backed - never a rubric or composite score. Plus the lecturer's list of teams without any
judge score before publishing (B2).
"""

from __future__ import annotations

from app.core.context import Scope
from app.schemas.awards import UnscoredTeamsOut
from app.schemas.judging import ResultsOut
from app.services import awards
from app.web.params import CampaignPath
from app.web.routing import LECTURER, MEMBER, PFBlueprint

bp = PFBlueprint("results", __name__, tag="results")


@bp.get(
    "/campaigns/<campaign_id>/awards/unscored", response_model=UnscoredTeamsOut, roles=LECTURER,
    summary="Teams whose rubric score counts as 0 because the judging run holds no score for them (lecturer)",
)
async def unscored_teams(s: Scope, path: CampaignPath) -> UnscoredTeamsOut:
    """B2: shown before publishing, so a 0 in the ranking is never a silent surprise. Each
    entry says why (no proposal, still processing, unreadable, ready only after the run)."""
    return await awards.unscored_teams_view(s, path.campaign_id)


@bp.get(
    "/campaigns/<campaign_id>/results", response_model=ResultsOut, roles=MEMBER,
    summary="Published results, shaped for the viewer's role (after publication)",
)
async def campaign_results(s: Scope, path: CampaignPath) -> ResultsOut:
    return await awards.results_view(s, path.campaign_id)
