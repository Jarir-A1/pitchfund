"""Request dependencies: who is calling, and a database scope bound to them.

Typical endpoint:

    @router.get("/campaigns/{campaign_id}")
    async def get_campaign(campaign_id: UUID, s: Scope = Depends(scoped("lecturer", "student"))):
        ...   # s.session, s.ctx, s.user, s.ip ; one transaction, committed after the handler

Rules for every endpoint author
  * Use `scoped(...)` for normal work. The transaction carries the caller's security context,
    so row-level security limits what any query can return.
  * NEVER hold the scope's transaction open across a call to a language model or another
    slow network service. For those endpoints depend on `current_user` (or `require_roles`)
    and open short `user_session(...)` blocks yourself before and after the slow call.
  * Call `await s.session.flush()` before returning when you inserted or updated rows, so a
    database trigger error surfaces inside the handler and becomes a proper JSON error.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from fastapi import Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.errors import Forbidden, NotAuthenticated
from app.core.security import hash_token
from app.db.models import AuthSession, User
from app.db.session import SecurityContext, tenant_session, user_session


@dataclass(frozen=True)
class CurrentUser:
    id: uuid.UUID
    role: str
    email: str
    full_name: str
    session_id: uuid.UUID


@dataclass
class Scope:
    session: AsyncSession
    ctx: SecurityContext
    user: CurrentUser
    ip: str | None
    # Coroutines to run only after the transaction COMMITS (e.g. the live funding event of an
    # investment), so a rolled-back action never announces something that did not happen.
    # Emails do not need this: they are written to the durable outbox inside the
    # transaction itself (app/core/email.py).
    after_commit: list[Callable[[], Awaitable[object]]] = field(default_factory=list)

    def on_commit(self, fn: Callable[[], Awaitable[object]]) -> None:
        self.after_commit.append(fn)


async def _run_after_commit(hooks: list[Callable[[], Awaitable[object]]]) -> None:
    for hook in hooks:
        try:
            await hook()
        except Exception:  # pragma: no cover - hooks must never break a committed request
            logging.getLogger("pitchfund.deps").exception("after-commit hook failed")


def client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    return request.client.host if request.client else None


def set_session_cookie(response: Response, *, token: str, persistent: bool) -> None:
    """httpOnly: page scripts (and injected scripts) cannot read it. SameSite=Lax: other
    sites cannot make the browser send it with a cross-site POST. Secure in production.
    `persistent` ("remember me") keeps it for REMEMBER_ME_DAYS; otherwise it ends with the
    browser session (the server still ends the session after SESSION_HOURS)."""
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        max_age=settings.remember_me_days * 24 * 3600 if persistent else None,
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(
        key=settings.session_cookie_name, path="/", secure=settings.cookie_secure, httponly=True, samesite="lax"
    )


async def _user_from_token(token: str) -> CurrentUser | None:
    async with tenant_session(SecurityContext.anonymous()) as session:
        row = (
            await session.execute(
                select(AuthSession, User)
                .join(User, User.id == AuthSession.user_id)
                .where(AuthSession.token_hash == hash_token(token))
            )
        ).first()
        if row is None:
            return None
        auth, user = row
        now = datetime.now(UTC)
        if auth.revoked_at is not None or auth.expires_at <= now or not user.is_active:
            return None
        if auth.last_seen_at is None or now - auth.last_seen_at > timedelta(minutes=5):
            auth.last_seen_at = now
        return CurrentUser(
            id=user.id,
            role=user.role,
            email=user.email,
            full_name=user.full_name,
            session_id=auth.id,
        )


async def optional_user(request: Request) -> CurrentUser | None:
    cached = getattr(request.state, "pf_user", None)
    if cached is not None:
        return cached
    token = request.cookies.get(settings.session_cookie_name)
    if not token:
        return None
    user = await _user_from_token(token)
    request.state.pf_user = user
    return user


async def current_user(request: Request) -> CurrentUser:
    user = await optional_user(request)
    if user is None:
        raise NotAuthenticated("Please sign in to continue.")
    return user


def require_roles(*roles: str) -> Callable[..., object]:
    async def _dep(user: CurrentUser = Depends(current_user)) -> CurrentUser:
        if roles and user.role not in roles:
            raise Forbidden("Your role cannot do that.")
        return user

    return _dep


def scoped(*roles: str) -> Callable[..., AsyncIterator[Scope]]:
    """Dependency factory: authenticated user (optionally restricted to roles) plus one
    database transaction carrying their full security context."""

    async def _dep(request: Request, user: CurrentUser = Depends(require_roles(*roles))) -> AsyncIterator[Scope]:
        async with user_session(user.id, user.role) as (session, ctx):
            scope = Scope(session=session, ctx=ctx, user=user, ip=client_ip(request))
            yield scope
        await _run_after_commit(scope.after_commit)

    return _dep


async def anonymous_scope(request: Request) -> AsyncIterator[Scope]:
    """Transaction for unauthenticated endpoints (login, invites, password reset).
    `scope.user` is None here."""
    async with tenant_session(SecurityContext.anonymous()) as session:
        scope = Scope(
            session=session,
            ctx=SecurityContext.anonymous(),
            user=None,  # type: ignore[arg-type]
            ip=client_ip(request),
        )
        yield scope
    await _run_after_commit(scope.after_commit)
