"""Loading campaigns and teams with the right permission checks.

Row-level security already hides rows the caller may not see, so a missing row becomes
a 404 here. These helpers add the application-level checks on top (role, lifecycle state,
team membership) and produce friendly error messages.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select

from app.core.context import Scope
from app.core.errors import Forbidden, InvalidState, NotFound
from app.db.enums import CampaignStatus
from app.db.models import Campaign, Team, TeamMember, Wallet

STATUS_LABEL: dict[str, str] = {
    "draft": "Draft",
    "open": "Open",
    "funding": "Funding",
    "locked": "Locked",
    "review": "In review",
    "published": "Published",
    "archived": "Archived",
}

# Lifecycle groupings used across modules.
UPLOAD_STATES = (CampaignStatus.OPEN, CampaignStatus.FUNDING)        # teams may upload (FR7)
COACH_STATES = (CampaignStatus.OPEN, CampaignStatus.FUNDING)         # Coach is active
INVEST_STATES = (CampaignStatus.FUNDING,)                            # investment window
JUDGE_STATES = (CampaignStatus.LOCKED, CampaignStatus.REVIEW)        # Judge may run
FINISHED_STATES = (CampaignStatus.PUBLISHED, CampaignStatus.ARCHIVED)
TEAM_EDIT_STATES = (CampaignStatus.DRAFT, CampaignStatus.OPEN, CampaignStatus.FUNDING)


async def load_campaign(s: Scope, campaign_id: uuid.UUID) -> Campaign:
    campaign = await s.session.get(Campaign, campaign_id)
    if campaign is None:
        raise NotFound("That campaign does not exist or you do not have access to it.")
    return campaign


def require_lecturer(s: Scope, campaign: Campaign) -> None:
    """Only the owning lecturer manages a campaign. (RLS already limits lecturers to their
    own campaigns; the role check stops participants.)"""
    if s.user.role != "lecturer" or campaign.owner_lecturer_id != s.user.id:
        raise Forbidden("Only the lecturer who owns this campaign can do that.")


def require_status(campaign: Campaign, allowed: tuple[str, ...] | list[str], action: str) -> None:
    if campaign.status not in [str(a) for a in allowed]:
        allowed_labels = ", ".join(STATUS_LABEL[str(a)] for a in allowed)
        raise InvalidState(
            f"You cannot {action} while the campaign is {STATUS_LABEL.get(campaign.status, campaign.status)}. "
            f"This is possible when it is: {allowed_labels}.",
            details={"status": campaign.status, "allowed": [str(a) for a in allowed]},
        )


def require_not_archived(campaign: Campaign) -> None:
    if campaign.status == CampaignStatus.ARCHIVED:
        raise InvalidState("This campaign is archived and read-only.", code="ARCHIVED")


async def load_team(s: Scope, team_id: uuid.UUID, *, include_removed: bool = False) -> Team:
    team = await s.session.get(Team, team_id)
    if team is None or (team.removed_at is not None and not include_removed):
        raise NotFound("That team does not exist or you do not have access to it.")
    return team


def is_team_member(s: Scope, team_id: uuid.UUID) -> bool:
    return team_id in s.ctx.team_ids


async def require_team_member(s: Scope, team_id: uuid.UUID) -> Team:
    team = await load_team(s, team_id)
    if s.user.role != "student" or not is_team_member(s, team_id):
        raise Forbidden("Only members of this team can do that.")
    return team


async def require_team_member_or_lecturer(s: Scope, team_id: uuid.UUID) -> Team:
    team = await load_team(s, team_id)
    if s.user.role == "lecturer":
        campaign = await load_campaign(s, team.campaign_id)
        require_lecturer(s, campaign)
        return team
    if s.user.role == "student" and is_team_member(s, team_id):
        return team
    raise Forbidden("Only this team's members and its lecturer can see that.")


async def my_team(s: Scope, campaign_id: uuid.UUID) -> Team | None:
    """The signed-in student's (active) team in a campaign, if any."""
    if s.user.role != "student":
        return None
    row = await s.session.execute(
        select(Team)
        .join(TeamMember, TeamMember.team_id == Team.id)
        .where(
            TeamMember.user_id == s.user.id,
            TeamMember.campaign_id == campaign_id,
            TeamMember.removed_at.is_(None),
            Team.removed_at.is_(None),
        )
    )
    return row.scalars().first()


async def my_wallet(s: Scope, campaign_id: uuid.UUID) -> Wallet | None:
    row = await s.session.execute(
        select(Wallet).where(Wallet.campaign_id == campaign_id, Wallet.user_id == s.user.id)
    )
    return row.scalars().first()


async def require_participant(s: Scope, campaign_id: uuid.UUID) -> Campaign:
    """Student or investor who takes part in the campaign, or its lecturer."""
    campaign = await load_campaign(s, campaign_id)
    if s.user.role == "lecturer":
        require_lecturer(s, campaign)
        return campaign
    if s.user.role in ("student", "investor") and campaign_id in s.ctx.campaign_ids:
        if s.user.role == "investor" and not campaign.external_investors_enabled:
            raise Forbidden("External investors are not enabled for this campaign.")
        return campaign
    raise Forbidden("You are not part of this campaign.")
