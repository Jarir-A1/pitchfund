"""Live campaign updates by polling: activity counters + the pulse endpoint (IR 2.4.4).

Producers call `publish()` INSIDE their database transaction, exactly as before:

    await events.publish(s.session, campaign.id, "funding", {"team_id": str(team.id)})

publish() bumps the campaign's activity counters (table campaign_activity, migration 0004)
in that same transaction. The counters therefore move at the moment the change commits -
never earlier, so a browser that refetches after seeing a new number always finds the
change - and a rolled-back change never moves them.

Browsers poll GET /api/campaigns/{id}/pulse (services/pulse.py) every few seconds; it
returns only the counters the viewer may see and refetches a view when one moved. Why not
Server-Sent Events any more: the API runs on gunicorn with a fixed number of threads, so
a request should not hold a connection open for minutes, and polling one indexed row is cheap.

Event types: funding | lifecycle | submission | judge_progress | results | settings. The
`data` argument is kept for the callers' readability but is never stored or sent: a
counter cannot reveal an amount. Only `data["team_id"]` is used, for two privacy rules -
students see submission counters of their own team only (FR6), and external investors do
not see funding activity of low-visibility teams (FR20).
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

EVENT_TYPES = ("funding", "lifecycle", "submission", "judge_progress", "results", "settings")


def _team_id(data: dict[str, Any] | None) -> uuid.UUID | None:
    value = (data or {}).get("team_id")
    try:
        return uuid.UUID(str(value)) if value else None
    except ValueError:
        return None


async def publish(session: AsyncSession, campaign_id: uuid.UUID, event_type: str, data: dict[str, Any] | None = None) -> None:
    """Record that something of `event_type` changed in the campaign (visible at commit)."""
    await session.execute(
        text("SELECT pf_campaign_activity_bump(:campaign, :type, :team)"),
        {"campaign": campaign_id, "type": event_type, "team": _team_id(data)},
    )
