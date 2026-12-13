"""Authentication and account self-service (FR1, FR5, FR33, NFR1, NFR11, NFR12).

Sessions
    The browser holds only a random 256-bit token in an httpOnly, SameSite=Lax cookie; the
    database stores HMAC(token) (core.security.hash_token), so a database leak does not
    leak live sessions. "Remember me" makes the cookie persistent for REMEMBER_ME_DAYS;
    otherwise it is a browser-session cookie and the server still ends the session after
    SESSION_HOURS. Signing in again in the same browser revokes the previous session.

Account enumeration
    Unknown emails and wrong passwords get one shared message (and the same Argon2 work);
    forgot-password always answers the same way; sign-up never says whether an address is
    taken - the owner of the address gets an email instead. The one deliberate exception
    is ACCOUNT_NOT_ACTIVATED, which tells an invited person to open their invitation
    rather than guess passwords.

Email links in console mode
    Links that a STAFF member creates for someone else (invitations) are returned as
    `dev_link` while EMAIL_BACKEND=console (SPEC 3), so the platform works before an email
    service is set up: the lecturer copies the link and sends it on.
    Links that an anonymous visitor requests for an address (verification, password
    reset) are only returned outside production: otherwise anyone could verify or reset
    any account on a server that forgot to configure real email.

Privileged steps (SPEC 2.1, SC4)
    Joining a team by code is triggered by a student but needs rights a student does not
    have (inserting a membership and a wallet). It runs in a SEPARATE short transaction
    with SecurityContext.system([owning lecturer]) after the request was validated; the
    student's own context is never widened. The student's own transaction has ENDED by
    then, so a join never holds two connections of the pool at once (twenty parallel joins
    used to exhaust it). The invitation page reads in the same two-step way.

Rate limits (SC1)
    The limiters below count attempts in the database by default, so every API server
    shares them, and a hit is committed on its own: a failed sign-in still counts although
    its request rolls back (core/ratelimit.py).
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core import audit
from app.core.context import CurrentUser, Scope
from app.core.email import app_link, console_mode
from app.core.errors import AppError, Conflict, Forbidden, NotAuthenticated, NotFound
from app.core.ratelimit import SlidingWindowLimiter
from app.core.security import (
    hash_password,
    hash_token,
    new_token,
    password_needs_rehash,
    password_problem,
    verify_password,
)
from app.db.enums import EmailKind, Role, TeamRole, TokenPurpose, WalletKind
from app.db.models import (
    AuthSession,
    Campaign,
    EmailToken,
    NoticeAcknowledgement,
    Team,
    TeamMember,
    User,
    Wallet,
)
from app.db.session import SecurityContext, tenant_session, user_session
from app.schemas.auth import (
    InviteDetailsOut,
    JoinTeamOut,
    MembershipOut,
    MessageOut,
    SignupOut,
    VerifyEmailOut,
)
from app.schemas.teams import MAX_TEAM_SIZE
from app.services.access import TEAM_EDIT_STATES, require_status
from app.services.accounts import (
    create_email_token,
    find_user_by_email,
    invite_user,
    is_student_email,
    queue_plain_email,
    require_student_email,
    revoke_sessions,
)
from app.services.ledger import net_stake

log = logging.getLogger("pitchfund.auth")


# Sign-ins of these roles are written to the platform audit chain (NFR12: actions that can
# change grades or accounts must be attributable). Student and investor sign-ins are not,
# to keep personal data to what the purpose needs (PDPA, NFR11).
STAFF_ROLES = (Role.ADMIN.value, Role.LECTURER.value)

INVALID_CREDENTIALS = "The email or password is incorrect."

# ----------------------------------------------------------------------------- rate limits
LOGIN_LIMITER = SlidingWindowLimiter(
    "login",
    limit=settings.login_rate_limit_per_minute,
    window_s=60,
    message="Too many sign-in attempts. Please wait {wait} and try again.",
)
# Per account, whatever the network. Stops guessing from many addresses (or a spoofed
# X-Forwarded-For header) while a typing mistake never comes close to it.
ACCOUNT_LOGIN_LIMITER = SlidingWindowLimiter(
    "login-account",
    limit=settings.login_rate_limit_per_minute * 3,
    window_s=15 * 60,
    message="Too many failed sign-in attempts for this account. Please wait {wait} or reset your password.",
)
# Per network address. Generous because a whole class may sign up behind one campus NAT.
SIGNUP_LIMITER = SlidingWindowLimiter(
    "signup", limit=20, window_s=10 * 60, message="Too many sign-ups from this network. Please wait {wait} and try again."
)
FORGOT_IP_LIMITER = SlidingWindowLimiter(
    "forgot-password-ip",
    limit=10,
    window_s=10 * 60,
    message="Too many password reset requests. Please wait {wait} and try again.",
)
# Per address and SILENT, for every email an ANONYMOUS visitor can make us send to someone
# (password reset, "you already have an account"): the answer stays the same, we just stop
# sending, so nobody can flood a student's inbox through us.
INBOX_LIMITER = SlidingWindowLimiter("inbox", limit=3, window_s=15 * 60, message="")
VERIFY_RESEND_LIMITER = SlidingWindowLimiter(
    "verify-resend",
    limit=3,
    window_s=10 * 60,
    message="We have sent several verification links already. Please wait {wait} and check your spam folder.",
)
JOIN_LIMITER = SlidingWindowLimiter(
    "join-code",
    limit=10,
    window_s=10 * 60,
    message="Too many join attempts. Please wait {wait} and check the code with your team.",
)
PASSWORD_CHANGE_LIMITER = SlidingWindowLimiter(
    "password-change",
    limit=5,
    window_s=15 * 60,
    message="Too many attempts to change the password. Please wait {wait} and try again.",
)


# ----------------------------------------------------------------------------- small helpers
def utcnow() -> datetime:
    return datetime.now(UTC)


def actor_context(user: User) -> SecurityContext:
    """Who the audit entry names as the actor. Used when the request runs under an
    anonymous or system context but a known person did the action (NFR12)."""
    return SecurityContext(user_id=user.id, role=user.role)


async def hash_password_async(password: str) -> str:
    """Argon2 takes ~50 ms of CPU; run it in a thread so other requests keep flowing."""
    return await asyncio.to_thread(hash_password, password)


async def verify_password_async(password: str, password_hash: str | None) -> bool:
    return await asyncio.to_thread(verify_password, password, password_hash)


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    """A real Argon2 hash of a random value, verified when the email is unknown so that
    "no such account" takes as long as "wrong password" (timing-based enumeration)."""
    return hash_password(secrets.token_urlsafe(16))


def self_service_links_visible() -> bool:
    """May an anonymous visitor be shown a verification/reset link? Only in console mode
    and never in production (see module docstring)."""
    return console_mode() and not settings.is_production


def check_new_password(password: str, *, email: str, field: str = "password") -> None:
    """Shared strength rule (core.security.password_problem) plus one context rule: the
    password may not contain the account's email name (e.g. the student number)."""
    problem = password_problem(password)
    local = email.split("@", 1)[0].lower()
    if problem is None and len(local) >= 4 and local in password.lower():
        problem = "Do not use your email name in the password."
    if problem:
        raise AppError(problem, code="WEAK_PASSWORD", field=field, status_code=422)


def _invalid_credentials() -> NotAuthenticated:
    return NotAuthenticated(INVALID_CREDENTIALS, code="INVALID_CREDENTIALS", field="password")


def account_deactivated() -> Forbidden:
    return Forbidden(
        "This account has been deactivated. If you think this is a mistake, contact your lecturer "
        "or the PitchFund administrator.",
        code="ACCOUNT_DEACTIVATED",
    )


def _account_not_activated(user: User) -> Forbidden:
    return Forbidden(
        f"This account has not been activated yet. Open the invitation email sent to {user.email} to "
        "set your password, or use 'Forgot password' to receive a new invitation.",
        code="ACCOUNT_NOT_ACTIVATED",
        field="email",
    )


# ----------------------------------------------------------------------------- sessions
@dataclass(frozen=True)
class IssuedSession:
    """A freshly opened session. `token` goes into the cookie and nowhere else."""

    token: str
    row: AuthSession
    persistent: bool  # "remember me": persistent cookie instead of a browser-session cookie


async def open_session(
    session: AsyncSession,
    user: User,
    *,
    remember: bool,
    ip: str | None,
    user_agent: str | None,
) -> IssuedSession:
    lifetime = timedelta(days=settings.remember_me_days) if remember else timedelta(hours=settings.session_hours)
    now = utcnow()
    token = new_token()
    row = AuthSession(
        user_id=user.id,
        token_hash=hash_token(token),
        expires_at=now + lifetime,
        last_seen_at=now,
        ip=ip,
        user_agent=(user_agent or "")[:400] or None,
    )
    session.add(row)
    await session.flush()
    return IssuedSession(token=token, row=row, persistent=remember)


# The cookie itself is set by the web layer (app/api/deps.py: set_session_cookie), so this
# module stays independent of the web framework.


async def revoke_token(session: AsyncSession, raw_token: str | None) -> None:
    """Revoke the session behind a cookie value (used when the browser signs in again)."""
    if not raw_token:
        return
    await session.execute(
        update(AuthSession)
        .where(AuthSession.token_hash == hash_token(raw_token), AuthSession.revoked_at.is_(None))
        .values(revoked_at=utcnow())
        .execution_options(synchronize_session=False)
    )


async def rotate_session(s: Scope, user: User, *, user_agent: str | None) -> IssuedSession:
    """Replace the browser's current session with a new token (S8).

    After a password change, a token that leaked before the change (a shared computer, a
    stolen cookie) must stop working even in THIS browser, while the person stays signed
    in. The new session keeps the old one's expiry and cookie type ("remember me")."""
    now = utcnow()
    current = await s.session.get(AuthSession, s.user.session_id)
    default_lifetime = timedelta(hours=settings.session_hours)
    expires_at = current.expires_at if current is not None else now + default_lifetime
    persistent = current is not None and current.expires_at - current.created_at > default_lifetime
    if current is not None and current.revoked_at is None:
        current.revoked_at = now
    token = new_token()
    row = AuthSession(
        user_id=user.id,
        token_hash=hash_token(token),
        expires_at=expires_at,
        last_seen_at=now,
        ip=s.ip,
        user_agent=(user_agent or "")[:400] or None,
    )
    s.session.add(row)
    await s.session.flush()
    return IssuedSession(token=token, row=row, persistent=persistent)


async def sign_in(
    s: Scope,
    user: User,
    *,
    remember: bool,
    user_agent: str | None,
    previous_token: str | None,
    method: str,
) -> IssuedSession:
    """Open a session for `user` (replacing this browser's previous one) and record it."""
    await revoke_token(s.session, previous_token)
    user.last_login_at = utcnow()
    issued = await open_session(s.session, user, remember=remember, ip=s.ip, user_agent=user_agent)
    if user.role in STAFF_ROLES:
        await audit.record(
            s.session,
            actor_context(user),
            "auth.login",
            owner_lecturer_id=None,
            entity_type="user",
            entity_id=user.id,
            payload={"method": method, "remember": remember},
            ip=s.ip,
        )
    return issued


# ----------------------------------------------------------------------------- password sign-in
async def authenticate(s: Scope, email: str, password: str) -> User:
    """Check an email + password pair and return the account, or raise a friendly error.

    Every attempt is counted BEFORE the password is checked (so a burst of parallel
    guesses cannot slip past the limit), and the count is committed on its own, so a
    failed attempt counts although this request rolls back. A successful sign-in clears
    the counters."""
    ip_key = login_key(s.ip, email)
    await LOGIN_LIMITER.hit(ip_key)
    await ACCOUNT_LOGIN_LIMITER.hit(email)

    user = await find_user_by_email(s, email)
    if user is None:
        await verify_password_async(password, _dummy_hash())  # same cost as a real check
        raise _invalid_credentials()
    if user.password_hash is None:
        raise account_deactivated() if not user.is_active else _account_not_activated(user)
    if not await verify_password_async(password, user.password_hash):
        raise _invalid_credentials()
    # Checked only AFTER the password, so nobody learns an account is deactivated without it.
    if not user.is_active:
        raise account_deactivated()

    await clear_login_limits(s.ip, email)
    if password_needs_rehash(user.password_hash):
        user.password_hash = await hash_password_async(password)  # library defaults got stronger
    return user


def login_key(ip: str | None, email: str) -> str:
    """Key of the per-network sign-in limiter: network address plus the email tried."""
    return f"{ip or '-'}|{email.strip().lower()}"


async def clear_login_limits(ip: str | None, email: str) -> None:
    """Forget failed sign-ins after a success or a password reset (S8): the owner of the
    account must not stay locked out by guesses made before they proved who they are."""
    await LOGIN_LIMITER.reset(login_key(ip, email))
    await ACCOUNT_LOGIN_LIMITER.reset(email.strip().lower())


@dataclass(frozen=True)
class PasswordChanged:
    other_sessions_revoked: int
    session: IssuedSession  # the browser's new session (the route sets its cookie)


async def change_password(
    s: Scope, current_password: str, new_password: str, *, user_agent: str | None = None
) -> PasswordChanged:
    """Change the signed-in user's password. Every OTHER session is signed out, and this
    browser's session token is replaced (S8), so it stays signed in with a fresh token."""
    key = str(s.user.id)
    await PASSWORD_CHANGE_LIMITER.hit(key)
    user = await load_self(s)
    if not await verify_password_async(current_password, user.password_hash):
        raise AppError(
            "Your current password is incorrect.", code="WRONG_PASSWORD", field="current_password", status_code=400
        )
    if new_password == current_password:
        raise AppError(
            "Choose a new password that is different from the current one.",
            code="WEAK_PASSWORD",
            field="new_password",
            status_code=422,
        )
    check_new_password(new_password, email=user.email, field="new_password")
    await PASSWORD_CHANGE_LIMITER.reset(key)

    user.password_hash = await hash_password_async(new_password)
    revoked = await revoke_sessions(s.session, user.id, keep=s.user.session_id)
    issued = await rotate_session(s, user, user_agent=user_agent)
    await audit.record(
        s.session, s.ctx, "auth.password_changed", owner_lecturer_id=None, entity_type="user",
        entity_id=user.id, payload={"other_sessions_revoked": revoked, "session_rotated": True}, ip=s.ip,
    )
    return PasswordChanged(other_sessions_revoked=revoked, session=issued)


async def load_self(s: Scope) -> User:
    """The signed-in user's own row (the users table is platform-level, not tenant data)."""
    user = await s.session.get(User, s.user.id)
    if user is None:  # pragma: no cover - the session dependency already checked it
        raise NotAuthenticated("Please sign in to continue.")
    return user


# ----------------------------------------------------------------------------- one-time email links
@dataclass(frozen=True)
class _LinkKind:
    prefix: str  # error code prefix: INVITE_INVALID, RESET_USED, VERIFY_EXPIRED, ...
    invalid: str
    used: str
    expired: str  # may contain {date} and {who}


_LINKS: dict[TokenPurpose, _LinkKind] = {
    TokenPurpose.INVITE: _LinkKind(
        "INVITE",
        invalid="This invitation link is not valid. Check that you copied the whole link from the email.",
        used="This invitation has already been accepted. Sign in with your email and password.",
        expired="This invitation expired on {date}. Ask {who} to send you a new one.",
    ),
    TokenPurpose.RESET_PASSWORD: _LinkKind(
        "RESET",
        invalid="This password reset link is not valid. Request a new one from the sign-in page.",
        used="This password reset link has already been used. Request a new one if you still need it.",
        expired="This password reset link expired on {date}. Request a new one from the sign-in page.",
    ),
    TokenPurpose.VERIFY_EMAIL: _LinkKind(
        "VERIFY",
        invalid="This verification link is not valid. Sign in and ask for a new one.",
        used="This verification link was replaced by a newer one. Open the most recent email.",
        expired="This verification link expired on {date}. Sign in and ask for a new one.",
    ),
}


async def load_link(
    session: AsyncSession, raw_token: str, purpose: TokenPurpose, *, for_update: bool = False
) -> tuple[EmailToken, User]:
    """Find a one-time link by the HMAC of its token, or raise <PREFIX>_INVALID (404)."""
    stmt = select(EmailToken).where(
        EmailToken.token_hash == hash_token(raw_token.strip()), EmailToken.purpose == purpose.value
    )
    if for_update:
        stmt = stmt.with_for_update()  # two clicks on "accept" cannot both succeed
    token = (await session.execute(stmt)).scalars().first()
    user = await session.get(User, token.user_id) if token is not None else None
    if token is None or user is None:
        kind = _LINKS[purpose]
        raise NotFound(kind.invalid, code=f"{kind.prefix}_INVALID")
    return token, user


def link_problem(token: EmailToken, user: User, purpose: TokenPurpose, *, inviter: str | None = None) -> AppError | None:
    """Why a found link can no longer be used, or None when it is valid."""
    kind = _LINKS[purpose]
    if not user.is_active:
        return account_deactivated()
    if token.used_at is not None:
        message = kind.used
        if purpose == TokenPurpose.INVITE and user.password_hash is None:
            # create_email_token() retires older links when a new invitation is sent.
            message = "This invitation was replaced by a newer one. Open the most recent invitation email."
        return AppError(message, code=f"{kind.prefix}_USED", status_code=410)
    if purpose == TokenPurpose.INVITE and user.password_hash is not None:
        # The account was activated some other way; an invitation never overwrites a password.
        return AppError(kind.used, code=f"{kind.prefix}_USED", status_code=410)
    if token.expires_at <= utcnow():
        message = kind.expired.format(
            date=token.expires_at.strftime("%d %b %Y"), who=inviter or "the person who invited you"
        )
        return AppError(message, code=f"{kind.prefix}_EXPIRED", status_code=410)
    return None


# ----------------------------------------------------------------------------- sign-up and verification
async def signup(s: Scope, full_name: str, email: str, password: str) -> SignupOut:
    """Self-service student account (FR5). Lecturers are only ever created by an admin
    invitation (FR1), so the university student domain is required here.

    The answer never says whether the address was already registered. (Outside production
    with console email, a NEW account also gets its copyable dev_link - a development aid
    that self_service_links_visible() switches off in production.)"""
    await SIGNUP_LIMITER.hit(s.ip or "-")
    require_student_email(email)
    check_new_password(password, email=email)
    message = (
        f"We sent a link to {email}. Open it to confirm your university email address, then join your team."
        if not console_mode()
        else "Your account is created. To confirm it, open the invitation link your lecturer sends you when "
        "they add you to a team."
    )

    existing = await find_user_by_email(s, email)
    if existing is not None:
        # Same answer as a new sign-up; the address owner learns the real situation by email.
        # The password is hashed anyway, so the response takes as long as a real sign-up
        # (otherwise the timing alone would reveal that the address is registered).
        await hash_password_async(password)
        if await INBOX_LIMITER.try_hit(email):
            await _notify_existing_account(s, existing)
        return SignupOut(email=email, message=message, dev_link=None)

    user = User(
        email=email,
        full_name=full_name,
        role=Role.STUDENT.value,
        password_hash=await hash_password_async(password),
        is_active=True,
    )
    try:
        async with s.session.begin_nested():  # savepoint: losing a race must not abort the request
            s.session.add(user)
            await s.session.flush()
    except IntegrityError:
        # A parallel sign-up registered the same address a moment ago: same answer as above.
        return SignupOut(email=email, message=message, dev_link=None)
    link = await send_verification_email(s, user)
    await audit.record(
        s.session, actor_context(user), "auth.signup", owner_lecturer_id=None, entity_type="user",
        entity_id=user.id, payload={"role": user.role}, ip=s.ip,
    )
    return SignupOut(email=email, message=message, dev_link=link if self_service_links_visible() else None)


async def _notify_existing_account(s: Scope, user: User) -> None:
    if not user.is_active:
        return
    if user.password_hash is None:
        await invite_user(
            s,
            user,
            created=False,
            headline="Activate your PitchFund account",
            body="Someone (hopefully you) tried to create a PitchFund account with this address. "
            "You already have an account; it only needs a password.",
        )
        return
    await queue_plain_email(
        s,
        to=user.email,
        subject="You already have a PitchFund account",
        body=f"Hello {user.full_name},\n\nSomeone (hopefully you) tried to create a new PitchFund account "
        "with this address, but you already have one. Sign in, or choose 'Forgot password' on the "
        "sign-in page if you cannot remember your password.",
        link=app_link("/login"),
        recipient_role=user.role,
    )


async def send_verification_email(s: Scope, user: User) -> str:
    """Create a verification link and queue the email. Returns the link (callers decide
    whether it may be shown, see self_service_links_visible)."""
    token = await create_email_token(
        s, user, TokenPurpose.VERIFY_EMAIL, valid_for=timedelta(days=settings.invite_valid_days)
    )
    link = app_link(f"/verify-email/{token}")
    await queue_plain_email(
        s,
        to=user.email,
        subject="Verify your PitchFund email address",
        body=f"Hello {user.full_name},\n\nPlease confirm that this is your university email address. "
        f"Verified students can join their team with a join code. The link is valid for "
        f"{settings.invite_valid_days} days.",
        link=link,
        kind=EmailKind.VERIFY_EMAIL,
        recipient_role=user.role,
    )
    return link


async def resend_verification(s: Scope) -> MessageOut:
    user = await load_self(s)
    if user.email_verified_at is not None:
        return MessageOut(message="Your email address is already verified.")
    await VERIFY_RESEND_LIMITER.hit(str(user.id))
    link = await send_verification_email(s, user)
    return MessageOut(
        message=f"We sent a new verification link to {user.email}."
        if not console_mode()
        else "Your account is confirmed by the invitation link your lecturer sends you when they add you to a team.",
        dev_link=link if self_service_links_visible() else None,
    )


async def verify_email(s: Scope, raw_token: str) -> VerifyEmailOut:
    token, user = await load_link(s.session, raw_token, TokenPurpose.VERIFY_EMAIL, for_update=True)
    if user.email_verified_at is not None and user.is_active:
        # Clicking the link twice (or after accepting an invitation) is not an error.
        token.used_at = token.used_at or utcnow()
        return VerifyEmailOut(email=user.email, verified=True, already_verified=True)
    problem = link_problem(token, user, TokenPurpose.VERIFY_EMAIL)
    if problem is not None:
        raise problem
    now = utcnow()
    token.used_at = now
    user.email_verified_at = now
    await audit.record(
        s.session, actor_context(user), "auth.email_verified", owner_lecturer_id=None, entity_type="user",
        entity_id=user.id, ip=s.ip,
    )
    return VerifyEmailOut(email=user.email, verified=True, already_verified=False)


# ----------------------------------------------------------------------------- invitations
async def invite_details(raw_token: str) -> InviteDetailsOut:
    """The invitation page. Two short transactions ONE AFTER THE OTHER (SC4): the link is read
    anonymously and that connection is released before the campaign and team names are
    resolved inside the inviter's tenant (_invite_context)."""
    async with tenant_session(SecurityContext.anonymous()) as session:
        token, user = await load_link(session, raw_token, TokenPurpose.INVITE)
        inviter = await _user_name(session, token.created_by)
        problem = link_problem(token, user, TokenPurpose.INVITE, inviter=inviter)
    campaign_title, team_name = await _invite_context(token)
    return InviteDetailsOut(
        valid=problem is None,
        code=problem.code if problem else None,
        message=problem.message if problem else None,
        email=user.email,
        full_name=user.full_name,
        role=user.role,  # type: ignore[arg-type]
        campaign_title=campaign_title,
        team_name=team_name,
        invited_by=inviter,
        expires_at=token.expires_at,
    )


async def accept_invite(s: Scope, raw_token: str, full_name: str | None, password: str) -> User:
    """Set the password of an invited account; opening the emailed link also proves the
    address, so the email counts as verified (FR5)."""
    token, user = await load_link(s.session, raw_token, TokenPurpose.INVITE, for_update=True)
    problem = link_problem(token, user, TokenPurpose.INVITE, inviter=await _user_name(s.session, token.created_by))
    if problem is not None:
        raise problem
    check_new_password(password, email=user.email)

    now = utcnow()
    user.password_hash = await hash_password_async(password)
    if full_name:
        user.full_name = full_name
    user.email_verified_at = user.email_verified_at or now
    token.used_at = now
    await audit.record(
        s.session, actor_context(user), "auth.invite_accepted", owner_lecturer_id=None, entity_type="user",
        entity_id=user.id, payload={"role": user.role}, ip=s.ip,
    )
    return user


async def _user_name(session: AsyncSession, user_id: uuid.UUID | None) -> str | None:
    if user_id is None:
        return None
    return (await session.execute(select(User.full_name).where(User.id == user_id))).scalar_one_or_none()


def _as_uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value else None
    except ValueError:
        return None


async def _invite_context(token: EmailToken) -> tuple[str | None, str | None]:
    """(campaign_title, team_name) for the invitation page.

    Titles stored in the payload are used directly. Otherwise ids in the payload are
    resolved inside the INVITER's tenant only (system context limited to created_by), so
    a crafted payload can never read another lecturer's campaign."""
    payload: dict[str, Any] = token.payload or {}
    campaign_title = payload.get("campaign_title")
    team_name = payload.get("team_name")
    campaign_id, team_id = _as_uuid(payload.get("campaign_id")), _as_uuid(payload.get("team_id"))
    if (campaign_title and (team_name or not team_id)) or token.created_by is None or not (campaign_id or team_id):
        return campaign_title, team_name
    async with tenant_session(SecurityContext.system([token.created_by])) as session:
        if team_id and not team_name:
            team = await session.get(Team, team_id)
            if team is not None:
                team_name = team.name
                campaign_id = campaign_id or team.campaign_id
        if campaign_id and not campaign_title:
            campaign = await session.get(Campaign, campaign_id)
            campaign_title = campaign.title if campaign is not None else None
    return campaign_title, team_name


# ----------------------------------------------------------------------------- password reset
async def request_password_reset(s: Scope, email: str) -> MessageOut:
    """Always the same answer, whether or not the account exists (no enumeration)."""
    await FORGOT_IP_LIMITER.hit(s.ip or "-")
    answer = MessageOut(
        message=(
            f"If an account exists for {email}, we have emailed it a link to reset the password. "
            if not console_mode()
            else f"If an account exists for {email}, a link to reset the password has been created. Ask the "
            "PitchFund administrator to pass it on to you. "
        )
        + f"The link is valid for {settings.reset_valid_hours} hours."
    )
    if not await INBOX_LIMITER.try_hit(email):
        return answer  # silently stop emailing this address for a while
    user = await find_user_by_email(s, email)
    if user is None or not user.is_active:
        return answer

    if user.password_hash is None:
        # Never activated: a "reset" is really a fresh invitation.
        result = await invite_user(
            s,
            user,
            created=False,
            headline="Activate your PitchFund account",
            body="You asked to reset your password, but your account has not been activated yet. "
            "Set your password with the link below.",
        )
        link = result.dev_link
    else:
        token = await create_email_token(
            s, user, TokenPurpose.RESET_PASSWORD, valid_for=timedelta(hours=settings.reset_valid_hours)
        )
        link = app_link(f"/reset-password/{token}")
        # The kind and role let the administrator's outbox withhold STAFF reset links (S4).
        await queue_plain_email(
            s,
            to=user.email,
            subject="Reset your PitchFund password",
            body=f"Hello {user.full_name},\n\nWe received a request to reset your password. The link "
            f"below is valid for {settings.reset_valid_hours} hours. If you did not ask for this, ignore "
            "this email: your password stays the same.",
            link=link,
            kind=EmailKind.RESET_PASSWORD,
            recipient_role=user.role,
        )
    await audit.record(
        s.session, actor_context(user), "auth.password_reset_requested", owner_lecturer_id=None,
        entity_type="user", entity_id=user.id, ip=s.ip,
    )
    answer.dev_link = link if self_service_links_visible() else None
    return answer


async def reset_password(s: Scope, raw_token: str, password: str) -> tuple[User, int]:
    """Set a new password from a reset link and revoke every existing session (a reset is
    what someone does when they think their account is compromised).

    Opening the emailed link proves the address, so the email counts as verified: a
    stranger who pre-registered the address loses the account here (S1). The failed
    sign-ins counted against the account are forgotten (S8), so its owner is not locked
    out by someone else's guesses."""
    token, user = await load_link(s.session, raw_token, TokenPurpose.RESET_PASSWORD, for_update=True)
    problem = link_problem(token, user, TokenPurpose.RESET_PASSWORD)
    if problem is not None:
        raise problem
    check_new_password(password, email=user.email)

    now = utcnow()
    user.password_hash = await hash_password_async(password)
    user.email_verified_at = user.email_verified_at or now  # the link proved the address
    token.used_at = now
    revoked = await revoke_sessions(s.session, user.id)
    await audit.record(
        s.session, actor_context(user), "auth.password_reset", owner_lecturer_id=None, entity_type="user",
        entity_id=user.id, payload={"sessions_revoked": revoked}, ip=s.ip,
    )
    await clear_login_limits(s.ip, user.email)
    return user, revoked


# ----------------------------------------------------------------------------- /auth/me memberships
async def memberships(s: Scope) -> list[MembershipOut]:
    """Campaigns the caller can open, read under THEIR row-level security (NFR1): a
    lecturer sees only their own campaigns, a participant only campaigns they belong to,
    and an admin nothing at all (no tenants by design)."""
    role = s.user.role
    if role == Role.LECTURER:
        condition = Campaign.owner_lecturer_id == s.user.id
    elif role in (Role.STUDENT, Role.INVESTOR) and s.ctx.campaign_ids:
        condition = Campaign.id.in_(s.ctx.campaign_ids)
    else:
        return []
    rows = (
        await s.session.execute(
            select(Campaign, User.full_name)
            .join(User, User.id == Campaign.owner_lecturer_id)
            .where(condition)
            .order_by(Campaign.created_at.desc())
        )
    ).all()
    teams = await _my_teams(s) if role == Role.STUDENT else {}
    acknowledged = await _my_acknowledgements(s) if role != Role.LECTURER else set()

    result: list[MembershipOut] = []
    for campaign, owner_name in rows:
        if role == Role.INVESTOR and not campaign.external_investors_enabled:
            continue  # the lecturer switched external investors off (FR20)
        team_id, team_name = teams.get(campaign.id, (None, None))
        result.append(
            MembershipOut(
                campaign_id=campaign.id,
                title=campaign.title,
                module_code=campaign.module_code,
                status=campaign.status,
                role=role,  # type: ignore[arg-type]
                team_id=team_id,
                team_name=team_name,
                owner_name=owner_name,
                notice_acknowledged=None
                if role == Role.LECTURER
                else (campaign.id, campaign.settings_version) in acknowledged,
            )
        )
    return result


async def _my_teams(s: Scope) -> dict[uuid.UUID, tuple[uuid.UUID, str]]:
    rows = (
        await s.session.execute(
            select(TeamMember.campaign_id, Team.id, Team.name)
            .join(Team, Team.id == TeamMember.team_id)
            .where(TeamMember.user_id == s.user.id, TeamMember.removed_at.is_(None), Team.removed_at.is_(None))
        )
    ).all()
    return {row.campaign_id: (row.id, row.name) for row in rows}


async def _my_acknowledgements(s: Scope) -> set[tuple[uuid.UUID, int]]:
    rows = (
        await s.session.execute(
            select(NoticeAcknowledgement.campaign_id, NoticeAcknowledgement.settings_version).where(
                NoticeAcknowledgement.user_id == s.user.id
            )
        )
    ).all()
    return {(row.campaign_id, row.settings_version) for row in rows}


# ----------------------------------------------------------------------------- joining a team by code (FR5)
async def join_team(current: CurrentUser, raw_code: str) -> JoinTeamOut:
    """A verified student joins a team with its join code: at most one team per campaign.

    Two short transactions ONE AFTER THE OTHER, never nested (SC4): the student's own
    transaction validates the request and resolves the code, and it has ended before the
    privileged step opens its system transaction (_add_member). Holding the first while
    waiting for the second let about twenty parallel joins exhaust the connection pool."""
    limit_key = str(current.id)
    async with user_session(current.id, current.role) as (session, _ctx):
        user = await session.get(User, current.id)
        if user is None:  # pragma: no cover - the session dependency already checked it
            raise NotAuthenticated("Please sign in to continue.")
        if user.email_verified_at is None:
            raise Forbidden(
                f"Verify your university email before joining a team. Open the link we sent to {user.email}, "
                "or ask for a new one from your profile."
                if not console_mode()
                else "Confirm your account first: open the invitation link your lecturer sent you when they added "
                "you to a team.",
                code="EMAIL_NOT_VERIFIED",
            )
        if not is_student_email(user.email):
            require_student_email(user.email)  # raises with the list of accepted domains
        # Counted on its own (core/ratelimit.py), so a wrong code still counts.
        await JOIN_LIMITER.hit(limit_key)
        code = raw_code.strip().upper()
        # SECURITY DEFINER lookup: reveals only names and status, and only to a signed-in user.
        found = (await session.execute(text("SELECT * FROM lookup_join_code(:code)"), {"code": code})).first()
    if found is None:
        raise NotFound(
            "We could not find a team with that join code. Check it with your team or your lecturer.",
            code="JOIN_CODE_INVALID",
            field="join_code",
        )
    result = await _add_member(user, found.team_id, found.campaign_id, found.owner_lecturer_id)
    await JOIN_LIMITER.reset(limit_key)
    return result


async def _add_member(user: User, team_id: uuid.UUID, campaign_id: uuid.UUID, owner_id: uuid.UUID) -> JoinTeamOut:
    """The privileged part of joining, in its own short transaction scoped to ONE tenant.

    The campaign row is locked first, as the lecturer's team changes do (lifecycle.lock_campaign),
    so the size check below cannot race with another join or with the lecturer adding someone."""
    async with tenant_session(SecurityContext.system([owner_id])) as session:
        campaign = (
            await session.execute(select(Campaign).where(Campaign.id == campaign_id).with_for_update())
        ).scalar_one_or_none()
        team = await session.get(Team, team_id)
        if campaign is None or team is None or team.removed_at is not None:
            raise NotFound("That team no longer exists.", code="JOIN_CODE_INVALID", field="join_code")
        require_status(campaign, TEAM_EDIT_STATES, "join a team")

        current = (
            await session.execute(
                select(Team.name)
                .join(TeamMember, TeamMember.team_id == Team.id)
                .where(
                    TeamMember.campaign_id == campaign.id,
                    TeamMember.user_id == user.id,
                    TeamMember.removed_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if current is not None:
            raise _already_in_team(current, campaign.title)
        # The same two rules as the lecturer's add-member path (services.teams.add_member).
        members = (
            await session.execute(
                select(func.count())
                .select_from(TeamMember)
                .where(TeamMember.team_id == team.id, TeamMember.removed_at.is_(None))
            )
        ).scalar_one()
        if members >= MAX_TEAM_SIZE:
            raise Conflict(
                f"Team {team.name} already has the maximum of {MAX_TEAM_SIZE} members, so you cannot join it.",
                code="TEAM_FULL",
                field="join_code",
            )
        stake = await net_stake(session, campaign.id, user.id, team.id)
        if stake > 0:
            raise Conflict(
                f"You have V${stake:,} invested in team {team.name}. Withdraw it before you join, "
                "because a team cannot invest in itself.",
                code="INVESTED_IN_TEAM",
                field="join_code",
            )

        session.add(
            TeamMember(
                team_id=team.id,
                user_id=user.id,
                campaign_id=campaign.id,
                owner_lecturer_id=owner_id,
                role_in_team=TeamRole.MEMBER.value,
            )
        )
        wallet_created = await _ensure_student_wallet(session, campaign, user)
        try:
            await session.flush()
        except IntegrityError as exc:  # a parallel request joined first (unique index)
            raise _already_in_team(None, campaign.title) from exc

        await audit.record(
            session,
            actor_context(user),
            "team.member_joined",
            owner_lecturer_id=owner_id,
            campaign_id=campaign.id,
            entity_type="team",
            entity_id=team.id,
            payload={"user_id": user.id, "via": "join_code", "wallet_created": wallet_created},
        )
        acknowledged = (
            await session.execute(
                select(NoticeAcknowledgement.id).where(
                    NoticeAcknowledgement.campaign_id == campaign.id,
                    NoticeAcknowledgement.user_id == user.id,
                    NoticeAcknowledgement.settings_version == campaign.settings_version,
                )
            )
        ).first()
        return JoinTeamOut(
            campaign_id=campaign.id,
            campaign_title=campaign.title,
            campaign_status=campaign.status,
            team_id=team.id,
            team_name=team.name,
            wallet_created=wallet_created,
            notice_required=acknowledged is None,
        )


def _already_in_team(team_name: str | None, campaign_title: str) -> Conflict:
    which = f"team {team_name}" if team_name else "a team"
    return Conflict(
        f"You are already in {which} for {campaign_title}. A student can belong to only one team per campaign.",
        code="ALREADY_IN_TEAM",
        field="join_code",
        details={"team_name": team_name},
    )


async def _ensure_student_wallet(session: AsyncSession, campaign: Campaign, user: User) -> bool:
    """FR13: every participant has one wallet per campaign. Returns True if created."""
    existing = (
        await session.execute(select(Wallet.id).where(Wallet.campaign_id == campaign.id, Wallet.user_id == user.id))
    ).first()
    if existing is not None:
        return False
    session.add(
        Wallet(
            campaign_id=campaign.id,
            user_id=user.id,
            owner_lecturer_id=campaign.owner_lecturer_id,
            kind=WalletKind.STUDENT.value,
            opening_balance=campaign.student_opening_balance,
        )
    )
    return True


# ----------------------------------------------------------------------------- data notice (FR33)
def default_data_notice(title: str, lecturer: str, retention_days: int) -> str:
    """The SPEC 4.2 default notice, used when a campaign has no custom text: the same template
    as services.campaigns, so both paths show identical wording."""
    from app.services.campaigns import render_data_notice  # imported here: campaigns imports this module

    return render_data_notice(title, lecturer, retention_days)
