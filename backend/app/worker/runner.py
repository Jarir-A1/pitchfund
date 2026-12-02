"""The worker loop: claims jobs with SELECT ... FOR UPDATE SKIP LOCKED and runs handlers.

Runs as its own process (`python -m app.worker`, app/worker/process.py); on AWS Lambda one
job at a time through `run_job_by_id` (app/lambda_handlers.py). Several workers can run at
once: SKIP LOCKED guarantees a job is claimed by one only.

Error policy (NFR14 - degrade safely):
  ProviderUnavailable (rate limit, outage, timeout) -> status 'waiting', retried after the
      delay the provider asked for, else an exponential back-off (30 s doubling to 10 min).
      A wait does NOT use up an attempt; a job that has waited without progress for
      AI_WAIT_BUDGET_HOURS is failed with a clear message (app.worker.queue).
  Handler returned JobOutcome.retry / unexpected exception -> retried with back-off until
      max_attempts, then 'failed' with the error kept for the UI.
  'failed' for good -> the job kind's failure hook cleans up (e.g. a judging run is marked
      failed instead of staying "waiting for the AI provider" for ever).

Locks, heartbeat and fencing
----------------------------
A claimed job carries `locked_by` (this worker) and `locked_at`. While the handler runs, a
heartbeat refreshes locked_at every WORKER_HEARTBEAT_S seconds. A lock older than
WORKER_STALE_LOCK_MINUTES therefore means the worker died, and the job is handed to
another worker. Every write about the job (heartbeat, outcome, progress, and the judge's
score writes) requires `locked_by = <this worker>`: a worker that lost its lock - it was
frozen, or cut off from the database, for longer than the stale limit - finds 0 rows,
stops quietly and leaves the job to its new owner. Without this a long judging run was
claimed twice: duplicate paid model calls and clashing score rows.

Shutdown: stop_worker() lets running jobs finish for a while, then cancels them and puts
this worker's own running jobs straight back in the queue (no attempt is used up), so a
restart resumes them at once instead of after the stale-lock limit.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import socket
import traceback
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from app.ai.base import ProviderConfigError, ProviderUnavailable
from app.config import settings
from app.db.enums import JobKind
from app.db.session import SecurityContext, tenant_session
from app.worker.dispatch import send_jobs, sqs_enabled
from app.worker.queue import (
    FAILURE_HOOKS,
    HANDLERS,
    WAITS,
    JobContext,
    JobInfo,
    JobOutcome,
    wait_budget,
    wait_delay,
    wait_progress,
    wait_state_only,
    waiting_since,
    without_wait_state,
)

log = logging.getLogger("pitchfund.worker")

MAX_CONCURRENT_JOBS = 3
# Judging runs take minutes. They may use at most MAX_LONG_JOBS of the slots, so one slot
# always stays free for the quick jobs someone is waiting for: a Pitch Coach answer, an
# uploaded proposal, an email.
LONG_JOB_KINDS: tuple[str, ...] = (str(JobKind.JUDGE_RUN),)
MAX_LONG_JOBS = 2
WORKER_ID = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
SHUTDOWN_GRACE_S = 20.0  # how long stop_worker() lets running jobs finish before cancelling them

_task: asyncio.Task[None] | None = None
_stop: asyncio.Event | None = None
_running: set[asyncio.Task[None]] = set()
_running_long: set[asyncio.Task[None]] = set()


def _backoff(attempts: int) -> float:
    return float(min(600, 15 * 2 ** max(0, min(attempts - 1, 6))))


def _load_handlers() -> None:
    """Import modules that register handlers (kept lazy to avoid import cycles)."""
    for module in ("app.worker.handlers", "app.worker.email_jobs"):
        with contextlib.suppress(ModuleNotFoundError):
            __import__(module)


async def recover_stale_jobs() -> int:
    """A running job whose lock was not refreshed for the stale limit lost its worker: put
    it back in the queue. Returns how many were recovered."""
    async with tenant_session(SecurityContext.system(())) as session:
        result = await session.execute(
            text(
                "UPDATE jobs SET status = 'queued', locked_at = NULL, locked_by = NULL, updated_at = now() "
                "WHERE status = 'running' AND locked_at < now() - make_interval(mins => :m)"
            ),
            {"m": settings.worker_stale_lock_minutes},
        )
    return int(result.rowcount or 0)


async def _claim(job_id: uuid.UUID | None = None, skip_kinds: tuple[str, ...] = ()) -> JobInfo | None:
    """Claim the next due job, or (job_id given, the SQS path) that job if it is due.
    Jobs of `skip_kinds` are left for later (the long-job slots are full)."""
    await recover_stale_jobs()
    async with tenant_session(SecurityContext.system(())) as session:
        row = (
            await session.execute(
                text(
                    """
                    UPDATE jobs SET status = 'running', locked_at = now(), locked_by = :w,
                                    attempts = attempts + 1, updated_at = now()
                     WHERE id = (SELECT id FROM jobs
                                  WHERE status IN ('queued', 'waiting') AND run_after <= now()
                                    AND (CAST(:job AS uuid) IS NULL OR id = CAST(:job AS uuid))
                                    AND kind <> ALL (CAST(:skip AS varchar[]))
                                  ORDER BY run_after, created_at
                                  FOR UPDATE SKIP LOCKED LIMIT 1)
                    RETURNING id, kind, campaign_id, owner_lecturer_id, payload, attempts, max_attempts, progress
                    """
                ),
                {"w": WORKER_ID, "job": job_id, "skip": list(skip_kinds)},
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
        locked_by=WORKER_ID,
    )


async def _refresh_lock(job: JobInfo) -> bool:
    """One heartbeat: True while this worker still owns the job."""
    async with tenant_session(SecurityContext.system(())) as session:
        result = await session.execute(
            text(
                "UPDATE jobs SET locked_at = now(), updated_at = now() "
                "WHERE id = :id AND locked_by = :w AND status = 'running'"
            ),
            {"id": job.id, "w": job.locked_by or WORKER_ID},
        )
    return bool(result.rowcount)


async def _heartbeat(job: JobInfo, lost: asyncio.Event) -> None:
    """Keep the job's lock fresh while its handler runs; note when it was lost."""
    while True:
        await asyncio.sleep(settings.worker_heartbeat_s)
        try:
            if not await _refresh_lock(job):
                log.warning("job %s (%s): the lock was taken over by another worker", job.id, job.kind)
                lost.set()
                return
        except Exception:  # noqa: BLE001 - a database hiccup must not stop the job; try again next beat
            log.exception("heartbeat of job %s failed", job.id)


async def _finish(job: JobInfo, outcome: JobOutcome) -> bool:
    """Store the outcome. Returns False when this worker no longer owns the job (nothing
    is written then, and no failure hook runs)."""
    status = {"done": "done", "failed": "failed", "waiting": "waiting", "retry": "queued"}[outcome.status]
    message = outcome.message
    now = datetime.now(UTC)
    # A handler may return its whole progress (it then replaces the stored one); otherwise
    # the stored progress is kept - it may hold what JobContext.report_progress wrote while
    # the job ran - and only the wait keys are updated.
    replace = outcome.progress is not None
    progress = dict(outcome.progress or {}) if replace else wait_state_only(job.progress)
    if status == "waiting":
        # Not an attempt (NFR14), but bounded by the wait budget. A handler that returned
        # its own wait state (the judge knows whether it made progress) is trusted.
        if not replace or waiting_since(progress) is None:
            progress = wait_progress(progress, progressed=False, now=now)
        if now - (waiting_since(progress) or now) >= wait_budget():
            status = "failed"
            hours = settings.ai_wait_budget_hours
            message = f"Stopped after waiting {hours:g} hours for the AI provider. Last error: {message}"
    elif status == "queued" and job.attempts >= job.max_attempts:
        status = "failed"
        message = f"Gave up after {job.attempts} attempts. Last error: {message}"
    if status in ("done", "failed"):
        progress = without_wait_state(progress)  # a finished job is not waiting any more
    run_after = now + timedelta(seconds=outcome.delay_s)
    async with tenant_session(SecurityContext.system(())) as session:
        result = await session.execute(
            text(
                """
                UPDATE jobs SET status = CAST(:s AS varchar), run_after = :ra, locked_at = NULL, locked_by = NULL,
                       attempts = CASE WHEN CAST(:waiting AS boolean) THEN GREATEST(attempts - 1, 0) ELSE attempts END,
                       last_error = :err, updated_at = now(),
                       finished_at = CASE WHEN CAST(:s AS varchar) IN ('done', 'failed') THEN now() ELSE NULL END,
                       progress = CASE WHEN CAST(:replace AS boolean) THEN CAST(:p AS jsonb)
                                       ELSE (progress - 'waiting_since' - 'waits') || CAST(:p AS jsonb) END
                 WHERE id = :id AND locked_by = :w AND status = 'running'
                """
            ),
            {
                "s": status,
                "ra": run_after,
                "waiting": status == "waiting",
                "err": message if outcome.status != "done" else None,
                "replace": replace,
                "p": json.dumps(progress if replace else wait_state_only(progress), default=str),
                "id": job.id,
                "w": job.locked_by or WORKER_ID,
            },
        )
    if not result.rowcount:
        log.warning("job %s (%s): outcome '%s' not stored, the lock was lost", job.id, job.kind, status)
        return False
    if status in ("queued", "waiting") and sqs_enabled():
        # No worker polls on Lambda: the retry goes back to SQS with its delay (waits longer
        # than SQS allows are sent again by the scheduled handler when they are due).
        send_jobs([job.id], delay_s=outcome.delay_s)
    if status == "failed" and job.kind in FAILURE_HOOKS:
        # Let the owner of the job kind clean up (e.g. mark a proposal 'failed' instead of
        # leaving it 'processing' for ever, or a judging run 'failed' instead of 'waiting').
        try:
            await FAILURE_HOOKS[job.kind](job, message or "failed")
        except Exception:  # pragma: no cover - logged, never fatal
            log.exception("failure hook for job %s raised", job.id)
    return True


async def run_job(job: JobInfo) -> JobOutcome:
    """Execute one claimed job and translate failures into outcomes."""
    handler_fn = HANDLERS.get(job.kind)
    if handler_fn is None:
        return JobOutcome.fail(f"No handler is registered for job kind '{job.kind}'.")
    ctx = JobContext(info=job, worker_id=job.locked_by or WORKER_ID, _progress=dict(job.progress))
    try:
        return await handler_fn(job, ctx)
    except ProviderUnavailable as exc:
        delay = wait_delay(exc.retry_after, int(job.progress.get(WAITS) or 0))
        log.warning("job %s (%s) waiting for the model endpoint: %s; retry in %.0fs", job.id, job.kind, exc, delay)
        return JobOutcome.wait(delay, f"The AI provider is unavailable ({exc}). Retrying automatically.")
    except ProviderConfigError as exc:
        log.error("job %s (%s) failed: configuration problem: %s", job.id, job.kind, exc)
        return JobOutcome.fail(str(exc))
    except Exception as exc:  # noqa: BLE001 - every failure must be recorded, never lost
        log.error("job %s (%s) crashed: %s\n%s", job.id, job.kind, exc, traceback.format_exc())
        return JobOutcome.retry(_backoff(job.attempts), f"{exc.__class__.__name__}: {exc}")


async def _process(job: JobInfo) -> None:
    lost = asyncio.Event()
    heartbeat = asyncio.create_task(_heartbeat(job, lost), name=f"heartbeat-{job.id}")
    try:
        outcome = await run_job(job)
    finally:
        heartbeat.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await heartbeat
    if lost.is_set():
        return  # another worker owns the job now; its outcome is not ours to write
    try:
        await _finish(job, outcome)
    except Exception:  # pragma: no cover - logged; stale-lock recovery will requeue the job
        log.exception("could not record the outcome of job %s", job.id)


async def run_job_by_id(job_id: uuid.UUID) -> bool:
    """Run one job if it is due and nobody else runs it (the SQS / Lambda path). Returns
    False when there was nothing to do (already done, running elsewhere or not due yet)."""
    _load_handlers()
    job = await _claim(job_id)
    if job is None:
        return False
    await _process(job)
    return True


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
                job = await _claim(skip_kinds=LONG_JOB_KINDS if len(_running_long) >= MAX_LONG_JOBS else ())
                if job is not None:
                    task = asyncio.create_task(_process(job), name=f"job-{job.kind}-{job.id}")
                    _running.add(task)
                    task.add_done_callback(_running.discard)
                    if job.kind in LONG_JOB_KINDS:
                        _running_long.add(task)
                        task.add_done_callback(_running_long.discard)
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


async def requeue_own_jobs(worker_id: str = WORKER_ID) -> int:
    """Put this worker's running jobs back in the queue at once. The interruption was not
    the job's fault, so the claim's attempt is given back."""
    async with tenant_session(SecurityContext.system(())) as session:
        result = await session.execute(
            text(
                "UPDATE jobs SET status = 'queued', locked_at = NULL, locked_by = NULL, run_after = now(), "
                "attempts = GREATEST(attempts - 1, 0), updated_at = now() "
                "WHERE status = 'running' AND locked_by = :w"
            ),
            {"w": worker_id},
        )
    return int(result.rowcount or 0)


async def stop_worker() -> None:
    global _task
    if _stop is not None:
        _stop.set()
    if _task is not None:
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await asyncio.wait_for(_task, timeout=10)
    if _running:
        _, pending = await asyncio.wait(_running, timeout=SHUTDOWN_GRACE_S)
        for task in pending:
            task.cancel()  # stored work is kept: every handler is resumable
        if pending:
            await asyncio.wait(pending, timeout=5)
    try:
        requeued = await requeue_own_jobs()
    except Exception:  # pragma: no cover - the stale-lock recovery requeues them later
        log.exception("could not requeue this worker's running jobs")
    else:
        if requeued:
            log.info("worker %s stopped; %s running job(s) put back in the queue", WORKER_ID, requeued)
    _task = None


__all__ = [
    "WORKER_ID", "recover_stale_jobs", "requeue_own_jobs", "run_job", "run_job_by_id", "run_pending_jobs",
    "start_worker", "stop_worker",
]
