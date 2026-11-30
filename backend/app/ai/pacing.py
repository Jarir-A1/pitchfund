"""Client-side pacing of model calls, one limiter per role (NFR14: queue, never fail).

Free tiers publish per-minute limits: Groq's free tier allows openai/gpt-oss-120b 30
requests and 8,000 tokens per minute, Gemini's free tier about 10 requests per minute.
Going over them earns HTTP 429 or 413 answers, which waste a request and trigger a long
back-off. So PitchFund paces itself instead: before every call, the role's limiter waits
until one more request - and its token estimate - fits into the last 60 seconds.

    token estimate = prompt tokens (rag.text.approx_tokens) + the max_tokens requested

The requested maximum counts because Groq charges it against the per-minute budget when
the request arrives, whatever the answer's real length turns out to be.

Limits per role: AI_{ROLE}_RPM / AI_{ROLE}_TPM when above 0, otherwise the preset's values
on ModelSpec (app.ai.base); 0 means unlimited (the paid presets).

Interactive calls (the Coach, the rubric re-parse, the admin connection test) never wait
long: when the next free slot is more than `max_wait` seconds away, `acquire` raises
ProviderUnavailable with `retry_after` instead, and the student is told to try again in a
moment. Background calls (the Judge) simply wait.

PER PROCESS: a limiter lives in this process's memory, so it paces the calls of ONE
process. The supported set-up runs one worker process (the API's in-process worker, or a
single `python -m app.worker`). If two processes shared one free key, each would use the
whole budget; the provider's 429 answers, which the job queue retries, would then do the
pacing. A shared limiter would need a shared store (a database row or Redis) - not worth
the complexity for one worker.

Loops and threads: the limiters are process-wide and hold NO asyncio object (no Lock,
Event or Condition, which belong to one event loop). The web layer may run each request in
its own short-lived event loop, possibly in its own thread, and the worker runs in another
loop; all of them share the same budget. Checking the window and recording a call happen
together under a threading.Lock, so two callers can never both take the last slot; the
waiting itself is a plain asyncio.sleep in the caller's own loop.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections import deque

from app.ai.base import ModelSpec, ProviderUnavailable

WINDOW_S = 60.0


class RateLimiter:
    """Sliding 60-second window over requests and estimated tokens."""

    def __init__(self, rpm: int = 0, tpm: int = 0) -> None:
        self.rpm = max(0, int(rpm or 0))
        self.tpm = max(0, int(tpm or 0))
        self._calls: deque[tuple[float, int]] = deque()  # (monotonic time, tokens)
        self._lock = threading.Lock()  # not asyncio.Lock: callers may run in different loops/threads

    @property
    def unlimited(self) -> bool:
        return not self.rpm and not self.tpm

    def _prune(self, now: float) -> None:
        while self._calls and now - self._calls[0][0] >= WINDOW_S:
            self._calls.popleft()

    def _cost(self, tokens: int) -> int:
        # A call larger than the whole budget is sent once the window is empty, otherwise
        # it could never be sent; the provider then decides.
        return min(max(0, tokens), self.tpm) if self.tpm else max(0, tokens)

    def delay(self, tokens: int, now: float | None = None) -> float:
        """Seconds until a call of `tokens` fits into the window (0 = it fits now)."""
        now = time.monotonic() if now is None else now
        self._prune(now)
        waits = [0.0]
        if self.rpm and len(self._calls) >= self.rpm:
            # The call that must leave the window before one more request fits.
            waits.append(self._calls[len(self._calls) - self.rpm][0] + WINDOW_S - now)
        if self.tpm:
            cost = self._cost(tokens)
            used = sum(t for _, t in self._calls)
            if used + cost > self.tpm:
                for at, spent in self._calls:  # oldest first: when has enough budget left?
                    used -= spent
                    if used + cost <= self.tpm:
                        waits.append(at + WINDOW_S - now)
                        break
        return max(waits)

    async def acquire(self, tokens: int, *, max_wait: float | None = None) -> float:
        """Wait until the call fits, then record it. Returns the seconds waited.

        With `max_wait`, raise ProviderUnavailable (retry_after = the wait still needed)
        instead of waiting longer than that in total."""
        if self.unlimited:
            return 0.0
        started = time.monotonic()
        while True:
            with self._lock:  # check and record in one step (never held across an await)
                now = time.monotonic()
                needed = self.delay(tokens, now)
                if needed <= 0:
                    self._calls.append((now, self._cost(tokens)))
                    return now - started
            if max_wait is not None and (now - started) + needed > max_wait:
                raise ProviderUnavailable(
                    "The AI provider's per-minute limit is used up for the moment.", retry_after=needed
                )
            await asyncio.sleep(needed)


_limiters: dict[str, RateLimiter] = {}
_limiters_lock = threading.Lock()


def limiter_for(spec: ModelSpec) -> RateLimiter:
    """The limiter of a role. Every client of the role shares it (the Judge's runs, the
    rubric re-parse and the connection test all spend the Judge model's budget), in every
    event loop and thread of the process."""
    with _limiters_lock:
        limiter = _limiters.get(spec.role)
        if limiter is None or (limiter.rpm, limiter.tpm) != (spec.rpm, spec.tpm):
            limiter = RateLimiter(spec.rpm, spec.tpm)
            _limiters[spec.role] = limiter
        return limiter


def reset_limiters() -> None:
    with _limiters_lock:
        _limiters.clear()


__all__ = ["WINDOW_S", "RateLimiter", "limiter_for", "reset_limiters"]
