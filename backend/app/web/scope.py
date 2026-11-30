"""Who is calling, and the database transaction bound to them (the Flask side of
app/core/context.py).

    request_scope(roles)   one transaction for the whole request: sign-in check, role check,
                           row-level security context, commit on success, rollback on error
    signed_in_user(roles)  the signed-in user only, for views that must NOT hold a
                           transaction (a language-model call), opened in a short transaction

`roles`: None = anyone (anonymous scope), () = any signed-in user, ("lecturer",) = only
lecturers. Order of the checks, as before: not signed in -> 401, wrong role -> 403, and only
then the request's parameters are validated (app/web/routing.py).

One transaction per request
---------------------------
The session cookie is resolved inside the request's own transaction: first under the
anonymous context (auth_sessions and users are platform tables), then the user's full
context is applied with SET LOCAL ROLE for the rest of the transaction. With NullPool
(app/db/session.py) a request therefore opens exactly one database connection.

The transaction COMMITS before the response is sent, so a browser that immediately reads
what it just changed always sees it. `Scope.after_commit` hooks run after the commit.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from flask import Response, request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.context import CurrentUser, Scope
from app.core.errors import Forbidden, NotAuthenticated
from app.core.security import hash_token
from app.db.models import AuthSession, User
from app.db.session import SecurityContext, SessionFactory, apply_security_context, resolve_context
from app.web.security import client_ip

log = logging.getLogger("pitchfund.web")

Roles = tuple[str, ...] | None
# last_seen_at is refreshed at most this often (one UPDATE per session per 5 minutes).
LAST_SEEN_EVERY = timedelta(minutes=5)


async def _user_from_cookie(session: AsyncSession) -> CurrentUser | None:
    """The live session behind the request's cookie, or None. Runs in the anonymous context."""
    token = request.cookies.get(settings.session_cookie_name)
    if not token:
        return None
    row = (
        await session.execute(
            select(AuthSession, User).join(User, User.id == AuthSession.user_id).where(AuthSession.token_hash == hash_token(token))
        )
    ).first()
    if row is None:
        return None
    auth, user = row
    now = datetime.now(UTC)
    if auth.revoked_at is not None or auth.expires_at <= now or not user.is_active:
        return None
    if auth.last_seen_at is None or now - auth.last_seen_at > LAST_SEEN_EVERY:
        auth.last_seen_at = now
    return CurrentUser(id=user.id, role=user.role, email=user.email, full_name=user.full_name, session_id=auth.id)


def _require(user: CurrentUser | None, roles: tuple[str, ...]) -> CurrentUser:
    if user is None:
        raise NotAuthenticated("Please sign in to continue.")
    if roles and user.role not in roles:
        raise Forbidden("Your role cannot do that.")
    return user


async def run_after_commit(hooks: list[Callable[[], Awaitable[object]]]) -> None:
    for hook in hooks:
        try:
            await hook()
        except Exception:  # pragma: no cover - hooks must never break a committed request
            log.exception("after-commit hook failed")


@asynccontextmanager
async def request_scope(roles: Roles) -> AsyncIterator[Scope]:
    """One transaction for the request (see the module docstring)."""
    async with SessionFactory() as session:
        async with session.begin():
            await apply_security_context(session, SecurityContext.anonymous())
            if roles is None:
                scope = Scope(session=session, ctx=SecurityContext.anonymous(), user=None, ip=client_ip())  # type: ignore[arg-type]
            else:
                user = _require(await _user_from_cookie(session), roles)
                await session.flush()  # last_seen_at, while the anonymous context still applies
                ctx = await resolve_context(session, user.id, user.role)
                await apply_security_context(session, ctx)
                scope = Scope(session=session, ctx=ctx, user=user, ip=client_ip())
            yield scope
    await run_after_commit(scope.after_commit)


async def signed_in_user(roles: tuple[str, ...] = ()) -> CurrentUser:
    """The signed-in user (401/403 as above), read in a short transaction of its own."""
    async with SessionFactory() as session:
        async with session.begin():
            await apply_security_context(session, SecurityContext.anonymous())
            return _require(await _user_from_cookie(session), roles)


def session_cookie() -> str | None:
    return request.cookies.get(settings.session_cookie_name)


def set_session_cookie(response: Response, *, token: str, persistent: bool) -> None:
    """httpOnly: page scripts (and injected scripts) cannot read it. SameSite=Lax: other
    sites cannot make the browser send it with a cross-site POST. Secure in production.
    `persistent` ("remember me") keeps it for REMEMBER_ME_DAYS; otherwise it ends with the
    browser session (the server still ends the session after SESSION_HOURS)."""
    response.set_cookie(
        settings.session_cookie_name,
        token,
        max_age=settings.remember_me_days * 24 * 3600 if persistent else None,
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="Lax",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(
        settings.session_cookie_name, path="/", secure=settings.cookie_secure, httponly=True, samesite="Lax"
    )
