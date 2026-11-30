"""Database engine, sessions and the per-request security context.

How tenant isolation works (IR 3.6.4, NFR1)
------------------------------------------
Every transaction the application opens starts with:

    SET LOCAL ROLE pitchfund_app;                       -- a role WITHOUT BYPASSRLS
    SELECT set_config('app.user_id',   '<uuid>',  true),
           set_config('app.role',      'student', true),
           set_config('app.tenant_ids','{<uuid>,...}', true);

Row-level security policies on every tenant table compare owner_lecturer_id with
app_tenant_ids(). A query that forgets its WHERE clause therefore returns only the
rows of the lecturers the caller is allowed to see - or nothing at all.

`is_local = true` scopes the settings to the transaction, so a pooled connection can
never leak one user's context into another user's request.

Use `tenant_session(ctx)` for every unit of work:

    async with tenant_session(ctx) as session:
        ...   # one transaction; commits on success, rolls back on exception

Connections: NullPool by default, a pool only in the worker
-----------------------------------------------------------
Flask runs every `async def` view in its own short-lived event loop, and AWS Lambda runs
every invocation the same way. An asyncpg connection belongs to the event loop that opened
it, so a connection kept in a pool and reused by the next request's loop would fail. The
default engine therefore uses NullPool: each transaction opens its own connection and
closes it at the end, so nothing is ever shared between event loops. This is also what a
Lambda function needs (no connections left open between invocations).

A long-running process with ONE event loop (the background worker, `python -m app.worker`)
calls `use_connection_pool()` once at start and gets a small pool (DB_POOL_SIZE +
DB_MAX_OVERFLOW, DB_POOL_TIMEOUT). In that mode a request-like unit must never wait for a
second connection of the same pool while holding one (about 20 parallel team joins once
exhausted a pool that way): privileged steps run AFTER the caller's own transaction ended
(services/auth.join_team), and the few writes that must commit on their own while another
transaction is open (rate-limit hits, core/ratelimit.py) use `independent_session()`, which
has its own tiny pool when pooling is on.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings

ANONYMOUS = "anonymous"
SYSTEM = "system"

# With pooling on, the independent pool holds at most 1 + 2 connections, each for one short
# statement batch (see the module docstring).
INDEPENDENT_POOL_SIZE = 1
INDEPENDENT_MAX_OVERFLOW = 2


def _make_engine(*, pooled: bool, application_name: str, pool_size: int = 1, max_overflow: int = 0) -> AsyncEngine:
    connect_args = {
        "statement_cache_size": settings.db_statement_cache_size,
        "server_settings": {"application_name": application_name},
    }
    if not pooled:
        return create_async_engine(settings.database_url, poolclass=NullPool, connect_args=connect_args)
    return create_async_engine(
        settings.database_url,
        pool_size=pool_size,
        max_overflow=max_overflow,
        # Fail after this many seconds without a free connection instead of hanging (SC4).
        pool_timeout=settings.db_pool_timeout,
        pool_pre_ping=True,
        pool_recycle=1800,
        connect_args=connect_args,
    )


class _Engines:
    """The engines of this process, created on first use."""

    def __init__(self) -> None:
        self.pooled = False
        self.main: AsyncEngine | None = None
        self.sessions: async_sessionmaker[AsyncSession] | None = None
        self.independent: AsyncEngine | None = None
        self.independent_sessions: async_sessionmaker[AsyncSession] | None = None

    def main_sessions(self) -> async_sessionmaker[AsyncSession]:
        if self.sessions is None:
            self.main = _make_engine(
                pooled=self.pooled,
                application_name="pitchfund-worker" if self.pooled else "pitchfund-api",
                pool_size=settings.db_pool_size,
                max_overflow=settings.db_max_overflow,
            )
            self.sessions = async_sessionmaker(self.main, expire_on_commit=False, class_=AsyncSession, autoflush=True)
        return self.sessions

    def side_sessions(self) -> async_sessionmaker[AsyncSession]:
        if not self.pooled:
            # Without a pool there is nothing to exhaust: a separate connection per use.
            return self.main_sessions()
        if self.independent_sessions is None:
            self.independent = _make_engine(
                pooled=True,
                application_name="pitchfund-independent",
                pool_size=INDEPENDENT_POOL_SIZE,
                max_overflow=INDEPENDENT_MAX_OVERFLOW,
            )
            self.independent_sessions = async_sessionmaker(self.independent, expire_on_commit=False, class_=AsyncSession)
        return self.independent_sessions


_engines = _Engines()


def use_connection_pool() -> None:
    """Switch THIS process to a connection pool. Only for a process that keeps one event
    loop for its whole life (the background worker); call it before the first query."""
    if _engines.main is not None and not _engines.pooled:
        raise RuntimeError("use_connection_pool() must be called before the first database access")
    _engines.pooled = True


def get_engine() -> AsyncEngine:
    _engines.main_sessions()
    assert _engines.main is not None
    return _engines.main


def SessionFactory() -> AsyncSession:  # noqa: N802 - kept the name every caller already knows
    """A new AsyncSession on this process's engine."""
    return _engines.main_sessions()()


@dataclass(frozen=True)
class SecurityContext:
    """Who is asking, and what they may see.

    tenant_ids   -> lecturers whose data is visible (layer 1: per-lecturer isolation, NFR1)
    campaign_ids -> for students/investors: the campaigns they take part in (layer 2)
    team_ids     -> for students: their own teams (layer 3: private project rooms, FR6)
    Lecturers and background jobs ("system") are "staff": layers 2 and 3 do not apply.
    """

    user_id: uuid.UUID | None = None
    role: str = ANONYMOUS  # admin | lecturer | student | investor | system | anonymous
    tenant_ids: tuple[uuid.UUID, ...] = field(default_factory=tuple)
    campaign_ids: tuple[uuid.UUID, ...] = field(default_factory=tuple)
    team_ids: tuple[uuid.UUID, ...] = field(default_factory=tuple)

    @staticmethod
    def anonymous() -> SecurityContext:
        return SecurityContext()

    @staticmethod
    def system(tenant_ids: Iterable[uuid.UUID]) -> SecurityContext:
        """Context for background jobs and privileged service steps, scoped to the
        tenants the work touches. Never pass an empty list to mean "everything"."""
        return SecurityContext(user_id=None, role=SYSTEM, tenant_ids=tuple(tenant_ids))

    @property
    def is_staff(self) -> bool:
        return self.role in ("lecturer", SYSTEM)

    def with_memberships(
        self,
        tenant_ids: Iterable[uuid.UUID],
        campaign_ids: Iterable[uuid.UUID] = (),
        team_ids: Iterable[uuid.UUID] = (),
    ) -> SecurityContext:
        return SecurityContext(
            user_id=self.user_id,
            role=self.role,
            tenant_ids=tuple(tenant_ids),
            campaign_ids=tuple(campaign_ids),
            team_ids=tuple(team_ids),
        )


def _pg_uuid_array(ids: Iterable[uuid.UUID]) -> str:
    return "{" + ",".join(str(i) for i in ids) + "}"


async def apply_security_context(session: AsyncSession, ctx: SecurityContext) -> None:
    """Switch to the restricted role and publish the context to RLS policies.

    Must run inside an open transaction (SET LOCAL / is_local=true are transaction-scoped).
    """
    role = settings.db_app_role
    if not role.replace("_", "").isalnum():  # defensive: role name is interpolated
        raise ValueError("invalid db_app_role")
    await session.execute(text(f"SET LOCAL ROLE {role}"))
    await session.execute(
        text(
            "SELECT set_config('app.user_id', :uid, true), "
            "set_config('app.role', :role, true), "
            "set_config('app.tenant_ids', :tenants, true), "
            "set_config('app.campaign_ids', :campaigns, true), "
            "set_config('app.team_ids', :teams, true)"
        ),
        {
            "uid": str(ctx.user_id) if ctx.user_id else "",
            "role": ctx.role,
            "tenants": _pg_uuid_array(ctx.tenant_ids),
            "campaigns": _pg_uuid_array(ctx.campaign_ids),
            "teams": _pg_uuid_array(ctx.team_ids),
        },
    )


@asynccontextmanager
async def tenant_session(ctx: SecurityContext) -> AsyncIterator[AsyncSession]:
    """One transaction with the security context applied. Commits on success."""
    async with SessionFactory() as session:
        async with session.begin():
            await apply_security_context(session, ctx)
            yield session


@asynccontextmanager
async def independent_session(ctx: SecurityContext | None = None) -> AsyncIterator[AsyncSession]:
    """A short transaction that commits ON ITS OWN, even while the caller's request
    transaction is still open and may later roll back (a failed sign-in must still count
    against the rate limit, SC1). It uses its own connection (with pooling on: the small
    independent pool, so the caller never waits for a second connection of the main pool).
    Keep the work inside it to a few quick statements."""
    async with _engines.side_sessions()() as session:
        async with session.begin():
            await apply_security_context(session, ctx or SecurityContext.anonymous())
            yield session


async def resolve_context(session: AsyncSession, user_id: uuid.UUID, role: str) -> SecurityContext:
    """Build the full security context for a signed-in user.

    lecturer           -> tenant = themselves (sees every campaign they own)
    student / investor -> memberships read through the SECURITY DEFINER function
                          app_user_memberships(), which only ever answers for the user in
                          `app.user_id`; so the base context must already be applied.
    admin              -> no tenants: the admin role never sees campaign content.
    """
    base = SecurityContext(user_id=user_id, role=role)
    if role == "lecturer":
        return base.with_memberships((user_id,))
    if role in ("student", "investor"):
        await apply_security_context(session, base)
        row = (await session.execute(text("SELECT tenant_ids, campaign_ids, team_ids FROM app_user_memberships()"))).one()
        return base.with_memberships(row.tenant_ids or (), row.campaign_ids or (), row.team_ids or ())
    return base


@asynccontextmanager
async def user_session(user_id: uuid.UUID, role: str) -> AsyncIterator[tuple[AsyncSession, SecurityContext]]:
    """Open one transaction for a signed-in user with the full context applied.
    Yields (session, ctx)."""
    async with SessionFactory() as session:
        async with session.begin():
            ctx = await resolve_context(session, user_id, role)
            await apply_security_context(session, ctx)
            yield session, ctx


async def dispose_engine() -> None:
    """Close this process's engines (pooled connections). Safe to call more than once."""
    for engine in (_engines.main, _engines.independent):
        if engine is not None:
            await engine.dispose()
    pooled = _engines.pooled
    _engines.__init__()
    _engines.pooled = pooled
