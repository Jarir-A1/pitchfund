"""The worker loop: claims jobs with SELECT ... FOR UPDATE SKIP LOCKED and runs handlers.

Runs inside the API process by default (RUN_WORKER_IN_PROCESS=true), which is the
simplest set-up for a free hosting tier. For larger deployments run it separately:
    uv run python -m app.worker
Several workers can run at once: SKIP LOCKED guarantees a job is processed by one only.

Error policy (NFR14 - degrade safely):
  ProviderUnavailable (rate limit, outage, timeout) -> status 'waiting', retried with
      exponential back-off (15 s doubling up to 10 min); the campaign is never failed.
  Handler returned JobOutcome.retry / unexpected exception -> retried with back-off until
      max_attempts, then 'failed' with the error kept for the UI.
  Crashed worker (job stuck in 'running') -> put back in the queue after
      WORKER_STALE_LOCK_MINUTES.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import socket
import traceback
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from app.ai.base import ProviderConfigError, ProviderUnavailable
from app.config import settings
from app.db.session import SecurityContext, tenant_session
from app.worker.queue import FAILURE_HOOKS, HANDLERS, JobContext, JobInfo, JobOutcome

log = logging.getLogger("pitchfund.worker")

MAX_CONCURRENT_JOBS = 2
WORKER_ID = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"

_task: asyncio.Task[None] | None = None
_stop: asyncio.Event | None = None
_running: set[asyncio.Task[None]] = set()


def _backoff(attempts: int) -> float:
    return float(min(600, 15 * 2 ** max(0, min(attempts - 1, 6))))


def _load_handlers() -> None:
    """Import modules that register handlers (kept lazy to avoid import cycles)."""
    for module in ("app.worker.handlers",):
        with contextlib.suppress(ModuleNotFoundError):
            __import__(module)


async def _claim() -> JobInfo | None:
    async with tenant_session(SecurityContext.system(())) as session:
        await session.execute(
            text(
                "UPDATE jobs SET status = 'queued', locked_at = NULL, locked_by = NULL, updated_at = now() "
                "WHERE status = 'running' AND locked_at < now() - make_interval(mins => :m)"
            ),
            {"m": settings.worker_stale_lock_minutes},
        )
        row = (
            await session.execute(
                text(
                    """
                    UPDATE jobs SET status = 'running', locked_at = now(), locked_by = :w,
                                    attempts = attempts + 1, updated_at = now()
                     WHERE id = (SELECT id FROM jobs
                                  WHERE status IN ('queued', 'waiting') AND run_after <= now()
                                  ORDER BY run_after, created_at
                                  FOR UPDATE SKIP LOCKED LIMIT 1)
                    RETURNING id, kind, campaign_id, owner_lecturer_id, payload, attempts, max_attempts, progress
                    """
                ),
                {"w": WORKER_ID},
            )
        ).first()
    if row is None:
        return None
    return JobInfo(
        id=row.id,
        kind=row.kind,
        campaign_id=row.campaign_id,
        owner_lecturer_id=row.owner_lecturer_id,
        payload=dict(row.payload or {}),
        attempts=int(row.attempts),
        max_attempts=int(row.max_attempts),
        progress=dict(row.progress or {}),
    )


async def _finish(job: JobInfo, outcome: JobOutcome) -> None:
    status = {"done": "done", "failed": "failed", "waiting": "waiting", "retry": "queued"}[outcome.status]
    if outcome.status in ("retry", "waiting") and job.attempts >= job.max_attempts:
        status = "failed"
        outcome.message = f"Gave up after {job.attempts} attempts. Last error: {outcome.message}"
    run_after = datetime.now(UTC) + timedelta(seconds=outcome.delay_s)
    async with tenant_session(SecurityContext.system(())) as session:
        await session.execute(
            text(
                """
                UPDATE jobs SET status = CAST(:s AS varchar), run_after = :ra, locked_at = NULL, locked_by = NULL,
                       last_error = :err, updated_at = now(),
                       finished_at = CASE WHEN CAST(:s AS varchar) IN ('done', 'failed') THEN now() ELSE NULL END,
                       progress = CASE WHEN CAST(:p AS jsonb) IS NULL THEN progress ELSE CAST(:p AS jsonb) END
                 WHERE id = :id
                """
            ),
            {
                "s": status,
                "ra": run_after,
                "err": outcome.message if outcome.status != "done" else None,
                "p": None if outcome.progress is None else __import__("json").dumps(outcome.progress, default=str),
                "id": job.id,
            },
        )
    if status == "failed" and job.kind in FAILURE_HOOKS:
        # Let the owner of the job kind clean up (e.g. mark a proposal 'failed' instead of
        # leaving it 'processing' for ever).
        try:
            await FAILURE_HOOKS[job.kind](job, outcome.message or "failed")
        except Exception:  # pragma: no cover - logged, never fatal
            log.exception("failure hook for job %s raised", job.id)


async def run_job(job: JobInfo) -> JobOutcome:
    """Execute one claimed job and translate failures into outcomes."""
    handler_fn = HANDLERS.get(job.kind)
    if handler_fn is None:
        return JobOutcome.fail(f"No handler is registered for job kind '{job.kind}'.")
    ctx = JobContext(info=job, worker_id=WORKER_ID, _progress=dict(job.progress))
    try:
        return await handler_fn(job, ctx)
    except ProviderUnavailable as exc:
        delay = _backoff(job.attempts)
        log.warning("job %s (%s) waiting for the model endpoint: %s; retry in %.0fs", job.id, job.kind, exc, delay)
        return JobOutcome.wait(delay, f"The AI provider is unavailable ({exc}). Retrying automatically.")
    except ProviderConfigError as exc:
        log.error("job %s (%s) failed: configuration problem: %s", job.id, job.kind, exc)
        return JobOutcome.fail(str(exc))
    except Exception as exc:  # noqa: BLE001 - every failure must be recorded, never lost
        log.error("job %s (%s) crashed: %s\n%s", job.id, job.kind, exc, traceback.format_exc())
        return JobOutcome.retry(_backoff(job.attempts), f"{exc.__class__.__name__}: {exc}")


async def _process(job: JobInfo) -> None:
    outcome = await run_job(job)
    try:
        await _finish(job, outcome)
    except Exception:  # pragma: no cover - logged; stale-lock recovery will requeue the job
        log.exception("could not record the outcome of job %s", job.id)


async def run_pending_jobs(limit: int = 100) -> int:
    """Run queued jobs to completion in the current task (used by tests and the CLI)."""
    _load_handlers()
    processed = 0
    while processed < limit:
        job = await _claim()
        if job is None:
            break
        await _process(job)
        processed += 1
    return processed


async def _loop() -> None:
    assert _stop is not None
    _load_handlers()
    log.info("worker %s started (handlers: %s)", WORKER_ID, ", ".join(sorted(HANDLERS)) or "none")
    while not _stop.is_set():
        try:
            if len(_running) < MAX_CONCURRENT_JOBS:
                job = await _claim()
                if job is not None:
                    task = asyncio.create_task(_process(job), name=f"job-{job.kind}-{job.id}")
                    _running.add(task)
                    task.add_done_callback(_running.discard)
                    continue
        except Exception:  # pragma: no cover - database hiccup; keep the loop alive
            log.exception("worker loop error")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(_stop.wait(), timeout=settings.worker_poll_interval_s)


async def start_worker() -> None:
    global _task, _stop
    if _task is not None and not _task.done():
        return
    _stop = asyncio.Event()
    _task = asyncio.create_task(_loop(), name="pitchfund-worker")


async def stop_worker() -> None:
    global _task
    if _stop is not None:
        _stop.set()
    if _task is not None:
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await asyncio.wait_for(_task, timeout=10)
    if _running:
        await asyncio.wait(_running, timeout=20)
    _task = None
