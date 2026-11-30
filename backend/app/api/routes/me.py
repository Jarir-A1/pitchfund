"""/api/me - the signed-in user's own account: profile, password, sessions, the optional
demographics self-declaration (NFR6) and campaign data notices (FR33).

Write routes use `scope="function"` so the change is committed before the response is
sent (see routes/auth.py for why).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import Scope, scoped, set_session_cookie
from app.core import audit
from app.core.errors import AppError
from app.db.enums import CampaignStatus, LanguageBackground, Residency
from app.db.models import AuthSession, Campaign, NoticeAcknowledgement, User, UserDemographics
from app.schemas.me import (
    DemographicsIn,
    DemographicsOut,
    NoticeOut,
    PasswordChangeIn,
    PasswordChangeOut,
    ProfileOut,
    ProfileUpdateIn,
    RevokedOut,
    SessionOut,
    SessionsOut,
)
from app.services import auth as auth_service
from app.services.access import require_participant, require_status

router = APIRouter(tags=["me"])

UserRead = Annotated[Scope, Depends(scoped())]
UserWrite = Annotated[Scope, Depends(scoped(), scope="function")]
StudentRead = Annotated[Scope, Depends(scoped("student"))]
StudentWrite = Annotated[Scope, Depends(scoped("student"), scope="function")]
# Lecturers may preview their own notice; only participants acknowledge it.
NoticeRead = Annotated[Scope, Depends(scoped("lecturer", "student", "investor"))]
NoticeWrite = Annotated[Scope, Depends(scoped("student", "investor"), scope="function")]

# Acknowledging is pointless once a campaign is archived (read-only record, FR34).
NOTICE_ACK_STATES = (
    CampaignStatus.DRAFT,
    CampaignStatus.OPEN,
    CampaignStatus.FUNDING,
    CampaignStatus.LOCKED,
    CampaignStatus.REVIEW,
    CampaignStatus.PUBLISHED,
)

DEMOGRAPHICS_PURPOSE = (
    "Optional. Used only to check that the AI Judge treats groups of students fairly (NFR6). "
    "Nobody can read your individual answers: the fairness audit only reports team-level groups, and "
    "any group held by fewer than three teams is suppressed. You can change or delete this at any time."
)


# ----------------------------------------------------------------------------- profile
@router.get("/me/profile", response_model=ProfileOut, summary="My profile")
async def get_profile(s: UserRead) -> ProfileOut:
    return ProfileOut.from_user(await auth_service.load_self(s))


@router.patch("/me/profile", response_model=ProfileOut, summary="Change my display name")
async def update_profile(body: ProfileUpdateIn, s: UserWrite) -> ProfileOut:
    user = await auth_service.load_self(s)
    if body.full_name != user.full_name:
        old = user.full_name
        user.full_name = body.full_name
        await s.session.flush()
        await audit.record(
            s.session, s.ctx, "account.profile_updated", owner_lecturer_id=None, entity_type="user",
            entity_id=user.id, payload={"full_name": [old, body.full_name]}, ip=s.ip,
        )
    return ProfileOut.from_user(user)


@router.post("/me/password", response_model=PasswordChangeOut, summary="Change my password")
async def change_password(body: PasswordChangeIn, request: Request, response: Response, s: UserWrite) -> PasswordChangeOut:
    """Needs the current password. Every OTHER signed-in browser is signed out; this one
    stays signed in with a NEW session cookie, so a token copied before the change stops
    working too (S8)."""
    changed = await auth_service.change_password(
        s, body.current_password, body.new_password, user_agent=request.headers.get("user-agent")
    )
    await s.session.flush()
    set_session_cookie(response, token=changed.session.token, persistent=changed.session.persistent)
    revoked = changed.other_sessions_revoked
    others = f" and signed out {revoked} other session{'s' if revoked != 1 else ''}" if revoked else ""
    return PasswordChangeOut(message=f"Your password has been changed{others}.", other_sessions_revoked=revoked)


# ----------------------------------------------------------------------------- sessions
@router.get("/me/sessions", response_model=SessionsOut, summary="Browsers where I am signed in")
async def list_sessions(s: UserRead) -> SessionsOut:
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


@router.post("/me/sessions/revoke-others", response_model=RevokedOut, summary="Sign out of every other browser")
async def revoke_other_sessions(s: UserWrite) -> RevokedOut:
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


@router.get("/me/demographics", response_model=DemographicsOut, summary="My optional fairness-audit declaration")
async def get_demographics(s: StudentRead) -> DemographicsOut:
    return _demographics_out(await _my_demographics(s))


@router.put("/me/demographics", response_model=DemographicsOut, summary="Save my optional fairness-audit declaration")
async def put_demographics(body: DemographicsIn, s: StudentWrite) -> DemographicsOut:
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


@router.delete("/me/demographics", response_model=DemographicsOut, summary="Withdraw consent and delete my declaration")
async def delete_demographics(s: StudentWrite) -> DemographicsOut:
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


@router.get("/me/notices/{campaign_id}", response_model=NoticeOut, summary="A campaign's data-handling notice")
async def get_notice(campaign_id: uuid.UUID, s: NoticeRead) -> NoticeOut:
    """Participants see whether they acknowledged the CURRENT version; the owning lecturer
    can preview the text. Campaigns outside the caller's row-level security are a 404."""
    campaign = await require_participant(s, campaign_id)
    return await _notice(s, campaign)


@router.post("/me/notices/{campaign_id}/ack", response_model=NoticeOut, summary="Acknowledge a campaign's data notice")
async def acknowledge_notice(campaign_id: uuid.UUID, s: NoticeWrite) -> NoticeOut:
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
