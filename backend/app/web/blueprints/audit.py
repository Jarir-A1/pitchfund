"""/api/campaigns/{id}/audit: the campaign's audit trail, chain check and CSV export (module B).
The owning lecturer only; the wording and the export live in services/audit_trail.py."""

from __future__ import annotations

from typing import Annotated

from flask import Response
from pydantic import AfterValidator, BaseModel, Field

from app.core.context import Scope
from app.schemas.audit import AuditPage, AuditVerifyOut
from app.services import audit_trail
from app.web.downloads import attachment
from app.web.params import CampaignPath
from app.web.routing import LECTURER, PFBlueprint

bp = PFBlueprint("audit", __name__, tag="audit")

MAX_PAGE = 200
PG_BIGINT_MAX = 2**63 - 1  # audit_log.id is BIGINT; a larger before_id cannot even be sent to PostgreSQL

ActionFilter = Annotated[
    str | None,
    Field(max_length=80, description="Only actions starting with this text, e.g. 'team.' or 'campaign.transition'."),
    AfterValidator(audit_trail.action_prefix),
]


class AuditQuery(BaseModel):
    action: ActionFilter = None
    limit: int = Field(50, ge=1, le=MAX_PAGE, description="Entries per page (at most 200).")
    before_id: int | None = Field(None, ge=1, le=PG_BIGINT_MAX, description="Return entries older than this id.")


class AuditExportQuery(BaseModel):
    action: ActionFilter = None


@bp.get(
    "/campaigns/<campaign_id>/audit", response_model=AuditPage, roles=LECTURER,
    summary="Audit trail of a campaign (newest first)",
)
async def list_audit(s: Scope, path: CampaignPath, query: AuditQuery) -> AuditPage:
    return await audit_trail.audit_page(
        s, path.campaign_id, action=query.action, limit=query.limit, before_id=query.before_id
    )


@bp.get(
    "/campaigns/<campaign_id>/audit/verify", response_model=AuditVerifyOut, roles=LECTURER,
    summary="Check the audit hash chain",
)
async def verify_audit(s: Scope, path: CampaignPath) -> AuditVerifyOut:
    """Recomputes sha256(prev_hash || row) for every entry of the lecturer's chain (FR31)."""
    return await audit_trail.verify(s, path.campaign_id)


@bp.get(
    "/campaigns/<campaign_id>/audit/export.csv", roles=LECTURER, summary="Download the audit trail as CSV",
    responses={200: {"content": {"text/csv": {}}, "description": "The campaign's audit entries, oldest first."}},
)
async def export_audit(s: Scope, path: CampaignPath, query: AuditExportQuery) -> Response:
    filename, content = await audit_trail.export_csv(s, path.campaign_id, action=query.action)
    return attachment(content.encode("utf-8"), filename, "text/csv; charset=utf-8")
