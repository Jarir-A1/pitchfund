"""External investors: alumni, industry and academic guests (FR13, FR14, FR20; SPEC 4.4).

  * Investor participation is opt-in per campaign (FR20): inviting requires
    `external_investors_enabled`, otherwise 409 INVESTORS_DISABLED.
  * An invite creates (or reuses) an investor account and a wallet whose opening balance is
    the lecturer's chosen amount or the campaign default (FR13).
  * Removing an investor revokes the wallet: the ledger is append-only, so the investments
    they already made stay and keep counting; they simply cannot invest again or open the
    campaign. Inviting the same person again reinstates the wallet.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit
from app.core.context import Scope
from app.core.errors import AppError, Conflict, InvalidState, NotFound
from app.db.enums import Role, WalletKind
from app.db.models import Campaign, LedgerEntry, Team, User, Wallet
from app.schemas.investors import InvestorInviteRequest, InvestorInviteResult, InvestorList, InvestorRow
from app.services.access import TEAM_EDIT_STATES, require_lecturer, require_not_archived, require_status
from app.services.accounts import ensure_user, invite_user, is_student_email
from app.services.campaigns import WalletProgress, lecturer_name, required_allocations, wallet_progress
from app.services.lifecycle import lock_campaign
from app.services.teams import invite_out


async def _team_counts(session: AsyncSession, campaign_id: uuid.UUID) -> tuple[int, int]:
    """(active teams, teams listed for investors). Low-visibility teams are hidden from
    external investors (FR20), so they do not count towards an investor's minimum."""
    rows = (
        await session.execute(
            select(Team.low_visibility).where(Team.campaign_id == campaign_id, Team.removed_at.is_(None))
        )
    ).scalars().all()
    return len(rows), sum(1 for low in rows if not low)


def _row(campaign: Campaign, wallet: Wallet, user: User, progress: WalletProgress | None, teams: tuple[int, int]) -> InvestorRow:
    invested = progress.invested if progress else 0
    distinct = progress.distinct_teams if progress else 0
    required = required_allocations(campaign, progress, *teams) if progress else campaign.min_distinct_allocations
    return InvestorRow(
        user_id=user.id,
        wallet_id=wallet.id,
        full_name=user.full_name,
        email=user.email,
        investor_type=user.investor_type,
        organisation=user.organisation,
        opening_balance=wallet.opening_balance,
        invested=invested,
        balance=wallet.opening_balance - invested,
        distinct_teams=distinct,
        complete=distinct >= required,
        activated=user.password_hash is not None,
        revoked=wallet.revoked_at is not None,
        revoked_at=wallet.revoked_at,
        invited_at=wallet.created_at,
    )


async def _investor_row(s: Scope, campaign: Campaign, wallet: Wallet, user: User) -> InvestorRow:
    progress = (await wallet_progress(s.session, campaign.id)).get(wallet.id)
    return _row(campaign, wallet, user, progress, await _team_counts(s.session, campaign.id))


async def list_investors(s: Scope, campaign: Campaign) -> InvestorList:
    """GET /campaigns/{id}/investors: every invited investor with wallet usage (lecturer only)."""
    rows = (
        await s.session.execute(
            select(Wallet, User)
            .join(User, User.id == Wallet.user_id)
            .where(Wallet.campaign_id == campaign.id, Wallet.kind == WalletKind.INVESTOR.value)
            .order_by(Wallet.revoked_at.is_not(None), Wallet.created_at)
        )
    ).all()
    progress = await wallet_progress(s.session, campaign.id)
    teams = await _team_counts(s.session, campaign.id)
    return InvestorList(
        campaign_id=campaign.id,
        enabled=campaign.external_investors_enabled,
        can_invite=campaign.external_investors_enabled and campaign.status in TEAM_EDIT_STATES,
        default_opening_balance=campaign.investor_opening_balance,
        min_required=campaign.min_distinct_allocations,
        investors=[_row(campaign, wallet, user, progress.get(wallet.id), teams) for wallet, user in rows],
    )


async def _has_entries(session: AsyncSession, wallet_id: uuid.UUID) -> bool:
    return bool((await session.execute(select(exists().where(LedgerEntry.wallet_id == wallet_id)))).scalar())


async def _investor_account(s: Scope, body: InvestorInviteRequest) -> tuple[User, bool]:
    if is_student_email(body.email):
        raise AppError(
            "Use the investor's personal or work email. University student addresses are for student accounts.",
            code="STUDENT_EMAIL",
            field="email",
            status_code=422,
        )
    try:
        # An existing account whose address was never verified is reset first (S1).
        user, created = await ensure_user(
            s,
            email=body.email,
            role=Role.INVESTOR.value,
            via="investor.invited",
            full_name=body.full_name,
            investor_type=body.investor_type.value,
            organisation=body.organisation,
        )
    except Conflict as exc:
        exc.field = "email"
        raise
    # Fill gaps on an existing account, but never overwrite what the person entered themselves.
    if not created:
        user.investor_type = user.investor_type or body.investor_type.value
        user.organisation = user.organisation or body.organisation
    return user, created


async def invite_investor(s: Scope, campaign_id: uuid.UUID, body: InvestorInviteRequest) -> InvestorInviteResult:
    """POST /campaigns/{id}/investors."""
    campaign = await lock_campaign(s, campaign_id)
    require_lecturer(s, campaign)
    require_status(campaign, TEAM_EDIT_STATES, "invite investors")
    if not campaign.external_investors_enabled:
        raise InvalidState(
            "External investors are switched off for this campaign. Turn them on in the campaign settings first.",
            code="INVESTORS_DISABLED",
        )
    user, created = await _investor_account(s, body)
    opening = body.opening_balance if body.opening_balance is not None else campaign.investor_opening_balance
    wallet = (
        await s.session.execute(select(Wallet).where(Wallet.campaign_id == campaign.id, Wallet.user_id == user.id))
    ).scalar_one_or_none()
    reinstated = False
    if wallet is None:
        wallet = Wallet(
            campaign_id=campaign.id,
            user_id=user.id,
            owner_lecturer_id=campaign.owner_lecturer_id,
            kind=WalletKind.INVESTOR.value,
            opening_balance=opening,
        )
        s.session.add(wallet)
    elif wallet.revoked_at is None:
        raise Conflict(f"{user.email} is already invited to this campaign.", code="ALREADY_INVITED", field="email")
    else:
        wallet.revoked_at = None
        reinstated = True
        if body.opening_balance is not None and not await _has_entries(s.session, wallet.id):
            wallet.opening_balance = opening
    await s.session.flush()

    lecturer = await lecturer_name(s.session, campaign.owner_lecturer_id)
    result = await invite_user(
        s,
        user,
        created=created,
        headline=f"Invitation to back student pitches - {campaign.title}",
        body=(
            f'{lecturer} invites you to join "{campaign.title}" on PitchFund as an external investor. '
            f"You receive V${wallet.opening_balance:,} in virtual dollars to back the student teams whose "
            "pitches convince you. No real money is involved."
        ),
        payload={"campaign_id": str(campaign.id), "kind": "investor"},
    )
    await audit.record(
        s.session,
        s.ctx,
        "investor.reinstated" if reinstated else "investor.invited",
        owner_lecturer_id=campaign.owner_lecturer_id,
        campaign_id=campaign.id,
        entity_type="wallet",
        entity_id=wallet.id,
        payload={
            "user_id": str(user.id),
            "email": user.email,
            "investor_type": user.investor_type,
            "opening_balance": wallet.opening_balance,
        },
        ip=s.ip,
    )
    return InvestorInviteResult(
        investor=await _investor_row(s, campaign, wallet, user),
        invite=invite_out(result, user.full_name),
        reinstated=reinstated,
    )


async def remove_investor(s: Scope, campaign: Campaign, user_id: uuid.UUID) -> InvestorRow:
    """DELETE /campaigns/{id}/investors/{user_id}: revoke the wallet; investments stay."""
    require_lecturer(s, campaign)
    require_not_archived(campaign)
    row = (
        await s.session.execute(
            select(Wallet, User)
            .join(User, User.id == Wallet.user_id)
            .where(
                Wallet.campaign_id == campaign.id,
                Wallet.user_id == user_id,
                Wallet.kind == WalletKind.INVESTOR.value,
            )
        )
    ).first()
    if row is None:
        raise NotFound("That investor is not part of this campaign.")
    wallet, user = row
    if wallet.revoked_at is None:  # removing twice is harmless and is not audited twice
        wallet.revoked_at = datetime.now(UTC)
        await s.session.flush()
        result = await _investor_row(s, campaign, wallet, user)
        await audit.record(
            s.session,
            s.ctx,
            "investor.removed",
            owner_lecturer_id=campaign.owner_lecturer_id,
            campaign_id=campaign.id,
            entity_type="wallet",
            entity_id=wallet.id,
            payload={"user_id": str(user.id), "email": user.email, "invested": result.invested},
            ip=s.ip,
        )
        return result
    return await _investor_row(s, campaign, wallet, user)
