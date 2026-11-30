"""Append-only, hash-chained audit trail (FR31, FR32, NFR12).

Always write audit entries through `record()`. It calls the SECURITY DEFINER function
audit_append(), which serialises writers per tenant chain and stores
sha256(prev_hash || row), so the trail is tamper-evident.

Action names are dotted verbs, e.g.:
    campaign.created  campaign.settings_changed  campaign.transition
    rubric.uploaded   rubric.confirmed   brief.uploaded
    team.formed  team.removed  team.member_joined  team.low_visibility_changed
    submission.uploaded  submission.cleared
    ledger.invest  ledger.withdraw
    investor.invited  investor.removed
    judge.run_started  judge.run_completed  judge.score_escalated
    score.overridden  award.changed  award.published  award.revised
    lecturer.invited  lecturer.deactivated  lecturer.reactivated
    auth.login  auth.password_reset  admin.created  admin.outbox_viewed
    account.unverified_reset (S1: staff attached an account whose email was never verified)
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import SecurityContext


def _jsonable(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


async def record(
    session: AsyncSession,
    ctx: SecurityContext,
    action: str,
    *,
    owner_lecturer_id: uuid.UUID | None,
    campaign_id: uuid.UUID | None = None,
    entity_type: str | None = None,
    entity_id: uuid.UUID | str | None = None,
    payload: dict[str, Any] | None = None,
    ip: str | None = None,
) -> int:
    """Append one audit entry inside the caller's transaction. Returns the entry id."""
    result = await session.execute(
        text(
            "SELECT audit_append(:owner, :campaign, :actor, :role, :action, :etype, :eid, "
            "CAST(:payload AS jsonb), :ip)"
        ),
        {
            "owner": owner_lecturer_id,
            "campaign": campaign_id,
            "actor": ctx.user_id,
            "role": ctx.role,
            "action": action,
            "etype": entity_type,
            "eid": str(entity_id) if entity_id is not None else None,
            "payload": json.dumps(_jsonable(payload or {})),
            "ip": ip,
        },
    )
    return int(result.scalar_one())


async def verify_chain(session: AsyncSession, owner_lecturer_id: uuid.UUID | None) -> dict[str, Any]:
    """Recompute every hash in one tenant's chain. Returns {checked, intact, first_broken_id}."""
    row = (
        await session.execute(text("SELECT checked, first_broken_id FROM audit_verify_chain(:o)"), {"o": owner_lecturer_id})
    ).one()
    return {"checked": int(row.checked), "intact": row.first_broken_id is None, "first_broken_id": row.first_broken_id}
