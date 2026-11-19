"""Request and response bodies for sign-in, sign-up, email links, joining a team and the
demo helpers (SPEC section 5, "Auth & accounts").

Validation that a student can fix in the form (empty name, malformed email) lives here and
becomes a 422 with `field` set. Rules that need the database or the settings (password
strength against the account's own email, university domains) live in services/auth.py.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field

from app.db.models import User

# ----------------------------------------------------------------------------- shared types
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def clean_email(value: str) -> str:
    """Trim and lower-case an email address and check its basic shape.

    Deliberately simple: deliverability is proven by the verification or invitation link,
    not by a regular expression."""
    cleaned = value.strip().lower()
    if len(cleaned) > 320 or not _EMAIL_RE.match(cleaned):
        raise ValueError("Enter a valid email address.")
    return cleaned


def clean_full_name(value: str) -> str:
    """Collapse whitespace and require a readable name of at most 200 characters."""
    cleaned = " ".join(value.split())
    if not cleaned:
        raise ValueError("Enter your full name.")
    if len(cleaned) > 200:
        raise ValueError("Use at most 200 characters for the name.")
    return cleaned


Email = Annotated[str, AfterValidator(clean_email)]
FullName = Annotated[str, AfterValidator(clean_full_name)]
# Upper bound only; strength is checked in services/auth.py so the message can mention the
# account's own email and the error names the right field.
Password = Annotated[str, Field(min_length=1, max_length=256)]
# Any malformed link is reported by the service as a friendly *_INVALID error, not a 422.
Token = Annotated[str, Field(min_length=1, max_length=200)]

Role = Literal["admin", "lecturer", "student", "investor"]


class UserOut(BaseModel):
    """The signed-in account, as every page header needs it."""

    id: uuid.UUID
    email: str
    full_name: str
    role: Role
    investor_type: str | None = None
    email_verified: bool
    created_at: datetime

    @classmethod
    def from_user(cls, user: User) -> UserOut:
        return cls(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            role=user.role,  # type: ignore[arg-type]
            investor_type=user.investor_type,
            email_verified=user.email_verified_at is not None,
            created_at=user.created_at,
        )


class MessageOut(BaseModel):
    """A plain confirmation. `dev_link` is only filled while EMAIL_BACKEND=console, so a
    demo can continue without a mailbox."""

    message: str
    dev_link: str | None = None


# ----------------------------------------------------------------------------- sign-in
class LoginIn(BaseModel):
    email: Email
    password: Password
    remember: bool = Field(False, description="Keep me signed in on this device (persistent cookie).")


class LoginOut(BaseModel):
    user: UserOut


class MembershipOut(BaseModel):
    """One campaign the user can open. Lecturers: campaigns they own. Students and
    investors: campaigns they take part in (read under their own row-level security)."""

    campaign_id: uuid.UUID
    title: str
    module_code: str | None = None
    status: str
    role: Literal["lecturer", "student", "investor"]
    team_id: uuid.UUID | None = None
    team_name: str | None = None
    owner_name: str
    # FR33: participants must acknowledge the current data notice. None for lecturers.
    notice_acknowledged: bool | None = None


class MeOut(BaseModel):
    user: UserOut
    memberships: list[MembershipOut]
    demo_mode: bool
    impersonating: bool = Field(description="True when this session was opened with 'switch account' (demo mode).")
    impersonated_by_name: str | None = None


# ----------------------------------------------------------------------------- sign-up and email links
class SignupIn(BaseModel):
    full_name: FullName
    email: Email
    password: Password


class SignupOut(BaseModel):
    email: str
    message: str
    dev_link: str | None = None


class TokenIn(BaseModel):
    token: Token


class VerifyEmailOut(BaseModel):
    email: str
    verified: bool
    already_verified: bool


class InviteDetailsOut(BaseModel):
    """What the invitation page shows before the person sets a password. For a link that
    can no longer be used, `valid` is false and `code`/`message` explain why
    (INVITE_EXPIRED, INVITE_USED, ACCOUNT_DEACTIVATED)."""

    valid: bool
    code: str | None = None
    message: str | None = None
    email: str
    full_name: str
    role: Role
    campaign_title: str | None = None
    team_name: str | None = None
    invited_by: str | None = None
    expires_at: datetime


class AcceptInviteIn(BaseModel):
    full_name: FullName | None = Field(None, description="Leave empty to keep the name the inviter typed.")
    password: Password


class ForgotPasswordIn(BaseModel):
    email: Email


class ResetPasswordIn(BaseModel):
    token: Token
    password: Password


# ----------------------------------------------------------------------------- joining a team (FR5)
class JoinTeamIn(BaseModel):
    join_code: Annotated[str, Field(min_length=3, max_length=32)]


class JoinTeamOut(BaseModel):
    campaign_id: uuid.UUID
    campaign_title: str
    campaign_status: str
    team_id: uuid.UUID
    team_name: str
    wallet_created: bool
    notice_required: bool = Field(description="True until the student acknowledges the data notice (FR33).")


# ----------------------------------------------------------------------------- demo mode
class DemoAccountOut(BaseModel):
    demo_key: str
    full_name: str
    email: str
    role: Role
    role_label: str
    blurb: str


class DemoShowcaseOut(BaseModel):
    """The seeded demo campaign the sign-in page shows beside the form (demo mode only)."""

    campaign_title: str
    status: str
    teams: int
    invested: int | None = Field(
        None, description="Total virtual dollars invested; null while the campaign hides funding totals (FR17)."
    )


class DemoAccountsOut(BaseModel):
    accounts: list[DemoAccountOut]
    demo_password: str = Field(description="Every demo account also accepts this password on the normal form.")
    showcase: DemoShowcaseOut | None = None


class DemoKeyIn(BaseModel):
    demo_key: Annotated[str, Field(min_length=1, max_length=40)]


class DemoSwitchOut(BaseModel):
    user: UserOut
    impersonating: bool


class DemoResetOut(BaseModel):
    message: str
    user: UserOut | None = None
