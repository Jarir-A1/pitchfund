"""User accounts and invitations (shared by admin, team formation and investor invites).

Account creation rules (FR1, FR5):
  * lecturers are created only by an admin invite
  * students are created when a lecturer forms a team from their university emails, or
    when they sign up themselves with a university email (STUDENT_EMAIL_DOMAINS)
  * external investors are created by a lecturer's invite
A new account has no password until the person opens the invite link and sets one;
opening that link also verifies the email address.

Pre-registration takeover (S1)
  Anyone can sign up with ANY university address and choose the password, because the
  address is only proven later, by the verification link. If a lecturer then added that
  address to a team, the real student would end up in an account whose password the
  stranger knows. So when staff attach an existing account whose address was never
  verified (`ensure_user`), the account is neutralised first: its password, its sessions
  and the name its creator chose are discarded, the reset is audited, and the invitation
  that follows is a real one that lets the address owner set the password. A student who
  verified their address (the normal sign-up -> verify -> join flow) is never affected.

Emails are written to the durable outbox inside the caller's transaction
(app.core.email.queue_email): nothing is sent for an action that rolls back, and no
request waits for an email service.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core import audit
from app.core.context import Scope
from app.core.email import OutgoingEmail, app_link, console_mode, queue_email
from app.core.errors import AppError, Conflict
from app.core.security import hash_token, new_token
from app.db.enums import EmailKind, TokenPurpose
from app.db.models import AuthSession, EmailToken, User

_EMAIL_FOOTER = (
    "\n\n--\nPitchFund · Asia Pacific University\n"
    "This is an automated message. If you did not expect it, you can ignore it."
)


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def email_domain(email: str) -> str:
    return normalize_email(email).rsplit("@", 1)[-1]


def is_student_email(email: str) -> bool:
    return email_domain(email) in {d.lower() for d in settings.student_email_domains}


def require_student_email(email: str, field: str = "email") -> None:
    if not is_student_email(email):
        domains = ", ".join("@" + d for d in settings.student_email_domains)
        raise AppError(
            f"{email} is not a university student email. Use an address ending in {domains}.",
            code="NOT_UNIVERSITY_EMAIL",
            field=field,
            status_code=422,
        )


def display_name_from_email(email: str) -> str:
    local = normalize_email(email).split("@", 1)[0]
    return local.replace(".", " ").replace("_", " ").title() if not local.startswith("tp") else local.upper()


async def find_user_by_email(s: Scope, email: str) -> User | None:
    result = await s.session.execute(select(User).where(func.lower(User.email) == normalize_email(email)))
    return result.scalars().first()


async def revoke_sessions(session: AsyncSession, user_id: uuid.UUID, *, keep: uuid.UUID | None = None) -> int:
    """Revoke every live session of a user except `keep`. Returns how many were live."""
    now = datetime.now(UTC)
    stmt = update(AuthSession).where(
        AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None), AuthSession.expires_at > now
    )
    if keep is not None:
        stmt = stmt.where(AuthSession.id != keep)
    result = await session.execute(stmt.values(revoked_at=now).execution_options(synchronize_session=False))
    return int(result.rowcount or 0)


async def neutralise_unproven_account(s: Scope, user: User, *, via: str, full_name: str | None = None) -> bool:
    """S1: an account whose address was never verified may have been registered by a
    stranger. Discard everything its creator chose (password, sessions, name) so that only
    the owner of the address, through the invitation sent next, can set a password.
    Returns True when the account was reset. Audited on the platform chain (NFR12)."""
    if user.email_verified_at is not None or user.password_hash is None:
        return False
    user.password_hash = None
    user.full_name = (full_name or display_name_from_email(user.email)).strip()[:200]
    revoked = await revoke_sessions(s.session, user.id)
    await s.session.flush()
    await audit.record(
        s.session,
        s.ctx,
        "account.unverified_reset",
        owner_lecturer_id=None,
        entity_type="user",
        entity_id=user.id,
        payload={"via": via, "sessions_revoked": revoked},
        ip=s.ip,
    )
    return True


async def ensure_user(
    s: Scope,
    *,
    email: str,
    role: str,
    via: str,
    full_name: str | None = None,
    investor_type: str | None = None,
    organisation: str | None = None,
    department: str | None = None,
) -> tuple[User, bool]:
    """Return (user, created) for an account that staff are about to attach to something
    (`via`: the audited action, e.g. "team.formed"). An existing account with a different
    role is refused; an existing account whose address was never verified is neutralised
    first (S1, see the module docstring)."""
    email = normalize_email(email)
    existing = await find_user_by_email(s, email)
    if existing is not None:
        if existing.role != role:
            raise Conflict(
                f"{email} already belongs to a {existing.role} account.", code="EMAIL_ROLE_CONFLICT", field="email"
            )
        await neutralise_unproven_account(s, existing, via=via, full_name=full_name)
        return existing, False
    user = User(
        email=email,
        full_name=(full_name or display_name_from_email(email)).strip()[:200],
        role=role,
        investor_type=investor_type,
        organisation=organisation,
        department=department,
        is_active=True,
    )
    s.session.add(user)
    await s.session.flush()
    return user, True


async def create_email_token(
    s: Scope,
    user: User,
    purpose: TokenPurpose,
    *,
    valid_for: timedelta,
    payload: dict[str, Any] | None = None,
) -> str:
    """Create a one-time token. Earlier unused tokens of the same purpose are retired."""
    now = datetime.now(UTC)
    previous = await s.session.execute(
        select(EmailToken).where(
            EmailToken.user_id == user.id, EmailToken.purpose == purpose.value, EmailToken.used_at.is_(None)
        )
    )
    for token_row in previous.scalars():
        token_row.used_at = now  # superseded
    token = new_token()
    s.session.add(
        EmailToken(
            user_id=user.id,
            purpose=purpose.value,
            token_hash=hash_token(token),
            payload=payload or {},
            expires_at=now + valid_for,
            created_by=s.user.id if s.user else None,
        )
    )
    await s.session.flush()
    return token


@dataclass
class InviteResult:
    user_id: uuid.UUID
    email: str
    created: bool
    needs_activation: bool
    dev_link: str | None  # only when EMAIL_BACKEND=console (no email service yet)


async def invite_user(
    s: Scope,
    user: User,
    *,
    created: bool,
    headline: str,
    body: str,
    payload: dict[str, Any] | None = None,
) -> InviteResult:
    """Send an invitation (new / not yet activated account) or a notification (active account).

    The email is queued in the outbox inside the surrounding transaction, so it is only
    sent if that transaction commits."""
    needs_activation = user.password_hash is None
    link: str
    if needs_activation:
        token = await create_email_token(
            s, user, TokenPurpose.INVITE, valid_for=timedelta(days=settings.invite_valid_days), payload=payload
        )
        link = app_link(f"/invite/{token}")
        text = (
            f"Hello {user.full_name},\n\n{body}\n\n"
            f"Open this link to set your password and activate your account "
            f"(valid for {settings.invite_valid_days} days):\n{link}"
        )
    else:
        link = app_link("/login")
        text = f"Hello {user.full_name},\n\n{body}\n\nSign in here:\n{link}"
    await queue_email(
        s.session,
        OutgoingEmail(
            to=user.email,
            subject=headline,
            text=text + _EMAIL_FOOTER,
            link=link,
            kind=EmailKind.INVITE if needs_activation else EmailKind.NOTICE,
            recipient_role=user.role,
        ),
    )
    return InviteResult(
        user_id=user.id,
        email=user.email,
        created=created,
        needs_activation=needs_activation,
        dev_link=link if console_mode() else None,
    )


async def queue_plain_email(
    s: Scope,
    *,
    to: str,
    subject: str,
    body: str,
    link: str | None = None,
    kind: EmailKind = EmailKind.NOTICE,
    recipient_role: str | None = None,
) -> str | None:
    """Queue any other transactional email. Returns the link in console mode."""
    text = body + (f"\n\n{link}" if link else "") + _EMAIL_FOOTER
    await queue_email(
        s.session, OutgoingEmail(to=to, subject=subject, text=text, link=link, kind=kind, recipient_role=recipient_role)
    )
    return link if console_mode() else None
