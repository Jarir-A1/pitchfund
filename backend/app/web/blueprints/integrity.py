"""/api/campaigns/{id}/integrity: the lecturer's integrity report (module D; FR27, NFR7).

Reciprocal investment between teams, the team-to-team flow graph behind it, text removed
from submissions during ingestion, Judge evidence flagged as keyword stuffing, wallet
completion (FR15) and low-visibility teams (FR20) - everything to check before awards are
confirmed. Lecturer only: the report names who funded whom (FR18).
"""

from __future__ import annotations

from app.core.context import Scope
from app.schemas.integrity import IntegrityReport
from app.services import integrity as service
from app.web.params import CampaignPath
from app.web.routing import LECTURER, PFBlueprint

bp = PFBlueprint("integrity", __name__, tag="integrity")


@bp.get(
    "/campaigns/<campaign_id>/integrity", response_model=IntegrityReport, roles=LECTURER,
    summary="Integrity report: reciprocity, flows, sanitisation and stuffing flags (lecturer)",
)
async def integrity_report(s: Scope, path: CampaignPath) -> IntegrityReport:
    """Read-only and safe to call in any lifecycle state. Before publishing awards the
    lecturer must acknowledge this report (SPEC 4.10)."""
    return await service.integrity_report(s, path.campaign_id)
