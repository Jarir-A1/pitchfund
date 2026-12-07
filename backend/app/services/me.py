"""The signed-in user's own account: profile, sessions, the optional demographics
self-declaration (NFR6) and campaign data notices (FR33). Password changes live in
services/auth.py."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core import audit
from app.core.context import Scope
from app.core.errors import AppError
from app.db.enums import CampaignStatus, LanguageBackground, Residency
from app.db.models import AuthSession, Campaign, NoticeAcknowledgement, User, UserDemographics
from app.schemas.me import (
    DemographicsIn,
    DemographicsOut,
    NoticeOut,
    ProfileOut,
    RevokedOut,
    SessionOut,
    SessionsOut,
)
from app.services import auth as auth_service
from app.services.access import require_participant, require_status

# Acknowledging is pointless once a campaign is archived (read-only record, FR34).
NOTICE_ACK_STATES = (
    CampaignStatus.DRAFT,
    CampaignStatus.OPEN,
    CampaignStatus.FUNDING,
    CampaignStatus.LOCKED,
    CampaignStatus.REVIEW,
    CampaignStatus.PUBLISHED,
)

# NFR6: the purpose shown with the optional fairness declaration.
DEMOGRAPHICS_PURPOSE = (
    "Optional. Your answers are used only to check that the AI Judge scores different groups of "
    "students consistently. Nobody can see individual answers: results are reported only for groups "
    "of at least three teams, and smaller groups are hidden. You can change or delete your answers "
    "at any time."
)


# ----------------------------------------------------------------------------- profile
async def profile(s: Scope) -> ProfileOut:
    return ProfileOut.from_user(await auth_service.load_self(s))


async def update_profile(s: Scope, full_name: str) -> ProfileOut:
    user = await auth_service.load_self(s)
    if full_name != user.full_name:
        old = user.full_name
        user.full_name = full_name
        await s.session.flush()
        await audit.record(
            s.session, s.ctx, "account.profile_updated", owner_lecturer_id=None, entity_type="user",
            entity_id=user.id, payload={"full_name": [old, full_name]}, ip=s.ip,
        )
    return ProfileOut.from_user(user)


# ----------------------------------------------------------------------------- sessions
async def sessions(s: Scope) -> SessionsOut:
    now = datetime.now(UTC)
    rows = (
        await s.session.execute(
            select(AuthSession)
            .where(AuthSession.user_id == s.user.id, AuthSession.revoked_at.is_(None), AuthSession.expires_at > now)
            .order_by(AuthSession.created_at.desc())
        )
    ).scalars()
    return SessionsOut(
        sessions=[
            SessionOut(
                id=row.id,
                created_at=row.created_at,
                last_seen_at=row.last_seen_at,
                expires_at=row.expires_at,
                ip=row.ip,
                user_agent=row.user_agent,
                current=row.id == s.user.session_id,
            )
            for row in rows
        ]
    )


async def revoke_other_sessions(s: Scope) -> RevokedOut:
    """What a user does after signing in on a shared computer. This browser stays signed in."""
    revoked = await auth_service.revoke_sessions(s.session, s.user.id, keep=s.user.session_id)
    await s.session.flush()
    if revoked:
        await audit.record(
            s.session, s.ctx, "auth.sessions_revoked", owner_lecturer_id=None, entity_type="user",
            entity_id=s.user.id, payload={"sessions_revoked": revoked}, ip=s.ip,
        )
    return RevokedOut(message=f"Signed out of {revoked} other session{'s' if revoked != 1 else ''}.", sessions_revoked=revoked)


# ----------------------------------------------------------------------------- demographics (NFR6)
def _demographics_out(row: UserDemographics | None) -> DemographicsOut:
    return DemographicsOut(
        declared=row is not None,
        language_background=LanguageBackground(row.language_background) if row else None,
        residency=Residency(row.residency) if row else None,
        consented_at=row.consented_at if row else None,
        purpose=DEMOGRAPHICS_PURPOSE,
        language_options=list(LanguageBackground),
        residency_options=list(Residency),
    )


async def _my_demographics(s: Scope) -> UserDemographics | None:
    # Row-level security returns only the caller's own row (policy pf_own_row).
    return await s.session.get(UserDemographics, s.user.id)


async def demographics(s: Scope) -> DemographicsOut:
    return _demographics_out(await _my_demographics(s))


async def save_demographics(s: Scope, body: DemographicsIn) -> DemographicsOut:
    """Consent must be given explicitly (PDPA). The audit entry records THAT consent was
    given, never the answers themselves."""
    if body.consent is not True:
        raise AppError(
            "Tick the consent box to save this information.", code="CONSENT_REQUIRED", field="consent", status_code=422
        )
    row = await _my_demographics(s)
    now = datetime.now(UTC)
    if row is None:
        row = UserDemographics(
            user_id=s.user.id,
            language_background=body.language_background.value,
            residency=body.residency.value,
            consented_at=now,
        )
        s.session.add(row)
    else:
        row.language_background = body.language_background.value
        row.residency = body.residency.value
        row.consented_at = now  # consent is given again with every save
    await s.session.flush()
    await audit.record(
        s.session, s.ctx, "account.demographics_consented", owner_lecturer_id=None, entity_type="user",
        entity_id=s.user.id, ip=s.ip,
    )
    return _demographics_out(row)


async def delete_demographics(s: Scope) -> DemographicsOut:
    row = await _my_demographics(s)
    if row is not None:
        await s.session.delete(row)
        await s.session.flush()
        await audit.record(
            s.session, s.ctx, "account.demographics_withdrawn", owner_lecturer_id=None, entity_type="user",
            entity_id=s.user.id, ip=s.ip,
        )
    return _demographics_out(None)


# ----------------------------------------------------------------------------- data notices (FR33)
async def _acknowledged_at(s: Scope, campaign: Campaign) -> datetime | None:
    """When the caller acknowledged the campaign's CURRENT notice version, if they did."""
    return (
        await s.session.execute(
            select(NoticeAcknowledgement.acknowledged_at).where(
                NoticeAcknowledgement.campaign_id == campaign.id,
                NoticeAcknowledgement.user_id == s.user.id,
                NoticeAcknowledgement.settings_version == campaign.settings_version,
            )
        )
    ).scalar_one_or_none()


async def _notice(s: Scope, campaign: Campaign) -> NoticeOut:
    lecturer_name = (
        await s.session.execute(select(User.full_name).where(User.id == campaign.owner_lecturer_id))
    ).scalar_one()
    custom = (campaign.data_notice or "").strip()
    text = custom or auth_service.default_data_notice(campaign.title, lecturer_name, campaign.retention_days)
    current = await _acknowledged_at(s, campaign)
    last_version = (
        await s.session.execute(
            select(func.max(NoticeAcknowledgement.settings_version)).where(
                NoticeAcknowledgement.campaign_id == campaign.id, NoticeAcknowledgement.user_id == s.user.id
            )
        )
    ).scalar_one_or_none()
    participant = s.user.role in ("student", "investor")
    return NoticeOut(
        campaign_id=campaign.id,
        campaign_title=campaign.title,
        lecturer_name=lecturer_name,
        text=text,
        is_default_text=not custom,
        settings_version=campaign.settings_version,
        retention_days=campaign.retention_days,
        acknowledged=current is not None,
        acknowledged_at=current,
        last_acknowledged_version=last_version,
        can_acknowledge=participant and current is None and campaign.status != CampaignStatus.ARCHIVED,
    )


async def notice(s: Scope, campaign_id: uuid.UUID) -> NoticeOut:
    """Participants see whether they acknowledged the CURRENT version; the owning lecturer
    can preview the text. Campaigns outside the caller's row-level security are a 404."""
    return await _notice(s, await require_participant(s, campaign_id))


async def acknowledge_notice(s: Scope, campaign_id: uuid.UUID) -> NoticeOut:
    """Idempotent: acknowledging the same version twice changes nothing."""
    campaign = await require_participant(s, campaign_id)
    require_status(campaign, NOTICE_ACK_STATES, "acknowledge the data notice")
    if await _acknowledged_at(s, campaign) is not None:
        return await _notice(s, campaign)
    try:
        # Savepoint: if a second tab acknowledged at the same moment, the unique constraint
        # (campaign, user, version) rejects this insert and the request still succeeds.
        async with s.session.begin_nested():
            s.session.add(
                NoticeAcknowledgement(
                    campaign_id=campaign.id,
                    owner_lecturer_id=campaign.owner_lecturer_id,
                    user_id=s.user.id,
                    settings_version=campaign.settings_version,
                )
            )
            await s.session.flush()
    except IntegrityError:
        return await _notice(s, campaign)
    else:
        await audit.record(
            s.session, s.ctx, "notice.acknowledged", owner_lecturer_id=campaign.owner_lecturer_id,
            campaign_id=campaign.id, entity_type="campaign", entity_id=campaign.id,
            payload={"settings_version": campaign.settings_version}, ip=s.ip,
        )
    return await _notice(s, campaign)
