"""Deleting a campaign: by its lecturer at any stage, or automatically when its retention
period ends (the data notice tells participants their data is deleted `retention_days`
after the campaign is archived).

Both paths go through the database function pf_purge_campaign (migration 0006): it checks
that the caller acts for the owning lecturer, returns the stored file keys and deletes the
campaign's ledger, queued jobs and the campaign row, from which every other campaign table
cascades. The ledger, the scores and the overrides are append-only; that function is the
only thing allowed to delete them, and only for the campaign it purges.

The audit log is never deleted. A `campaign.deleted` entry, written in the same
transaction, records the title, who deleted it and what was removed, so the hash chain
stays intact and still shows that the campaign existed. Stored files are removed after
the commit, so a failed deletion never leaves rows pointing at missing files.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import distinct, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit
from app.core.context import Scope
from app.core.errors import AppError
from app.core.storage import get_storage
from app.db.enums import CampaignStatus, EntryType, WalletKind
from app.db.models import LedgerEntry, Submission, Team, TeamMember, Wallet
from app.db.session import SecurityContext, tenant_session
from app.schemas.campaigns import CampaignDeleted, CampaignDeleteRequest, CampaignDeletionPreview
from app.services.access import load_campaign, require_lecturer

log = logging.getLogger("pitchfund.deletion")


async def _count(session: AsyncSession, stmt: Any) -> int:
    return int(await session.scalar(stmt) or 0)


async def removal_counts(session: AsyncSession, campaign_id: uuid.UUID) -> dict[str, int]:
    """What deleting the campaign removes, for the confirmation and the audit entry."""
    return {
        "teams": await _count(session, select(func.count()).select_from(Team).where(Team.campaign_id == campaign_id)),
        "students": await _count(
            session, select(func.count(distinct(TeamMember.user_id))).where(TeamMember.campaign_id == campaign_id)
        ),
        "investors": await _count(
            session,
            select(func.count()).select_from(Wallet).where(
                Wallet.campaign_id == campaign_id, Wallet.kind == WalletKind.INVESTOR.value
            ),
        ),
        "submissions": await _count(
            session, select(func.count()).select_from(Submission).where(Submission.campaign_id == campaign_id)
        ),
        "investments": await _count(
            session,
            select(func.count()).select_from(LedgerEntry).where(
                LedgerEntry.campaign_id == campaign_id, LedgerEntry.entry_type == EntryType.INVEST.value
            ),
        ),
    }


async def _purge(
    session: AsyncSession,
    ctx: SecurityContext,
    campaign_id: uuid.UUID,
    owner_lecturer_id: uuid.UUID,
    payload: dict[str, Any],
    ip: str | None,
) -> list[str]:
    """Audit, then delete the campaign. Returns the storage keys of its files."""
    await audit.record(
        session,
        ctx,
        "campaign.deleted",
        owner_lecturer_id=owner_lecturer_id,
        campaign_id=campaign_id,
        entity_type="campaign",
        entity_id=campaign_id,
        payload=payload,
        ip=ip,
    )
    keys = (await session.execute(text("SELECT pf_purge_campaign(:id)"), {"id": campaign_id})).scalars().all()
    return [str(key) for key in keys if key]


async def delete_files(keys: list[str]) -> None:
    """Remove stored files after the deletion committed. A missing file is not an error."""
    storage = get_storage()
    for key in keys:
        try:
            await storage.delete(key)
        except Exception:  # noqa: BLE001 - one missing file must not stop the others
            log.warning("could not delete stored file %s", key)


def confirmation_required(status: str, counts: dict[str, int]) -> bool:
    """A draft nobody has joined is deleted after a simple confirmation; anything else
    needs the title typed, because students' work and investments go with it."""
    return status != CampaignStatus.DRAFT or any(counts.values())


async def deletion_preview(s: Scope, campaign_id: uuid.UUID) -> CampaignDeletionPreview:
    """What deleting the campaign would remove, shown before the lecturer confirms."""
    campaign = await load_campaign(s, campaign_id)
    require_lecturer(s, campaign)
    counts = await removal_counts(s.session, campaign.id)
    return CampaignDeletionPreview(
        title=campaign.title,
        status=campaign.status,
        confirmation_required=confirmation_required(campaign.status, counts),
        **counts,
    )


async def delete_campaign(s: Scope, campaign_id: uuid.UUID, body: CampaignDeleteRequest) -> CampaignDeleted:
    """DELETE /campaigns/{id}: the owning lecturer deletes the campaign at any stage."""
    campaign = await load_campaign(s, campaign_id)
    require_lecturer(s, campaign)
    counts = await removal_counts(s.session, campaign.id)
    title = campaign.title
    if confirmation_required(campaign.status, counts) and (body.confirm_title or "").strip() != title.strip():
        raise AppError(
            "Type the campaign title exactly as it is shown to confirm the deletion.",
            code="CONFIRMATION_MISMATCH",
            field="confirm_title",
            status_code=422,
        )
    payload = {"title": title, "status": campaign.status, "reason": "deleted_by_lecturer", **counts}
    s.session.expunge(campaign)  # its row is about to disappear underneath the ORM
    keys = await _purge(s.session, s.ctx, campaign_id, s.user.id, payload, s.ip)

    async def remove_files() -> None:
        await delete_files(keys)

    s.after_commit.append(remove_files)
    return CampaignDeleted(id=campaign_id, title=title, files=len(keys), **counts)


async def purge_expired_campaigns() -> int:
    """Delete every archived campaign whose retention period has ended (worker maintenance).
    Each campaign is deleted in its own transaction, acting for its own lecturer only."""
    async with tenant_session(SecurityContext.system(())) as session:
        expired = (
            await session.execute(
                text("SELECT id, owner_lecturer_id, title, archived_at, retention_days FROM pf_expired_campaigns()")
            )
        ).all()
    for row in expired:
        ctx = SecurityContext.system([row.owner_lecturer_id])
        async with tenant_session(ctx) as session:
            counts = await removal_counts(session, row.id)
            payload = {
                "title": row.title,
                "status": CampaignStatus.ARCHIVED.value,
                "reason": "retention_period_ended",
                "archived_at": row.archived_at.isoformat(),
                "retention_days": row.retention_days,
                **counts,
            }
            keys = await _purge(session, ctx, row.id, row.owner_lecturer_id, payload, None)
        await delete_files(keys)
        log.info("deleted campaign %s: its retention period of %s days ended", row.id, row.retention_days)
    return len(expired)


__all__ = ["confirmation_required", "delete_campaign", "deletion_preview", "delete_files", "purge_expired_campaigns", "removal_counts"]
