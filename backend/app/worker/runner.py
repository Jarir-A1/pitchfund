"""Background job runner (Postgres-backed queue). Implemented in the judge/worker module.

Interface used by app.main:
    start_worker() -> None    start the polling loop as an asyncio task (idempotent)
    stop_worker()  -> None    stop it and wait for the current job to checkpoint
"""

from __future__ import annotations


async def start_worker() -> None:  # replaced by the full implementation
    return None


async def stop_worker() -> None:
    return None
