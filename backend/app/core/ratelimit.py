"""Sliding-window rate limits.

Used where a request is cheap for an attacker but valuable to them: password guessing on
sign-in, mass sign-ups, password-reset email floods and join-code guessing.

Algorithm - sliding window log
    For every key (for example "203.0.113.7|tp080392@mail.apu.edu.my") the limiter keeps
    the times of the attempts made in the last `window_s` seconds. An attempt is allowed
    while fewer than `limit` attempts happened inside that window. Refused attempts are NOT
    recorded, so a client that keeps hammering is let back in as soon as its oldest attempt
    leaves the window: the lockout never grows without bound.

Where the counters live (setting RATE_LIMIT_BACKEND)
    database  (default) the table rate_limit_hits, shared by every API server: with several
              servers behind a load balancer (AWS ECS) an attacker still gets `limit`
              attempts, not `limit` per server. Each attempt is committed in its OWN short
              transaction (db.session.independent_session), so a failed sign-in, whose
              request transaction rolls back, still counts. A transaction-scoped advisory
              lock on (limiter, key) makes "count, then record" atomic, so a burst of
              parallel requests cannot all slip through. Keys are stored only as an
              HMAC-SHA256 keyed with SECRET_KEY: no raw email or IP address is kept
              (PDPA 2010). Expired rows are deleted on the way: a key's own rows on each of
              its attempts, every expired row every few minutes.
    memory    a dictionary inside one process: the test suite and a single-process
              development server. Memory is bounded: a key holds at most `limit`
              timestamps, empty keys are dropped, and above `max_keys` keys the least
              recently used ones are evicted.

Both stores answer the same questions, so callers only see:
    await LIMITER.hit(key)        count one attempt, or raise RateLimited (not counted)
    await LIMITER.try_hit(key)    the same, returning False instead of raising
    await LIMITER.check(key)      raise RateLimited if over the limit; records nothing
    await LIMITER.reset(key)      forget the key (e.g. after a successful sign-in)
"""

from __future__ import annotations

import hashlib
import hmac
import math
import threading
import time
import weakref
from collections import OrderedDict, deque
from collections.abc import Callable
from typing import Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.errors import RateLimited
from app.db.session import independent_session

Clock = Callable[[], float]
Backend = Literal["database", "memory"]

# First key of pg_advisory_xact_lock(int, int). 4242-4244 are used by the audit chain,
# wallets and funding events (services/ledger.py), 4246 by migrations (migrations/env.py).
LOCK_NAMESPACE = 4245
# How often one API process deletes every expired row (the table only holds live hits).
SWEEP_EVERY_S = 300.0

# Every limiter registers itself here so tests (and a future admin "reset" button) can
# clear all counters at once.
_REGISTRY: weakref.WeakSet[SlidingWindowLimiter] = weakref.WeakSet()


def human_wait(seconds: int) -> str:
    """'45 seconds', '1 minute', '3 minutes' - for messages a student can read."""
    if seconds < 60:
        return f"{seconds} second{'s' if seconds != 1 else ''}"
    minutes = math.ceil(seconds / 60)
    return f"{minutes} minute{'s' if minutes != 1 else ''}"


def key_hash(limiter: str, key: str) -> str:
    """What the database stores instead of the key. The limiter name is part of the input,
    so the same email under two limiters cannot be linked either."""
    return hmac.new(settings.secret_key.encode(), f"{limiter}\n{key}".encode(), hashlib.sha256).hexdigest()


# =============================================================================
# In-memory store (one process)
# =============================================================================
class _MemoryStore:
    def __init__(self, *, max_keys: int, clock: Clock) -> None:
        self.max_keys = max_keys
        self.clock = clock
        self._events: OrderedDict[str, deque[float]] = OrderedDict()
        # The API is single-threaded asyncio, but helpers may run in worker threads.
        self._lock = threading.Lock()

    # Methods starting with "_" expect self._lock to be held by the caller.
    def _live_events(self, key: str, now: float, window_s: float) -> deque[float] | None:
        events = self._events.get(key)
        if events is None:
            return None
        cutoff = now - window_s
        while events and events[0] <= cutoff:
            events.popleft()
        if not events:
            del self._events[key]
            return None
        return events

    def _wait(self, key: str, now: float, limit: int, window_s: float) -> float:
        events = self._live_events(key, now, window_s)
        if events is None or len(events) < limit:
            return 0.0
        # The oldest of the last `limit` attempts is the first to leave the window.
        return max(0.0, events[-limit] + window_s - now)

    def _append(self, key: str, now: float, limit: int, window_s: float) -> None:
        events = self._events.get(key)
        if events is None:
            events = deque()
            self._events[key] = events
        else:
            self._events.move_to_end(key)
        events.append(now)
        while len(events) > limit:  # older events can no longer change a decision
            events.popleft()
        if len(self._events) > self.max_keys:
            for other in list(self._events):
                self._live_events(other, now, window_s)
            while len(self._events) > self.max_keys:
                self._events.popitem(last=False)  # least recently used first

    def wait(self, key: str, limit: int, window_s: float) -> float:
        with self._lock:
            return self._wait(key, self.clock(), limit, window_s)

    def hit(self, key: str, limit: int, window_s: float) -> float:
        """Count one attempt unless over the limit. Returns the wait (0.0 = counted).
        The check and the count happen under one lock, so concurrent calls cannot both
        slip through between them."""
        with self._lock:
            now = self.clock()
            wait = self._wait(key, now, limit, window_s)
            if wait <= 0:
                self._append(key, now, limit, window_s)
            return wait

    def reset(self, key: str) -> None:
        with self._lock:
            self._events.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._events.clear()

    def __len__(self) -> int:
        return len(self._events)


# =============================================================================
# Database store (shared by every API server)
# =============================================================================
class _DatabaseStore:
    def __init__(self) -> None:
        self._next_sweep = 0.0  # time.monotonic() of this process's next full sweep

    @staticmethod
    async def _lock(session: AsyncSession, limiter: str, digest: str) -> None:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(:ns, hashtext(:k))"), {"ns": LOCK_NAMESPACE, "k": f"{limiter}:{digest}"}
        )

    @staticmethod
    async def _wait(session: AsyncSession, limiter: str, digest: str, limit: int) -> float:
        """Seconds until the key may try again. Times come from the database clock, so
        API servers whose clocks drift apart still agree."""
        seconds_left = (
            await session.execute(
                text(
                    "SELECT EXTRACT(EPOCH FROM expires_at - clock_timestamp()) FROM rate_limit_hits "
                    "WHERE limiter = :l AND key_hash = :h AND expires_at > clock_timestamp() "
                    "ORDER BY hit_at DESC LIMIT :n"
                ),
                {"l": limiter, "h": digest, "n": limit},
            )
        ).scalars().all()
        if len(seconds_left) < limit:
            return 0.0
        # The oldest of the last `limit` attempts is the first to leave the window.
        return max(0.0, float(min(seconds_left)))

    async def _maybe_sweep(self, session: AsyncSession) -> None:
        now = time.monotonic()
        if now < self._next_sweep:
            return
        self._next_sweep = now + SWEEP_EVERY_S
        await session.execute(text("DELETE FROM rate_limit_hits WHERE expires_at <= clock_timestamp()"))

    async def wait(self, limiter: str, key: str, limit: int) -> float:
        async with independent_session() as session:
            return await self._wait(session, limiter, key_hash(limiter, key), limit)

    async def hit(self, limiter: str, key: str, limit: int, window_s: float) -> float:
        digest = key_hash(limiter, key)
        async with independent_session() as session:
            await self._lock(session, limiter, digest)  # held until this transaction commits
            await session.execute(
                text(
                    "DELETE FROM rate_limit_hits "
                    "WHERE limiter = :l AND key_hash = :h AND expires_at <= clock_timestamp()"
                ),
                {"l": limiter, "h": digest},
            )
            wait = await self._wait(session, limiter, digest, limit)
            if wait <= 0:
                await session.execute(
                    text(
                        "INSERT INTO rate_limit_hits (limiter, key_hash, hit_at, expires_at) "
                        "VALUES (:l, :h, clock_timestamp(), clock_timestamp() + make_interval(secs => :w))"
                    ),
                    {"l": limiter, "h": digest, "w": float(window_s)},
                )
            await self._maybe_sweep(session)
        return wait

    async def reset(self, limiter: str, key: str) -> None:
        digest = key_hash(limiter, key)
        async with independent_session() as session:
            await self._lock(session, limiter, digest)
            await session.execute(
                text("DELETE FROM rate_limit_hits WHERE limiter = :l AND key_hash = :h"), {"l": limiter, "h": digest}
            )

    async def clear(self, limiter: str) -> None:
        async with independent_session() as session:
            await session.execute(text("DELETE FROM rate_limit_hits WHERE limiter = :l"), {"l": limiter})


_DATABASE = _DatabaseStore()


# =============================================================================
# The limiter
# =============================================================================
class SlidingWindowLimiter:
    """At most `limit` attempts per key in any `window_s`-second window.

    `message` is shown when the limit is hit; it may contain `{wait}`, which is replaced by
    a readable duration such as "2 minutes". `backend` overrides RATE_LIMIT_BACKEND for
    this limiter (tests); `clock` and `max_keys` apply to the memory store only. `name`
    identifies the limiter's rows in the database, so it must be unique."""

    def __init__(
        self,
        name: str,
        *,
        limit: int,
        window_s: float,
        message: str,
        max_keys: int = 50_000,
        clock: Clock = time.monotonic,
        backend: Backend | None = None,
    ) -> None:
        if limit < 1 or window_s <= 0:
            raise ValueError("limit must be >= 1 and window_s > 0")
        if len(name) > 40:
            raise ValueError("limiter names are stored in a 40-character column")
        self.name = name
        self.limit = limit
        self.window_s = window_s
        self.message = message
        self.backend = backend
        self._memory = _MemoryStore(max_keys=max_keys, clock=clock)
        _REGISTRY.add(self)

    def _uses_database(self) -> bool:
        # Read at call time, so tests can switch one limiter (or the setting) to the database.
        return (self.backend or settings.rate_limit_backend) == "database"

    def _refusal(self, wait: float) -> RateLimited:
        seconds = max(1, math.ceil(wait))
        return RateLimited(
            self.message.format(wait=human_wait(seconds)),
            details={"retry_after_seconds": seconds, "limit": self.limit, "window_seconds": int(self.window_s)},
        )

    async def _record(self, key: str) -> float:
        """Count one attempt unless over the limit; returns the wait (0.0 = counted)."""
        if self._uses_database():
            return await _DATABASE.hit(self.name, key, self.limit, self.window_s)
        return self._memory.hit(key, self.limit, self.window_s)

    # ------------------------------------------------------------------ public API
    async def retry_after(self, key: str) -> float:
        """Seconds until `key` may try again (0.0 means it may try now)."""
        if self._uses_database():
            return await _DATABASE.wait(self.name, key, self.limit)
        return self._memory.wait(key, self.limit, self.window_s)

    async def check(self, key: str) -> None:
        """Raise RateLimited if `key` has used its allowance. Records nothing."""
        wait = await self.retry_after(key)
        if wait > 0:
            raise self._refusal(wait)

    async def hit(self, key: str) -> None:
        """Count one attempt, or raise RateLimited (without counting it) if over the limit."""
        wait = await self._record(key)
        if wait > 0:
            raise self._refusal(wait)

    async def try_hit(self, key: str) -> bool:
        """Like hit() but returns False instead of raising (for silent limits)."""
        return await self._record(key) <= 0

    async def reset(self, key: str) -> None:
        """Forget the attempts of one key (e.g. after a successful sign-in)."""
        if self._uses_database():
            await _DATABASE.reset(self.name, key)
        else:
            self._memory.reset(key)

    async def clear(self) -> None:
        """Forget every key of this limiter."""
        if self._uses_database():
            await _DATABASE.clear(self.name)
        self._memory.clear()

    def __len__(self) -> int:
        """Keys held in memory (the memory store only)."""
        return len(self._memory)


def reset_all() -> None:
    """Clear the in-memory counters of every limiter. Tests call this so counters never leak
    between tests; database counters are emptied with the tables between tests."""
    for limiter in list(_REGISTRY):
        limiter._memory.clear()
