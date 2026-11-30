"""/api/me - the signed-in user's own account: profile, password, sessions, the optional
demographics self-declaration (NFR6) and campaign data notices (FR33). The rules live in
services/me.py and services/auth.py."""

from __future__ import annotations

from flask import Response, request

from app.core.context import Scope
from app.schemas.me import (
    DemographicsIn,
    DemographicsOut,
    NoticeOut,
    PasswordChangeIn,
    PasswordChangeOut,
    ProfileOut,
    ProfileUpdateIn,
    RevokedOut,
    SessionsOut,
)
from app.services import auth as auth_service
from app.services import me as service
from app.web.params import CampaignPath
from app.web.routing import MEMBER, PARTICIPANT, SIGNED_IN, STUDENT, PFBlueprint, respond
from app.web.scope import set_session_cookie

bp = PFBlueprint("me", __name__, tag="me")


# ----------------------------------------------------------------------------- profile
@bp.get("/me/profile", response_model=ProfileOut, roles=SIGNED_IN, summary="My profile")
async def get_profile(s: Scope) -> ProfileOut:
    return await service.profile(s)


@bp.patch("/me/profile", response_model=ProfileOut, roles=SIGNED_IN, summary="Change my display name")
async def update_profile(s: Scope, body: ProfileUpdateIn) -> ProfileOut:
    return await service.update_profile(s, body.full_name)


@bp.post("/me/password", response_model=PasswordChangeOut, roles=SIGNED_IN, summary="Change my password")
async def change_password(s: Scope, body: PasswordChangeIn) -> Response:
    """Needs the current password. Every OTHER signed-in browser is signed out; this one
    stays signed in with a NEW session cookie, so a token copied before the change stops
    working too (S8)."""
    changed = await auth_service.change_password(
        s, body.current_password, body.new_password, user_agent=request.headers.get("User-Agent")
    )
    await s.session.flush()
    revoked = changed.other_sessions_revoked
    others = f" and signed out {revoked} other session{'s' if revoked != 1 else ''}" if revoked else ""
    response = respond(
        PasswordChangeOut(message=f"Your password has been changed{others}.", other_sessions_revoked=revoked),
        PasswordChangeOut,
        200,
    )
    set_session_cookie(response, token=changed.session.token, persistent=changed.session.persistent)
    return response


# ----------------------------------------------------------------------------- sessions
@bp.get("/me/sessions", response_model=SessionsOut, roles=SIGNED_IN, summary="Browsers where I am signed in")
async def list_sessions(s: Scope) -> SessionsOut:
    return await service.sessions(s)


@bp.post(
    "/me/sessions/revoke-others", response_model=RevokedOut, roles=SIGNED_IN, summary="Sign out of every other browser"
)
async def revoke_other_sessions(s: Scope) -> RevokedOut:
    """What a user does after signing in on a shared computer. This browser stays signed in."""
    return await service.revoke_other_sessions(s)


# ----------------------------------------------------------------------------- demographics (NFR6)
@bp.get(
    "/me/demographics", response_model=DemographicsOut, roles=STUDENT, summary="My optional fairness-audit declaration"
)
async def get_demographics(s: Scope) -> DemographicsOut:
    return await service.demographics(s)


@bp.put(
    "/me/demographics", response_model=DemographicsOut, roles=STUDENT,
    summary="Save my optional fairness-audit declaration",
)
async def put_demographics(s: Scope, body: DemographicsIn) -> DemographicsOut:
    """Consent must be given explicitly (PDPA). The audit entry records THAT consent was
    given, never the answers themselves."""
    return await service.save_demographics(s, body)


@bp.delete(
    "/me/demographics", response_model=DemographicsOut, roles=STUDENT,
    summary="Withdraw consent and delete my declaration",
)
async def delete_demographics(s: Scope) -> DemographicsOut:
    return await service.delete_demographics(s)


# ----------------------------------------------------------------------------- data notices (FR33)
@bp.get(
    "/me/notices/<campaign_id>", response_model=NoticeOut, roles=MEMBER, summary="A campaign's data-handling notice"
)
async def get_notice(s: Scope, path: CampaignPath) -> NoticeOut:
    """Participants see whether they acknowledged the CURRENT version; the owning lecturer
    can preview the text. Campaigns outside the caller's row-level security are a 404."""
    return await service.notice(s, path.campaign_id)


@bp.post(
    "/me/notices/<campaign_id>/ack", response_model=NoticeOut, roles=PARTICIPANT,
    summary="Acknowledge a campaign's data notice",
)
async def acknowledge_notice(s: Scope, path: CampaignPath) -> NoticeOut:
    """Idempotent: acknowledging the same version twice changes nothing."""
    return await service.acknowledge_notice(s, path.campaign_id)
