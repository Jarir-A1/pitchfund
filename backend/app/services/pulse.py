"""GET /api/campaigns/{id}/pulse: which kinds of change happened, per viewer (IR 2.4.4).

The counters are written by core/events.publish() in the transaction of every change; this
module only decides which of them a viewer may follow. It replaces the per-viewer filter of
the old Server-Sent Events stream with the same rules:

    funding         the lecturer always. Participants only while funding totals are visible
                    to them (FR17, the rule of campaign_team_totals()): counting changes
                    while totals are hidden would reveal how often, and when, teams are
                    backed. External investors get a counter that ignores low-visibility
                    teams (FR20).
    lifecycle,
    settings,
    results         everyone in the campaign
    submission      the lecturer (all teams) and students (their own team only, FR6)
    judge_progress  the lecturer only

`seq` is the sum of what the viewer may follow, so it moves exactly when one of their
counters moves. The answer never holds an amount, a name or another team's id. It costs
one primary-key read of campaign_activity (plus, only in "hidden until threshold" mode,
the totals function that applies FR17).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from app.core.context import Scope
from app.db.enums import FundingVisibility
from app.db.models import Campaign, CampaignActivity
from app.schemas.pulse import PulseOut
from app.services.funding import campaign_totals
from app.services.ledger import require_campaign_viewer
from app.services.pitches import CLOSED_STATES, participant_totals_visible, viewer_sees_totals
from app.services.visibility import Viewer, viewer_from_scope


async def _funding_visible(s: Scope, viewer: Viewer, campaign: Campaign) -> bool:
    if viewer.is_lecturer:
        return True
    if campaign.funding_visibility == FundingVisibility.HIDDEN_UNTIL_THRESHOLD and campaign.status not in CLOSED_STATES:
        return viewer_sees_totals(viewer, campaign, await campaign_totals(s.session, campaign.id))
    return participant_totals_visible(campaign.funding_visibility, campaign.status, None, campaign.funding_threshold)


_COUNTERS = ("seq", "funding_seq", "funding_listed_seq", "lifecycle_seq", "submission_seq", "judge_seq",
             "results_seq", "settings_seq")


def _counters(activity: CampaignActivity | None) -> dict[str, int]:
    """The campaign's counters (all 0 before its first change)."""
    return {name: int(getattr(activity, name)) if activity else 0 for name in _COUNTERS}


def _own_team_uploads(activity: CampaignActivity | None, team_ids: tuple[uuid.UUID, ...]) -> int:
    counters = (activity.team_submission_seq if activity else None) or {}
    return sum(int(counters.get(str(team_id), 0)) for team_id in team_ids)


async def pulse(s: Scope, campaign_id: uuid.UUID) -> PulseOut:
    campaign = await require_campaign_viewer(s, campaign_id)
    activity = await s.session.get(CampaignActivity, campaign.id)
    counters = _counters(activity)
    viewer = viewer_from_scope(s)
    types = {
        "lifecycle": counters["lifecycle_seq"],
        "settings": counters["settings_seq"],
        "results": counters["results_seq"],
    }
    if await _funding_visible(s, viewer, campaign):
        types["funding"] = counters["funding_listed_seq" if viewer.role == "investor" else "funding_seq"]
    if viewer.is_lecturer:
        types["submission"] = counters["submission_seq"]
        types["judge_progress"] = counters["judge_seq"]
    elif viewer.role == "student":
        types["submission"] = _own_team_uploads(activity, s.ctx.team_ids)
    seq = counters["seq"] if viewer.is_lecturer else sum(types.values())
    return PulseOut(seq=seq, types=dict(sorted(types.items())), ts=datetime.now(UTC))
