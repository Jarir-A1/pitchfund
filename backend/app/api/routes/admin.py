"""/api/admin - lecturer accounts (FR1) and platform health. Administrators only.

An admin's database context has no tenants, so nothing here can read campaign content;
lecturer rows carry campaign COUNTS from admin_platform_stats() and nothing else.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Query

from app.api.deps import CurrentUser, Scope, require_roles, scoped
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
from app.services.auth import send_emails_after_response

router = APIRouter(tags=["admin"])

AdminRead = Annotated[Scope, Depends(scoped("admin"))]
# Commit before the response is sent (see routes/auth.py), so the list the page reloads
# right after an action already shows the change.
AdminWrite = Annotated[Scope, Depends(scoped("admin"), scope="function")]

# Each test costs a real model call (and money on a paid key).
AI_TEST_LIMITER = SlidingWindowLimiter(
    "admin-test-ai", limit=6, window_s=60, message="Please wait {wait} before testing the AI connection again."
)


@router.get("/admin/lecturers", response_model=LecturerListOut, summary="Lecturer accounts with campaign counts")
async def list_lecturers(
    s: AdminRead,
    status: Annotated[LecturerStatus | None, Query(description="Only accounts in this state.")] = None,
    q: Annotated[str | None, Query(max_length=100, description="Search in name or email.")] = None,
) -> LecturerListOut:
    """Totals always cover every lecturer; `status` and `q` only filter the rows."""
    return await admin_service.list_lecturers(s, status=status, query=q)


@router.post(
    "/admin/lecturers", response_model=LecturerInviteOut, status_code=201, summary="Invite a lecturer (creates the account)"
)
async def invite_lecturer(body: LecturerInviteIn, background: BackgroundTasks, s: AdminWrite) -> LecturerInviteOut:
    """FR1: the only way to create an account with lecturer rights. While
    EMAIL_BACKEND=console the response carries `dev_link` to copy instead of an email."""
    result = await admin_service.invite_lecturer(s, body)
    send_emails_after_response(s, background)
    return result


@router.post(
    "/admin/lecturers/{lecturer_id}/deactivate",
    response_model=LecturerActionOut,
    summary="Deactivate a lecturer and sign them out everywhere",
)
async def deactivate_lecturer(
    lecturer_id: uuid.UUID, s: AdminWrite, body: LecturerActionIn | None = None
) -> LecturerActionOut:
    """Their campaigns are kept. Deactivating an already deactivated account changes nothing."""
    return await admin_service.deactivate(s, lecturer_id, body.reason if body else None)


@router.post(
    "/admin/lecturers/{lecturer_id}/reactivate", response_model=LecturerActionOut, summary="Let a lecturer sign in again"
)
async def reactivate_lecturer(lecturer_id: uuid.UUID, s: AdminWrite) -> LecturerActionOut:
    return await admin_service.reactivate(s, lecturer_id)


@router.post(
    "/admin/lecturers/{lecturer_id}/resend-invite",
    response_model=LecturerActionOut,
    summary="Send a new invitation to a lecturer who has not activated yet",
)
async def resend_invite(lecturer_id: uuid.UUID, background: BackgroundTasks, s: AdminWrite) -> LecturerActionOut:
    result = await admin_service.resend_invite(s, lecturer_id)
    send_emails_after_response(s, background)
    return result


@router.get("/admin/system", response_model=SystemStatusOut, summary="Platform health: AI, database, storage, email, jobs")
async def system_status(s: AdminRead) -> SystemStatusOut:
    """Configuration and health only - no campaign content."""
    return await admin_service.system_status(s)


@router.get(
    "/admin/email-outbox", response_model=OutboxOut, summary="Recent emails that were not sent (no email service yet)"
)
async def email_outbox(s: AdminWrite, limit: Annotated[int, Query(ge=1, le=100)] = 50) -> OutboxOut:
    """While EMAIL_BACKEND=console nothing is emailed. This lists the recent messages (newest
    first) with their links, so an administrator can pass on a verification or password
    reset link during testing. Each read is written to the audit log."""
    return await admin_service.email_outbox(s, limit=limit)


@router.post(
    "/admin/system/test-ai", response_model=AIConnectionTestOut, summary="Send one tiny request to the Coach or Judge model"
)
async def run_ai_test(
    body: AIConnectionTestIn, user: Annotated[CurrentUser, Depends(require_roles("admin"))]
) -> AIConnectionTestOut:
    """Deliberately holds NO database transaction: a model call can take seconds (SPEC 3).
    Returns ok, provider, model, latency and the provider's error message if it failed."""
    AI_TEST_LIMITER.hit(str(user.id))
    return await admin_service.check_ai_connection(body.role)
