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
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings

ANONYMOUS = "anonymous"
SYSTEM = "system"


def _make_engine() -> AsyncEngine:
    return create_async_engine(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_pre_ping=True,
        pool_recycle=1800,
        connect_args={
            "statement_cache_size": settings.db_statement_cache_size,
            "server_settings": {"application_name": "pitchfund-api"},
        },
    )


engine: AsyncEngine = _make_engine()
SessionFactory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession, autoflush=True)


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
    await engine.dispose()
