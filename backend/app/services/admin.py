"""Administrator operations (FR1): lecturer accounts and platform health.

Admins never see campaign content (IR 3.6.4). Their database context carries no tenants,
so every campaign-scoped table looks empty to them; the only campaign information they
receive is the per-lecturer COUNTS from the SECURITY DEFINER function
admin_platform_stats(). Every account change is written to the platform audit chain
(owner_lecturer_id = NULL), which only admins can read (FR31, NFR12).
"""

from __future__ import annotations

import asyncio
import importlib
import logging
import platform
import time
import uuid
from datetime import UTC, datetime
from importlib import metadata
from typing import Any

from sqlalchemy import func, select, text, update

from app.ai.base import (
    ProviderConfigError,
    ProviderError,
    ProviderOutputError,
    ProviderUnavailable,
    get_ai_config,
)
from app.ai.providers import get_client
from app.config import settings
from app.core import audit
from app.core.context import Scope
from app.core.email import StoredEmail, purge_expired, recent_messages
from app.core.errors import AppError, Conflict, NotFound
from app.core.startup import MIN_SECRET_KEY_LENGTH, weak_secret_key
from app.core.storage import get_storage
from app.db.enums import EmailKind, EmailStatus, JobStatus, Role, TokenPurpose
from app.db.models import EmailToken, User
from app.schemas.admin import (
    AIConfigOut,
    AIConnectionTestOut,
    ComponentOut,
    DatabaseOut,
    EmbeddingsOut,
    EventsOut,
    LecturerActionOut,
    LecturerInvitationOut,
    LecturerInviteIn,
    LecturerInviteOut,
    LecturerListOut,
    LecturerOut,
    LecturerTotals,
    OutboxMessageOut,
    OutboxOut,
    SystemStatusOut,
)
from app.services.accounts import InviteResult, ensure_user, invite_user, is_student_email
from app.services.auth import revoke_sessions
from app.worker.queue import queue_counts

log = logging.getLogger("pitchfund.admin")


def _now() -> datetime:
    return datetime.now(UTC)


# ----------------------------------------------------------------------------- lecturer rows
def lecturer_status(user: User) -> str:
    if not user.is_active:
        return "deactivated"
    if user.password_hash is None:
        return "invited"  # account exists, invitation not accepted yet
    return "active"


async def _campaign_counts(s: Scope) -> dict[uuid.UUID, Any]:
    """Per-lecturer campaign COUNTS - the admin's only view of campaigns."""
    rows = (await s.session.execute(text("SELECT * FROM admin_platform_stats()"))).all()
    return {row.lecturer_id: row for row in rows}


async def _pending_invites(s: Scope, user_id: uuid.UUID | None = None) -> dict[uuid.UUID, datetime]:
    """Expiry of each lecturer's newest unused invitation."""
    stmt = (
        select(EmailToken.user_id, func.max(EmailToken.expires_at))
        .where(EmailToken.purpose == TokenPurpose.INVITE.value, EmailToken.used_at.is_(None))
        .group_by(EmailToken.user_id)
    )
    if user_id is not None:
        stmt = stmt.where(EmailToken.user_id == user_id)
    return {row[0]: row[1] for row in (await s.session.execute(stmt)).all()}


def _lecturer_out(user: User, counts: Any | None, invite_expires: datetime | None) -> LecturerOut:
    status = lecturer_status(user)
    pending = invite_expires if status == "invited" else None
    return LecturerOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        department=user.department,
        status=status,  # type: ignore[arg-type]
        campaigns=int(counts.campaigns) if counts else 0,
        live_campaigns=int(counts.live_campaigns) if counts else 0,
        archived_campaigns=int(counts.archived_campaigns) if counts else 0,
        created_at=user.created_at,
        last_login_at=user.last_login_at,
        deactivated_at=user.deactivated_at,
        invite_expires_at=pending,
        invite_expired=status == "invited" and (pending is None or pending <= _now()),
    )


async def lecturer_row(s: Scope, user: User) -> LecturerOut:
    counts = (await _campaign_counts(s)).get(user.id)
    return _lecturer_out(user, counts, (await _pending_invites(s, user.id)).get(user.id))


async def list_lecturers(s: Scope, *, status: str | None = None, query: str | None = None) -> LecturerListOut:
    users = (
        await s.session.execute(
            select(User).where(User.role == Role.LECTURER.value).order_by(func.lower(User.full_name))
        )
    ).scalars().all()
    counts = await _campaign_counts(s)
    invites = await _pending_invites(s)
    rows = [_lecturer_out(u, counts.get(u.id), invites.get(u.id)) for u in users]
    totals = LecturerTotals(
        lecturers=len(rows),
        active=sum(r.status == "active" for r in rows),
        invited=sum(r.status == "invited" for r in rows),
        deactivated=sum(r.status == "deactivated" for r in rows),
        campaigns=sum(r.campaigns for r in rows),
        live_campaigns=sum(r.live_campaigns for r in rows),
    )
    if status:
        rows = [r for r in rows if r.status == status]
    if query:
        needle = query.strip().lower()
        rows = [r for r in rows if needle in r.full_name.lower() or needle in r.email.lower()]
    return LecturerListOut(lecturers=rows, totals=totals)


async def _load_lecturer(s: Scope, lecturer_id: uuid.UUID) -> User:
    user = await s.session.get(User, lecturer_id)
    if user is None or user.role != Role.LECTURER:
        raise NotFound("There is no lecturer account with that id.", code="LECTURER_NOT_FOUND")
    return user


# ----------------------------------------------------------------------------- invitations
async def _send_invite(s: Scope, user: User, *, created: bool) -> InviteResult:
    return await invite_user(
        s,
        user,
        created=created,
        headline="You are invited to PitchFund as a lecturer",
        body=f"{s.user.full_name} created a lecturer account for you on PitchFund, the simulated "
        "crowdfunding platform for business-pitch assignments. As a lecturer you can create campaigns, "
        "form student teams, run the evidence-cited AI Judge and confirm the awards.",
        payload={"role": Role.LECTURER.value},
    )


def _invite_out(result: InviteResult) -> LecturerInvitationOut:
    return LecturerInvitationOut(
        email=result.email, created=result.created, needs_activation=result.needs_activation, dev_link=result.dev_link
    )


async def invite_lecturer(s: Scope, data: LecturerInviteIn) -> LecturerInviteOut:
    """FR1: only an administrator can create an account with lecturer rights. An address
    that is already invited (but not activated) simply gets a fresh invitation."""
    if is_student_email(data.email):
        raise AppError(
            "That is a student email address. Lecturer accounts need a staff email.",
            code="STUDENT_EMAIL_FOR_LECTURER",
            field="email",
            status_code=422,
        )
    user, created = await ensure_user(
        s, email=data.email, role=Role.LECTURER.value, via="lecturer.invited",
        full_name=data.full_name, department=data.department,
    )
    if not created:
        if not user.is_active:
            raise Conflict(
                f"{user.email} belongs to a deactivated lecturer account. Reactivate it instead.",
                code="LECTURER_DEACTIVATED",
                field="email",
            )
        if user.password_hash is not None:
            raise Conflict(f"{user.email} already has an active lecturer account.", code="LECTURER_EXISTS", field="email")
        user.full_name = data.full_name  # the admin may be correcting a typo before activation
        if data.department is not None:
            user.department = data.department
    result = await _send_invite(s, user, created=created)
    await s.session.flush()
    await audit.record(
        s.session, s.ctx, "lecturer.invited", owner_lecturer_id=None, entity_type="user", entity_id=user.id,
        payload={"email": user.email, "department": user.department, "new_account": created}, ip=s.ip,
    )
    return LecturerInviteOut(lecturer=await lecturer_row(s, user), invite=_invite_out(result))


async def resend_invite(s: Scope, lecturer_id: uuid.UUID) -> LecturerActionOut:
    user = await _load_lecturer(s, lecturer_id)
    if not user.is_active:
        raise Conflict("Reactivate this account before sending a new invitation.", code="LECTURER_DEACTIVATED")
    if user.password_hash is not None:
        raise Conflict(
            f"{user.full_name} has already activated the account. If they forgot the password, they can use "
            "'Forgot password' on the sign-in page.",
            code="ALREADY_ACTIVATED",
        )
    result = await _send_invite(s, user, created=False)  # older links are retired automatically
    await s.session.flush()
    await audit.record(
        s.session, s.ctx, "lecturer.invite_resent", owner_lecturer_id=None, entity_type="user", entity_id=user.id,
        ip=s.ip,
    )
    return LecturerActionOut(
        lecturer=await lecturer_row(s, user),
        changed=True,
        message=f"A new invitation was sent to {user.email}. Earlier links no longer work.",
        invite=_invite_out(result),
    )


# ----------------------------------------------------------------------------- activation
async def deactivate(s: Scope, lecturer_id: uuid.UUID, reason: str | None) -> LecturerActionOut:
    """The account can no longer sign in: its sessions and unused email links are revoked
    at once. Its campaigns are kept untouched (archived data must survive, FR34)."""
    if lecturer_id == s.user.id:
        raise Conflict("You cannot deactivate your own account.", code="CANNOT_DEACTIVATE_SELF")
    user = await _load_lecturer(s, lecturer_id)
    if not user.is_active:
        return LecturerActionOut(
            lecturer=await lecturer_row(s, user), changed=False, message=f"{user.full_name} is already deactivated."
        )
    now = _now()
    user.is_active = False
    user.deactivated_at = now
    revoked = await revoke_sessions(s.session, user.id)
    retired = await s.session.execute(
        update(EmailToken)
        .where(EmailToken.user_id == user.id, EmailToken.used_at.is_(None))
        .values(used_at=now)
        .execution_options(synchronize_session=False)
    )
    await s.session.flush()
    await audit.record(
        s.session, s.ctx, "lecturer.deactivated", owner_lecturer_id=None, entity_type="user", entity_id=user.id,
        payload={"reason": reason, "sessions_revoked": revoked, "links_retired": int(retired.rowcount or 0)}, ip=s.ip,
    )
    return LecturerActionOut(
        lecturer=await lecturer_row(s, user),
        changed=True,
        message=f"{user.full_name} can no longer sign in. Their campaigns are kept.",
        sessions_revoked=revoked,
    )


async def reactivate(s: Scope, lecturer_id: uuid.UUID) -> LecturerActionOut:
    user = await _load_lecturer(s, lecturer_id)
    if user.is_active:
        return LecturerActionOut(
            lecturer=await lecturer_row(s, user), changed=False, message=f"{user.full_name} is already active."
        )
    user.is_active = True
    user.deactivated_at = None
    await s.session.flush()
    await audit.record(
        s.session, s.ctx, "lecturer.reactivated", owner_lecturer_id=None, entity_type="user", entity_id=user.id,
        ip=s.ip,
    )
    message = (
        f"{user.full_name} can sign in again."
        if user.password_hash is not None
        else f"{user.full_name} is active again but has not set a password yet. Send a new invitation."
    )
    return LecturerActionOut(lecturer=await lecturer_row(s, user), changed=True, message=message)


# ----------------------------------------------------------------------------- system health
_SDK_PACKAGES = (
    "flask", "flask-openapi3", "sqlalchemy", "asyncpg", "pgvector", "pydantic", "argon2-cffi",
    "anthropic", "openai", "google-genai", "fastembed", "pdfplumber", "python-docx",
)


def deployment_warnings() -> list[str]:
    """Settings that are fine on a laptop but unsafe for a real cohort on the internet.
    A production server refuses to START with the worst of them (core/startup.py); the
    System page lists them all. `weak_secret_key` lives in core/startup.py."""
    if not settings.is_production:
        return []
    warnings: list[str] = []
    if weak_secret_key(settings.secret_key):
        warnings.append(
            f"SECRET_KEY is a placeholder or shorter than {MIN_SECRET_KEY_LENGTH} characters. "
            "Set a long random value (on AWS deploy.ps1 makes one; on another server deploy/configure.sh)."
        )
    if not settings.cookie_secure:
        warnings.append("COOKIE_SECURE is off: the session cookie could travel over plain HTTP.")
    if settings.email_backend == "console":
        warnings.append(
            "EMAIL_BACKEND is console: no email is sent, so students cannot verify their address or "
            "reset a password themselves."
        )
    if "localhost" in settings.public_base_url or "127.0.0.1" in settings.public_base_url:
        warnings.append("PUBLIC_BASE_URL points at this computer: links in invitation and reset emails will not open.")
    return warnings


async def _database_info(s: Scope) -> DatabaseOut:
    try:
        async with s.session.begin_nested():  # a failure here must not abort the transaction
            row = (
                await s.session.execute(
                    text(
                        "SELECT current_setting('server_version') AS pg, current_database() AS db, "
                        "(SELECT extversion FROM pg_extension WHERE extname = 'vector') AS vec"
                    )
                )
            ).one()
        return DatabaseOut(ok=row.vec is not None, postgres_version=row.pg, pgvector_version=row.vec, database=row.db)
    except Exception as exc:  # pragma: no cover - environment dependent
        return DatabaseOut(ok=False, error=exc.__class__.__name__)


def _storage_info() -> ComponentOut:
    try:
        storage = get_storage()
    except Exception as exc:  # e.g. STORAGE_BACKEND=s3 without S3_BUCKET
        return ComponentOut(backend=settings.storage_backend, ok=False, detail=str(exc))
    detail = settings.storage_local_dir if storage.name == "local" else f"bucket {settings.s3_bucket}"
    return ComponentOut(backend=storage.name, ok=True, detail=detail)


def _email_info() -> ComponentOut:
    backend = settings.email_backend
    if backend == "smtp":
        return ComponentOut(backend=backend, ok=bool(settings.smtp_host), detail=f"{settings.smtp_host}:{settings.smtp_port}")
    if backend == "resend":
        return ComponentOut(backend=backend, ok=bool(settings.resend_api_key), detail="Resend HTTP API")
    return ComponentOut(
        backend=backend,
        ok=True,
        detail=f"Emails are not sent. Staff see invitation links on screen, and every message is kept for "
        f"{settings.email_outbox_days} days in the Email outbox below (staff password-reset links excepted).",
    )


# ----------------------------------------------------------------------------- email outbox (S4)
# Messages the administrator may see: never delivered (console), waiting for the email
# worker, or given up after the last attempt. Delivered messages are not listed.
OUTBOX_STATUSES = (EmailStatus.CONSOLE.value, EmailStatus.QUEUED.value, EmailStatus.FAILED.value)
STAFF_ROLES = (Role.LECTURER.value, Role.ADMIN.value)
WITHHELD_NOTE = (
    "Password-reset links of staff accounts are never shown here, so an administrator cannot take "
    "over a lecturer's account. Set up an email service (EMAIL_BACKEND=smtp or resend) so staff can "
    "reset their own password."
)


def link_withheld(message: StoredEmail) -> bool:
    """S4: with console email, an administrator who could read a lecturer's reset link could
    sign in as that lecturer and see their whole cohort. Students' links stay visible: the
    administrator passes those on while no email service is set up."""
    return message.kind == EmailKind.RESET_PASSWORD and message.recipient_role in STAFF_ROLES


def _outbox_row(message: StoredEmail) -> OutboxMessageOut:
    withheld = link_withheld(message)
    note: str | None = None
    if withheld:
        note = WITHHELD_NOTE
    elif message.status == EmailStatus.QUEUED:
        note = f"Waiting for the email worker ({message.attempts} attempt{'s' if message.attempts != 1 else ''} so far)."
    elif message.status == EmailStatus.FAILED:
        note = "The email service refused this message. Pass the link on yourself, or fix the email settings."
    # A queued message is still on its way by email, so its link is not needed here.
    shown = not withheld and message.status in (EmailStatus.CONSOLE, EmailStatus.FAILED)
    return OutboxMessageOut(
        to=message.to,
        subject=message.subject,
        kind=message.kind,  # type: ignore[arg-type]
        status=message.status,  # type: ignore[arg-type]
        link=message.link if shown else None,
        link_withheld=withheld,
        note=note,
        attempts=message.attempts,
        created_at=message.created_at,
        error=message.error,
    )


async def email_outbox(s: Scope, *, limit: int = 50) -> OutboxOut:
    """Recent messages that did not go out by email (console mode, waiting or failed sends).

    Without an email service, students cannot open their own verification or reset links on
    a production server (they are never shown to anonymous visitors). The administrator can
    read them here and pass them on, which makes a test deployment usable before SMTP is
    set up. Messages are kept in the database for EMAIL_OUTBOX_DAYS days (older ones are
    deleted here), encrypted at rest. Reading the outbox is audited (NFR12), because it shows
    other people's links; staff password-reset links are never shown (S4)."""
    await purge_expired(s.session)
    stored = await recent_messages(s.session, statuses=OUTBOX_STATUSES, limit=max(1, min(limit, 100)))
    messages = [_outbox_row(message) for message in stored]
    await audit.record(
        s.session, s.ctx, "admin.outbox_viewed", owner_lecturer_id=None, entity_type="user", entity_id=s.user.id,
        payload={
            "messages": len(messages),
            "links_withheld": sum(1 for m in messages if m.link_withheld),
            "backend": settings.email_backend,
        },
        ip=s.ip,
    )
    return OutboxOut(backend=settings.email_backend, retention_days=settings.email_outbox_days, messages=messages)


def _embedding_info() -> EmbeddingsOut:
    """Whether the retrieval model is in memory. The retrieval module is optional here
    (written by another module), so a missing module is reported, not raised."""
    try:
        embeddings = importlib.import_module("app.rag.embeddings")
        loaded: bool | None = bool(embeddings.is_loaded())
        detail = None if loaded else "Loaded on first use (first upload or search)."
    except Exception:
        loaded, detail = None, "The retrieval module is not available in this build."
    return EmbeddingsOut(model=settings.embedding_model, dimension=settings.embedding_dim, loaded=loaded, detail=detail)


def _sdk_versions() -> dict[str, str | None]:
    versions: dict[str, str | None] = {}
    for package in _SDK_PACKAGES:
        try:
            versions[package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            versions[package] = None
    return versions


async def system_status(s: Scope) -> SystemStatusOut:
    jobs = await queue_counts(s.session)
    users = (await s.session.execute(select(User.role, func.count()).group_by(User.role))).all()
    counts = await _campaign_counts(s)
    return SystemStatusOut(
        environment=settings.environment,
        python_version=platform.python_version(),
        ai=AIConfigOut.model_validate(get_ai_config().as_dict()),
        database=await _database_info(s),
        storage=_storage_info(),
        email=_email_info(),
        embeddings=_embedding_info(),
        events=EventsOut(listening=True, subscribers=0, mode="polling"),
        jobs={status.value: int(jobs.get(status.value, 0)) for status in JobStatus},
        users={role.value: 0 for role in Role} | {row[0]: int(row[1]) for row in users},
        campaigns=sum(int(r.campaigns) for r in counts.values()),
        live_campaigns=sum(int(r.live_campaigns) for r in counts.values()),
        sdk_versions=_sdk_versions(),
        warnings=deployment_warnings(),
        checked_at=_now(),
    )


# ----------------------------------------------------------------------------- AI connectivity test
AI_TEST_TIMEOUT_S = 60.0
_PING_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}
_PING_SYSTEM = "You are a connectivity check for the PitchFund platform. Always answer with the JSON object {\"ok\": true}."
_PING_USER = "Connectivity check. Reply with ok set to true."


def _error_kind(exc: ProviderError) -> str:
    if isinstance(exc, ProviderUnavailable):
        return "unavailable"
    if isinstance(exc, ProviderConfigError):
        return "config"
    if isinstance(exc, ProviderOutputError):
        return "output"
    return "unexpected"


async def check_ai_connection(role: str) -> AIConnectionTestOut:
    """One tiny structured request to the model that plays `role`. It carries no student
    data. The caller must NOT hold a database transaction while this runs (SPEC 3)."""
    config = get_ai_config()
    spec = config.coach if role == "coach" else config.judge
    base: dict[str, Any] = {"role": role, "provider": spec.provider, "model": spec.model, "family": spec.family}
    note = f"The Judge is blocked: {config.judge_blocked}" if role == "judge" and config.judge_blocked else None
    if spec.is_offline:
        return AIConnectionTestOut(
            ok=True,
            latency_ms=0,
            note="The built-in offline component needs no network or API key, so there is nothing to test.",
            **base,
        )

    started = time.perf_counter()

    def elapsed() -> int:
        return int((time.perf_counter() - started) * 1000)

    try:
        # Interactive: answers within the CDN time limit (one retry, short timeout).
        client = get_client(spec, interactive=True)
        if client is None:  # only offline specs have no client, and they returned above
            raise ProviderConfigError(f"No client is available for the provider '{spec.provider}'.")
        response = await asyncio.wait_for(
            client.generate_json(
                system=_PING_SYSTEM,
                user=_PING_USER,
                schema=_PING_SCHEMA,
                schema_name="connectivity_check",
                max_tokens=2000,
                effort="low",
            ),
            timeout=min(AI_TEST_TIMEOUT_S, settings.ai_request_timeout_s),
        )
    except ProviderError as exc:
        return AIConnectionTestOut(ok=False, latency_ms=elapsed(), error=str(exc), error_kind=_error_kind(exc), note=note, **base)  # type: ignore[arg-type]
    except TimeoutError:
        return AIConnectionTestOut(
            ok=False, latency_ms=elapsed(), error="The model did not answer in time.", error_kind="timeout", note=note, **base
        )
    except Exception as exc:  # never leak a stack trace (or a key) to the browser
        log.exception("AI connectivity test failed unexpectedly")
        return AIConnectionTestOut(
            ok=False, latency_ms=elapsed(), error=f"Unexpected error ({exc.__class__.__name__}); see the server log.",
            error_kind="unexpected", note=note, **base,
        )

    ok = response.data.get("ok") is True
    return AIConnectionTestOut(
        ok=ok,
        role=role,  # type: ignore[arg-type]
        provider=response.provider,
        model=response.model,
        family=spec.family,
        latency_ms=response.latency_ms or elapsed(),
        error=None if ok else 'The model answered, but not with {"ok": true}.',
        error_kind=None if ok else "output",
        note=note,
    )
