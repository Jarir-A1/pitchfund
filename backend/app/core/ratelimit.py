"""A small in-memory sliding-window rate limiter.

Used where a request is cheap for an attacker but valuable to them: password guessing on
sign-in, mass sign-ups, password-reset email floods and join-code guessing.

Algorithm - sliding window log
    For every key (for example "203.0.113.7|tp080392@mail.apu.edu.my") the limiter keeps
    the times of the attempts made in the last `window_s` seconds. An attempt is allowed
    while fewer than `limit` attempts happened inside that window. Refused attempts are NOT
    recorded, so a client that keeps hammering is let back in as soon as its oldest attempt
    leaves the window: the lockout never grows without bound.

Why in memory
    The reference deployment runs one API process, so a dictionary is the simplest thing
    that works and needs no Redis. Counters are per process: with N workers an attacker
    gets at most N times the limit, which still makes online password guessing impractical.
    A deployment with several API instances should move the counters to a shared store
    (Redis, or a small Postgres table) behind the same three methods.

Memory is bounded: a key holds at most `limit` timestamps, empty keys are dropped, and
when more than `max_keys` keys exist the least recently used ones are evicted.
"""

from __future__ import annotations

import math
import threading
import time
import weakref
from collections import OrderedDict, deque
from collections.abc import Callable

from app.core.errors import RateLimited

Clock = Callable[[], float]

# Every limiter registers itself here so tests (and a future admin "reset" button) can
# clear all counters at once.
_REGISTRY: weakref.WeakSet[SlidingWindowLimiter] = weakref.WeakSet()


def human_wait(seconds: int) -> str:
    """'45 seconds', '1 minute', '3 minutes' - for messages a student can read."""
    if seconds < 60:
        return f"{seconds} second{'s' if seconds != 1 else ''}"
    minutes = math.ceil(seconds / 60)
    return f"{minutes} minute{'s' if minutes != 1 else ''}"


class SlidingWindowLimiter:
    """At most `limit` attempts per key in any `window_s`-second window.

    `message` is shown when the limit is hit; it may contain `{wait}`, which is replaced by
    a readable duration such as "2 minutes".
    """

    def __init__(
        self,
        name: str,
        *,
        limit: int,
        window_s: float,
        message: str,
        max_keys: int = 50_000,
        clock: Clock = time.monotonic,
    ) -> None:
        if limit < 1 or window_s <= 0:
            raise ValueError("limit must be >= 1 and window_s > 0")
        self.name = name
        self.limit = limit
        self.window_s = window_s
        self.message = message
        self.max_keys = max_keys
        self.clock = clock
        self._events: OrderedDict[str, deque[float]] = OrderedDict()
        # The API is single-threaded asyncio, but helpers may run in worker threads.
        self._lock = threading.Lock()
        _REGISTRY.add(self)

    # ------------------------------------------------------------------ internals
    # Methods starting with "_" expect self._lock to be held by the caller.
    def _live_events(self, key: str, now: float) -> deque[float] | None:
        events = self._events.get(key)
        if events is None:
            return None
        cutoff = now - self.window_s
        while events and events[0] <= cutoff:
            events.popleft()
        if not events:
            del self._events[key]
            return None
        return events

    def _wait_seconds(self, key: str, now: float) -> float:
        events = self._live_events(key, now)
        if events is None or len(events) < self.limit:
            return 0.0
        return max(0.0, events[0] + self.window_s - now)

    def _append(self, key: str, now: float) -> None:
        events = self._events.get(key)
        if events is None:
            events = deque()
            self._events[key] = events
        else:
            self._events.move_to_end(key)
        events.append(now)
        while len(events) > self.limit:  # older events can no longer change a decision
            events.popleft()
        if len(self._events) > self.max_keys:
            self._evict(now)

    def _evict(self, now: float) -> None:
        for key in list(self._events):
            self._live_events(key, now)
        while len(self._events) > self.max_keys:
            self._events.popitem(last=False)  # least recently used first

    def _refusal(self, wait: float) -> RateLimited:
        seconds = max(1, math.ceil(wait))
        return RateLimited(
            self.message.format(wait=human_wait(seconds)),
            details={"retry_after_seconds": seconds, "limit": self.limit, "window_seconds": int(self.window_s)},
        )

    # ------------------------------------------------------------------ public API
    def retry_after(self, key: str) -> float:
        """Seconds until `key` may try again (0.0 means it may try now)."""
        with self._lock:
            return self._wait_seconds(key, self.clock())

    def check(self, key: str) -> None:
        """Raise RateLimited if `key` has used its allowance. Records nothing."""
        with self._lock:
            wait = self._wait_seconds(key, self.clock())
        if wait > 0:
            raise self._refusal(wait)

    def hit(self, key: str) -> None:
        """Count one attempt, or raise RateLimited (without counting it) if over the limit.

        The check and the count happen under one lock, so concurrent requests cannot all
        slip through between them."""
        with self._lock:
            now = self.clock()
            wait = self._wait_seconds(key, now)
            if wait <= 0:
                self._append(key, now)
        if wait > 0:
            raise self._refusal(wait)

    def try_hit(self, key: str) -> bool:
        """Like hit() but returns False instead of raising (for silent limits)."""
        with self._lock:
            now = self.clock()
            if self._wait_seconds(key, now) > 0:
                return False
            self._append(key, now)
            return True

    def reset(self, key: str) -> None:
        """Forget the attempts of one key (e.g. after a successful sign-in)."""
        with self._lock:
            self._events.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._events.clear()

    def __len__(self) -> int:
        return len(self._events)


def reset_all() -> None:
    """Clear every limiter. Tests call this so counters never leak between tests."""
    for limiter in list(_REGISTRY):
        limiter.clear()
