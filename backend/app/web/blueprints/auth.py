"""/api/auth - sign-in, sign-up, email links and joining a team (SPEC 5, module A).

Views stay thin: they validate input (schemas), call services/auth.py and set or clear the
session cookie. The request transaction commits BEFORE the response is sent, so a browser
never receives a session cookie whose session row is not committed yet.

Emails are written to the durable outbox inside the same transaction and sent by the
background worker after the commit (app/core/email.py), so no view waits for an email
service and the response time does not reveal whether an account exists.

Two views open their own short transactions instead of one per request (SC4): the
invitation page and joining by code each run two transactions one after the other.
"""

from __future__ import annotations

from flask import Response, request

from app.core.context import CurrentUser, Scope
from app.core.email import console_mode
from app.schemas.auth import (
    AcceptInviteIn,
    ForgotPasswordIn,
    InviteDetailsOut,
    JoinTeamIn,
    JoinTeamOut,
    LoginIn,
    LoginOut,
    MeOut,
    MessageOut,
    ResetPasswordIn,
    SignupIn,
    SignupOut,
    TokenIn,
    UserOut,
    VerifyEmailOut,
)
from app.services import auth as auth_service
from app.web.params import TokenPath
from app.web.routing import PUBLIC, SIGNED_IN, STUDENT, PFBlueprint, respond
from app.web.scope import clear_session_cookie, session_cookie, set_session_cookie

bp = PFBlueprint("auth", __name__, tag="auth")


def _user_agent() -> str | None:
    return request.headers.get("User-Agent")


def _signed_in(user_out: LoginOut, issued: auth_service.IssuedSession) -> Response:
    response = respond(user_out, LoginOut, 200)
    set_session_cookie(response, token=issued.token, persistent=issued.persistent)
    return response


# ----------------------------------------------------------------------------- sessions
@bp.post("/auth/login", response_model=LoginOut, roles=PUBLIC, summary="Sign in with email and password")
async def login(s: Scope, body: LoginIn) -> Response:
    """Sets the httpOnly session cookie. An unknown email and a wrong password get the same
    message; attempts are rate-limited per network address + email and per account."""
    user = await auth_service.authenticate(s, body.email, body.password)
    issued = await auth_service.sign_in(
        s, user, remember=body.remember, user_agent=_user_agent(), previous_token=session_cookie(), method="password"
    )
    await s.session.flush()
    return _signed_in(LoginOut(user=UserOut.from_user(user)), issued)


@bp.post("/auth/logout", response_model=MessageOut, roles=PUBLIC, summary="Sign out of this browser")
async def logout(s: Scope) -> Response:
    """Revokes the session on the server and deletes the cookie. Always succeeds, so a
    browser with an expired session can still sign out cleanly."""
    await auth_service.revoke_token(s.session, session_cookie())
    await s.session.flush()
    response = respond(MessageOut(message="You have been signed out."), MessageOut, 200)
    clear_session_cookie(response)
    return response


@bp.get("/auth/me", response_model=MeOut, roles=SIGNED_IN, summary="The signed-in user and their campaigns")
async def me(s: Scope) -> MeOut:
    """Memberships are read under the caller's own row-level security: a lecturer gets the
    campaigns they own, a participant the campaigns they take part in, an admin none."""
    user = await auth_service.load_self(s)
    return MeOut(
        user=UserOut.from_user(user), memberships=await auth_service.memberships(s),
        email_service=not console_mode(),
    )


# ----------------------------------------------------------------------------- sign-up and verification
@bp.post(
    "/auth/signup", response_model=SignupOut, status_code=201, roles=PUBLIC,
    summary="Create a student account with a university email",
)
async def signup(s: Scope, body: SignupIn) -> SignupOut:
    """Students only (lecturer accounts come from an admin invitation). Sends a
    verification link; an unverified student can sign in but cannot join a team by code.
    The answer is the same when the address already has an account (no enumeration)."""
    result = await auth_service.signup(s, body.full_name, body.email, body.password)
    await s.session.flush()
    return result


@bp.post(
    "/auth/verify-email", response_model=VerifyEmailOut, roles=PUBLIC,
    summary="Confirm an email address from the emailed link",
)
async def verify_email(s: Scope, body: TokenIn) -> VerifyEmailOut:
    result = await auth_service.verify_email(s, body.token)
    await s.session.flush()
    return result


@bp.post(
    "/auth/verify-email/resend", response_model=MessageOut, roles=SIGNED_IN,
    summary="Email a new verification link to the signed-in user",
)
async def resend_verification(s: Scope) -> MessageOut:
    result = await auth_service.resend_verification(s)
    await s.session.flush()
    return result


# ----------------------------------------------------------------------------- invitations
@bp.get(
    "/auth/invite/<token>", response_model=InviteDetailsOut, roles=PUBLIC, transaction=False,
    summary="Invitation details before accepting it",
)
async def invite_details(path: TokenPath) -> InviteDetailsOut:
    """Unknown links are a 404 (INVITE_INVALID). A known link that can no longer be used
    still returns its details with `valid: false` and the reason (INVITE_EXPIRED,
    INVITE_USED, ACCOUNT_DEACTIVATED), so the page can say who to ask for a new one."""
    return await auth_service.invite_details(path.token)


@bp.post(
    "/auth/invite/<token>/accept", response_model=LoginOut, roles=PUBLIC,
    summary="Set a password from an invitation and sign in",
)
async def accept_invite(s: Scope, path: TokenPath, body: AcceptInviteIn) -> Response:
    user = await auth_service.accept_invite(s, path.token, body.full_name, body.password)
    issued = await auth_service.sign_in(
        s, user, remember=False, user_agent=_user_agent(), previous_token=session_cookie(), method="invite"
    )
    await s.session.flush()
    return _signed_in(LoginOut(user=UserOut.from_user(user)), issued)


# ----------------------------------------------------------------------------- password reset
@bp.post(
    "/auth/forgot-password", response_model=MessageOut, roles=PUBLIC,
    summary="Email a password reset link (always 200)",
)
async def forgot_password(s: Scope, body: ForgotPasswordIn) -> MessageOut:
    """Answers identically whether or not the account exists, and the email is sent by the
    background worker, so neither the text nor the timing reveals an account."""
    result = await auth_service.request_password_reset(s, body.email)
    await s.session.flush()
    return result


@bp.post(
    "/auth/reset-password", response_model=LoginOut, roles=PUBLIC, summary="Choose a new password from a reset link"
)
async def reset_password(s: Scope, body: ResetPasswordIn) -> Response:
    """Revokes every existing session of the account, marks the email verified (the link
    proved it), clears the account's failed sign-in counter, then signs this browser in."""
    user, _ = await auth_service.reset_password(s, body.token, body.password)
    issued = await auth_service.sign_in(
        s, user, remember=False, user_agent=_user_agent(), previous_token=session_cookie(), method="reset"
    )
    await s.session.flush()
    return _signed_in(LoginOut(user=UserOut.from_user(user)), issued)


# ----------------------------------------------------------------------------- joining a team (FR5)
@bp.post(
    "/auth/join", response_model=JoinTeamOut, roles=STUDENT, transaction=False,
    summary="Join a team with its join code (students)",
)
async def join_team(user: CurrentUser, body: JoinTeamIn) -> JoinTeamOut:
    """Needs a verified university email. A student belongs to at most one team per
    campaign, and only while the campaign is Draft, Open or Funding."""
    return await auth_service.join_team(user, body.join_code)
