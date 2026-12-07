"""Operator tasks that sit outside the API: the first administrator and a full data wipe.

FR1 says only an administrator can create lecturer accounts, and no API route can create an
administrator. So the very first administrator comes from outside the API, in one of two ways:

    1. Environment variables (best for cloud hosting, where you may have no shell):
           BOOTSTRAP_ADMIN_EMAIL, BOOTSTRAP_ADMIN_PASSWORD, BOOTSTRAP_ADMIN_NAME
       On every start-up `ensure_bootstrap_admin()` creates that account if it does not
       exist yet. It never changes an existing account, so after the first start you can
       (and should) remove BOOTSTRAP_ADMIN_PASSWORD from the server settings.
    2. The command line:   python -m app.cli create-admin --email ... --name ...

`wipe_all_data()` empties every table (CLI `reset-data --yes`), for starting a test round
again from a clean database.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select, text

from app.config import settings
from app.core import audit
from app.core.errors import AppError
from app.core.storage import get_storage
from app.db.enums import Role
from app.db.models import User
from app.db.session import SecurityContext, get_engine, tenant_session

log = logging.getLogger("pitchfund.bootstrap")

# One process at a time creates the first administrator (several API workers may start together).
_BOOTSTRAP_LOCK_KEY = 0x0B00_75A7


async def create_admin(email: str, full_name: str, password: str, *, via: str = "cli") -> tuple[uuid.UUID, bool]:
    """Create an administrator account, or return the existing one.

    Returns (user id, created). An existing account with another role is refused with a
    ValueError rather than silently promoted. The caller checks the password strength."""
    from app.services import auth as auth_service  # local import: avoids an import cycle at start-up

    email = email.strip().lower()
    full_name = " ".join(full_name.split())
    if not email or "@" not in email:
        raise ValueError("Give a valid email address for the administrator.")
    if not full_name:
        raise ValueError("Give the administrator a name.")
    password_hash = await auth_service.hash_password_async(password)
    async with tenant_session(SecurityContext.anonymous()) as session:
        user = (await session.execute(select(User).where(func.lower(User.email) == email))).scalars().first()
        if user is not None:
            if user.role != Role.ADMIN:
                raise ValueError(f"{email} already belongs to a {user.role} account.")
            return user.id, False
        user = User(
            email=email,
            full_name=full_name,
            role=Role.ADMIN.value,
            password_hash=password_hash,
            email_verified_at=datetime.now(UTC),
            is_active=True,
        )
        session.add(user)
        await session.flush()
        await audit.record(
            session, auth_service.actor_context(user), "admin.created", owner_lecturer_id=None,
            entity_type="user", entity_id=user.id, payload={"email": email, "via": via},
        )
        return user.id, True


async def admin_count() -> int:
    """Number of ACTIVE administrator accounts."""
    async with tenant_session(SecurityContext.anonymous()) as session:
        return int(
            (
                await session.execute(
                    select(func.count()).select_from(User).where(User.role == Role.ADMIN.value, User.is_active.is_(True))
                )
            ).scalar_one()
        )


async def ensure_bootstrap_admin() -> str:
    """Create the administrator named by BOOTSTRAP_ADMIN_* if it does not exist yet.

    Called once at start-up. Never raises: a problem is logged, and the API still starts, so
    a typo in a setting cannot take the whole site down. Returns a short status word
    (created | exists | skipped | weak_password | error | not_configured) for tests and logs."""
    email = (settings.bootstrap_admin_email or "").strip()
    password = settings.bootstrap_admin_password or ""
    if not email or not password:
        if email or password:
            log.error("Set BOTH BOOTSTRAP_ADMIN_EMAIL and BOOTSTRAP_ADMIN_PASSWORD to create the first administrator.")
            return "error"
        try:
            if await admin_count() == 0:
                log.warning(
                    "No administrator account exists yet. Set BOOTSTRAP_ADMIN_EMAIL and BOOTSTRAP_ADMIN_PASSWORD "
                    "and restart, or run: python -m app.cli create-admin --email you@example.com --name \"Your Name\""
                )
        except Exception:  # the database may not be reachable yet; the health check reports that
            log.warning("could not check for an administrator account", exc_info=True)
        return "not_configured"

    from app.services.auth import check_new_password

    try:
        check_new_password(password, email=email)
    except AppError as exc:
        log.error("BOOTSTRAP_ADMIN_PASSWORD was refused: %s The administrator was not created.", exc.message)
        return "weak_password"

    try:
        async with get_engine().connect() as conn:
            locked = (await conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": _BOOTSTRAP_LOCK_KEY})).scalar_one()
            await conn.commit()  # the lock is session-level; hold no transaction while working
            if not locked:
                return "skipped"  # another process is doing it right now
            try:
                _user_id, created = await create_admin(email, settings.bootstrap_admin_name, password, via="bootstrap")
            finally:
                await conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _BOOTSTRAP_LOCK_KEY})
                await conn.commit()
    except ValueError as exc:
        log.error("The first administrator could not be created: %s", exc)
        return "error"
    except Exception:
        log.exception("The first administrator could not be created")
        return "error"
    if created:
        log.info(
            "Created the administrator %s from BOOTSTRAP_ADMIN_EMAIL. You can now remove "
            "BOOTSTRAP_ADMIN_PASSWORD from the server settings.",
            email.lower(),
        )
        return "created"
    return "exists"


async def wipe_all_data(*, keep_admins: bool = False) -> int:
    """TRUNCATE every application table (alembic_version is kept) as the database OWNER.
    With keep_admins, administrator accounts stay (everything else, their sessions included,
    goes), so a cleaned site keeps its administrator and needs no new bootstrap password.

    The restricted application role may not delete from the append-only tables (ledger,
    judge scores, audit log) - that is the point of them - so this uses the owner connection
    directly, outside any request. Uploaded files are removed after the truncate commits,
    so a failure never leaves rows pointing at deleted files. Returns the number of tables
    emptied. The caller must hold NO open transaction: TRUNCATE waits for every other
    transaction that touched the tables."""
    async with get_engine().connect() as conn:
        await conn.execute(text("RESET ROLE"))
        await conn.execute(text("SET LOCAL lock_timeout = '20s'"))
        tables = (
            await conn.execute(
                text(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                    "AND tablename <> 'alembic_version' ORDER BY tablename"
                )
            )
        ).scalars().all()
        if keep_admins:
            tables = [t for t in tables if t != "users"]
        keys = (
            await conn.execute(
                text(
                    "SELECT storage_key FROM rubrics WHERE storage_key IS NOT NULL "
                    "UNION SELECT storage_key FROM briefs WHERE storage_key IS NOT NULL "
                    "UNION SELECT proposal_storage_key FROM submissions WHERE proposal_storage_key IS NOT NULL "
                    "UNION SELECT slides_storage_key FROM submissions WHERE slides_storage_key IS NOT NULL"
                )
            )
        ).scalars().all()
        if tables:
            # Names come from pg_tables, never from user input; quoting keeps odd names safe.
            await conn.execute(text("TRUNCATE " + ", ".join(f'"{t}"' for t in tables) + " RESTART IDENTITY CASCADE"))
        if keep_admins:
            await conn.execute(text("DELETE FROM users WHERE role <> 'admin'"))
        await conn.commit()
    storage = get_storage()
    for key in keys:
        try:
            await storage.delete(key)
        except Exception:  # a missing file must not fail the wipe
            log.warning("could not delete stored file %s", key)
    return len(tables)


__all__ = ["admin_count", "create_admin", "ensure_bootstrap_admin", "wipe_all_data"]
