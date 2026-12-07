"""Who sees what, in one place (FR17-FR21 and IR 3.6.1).

The database already enforces the hard rules (funding totals and named backers come
from SECURITY DEFINER aggregates that apply FR17/FR18; scores are invisible to investors
and to students before publication). This module holds the DISPLAY rules the API applies
on top, and the explanations the interface shows next to hidden information.

    team_display_name   FR19 anonymised display: "Team T04" instead of the name
    team_listed_for     FR20 low-visibility teams are hidden from external investors
    allowed_sorts       FR21 no ranked leaderboard while a campaign runs
    funding_note        plain-English reason why totals are or are not shown
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass

from app.db.enums import CampaignStatus, FundingVisibility
from app.db.models import Campaign, Team

RUNNING_STATES = (CampaignStatus.OPEN, CampaignStatus.FUNDING)


@dataclass(frozen=True)
class Viewer:
    user_id: uuid.UUID
    role: str  # lecturer | student | investor
    team_ids: frozenset[uuid.UUID] = frozenset()

    @property
    def is_lecturer(self) -> bool:
        return self.role == "lecturer"

    def owns(self, team_id: uuid.UUID) -> bool:
        return team_id in self.team_ids


def viewer_from_scope(scope: object) -> Viewer:
    s = scope  # app.core.context.Scope (kept untyped to avoid an import cycle)
    return Viewer(user_id=s.user.id, role=s.user.role, team_ids=frozenset(s.ctx.team_ids))  # type: ignore[attr-defined]


def team_display_name(viewer: Viewer, campaign: Campaign, team: Team) -> str:
    if campaign.anonymised_display and not viewer.is_lecturer and not viewer.owns(team.id):
        return f"Team {team.code}"
    return team.name


def team_is_anonymised(viewer: Viewer, campaign: Campaign, team: Team) -> bool:
    return campaign.anonymised_display and not viewer.is_lecturer and not viewer.owns(team.id)


def team_listed_for(viewer: Viewer, team: Team) -> bool:
    """Low-visibility teams (FR20) are not shown to external investors."""
    if team.removed_at is not None:
        return False
    if team.low_visibility and viewer.role == "investor":
        return False
    return True


def members_visible(viewer: Viewer, campaign: Campaign, team: Team) -> bool:
    """Member names are hidden whenever the team itself is anonymised."""
    return not team_is_anonymised(viewer, campaign, team)


def leaderboard_allowed(viewer: Viewer, campaign: Campaign) -> bool:
    """FR21: no ranked leaderboard of teams during a campaign (lecturers excepted)."""
    return viewer.is_lecturer or campaign.status not in RUNNING_STATES


def allowed_sorts(viewer: Viewer, campaign: Campaign) -> list[str]:
    base = ["shuffled", "name", "not_backed_first"]
    if leaderboard_allowed(viewer, campaign):
        base += ["most_funded", "least_funded", "most_backers"]
    return base


def shuffle_key(viewer: Viewer, campaign_id: uuid.UUID, team_id: uuid.UUID) -> str:
    """Stable per-viewer pseudo-random order: no team is always first (position effects),
    and the list does not jump around between page loads."""
    return hashlib.sha256(f"{viewer.user_id}:{campaign_id}:{team_id}".encode()).hexdigest()


def funding_note(campaign: Campaign, visible: bool, investments: int | None = None) -> str:
    if visible:
        if campaign.status in (CampaignStatus.PUBLISHED, CampaignStatus.ARCHIVED):
            return "Final funding totals."
        if campaign.funding_visibility == FundingVisibility.LIVE:
            return "Funding totals update live."
        return "Funding totals are now visible."
    mode = campaign.funding_visibility
    if mode == FundingVisibility.LECTURER_ONLY:
        return "Your lecturer keeps funding totals private during this campaign."
    if mode == FundingVisibility.REVEALED_AT_CLOSE:
        return "Funding totals are revealed when the campaign closes."
    if mode == FundingVisibility.HIDDEN_UNTIL_THRESHOLD:
        return f"Funding totals appear after {campaign.funding_threshold} investments have been placed."
    return "Funding totals are hidden."


def can_view_rubric_scores(viewer: Viewer, campaign: Campaign, team_id: uuid.UUID) -> bool:
    """IR 3.6.1: investors never see assessments; students see only their own team's,
    and only after the lecturer publishes."""
    if viewer.is_lecturer:
        return True
    if viewer.role != "student" or not viewer.owns(team_id):
        return False
    return campaign.status in (CampaignStatus.PUBLISHED, CampaignStatus.ARCHIVED) and campaign.published_at is not None
