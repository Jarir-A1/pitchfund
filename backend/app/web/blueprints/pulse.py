"""/api/campaigns/{id}/pulse - live updates by polling (replaces the Server-Sent Events stream).

The browser asks every few seconds and refetches a view when one of its counters moved.
Which counters a viewer receives is decided in services/pulse.py (FR6, FR17, FR20).
"""

from __future__ import annotations

from app.core.context import Scope
from app.schemas.pulse import PulseOut
from app.services import pulse as service
from app.web.params import CampaignPath
from app.web.routing import MEMBER, PFBlueprint

bp = PFBlueprint("pulse", __name__, tag="pulse")


@bp.get(
    "/campaigns/<campaign_id>/pulse", response_model=PulseOut, roles=MEMBER,
    summary="What changed in the campaign, as counters (poll every few seconds)",
)
async def campaign_pulse(s: Scope, path: CampaignPath) -> PulseOut:
    """Members, investors and the owning lecturer. Never contains amounts or names."""
    return await service.pulse(s, path.campaign_id)
