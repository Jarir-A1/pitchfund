"""/api/admin - lecturer accounts (FR1) and platform health. Administrators only.

An admin's database context has no tenants, so nothing here can read campaign content;
lecturer rows carry campaign COUNTS from admin_platform_stats() and nothing else.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.core.context import CurrentUser, Scope
from app.core.ratelimit import SlidingWindowLimiter
from app.schemas.admin import (
    AIConnectionTestIn,
    AIConnectionTestOut,
    LecturerActionIn,
    LecturerActionOut,
    LecturerInviteIn,
    LecturerInviteOut,
    LecturerListOut,
    LecturerStatus,
    OutboxOut,
    SystemStatusOut,
)
from app.services import admin as admin_service
from app.web.params import LecturerPath
from app.web.routing import ADMIN, PFBlueprint

bp = PFBlueprint("admin", __name__, tag="admin")

# Each test costs a real model call (and money on a paid key).
AI_TEST_LIMITER = SlidingWindowLimiter(
    "admin-test-ai", limit=6, window_s=60, message="Please wait {wait} before testing the AI connection again."
)


class LecturerQuery(BaseModel):
    status: LecturerStatus | None = Field(None, description="Only accounts in this state.")
    q: str | None = Field(None, max_length=100, description="Search in name or email.")


class OutboxQuery(BaseModel):
    limit: int = Field(50, ge=1, le=100)


@bp.get("/admin/lecturers", response_model=LecturerListOut, roles=ADMIN, summary="Lecturer accounts with campaign counts")
async def list_lecturers(s: Scope, query: LecturerQuery) -> LecturerListOut:
    """Totals always cover every lecturer; `status` and `q` only filter the rows."""
    return await admin_service.list_lecturers(s, status=query.status, query=query.q)


@bp.post(
    "/admin/lecturers", response_model=LecturerInviteOut, status_code=201, roles=ADMIN,
    summary="Invite a lecturer (creates the account)",
)
async def invite_lecturer(s: Scope, body: LecturerInviteIn) -> LecturerInviteOut:
    """FR1: the only way to create an account with lecturer rights. While
    EMAIL_BACKEND=console the response carries `dev_link` to copy instead of an email."""
    return await admin_service.invite_lecturer(s, body)


@bp.post(
    "/admin/lecturers/<lecturer_id>/deactivate", response_model=LecturerActionOut, roles=ADMIN, body_optional=True,
    summary="Deactivate a lecturer and sign them out everywhere",
)
async def deactivate_lecturer(s: Scope, path: LecturerPath, body: LecturerActionIn) -> LecturerActionOut:
    """Their campaigns are kept. Deactivating an already deactivated account changes nothing.
    The body (a reason) is optional."""
    return await admin_service.deactivate(s, path.lecturer_id, body.reason if body else None)


@bp.post(
    "/admin/lecturers/<lecturer_id>/reactivate", response_model=LecturerActionOut, roles=ADMIN,
    summary="Let a lecturer sign in again",
)
async def reactivate_lecturer(s: Scope, path: LecturerPath) -> LecturerActionOut:
    return await admin_service.reactivate(s, path.lecturer_id)


@bp.post(
    "/admin/lecturers/<lecturer_id>/resend-invite", response_model=LecturerActionOut, roles=ADMIN,
    summary="Send a new invitation to a lecturer who has not activated yet",
)
async def resend_invite(s: Scope, path: LecturerPath) -> LecturerActionOut:
    return await admin_service.resend_invite(s, path.lecturer_id)


@bp.get(
    "/admin/system", response_model=SystemStatusOut, roles=ADMIN,
    summary="Platform health: AI, database, storage, email, jobs",
)
async def system_status(s: Scope) -> SystemStatusOut:
    """Configuration and health only - no campaign content."""
    return await admin_service.system_status(s)


@bp.get(
    "/admin/email-outbox", response_model=OutboxOut, roles=ADMIN,
    summary="Recent emails that were not sent (no email service yet)",
)
async def email_outbox(s: Scope, query: OutboxQuery) -> OutboxOut:
    """Messages that were not delivered by email (newest first): everything while
    EMAIL_BACKEND=console, and messages waiting for or given up by the email worker. Links
    are shown so an administrator can pass on a verification or student password-reset
    link, except password-reset links of staff accounts, which are never shown (an
    administrator must not be able to take over a lecturer's account). Each read is
    written to the audit log."""
    return await admin_service.email_outbox(s, limit=query.limit)


@bp.post(
    "/admin/system/test-ai", response_model=AIConnectionTestOut, roles=ADMIN, transaction=False,
    summary="Send one tiny request to the Coach or Judge model",
)
async def run_ai_test(user: CurrentUser, body: AIConnectionTestIn) -> AIConnectionTestOut:
    """Deliberately holds NO database transaction: a model call can take seconds (SPEC 3).
    Returns ok, provider, model, latency and the provider's error message if it failed."""
    await AI_TEST_LIMITER.hit(str(user.id))
    return await admin_service.check_ai_connection(body.role)
