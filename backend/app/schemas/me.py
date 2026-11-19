"""Request and response bodies for the signed-in user's own pages: profile, password,
sessions, optional demographics (NFR6) and campaign data notices (FR33)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.db.enums import LanguageBackground, Residency
from app.db.models import User
from app.schemas.auth import FullName, Password, Role


class ProfileOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: Role
    investor_type: str | None = None
    organisation: str | None = None
    department: str | None = None
    email_verified: bool
    created_at: datetime
    last_login_at: datetime | None = None
    is_demo_account: bool

    @classmethod
    def from_user(cls, user: User) -> ProfileOut:
        return cls(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            role=user.role,  # type: ignore[arg-type]
            investor_type=user.investor_type,
            organisation=user.organisation,
            department=user.department,
            email_verified=user.email_verified_at is not None,
            created_at=user.created_at,
            last_login_at=user.last_login_at,
            is_demo_account=user.demo_key is not None,
        )


class ProfileUpdateIn(BaseModel):
    full_name: FullName


class PasswordChangeIn(BaseModel):
    current_password: Password
    new_password: Password


class PasswordChangeOut(BaseModel):
    message: str
    other_sessions_revoked: int


class SessionOut(BaseModel):
    """One signed-in browser. The token itself is never returned."""

    id: uuid.UUID
    created_at: datetime
    last_seen_at: datetime | None = None
    expires_at: datetime
    ip: str | None = None
    user_agent: str | None = None
    current: bool
    switched_account: bool = Field(description="Opened with demo 'switch account'.")


class SessionsOut(BaseModel):
    sessions: list[SessionOut]


class RevokedOut(BaseModel):
    message: str
    sessions_revoked: int


class DemographicsIn(BaseModel):
    """Optional self-declaration used ONLY in aggregate by the fairness audit (NFR6)."""

    language_background: LanguageBackground
    residency: Residency
    consent: bool = Field(description="Must be true: the student agrees to the stated purpose.")


class DemographicsOut(BaseModel):
    declared: bool
    language_background: LanguageBackground | None = None
    residency: Residency | None = None
    consented_at: datetime | None = None
    purpose: str
    language_options: list[LanguageBackground]
    residency_options: list[Residency]


class NoticeOut(BaseModel):
    """A campaign's data-handling notice (FR33) and whether this user acknowledged the
    current version. A settings change bumps the version, so participants re-acknowledge."""

    campaign_id: uuid.UUID
    campaign_title: str
    lecturer_name: str
    text: str
    is_default_text: bool
    settings_version: int
    retention_days: int
    acknowledged: bool
    acknowledged_at: datetime | None = None
    last_acknowledged_version: int | None = None
    can_acknowledge: bool
