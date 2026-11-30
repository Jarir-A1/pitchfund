"""Request and response bodies for the administrator pages (FR1) and the system health
page. Nothing here carries campaign content: admins see counts only (IR 3.6.4)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.schemas.auth import Email, FullName

LecturerStatus = Literal["active", "invited", "deactivated"]


# ----------------------------------------------------------------------------- lecturers
class LecturerOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    department: str | None = None
    status: LecturerStatus
    campaigns: int
    live_campaigns: int
    archived_campaigns: int
    created_at: datetime
    last_login_at: datetime | None = None
    deactivated_at: datetime | None = None
    invite_expires_at: datetime | None = Field(None, description="Latest unused invitation, for invited accounts.")
    invite_expired: bool = False


class LecturerTotals(BaseModel):
    lecturers: int
    active: int
    invited: int
    deactivated: int
    campaigns: int
    live_campaigns: int


class LecturerListOut(BaseModel):
    lecturers: list[LecturerOut]
    totals: LecturerTotals


class LecturerInviteIn(BaseModel):
    full_name: FullName
    email: Email
    department: Annotated[str | None, Field(max_length=200)] = None


class LecturerInvitationOut(BaseModel):
    email: str
    created: bool
    needs_activation: bool
    dev_link: str | None = Field(None, description="Only while EMAIL_BACKEND=console: copy it instead of an email.")


class LecturerInviteOut(BaseModel):
    lecturer: LecturerOut
    invite: LecturerInvitationOut


class LecturerActionIn(BaseModel):
    reason: Annotated[str | None, Field(max_length=300)] = None


class LecturerActionOut(BaseModel):
    lecturer: LecturerOut
    changed: bool
    message: str
    sessions_revoked: int = 0
    invite: LecturerInvitationOut | None = None


# ----------------------------------------------------------------------------- system health
class AIRoleOut(BaseModel):
    provider: str
    model: str
    fallback_model: str | None = None
    family: str
    effort: str | None = None
    concurrency: int
    has_key: bool
    label: str


class AIConfigOut(BaseModel):
    """Which model plays the Coach and which plays the Judge (NFR3: different families)."""

    preset: str
    coach: AIRoleOut
    judge: AIRoleOut
    same_family: bool
    warnings: list[str]
    errors: list[str]


class DatabaseOut(BaseModel):
    ok: bool
    postgres_version: str | None = None
    pgvector_version: str | None = None
    database: str | None = None
    error: str | None = None


class ComponentOut(BaseModel):
    backend: str
    ok: bool
    detail: str | None = None


class EmbeddingsOut(BaseModel):
    model: str
    dimension: int
    loaded: bool | None = Field(None, description="None when the retrieval module is not installed yet.")
    detail: str | None = None


class EventsOut(BaseModel):
    """Live updates. Since the Flask port browsers poll GET /campaigns/{id}/pulse, so there
    is no listener or open connection any more: `listening` is always true and
    `subscribers` always 0 (kept so older clients keep working)."""

    listening: bool
    subscribers: int
    mode: str = Field("polling", description="How browsers receive live updates: 'polling' (the pulse endpoint).")


class SystemStatusOut(BaseModel):
    environment: str
    python_version: str
    ai: AIConfigOut
    database: DatabaseOut
    storage: ComponentOut
    email: ComponentOut
    embeddings: EmbeddingsOut
    events: EventsOut
    jobs: dict[str, int]
    users: dict[str, int]
    campaigns: int
    live_campaigns: int
    sdk_versions: dict[str, str | None]
    warnings: list[str] = Field(description="Deployment settings that are unsafe for a real cohort.")
    checked_at: datetime


class AIConnectionTestIn(BaseModel):
    role: Literal["coach", "judge"]


class AIConnectionTestOut(BaseModel):
    """Result of one tiny structured call to the configured provider (no student data)."""

    ok: bool
    role: Literal["coach", "judge"]
    provider: str
    model: str
    family: str
    latency_ms: int | None = None
    error: str | None = None
    error_kind: Literal["unavailable", "config", "output", "timeout", "unexpected"] | None = None
    note: str | None = None


class OutboxMessageOut(BaseModel):
    to: str
    subject: str
    kind: Literal["invite", "verify_email", "reset_password", "notice"]
    status: Literal["console", "queued", "failed"] = Field(
        description="console: never sent (no email service); queued: waiting for the email worker; "
        "failed: the email service refused it after the last attempt."
    )
    link: str | None = Field(
        None,
        description="The invitation, verification or reset link in the message. Null while the message is still "
        "queued, and always null for the password-reset link of a staff account (see link_withheld).",
    )
    link_withheld: bool = Field(
        False, description="True for a lecturer's or administrator's password-reset link, which is never shown."
    )
    note: str | None = Field(None, description="Why the link is not shown, or what the status means.")
    attempts: int = Field(0, description="Delivery attempts made by the email worker.")
    created_at: datetime
    error: str | None = Field(None, description="Why a real email backend could not send it (null in console mode).")


class OutboxOut(BaseModel):
    """Messages that were not delivered by email: everything while EMAIL_BACKEND=console,
    and messages waiting for or given up by the email worker otherwise. Newest first, at
    most 100. They are kept in the database (encrypted) for `retention_days` days, so they
    survive restarts and are the same on every API server."""

    backend: str
    retention_days: int
    messages: list[OutboxMessageOut]
