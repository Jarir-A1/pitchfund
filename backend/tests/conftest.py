"""Test harness.

* A real PostgreSQL + pgvector database is used (row-level security, triggers and
  pgvector cannot be faked). The database is DROPPED and re-created once per test
  session, then migrated with Alembic.
* Each test starts from empty tables (TRUNCATE ... CASCADE).
* Parallel test runs must use different databases: set PF_TEST_DB (default pitchfund_test).
* Connection settings: PF_TEST_PG_HOST / _PORT / _USER / _PASSWORD
  (defaults: localhost 5433 postgres postgres - the local dev server in docs/LOCAL_SETUP).

Fixtures
  owner_db   asyncpg connection as the database owner (bypasses RLS) - for test setup only
  client     httpx.AsyncClient bound to the Flask app through WsgiToAsgi (sends the CSRF header)
  factory    helpers that insert users, campaigns, teams, wallets directly
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parent.parent
TEST_DB = os.environ.get("PF_TEST_DB", "pitchfund_test")
PG_HOST = os.environ.get("PF_TEST_PG_HOST", "localhost")
PG_PORT = os.environ.get("PF_TEST_PG_PORT", "5433")
PG_USER = os.environ.get("PF_TEST_PG_USER", "postgres")
PG_PASSWORD = os.environ.get("PF_TEST_PG_PASSWORD", "postgres")

# Configure the app BEFORE any app module is imported (settings are read at import).
os.environ["PITCHFUND_IGNORE_ENV_FILE"] = "1"  # a developer's backend/.env must not leak into the tests
os.environ["DATABASE_URL"] = f"postgresql+asyncpg://{PG_USER}:{PG_PASSWORD}@{PG_HOST}:{PG_PORT}/{TEST_DB}"
os.environ["ENVIRONMENT"] = "test"
os.environ["AI_PRESET"] = "offline"
for _key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY",
             "AI_COACH_PROVIDER", "AI_JUDGE_PROVIDER", "AI_COACH_MODEL", "AI_JUDGE_MODEL"):
    os.environ.pop(_key, None)
os.environ["EMAIL_BACKEND"] = "console"
# In-process counters keep the suite fast; tests/test_ratelimit_store.py covers the database store.
os.environ["RATE_LIMIT_BACKEND"] = "memory"
os.environ["RUN_WORKER_IN_PROCESS"] = "false"
os.environ["LOG_LEVEL"] = "WARNING"
os.environ["COOKIE_SECURE"] = "false"
os.environ.setdefault("STORAGE_LOCAL_DIR", str(Path(tempfile.gettempdir()) / f"pf-test-uploads-{TEST_DB}"))
os.environ.setdefault("EMBEDDING_CACHE_DIR", str(BACKEND_DIR / "data" / "models"))

import asyncpg  # noqa: E402
import httpx  # noqa: E402
import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402

from app.rag import embeddings as _embeddings  # noqa: E402

# The suite computes vectors inline, like the worker (tests that need the API's deferred
# path switch this off: tests/test_deferred_embeddings.py).
_embeddings.enable_local_model()

ADMIN_DSN = f"postgresql://{PG_USER}:{PG_PASSWORD}@{PG_HOST}:{PG_PORT}/postgres"
TEST_DSN = f"postgresql://{PG_USER}:{PG_PASSWORD}@{PG_HOST}:{PG_PORT}/{TEST_DB}"


def _prepare_database() -> None:
    async def _recreate() -> None:
        conn = await asyncpg.connect(ADMIN_DSN)
        try:
            await conn.execute(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)')
            await conn.execute(f'CREATE DATABASE "{TEST_DB}"')
        finally:
            await conn.close()

    asyncio.run(_recreate())
    env = dict(os.environ)
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"alembic upgrade failed:\n{result.stdout}\n{result.stderr}")


def pytest_sessionstart(session: pytest.Session) -> None:  # noqa: ARG001
    _prepare_database()


@pytest_asyncio.fixture(scope="session")
async def owner_db() -> Any:
    conn = await asyncpg.connect(TEST_DSN)
    yield conn
    await conn.close()


_TABLES: list[str] = []


@pytest_asyncio.fixture(autouse=True)
async def _clean_database(owner_db: asyncpg.Connection) -> Any:
    global _TABLES
    if not _TABLES:
        rows = await owner_db.fetch(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
        )
        _TABLES = [r["tablename"] for r in rows]
    # Also empties the email outbox and the rate-limit table (both are database tables now).
    await owner_db.execute("TRUNCATE " + ", ".join(f'"{t}"' for t in _TABLES) + " RESTART IDENTITY CASCADE")
    from app.ai.base import get_ai_config

    get_ai_config(refresh=True)
    yield


_ASGI_APP: Any = None


def asgi_app() -> Any:
    """The Flask app (built once per test session) behind a WSGI-to-ASGI adapter, so the
    tests call the real HTTP API through httpx exactly as browsers do."""
    global _ASGI_APP
    if _ASGI_APP is None:
        from asgiref.wsgi import WsgiToAsgi

        from app import create_app

        _ASGI_APP = WsgiToAsgi(create_app())
    return _ASGI_APP


def api_client(**options: Any) -> httpx.AsyncClient:
    """A new browser-like client of the API (its own cookie jar). Sends the CSRF header."""
    headers = {"X-PF-Request": "1", **options.pop("headers", {})}
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=asgi_app()), base_url="http://testserver", headers=headers, **options
    )


@pytest_asyncio.fixture
async def client() -> Any:
    async with api_client() as c:
        yield c


# =============================================================================
# Factories: direct inserts as the owner (fast, independent of the services)
# =============================================================================
LIFECYCLE_PATH = ["draft", "open", "funding", "locked", "review", "published"]


class Factory:
    def __init__(self, db: asyncpg.Connection) -> None:
        self.db = db
        self._n = 0

    def _next(self) -> int:
        self._n += 1
        return self._n

    async def user(
        self,
        role: str = "student",
        *,
        email: str | None = None,
        name: str | None = None,
        password: str | None = "Passw0rd!",
        verified: bool = True,
        active: bool = True,
    ) -> dict[str, Any]:
        from app.core.security import hash_password

        n = self._next()
        if email is None:
            email = f"tp{80000 + n}@mail.apu.edu.my" if role == "student" else f"{role}{n}@apu.edu.my"
        row = await self.db.fetchrow(
            """INSERT INTO users (email, password_hash, full_name, role, is_active, email_verified_at)
               VALUES ($1, $2, $3, $4, $5, CASE WHEN $6 THEN now() END) RETURNING id""",
            email,
            hash_password(password) if password else None,
            name or f"{role.title()} {n}",
            role,
            active,
            verified,
        )
        return {"id": row["id"], "email": email, "password": password, "role": role}

    async def campaign(self, owner_id: uuid.UUID, *, status: str = "draft", **fields: Any) -> uuid.UUID:
        columns = {"title": fields.pop("title", f"Campaign {self._next()}"), "owner_lecturer_id": owner_id, **fields}
        names = ", ".join(columns)
        params = ", ".join(f"${i + 1}" for i in range(len(columns)))
        row = await self.db.fetchrow(f"INSERT INTO campaigns ({names}) VALUES ({params}) RETURNING id", *columns.values())
        campaign_id = row["id"]
        if status != "draft":
            await self.advance(campaign_id, status)
        return campaign_id

    async def advance(self, campaign_id: uuid.UUID, to_status: str) -> None:
        """Walk the permitted lifecycle path up to `to_status` (the DB guard forbids jumps)."""
        current = await self.db.fetchval("SELECT status FROM campaigns WHERE id = $1", campaign_id)
        if to_status == "archived":
            await self.db.execute("UPDATE campaigns SET status = 'archived', archived_at = now() WHERE id = $1", campaign_id)
            return
        path = LIFECYCLE_PATH
        for status in path[path.index(current) + 1 : path.index(to_status) + 1]:
            extra = ", published_at = now()" if status == "published" else ""
            await self.db.execute(f"UPDATE campaigns SET status = $2{extra} WHERE id = $1", campaign_id, status)

    async def team(
        self, campaign_id: uuid.UUID, owner_id: uuid.UUID, *, name: str | None = None, members: list[uuid.UUID] = ()
    ) -> uuid.UUID:
        from app.core.security import new_join_code

        n = self._next()
        row = await self.db.fetchrow(
            """INSERT INTO teams (campaign_id, owner_lecturer_id, name, code, join_code, idea)
               VALUES ($1, $2, $3, $4, $5, $6) RETURNING id""",
            campaign_id, owner_id, name or f"Team {n}", f"T{n:02d}", new_join_code(), "An idea",
        )
        for i, user_id in enumerate(members):
            await self.db.execute(
                """INSERT INTO team_members (team_id, user_id, campaign_id, owner_lecturer_id, role_in_team)
                   VALUES ($1, $2, $3, $4, $5)""",
                row["id"], user_id, campaign_id, owner_id, "lead" if i == 0 else "member",
            )
        return row["id"]

    async def wallet(
        self, campaign_id: uuid.UUID, user_id: uuid.UUID, owner_id: uuid.UUID, *, kind: str = "student", opening: int = 1000
    ) -> uuid.UUID:
        return await self.db.fetchval(
            """INSERT INTO wallets (campaign_id, user_id, owner_lecturer_id, kind, opening_balance)
               VALUES ($1, $2, $3, $4, $5) RETURNING id""",
            campaign_id, user_id, owner_id, kind, opening,
        )


@pytest.fixture
def factory(owner_db: asyncpg.Connection) -> Factory:
    return Factory(owner_db)


async def login(client: httpx.AsyncClient, email: str, password: str = "Passw0rd!") -> httpx.Response:
    """Sign in through the real endpoint; the session cookie stays on the client."""
    response = await client.post("/api/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return response


@dataclass(frozen=True)
class Mail:
    """One message of the email outbox as the recipient would read it (decrypted)."""

    to: str
    subject: str
    text: str | None
    link: str | None
    kind: str
    status: str


async def outbox(db: asyncpg.Connection) -> list[Mail]:
    """Every message in the email outbox, oldest first (EMAIL_BACKEND=console in tests)."""
    from app.core.email import decrypt

    rows = await db.fetch(
        "SELECT recipient, subject, body_encrypted, link_encrypted, kind, status FROM email_outbox "
        "ORDER BY created_at, id"
    )
    return [
        Mail(r["recipient"], r["subject"], decrypt(r["body_encrypted"]), decrypt(r["link_encrypted"]), r["kind"], r["status"])
        for r in rows
    ]
