"""SC1: rate-limit counters in the database, shared by every API server.

The rest of the suite uses the in-memory store (conftest sets RATE_LIMIT_BACKEND=memory);
these tests switch limiters to the database store explicitly."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import text

from app.config import settings
from app.core import ratelimit
from app.core.errors import RateLimited
from app.core.ratelimit import SlidingWindowLimiter, key_hash
from app.db.session import SecurityContext, tenant_session
from app.services import auth as auth_service

EMAIL = "tp066001@mail.apu.edu.my"


def db_limiter(limit: int = 3, window_s: float = 60) -> SlidingWindowLimiter:
    name = f"t-{uuid.uuid4().hex[:12]}"
    return SlidingWindowLimiter(name, limit=limit, window_s=window_s, message="Wait {wait}.", backend="database")


async def hits(owner_db, limiter: SlidingWindowLimiter) -> int:
    return await owner_db.fetchval("SELECT count(*) FROM rate_limit_hits WHERE limiter = $1", limiter.name)


async def test_limit_refusal_and_wait_come_from_the_shared_table(owner_db):
    limiter = db_limiter(limit=2, window_s=60)
    await limiter.hit(EMAIL)
    await limiter.hit(EMAIL)
    with pytest.raises(RateLimited) as refused:
        await limiter.hit(EMAIL)
    assert 58 <= refused.value.details["retry_after_seconds"] <= 60 and refused.value.message.startswith("Wait")
    assert await limiter.try_hit(EMAIL) is False
    with pytest.raises(RateLimited):
        await limiter.check(EMAIL)
    assert await hits(owner_db, limiter) == 2  # refusals are not recorded

    await limiter.check("someone-else")  # other keys are not affected
    await limiter.reset(EMAIL)
    assert await limiter.retry_after(EMAIL) == 0 and await hits(owner_db, limiter) == 0
    assert await limiter.try_hit(EMAIL) is True


async def test_keys_are_stored_only_as_a_keyed_hash(owner_db):
    limiter = db_limiter()
    await limiter.hit(f"203.0.113.7|{EMAIL}")
    row = await owner_db.fetchrow("SELECT * FROM rate_limit_hits WHERE limiter = $1", limiter.name)
    assert row["key_hash"] == key_hash(limiter.name, f"203.0.113.7|{EMAIL}") and len(row["key_hash"]) == 64
    assert EMAIL not in row["key_hash"] and "203.0.113.7" not in str(dict(row))
    # Keyed with SECRET_KEY and the limiter name: the same email gives another hash elsewhere.
    assert key_hash("other-limiter", f"203.0.113.7|{EMAIL}") != row["key_hash"]


async def test_a_hit_is_committed_even_when_the_request_rolls_back(owner_db):
    """A failed sign-in raises, so its request transaction rolls back; the hit must stay."""
    limiter = db_limiter()
    with pytest.raises(RuntimeError):
        async with tenant_session(SecurityContext.anonymous()) as session:
            await session.execute(text("SELECT 1"))  # the request holds its own connection
            await limiter.hit(EMAIL)
            raise RuntimeError("wrong password")
    assert await hits(owner_db, limiter) == 1


async def test_parallel_attempts_cannot_slip_past_the_limit(owner_db):
    limiter = db_limiter(limit=5)
    results = await asyncio.gather(*(limiter.try_hit(EMAIL) for _ in range(20)))
    assert sum(results) == 5 and await hits(owner_db, limiter) == 5


async def test_expired_hits_stop_counting_and_are_deleted(owner_db, monkeypatch):
    limiter = db_limiter(limit=1)
    stale = key_hash(limiter.name, "old-key")
    await owner_db.execute(
        """INSERT INTO rate_limit_hits (limiter, key_hash, hit_at, expires_at)
           VALUES ($1, $2, now() - interval '2 hours', now() - interval '1 hour'),
                  ($1, $3, now() - interval '2 hours', now() - interval '1 hour')""",
        limiter.name, key_hash(limiter.name, EMAIL), stale,
    )
    assert await limiter.retry_after(EMAIL) == 0  # an expired hit no longer counts
    monkeypatch.setattr(ratelimit._DATABASE, "_next_sweep", 0.0)  # force this process's periodic sweep
    await limiter.hit(EMAIL)
    rows = await owner_db.fetch("SELECT key_hash FROM rate_limit_hits WHERE limiter = $1", limiter.name)
    assert [r["key_hash"] for r in rows] == [key_hash(limiter.name, EMAIL)]  # both expired rows are gone


async def test_failed_sign_ins_count_across_requests_with_the_database_store(client, factory, owner_db, monkeypatch):
    """End to end: every failed attempt rolls its request back, yet the account locks."""
    monkeypatch.setattr(settings, "rate_limit_backend", "database")
    student = await factory.user("student")
    limit = settings.login_rate_limit_per_minute
    for _ in range(limit):
        response = await client.post("/api/auth/login", json={"email": student["email"], "password": "wrong1234"})
        assert response.status_code == 401
    blocked = await client.post("/api/auth/login", json={"email": student["email"], "password": "Passw0rd!"})
    assert blocked.status_code == 429 and blocked.json()["error"]["code"] == "RATE_LIMITED"
    names = {r["limiter"] for r in await owner_db.fetch("SELECT DISTINCT limiter FROM rate_limit_hits")}
    assert names == {auth_service.LOGIN_LIMITER.name, auth_service.ACCOUNT_LOGIN_LIMITER.name}

    other = await factory.user("student")  # the per-account counter does not punish other accounts
    assert (await client.post("/api/auth/login", json={"email": other["email"], "password": "Passw0rd!"})).status_code == 200
    # A successful sign-in clears that account's counters.
    assert await owner_db.fetchval("SELECT count(*) FROM rate_limit_hits WHERE key_hash = $1",
                                   key_hash(auth_service.ACCOUNT_LOGIN_LIMITER.name, other["email"])) == 0


def test_limiter_names_are_unique():
    names = [limiter.name for limiter in ratelimit._REGISTRY if not limiter.name.startswith(("t-", "unit"))]
    assert len(names) == len(set(names))
