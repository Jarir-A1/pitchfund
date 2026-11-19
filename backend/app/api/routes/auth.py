"""/api/auth - sign-in, sign-up, email links and joining a team (SPEC 5, module A).

Routes stay thin: they validate input (schemas), call services/auth.py and set or clear
the session cookie. Every route that writes declares its database scope with
`scope="function"`: the transaction then COMMITS BEFORE the response is sent. With the
default scope FastAPI sends the response first and commits afterwards, so a browser could
receive a session cookie whose session row is not committed yet and be told "please sign
in" on its very next request.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Path, Request, Response

from app.api.deps import Scope, anonymous_scope, scoped
from app.config import settings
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

router = APIRouter(tags=["auth"])

AnonymousWrite = Annotated[Scope, Depends(anonymous_scope, scope="function")]
AnonymousRead = Annotated[Scope, Depends(anonymous_scope)]
UserRead = Annotated[Scope, Depends(scoped())]
UserWrite = Annotated[Scope, Depends(scoped(), scope="function")]
StudentWrite = Annotated[Scope, Depends(scoped("student"), scope="function")]
LinkToken = Annotated[str, Path(min_length=1, max_length=200)]


def _cookie(request: Request) -> str | None:
    return request.cookies.get(settings.session_cookie_name)


def _user_agent(request: Request) -> str | None:
    return request.headers.get("user-agent")


# ----------------------------------------------------------------------------- sessions
@router.post("/auth/login", response_model=LoginOut, summary="Sign in with email and password")
async def login(body: LoginIn, request: Request, response: Response, s: AnonymousWrite) -> LoginOut:
    """Sets the httpOnly session cookie. An unknown email and a wrong password get the same
    message; attempts are rate-limited per network address + email and per account."""
    user = await auth_service.authenticate(s, body.email, body.password)
    issued = await auth_service.sign_in(
        s, user, remember=body.remember, user_agent=_user_agent(request), previous_token=_cookie(request),
        method="password",
    )
    await s.session.flush()
    auth_service.set_session_cookie(response, issued)
    return LoginOut(user=UserOut.from_user(user))


@router.post("/auth/logout", response_model=MessageOut, summary="Sign out of this browser")
async def logout(request: Request, response: Response, s: AnonymousWrite) -> MessageOut:
    """Revokes the session on the server and deletes the cookie. Always succeeds, so a
    browser with an expired session can still sign out cleanly."""
    await auth_service.revoke_token(s.session, _cookie(request))
    await s.session.flush()
    auth_service.clear_session_cookie(response)
    return MessageOut(message="You have been signed out.")


@router.get("/auth/me", response_model=MeOut, summary="The signed-in user, their campaigns and demo state")
async def me(s: UserRead) -> MeOut:
    """Memberships are read under the caller's own row-level security: a lecturer gets the
    campaigns they own, a participant the campaigns they take part in, an admin none."""
    user = await auth_service.load_self(s)
    return MeOut(
        user=UserOut.from_user(user),
        memberships=await auth_service.memberships(s),
        demo_mode=settings.demo_mode,
        impersonating=s.user.impersonated_by is not None,
        impersonated_by_name=await auth_service.impersonator_name(s),
    )


# ----------------------------------------------------------------------------- sign-up and verification
@router.post(
    "/auth/signup", response_model=SignupOut, status_code=201, summary="Create a student account with a university email"
)
async def signup(body: SignupIn, background: BackgroundTasks, s: AnonymousWrite) -> SignupOut:
    """Students only (FR1: lecturer accounts come from an admin invitation). Sends a
    verification link; an unverified student can sign in but cannot join a team by code.
    The answer is the same when the address already has an account (no enumeration)."""
    result = await auth_service.signup(s, body.full_name, body.email, body.password)
    await s.session.flush()
    auth_service.send_emails_after_response(s, background)
    return result


@router.post("/auth/verify-email", response_model=VerifyEmailOut, summary="Confirm an email address from the emailed link")
async def verify_email(body: TokenIn, s: AnonymousWrite) -> VerifyEmailOut:
    result = await auth_service.verify_email(s, body.token)
    await s.session.flush()
    return result


@router.post(
    "/auth/verify-email/resend", response_model=MessageOut, summary="Email a new verification link to the signed-in user"
)
async def resend_verification(background: BackgroundTasks, s: UserWrite) -> MessageOut:
    result = await auth_service.resend_verification(s)
    await s.session.flush()
    auth_service.send_emails_after_response(s, background)
    return result


# ----------------------------------------------------------------------------- invitations
@router.get("/auth/invite/{token}", response_model=InviteDetailsOut, summary="Invitation details before accepting it")
async def invite_details(token: LinkToken, s: AnonymousRead) -> InviteDetailsOut:
    """Unknown links are a 404 (INVITE_INVALID). A known link that can no longer be used
    still returns its details with `valid: false` and the reason (INVITE_EXPIRED,
    INVITE_USED, ACCOUNT_DEACTIVATED), so the page can say who to ask for a new one."""
    return await auth_service.invite_details(s, token)


@router.post(
    "/auth/invite/{token}/accept", response_model=LoginOut, summary="Set a password from an invitation and sign in"
)
async def accept_invite(
    token: LinkToken, body: AcceptInviteIn, request: Request, response: Response, s: AnonymousWrite
) -> LoginOut:
    user = await auth_service.accept_invite(s, token, body.full_name, body.password)
    issued = await auth_service.sign_in(
        s, user, remember=False, user_agent=_user_agent(request), previous_token=_cookie(request), method="invite"
    )
    await s.session.flush()
    auth_service.set_session_cookie(response, issued)
    return LoginOut(user=UserOut.from_user(user))


# ----------------------------------------------------------------------------- password reset
@router.post("/auth/forgot-password", response_model=MessageOut, summary="Email a password reset link (always 200)")
async def forgot_password(body: ForgotPasswordIn, background: BackgroundTasks, s: AnonymousWrite) -> MessageOut:
    """Answers identically whether or not the account exists, and sends the email only
    after the response, so neither the text nor the timing reveals an account."""
    result = await auth_service.request_password_reset(s, body.email)
    await s.session.flush()
    auth_service.send_emails_after_response(s, background)
    return result


@router.post("/auth/reset-password", response_model=LoginOut, summary="Choose a new password from a reset link")
async def reset_password(body: ResetPasswordIn, request: Request, response: Response, s: AnonymousWrite) -> LoginOut:
    """Revokes every existing session of the account, then signs this browser in."""
    user, _ = await auth_service.reset_password(s, body.token, body.password)
    issued = await auth_service.sign_in(
        s, user, remember=False, user_agent=_user_agent(request), previous_token=_cookie(request), method="reset"
    )
    await s.session.flush()
    auth_service.set_session_cookie(response, issued)
    return LoginOut(user=UserOut.from_user(user))


# ----------------------------------------------------------------------------- joining a team (FR5)
@router.post("/auth/join", response_model=JoinTeamOut, summary="Join a team with its join code (students)")
async def join_team(body: JoinTeamIn, s: StudentWrite) -> JoinTeamOut:
    """Needs a verified university email. A student belongs to at most one team per
    campaign, and only while the campaign is Draft, Open or Funding."""
    return await auth_service.join_team(s, body.join_code)
