"""Durable job queue on PostgreSQL (no Redis or Celery needed).

Why a database queue: the AI Judge runs for minutes and the model endpoint may be down
or rate-limited. NFR14 asks the platform to "degrade safely ... queueing rather than
failing a campaign". Jobs live in the `jobs` table, so they survive restarts, and a job
waiting for a model endpoint is simply rescheduled with `run_after` in the future.

Producers:
    job = await enqueue(session, JobKind.JUDGE_RUN, {"run_id": str(run.id)},
                        campaign_id=campaign.id, owner_lecturer_id=campaign.owner_lecturer_id)

Consumers register a handler:
    @handler(JobKind.JUDGE_RUN)
    async def run_judge(job: JobInfo, ctx: JobContext) -> JobOutcome:
        ...
        return JobOutcome.done()            # finished
        return JobOutcome.wait(60, "...")   # provider unavailable: try again in 60 s
        return JobOutcome.retry(10, "...")  # transient error: retry soon
        return JobOutcome.fail("...")       # permanent failure

Handlers must be IDEMPOTENT and RESUMABLE: a job may be picked up again after a crash or
a wait, so skip work that is already stored (e.g. scores already written for a run).

Waiting is not failing (NFR14)
------------------------------
`attempts` counts tries that crashed or asked for a retry; max_attempts stops a job that
keeps failing. A WAIT for an unavailable provider is not such a try, so it does not use up
an attempt. Instead a job stops waiting once it has waited without progress for
settings.ai_wait_budget_hours: jobs.progress keeps "waiting_since" (the first wait since
the job last made progress) and "waits" (how many waits in a row, for the back-off). Both
are cleared when the job makes progress, and by 'Retry now' (`wake_jobs`).

Every write a worker makes to its job row names the worker (`locked_by = :me`): a worker
that lost its lock (another worker took the job over as stale) writes nothing.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.enums import JobStatus
from app.db.models import Job
from app.db.session import SecurityContext, tenant_session
from app.worker.dispatch import dispatch_after_commit

# jobs.progress keys of the wait bookkeeping (see "Waiting is not failing" above).
WAITING_SINCE = "waiting_since"
WAITS = "waits"
MIN_WAIT_S = 5.0          # never retry a provider sooner than this ...
MAX_WAIT_S = 3600.0       # ... nor wait longer than an hour between two tries


@dataclass(frozen=True)
class JobInfo:
    id: uuid.UUID
    kind: str
    campaign_id: uuid.UUID | None
    owner_lecturer_id: uuid.UUID | None
    payload: dict[str, Any]
    attempts: int
    max_attempts: int
    progress: dict[str, Any]
    locked_by: str | None = None  # the worker that claimed the job: every write is fenced by it

    def system_context(self) -> SecurityContext:
        """Security context for the job's work: staff rights limited to its tenant."""
        tenants = (self.owner_lecturer_id,) if self.owner_lecturer_id else ()
        return SecurityContext.system(tenants)


@dataclass
class JobOutcome:
    status: str  # done | retry | waiting | failed
    delay_s: float = 0.0
    message: str | None = None
    progress: dict[str, Any] | None = None

    @staticmethod
    def done(message: str | None = None, progress: dict[str, Any] | None = None) -> JobOutcome:
        return JobOutcome("done", 0, message, progress)

    @staticmethod
    def retry(delay_s: float, message: str) -> JobOutcome:
        return JobOutcome("retry", delay_s, message)

    @staticmethod
    def wait(delay_s: float, message: str, progress: dict[str, Any] | None = None) -> JobOutcome:
        return JobOutcome("waiting", delay_s, message, progress)

    @staticmethod
    def fail(message: str) -> JobOutcome:
        return JobOutcome("failed", 0, message)


# --------------------------------------------------------------------------- wait bookkeeping
def waiting_since(progress: dict[str, Any] | None) -> datetime | None:
    """When the current run of waits began (None when the job is not waiting)."""
    value = (progress or {}).get(WAITING_SINCE)
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def wait_budget() -> timedelta:
    return timedelta(hours=settings.ai_wait_budget_hours)


def wait_delay(retry_after: float | None, waits: int) -> float:
    """Seconds until the next try: what the provider asked for (bounded to 5 s - 1 h), else
    an exponential back-off 30 s, 1, 2, 4, 8 min, capped at 10 min. `waits` counts the waits
    since the job last made progress, so the back-off starts again after progress."""
    if retry_after is not None:
        return float(min(MAX_WAIT_S, max(MIN_WAIT_S, retry_after)))
    return float(min(600, 30 * 2 ** min(max(waits, 0), 4)))


def wait_progress(previous: dict[str, Any] | None, *, progressed: bool, now: datetime | None = None) -> dict[str, Any]:
    """The progress dict to store with a 'waiting' outcome: WAITING_SINCE kept from earlier
    waits (or now, the first wait or the first wait after progress), WAITS increased."""
    now = now or datetime.now(UTC)
    progress = dict(previous or {})
    since = None if progressed else waiting_since(progress)
    waits = 0 if progressed else int(progress.get(WAITS) or 0)
    progress[WAITING_SINCE] = (since or now).isoformat()
    progress[WAITS] = waits + 1
    return progress


def without_wait_state(progress: dict[str, Any] | None) -> dict[str, Any]:
    return {k: v for k, v in (progress or {}).items() if k not in (WAITING_SINCE, WAITS)}


def wait_state_only(progress: dict[str, Any] | None) -> dict[str, Any]:
    return {k: v for k, v in (progress or {}).items() if k in (WAITING_SINCE, WAITS)}


@dataclass
class JobContext:
    info: JobInfo
    worker_id: str
    _progress: dict[str, Any] = field(default_factory=dict)

    async def report_progress(self, **values: Any) -> None:
        """Persist progress so the UI (and a resumed job) can see it. Fenced: nothing is
        written once another worker has taken the job over."""
        self._progress.update(values)
        async with tenant_session(SecurityContext.system(())) as session:
            await session.execute(
                text(
                    "UPDATE jobs SET progress = CAST(:p AS jsonb), updated_at = now() "
                    "WHERE id = :id AND locked_by = :w AND status = 'running'"
                ),
                {"p": _json(self._progress), "id": self.info.id, "w": self.worker_id},
            )


Handler = Callable[[JobInfo, JobContext], Awaitable[JobOutcome]]
HANDLERS: dict[str, Handler] = {}
FailureHook = Callable[[JobInfo, str], Awaitable[None]]
# Called once when a job has finally failed (after its last attempt).
FAILURE_HOOKS: dict[str, FailureHook] = {}


def on_failure(kind: str) -> Callable[[FailureHook], FailureHook]:
    def register(fn: FailureHook) -> FailureHook:
        FAILURE_HOOKS[str(kind)] = fn
        return fn

    return register


def handler(kind: str) -> Callable[[Handler], Handler]:
    def register(fn: Handler) -> Handler:
        HANDLERS[str(kind)] = fn
        return fn

    return register


def _json(value: Any) -> str:
    import json

    return json.dumps(value, default=str)


async def enqueue(
    session: AsyncSession,
    kind: str,
    payload: dict[str, Any],
    *,
    campaign_id: uuid.UUID | None = None,
    owner_lecturer_id: uuid.UUID | None = None,
    delay_s: float = 0,
    max_attempts: int = 200,
) -> Job:
    job = Job(
        kind=str(kind),
        payload={k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in payload.items()},
        campaign_id=campaign_id,
        owner_lecturer_id=owner_lecturer_id,
        status=JobStatus.QUEUED.value,
        run_after=datetime.now(UTC) + timedelta(seconds=delay_s),
        max_attempts=max_attempts,
    )
    session.add(job)
    await session.flush()
    # JOB_DISPATCH=sqs: the job id also goes to SQS once this transaction commits.
    dispatch_after_commit(session, job.id, delay_s=delay_s)
    return job


async def cancel_jobs(session: AsyncSession, *, kind: str, payload_key: str, payload_value: str) -> int:
    result = await session.execute(
        text(
            "UPDATE jobs SET status = 'cancelled', finished_at = now(), updated_at = now() "
            "WHERE kind = :k AND status IN ('queued', 'waiting') AND payload ->> :pk = :pv"
        ),
        {"k": str(kind), "pk": payload_key, "pv": payload_value},
    )
    return result.rowcount or 0


async def wake_jobs(session: AsyncSession, *, kind: str, payload_key: str, payload_value: str) -> int:
    """Make waiting or failed jobs eligible immediately (the 'Retry now' button).

    A person asked for a fresh try, so the job starts over: attempts back to 0 and the
    wait budget (WAITING_SINCE, WAITS) cleared."""
    result = await session.execute(
        text(
            "UPDATE jobs SET run_after = now(), status = 'queued', attempts = 0, finished_at = NULL, "
            "locked_at = NULL, locked_by = NULL, updated_at = now(), "
            "progress = progress - CAST(:since AS text) - CAST(:waits AS text) "
            "WHERE kind = :k AND status IN ('queued', 'waiting', 'failed') AND payload ->> :pk = :pv "
            "RETURNING id"
        ),
        {"k": str(kind), "pk": payload_key, "pv": payload_value, "since": WAITING_SINCE, "waits": WAITS},
    )
    woken = list(result.scalars())
    for job_id in woken:
        dispatch_after_commit(session, job_id)
    return len(woken)


async def queue_counts(session: AsyncSession) -> dict[str, int]:
    rows = (await session.execute(text("SELECT status, count(*) AS n FROM jobs GROUP BY status"))).all()
    return {r.status: int(r.n) for r in rows}
