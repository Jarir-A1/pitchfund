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
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import JobStatus
from app.db.models import Job
from app.db.session import SecurityContext, tenant_session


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
    def wait(delay_s: float, message: str) -> JobOutcome:
        return JobOutcome("waiting", delay_s, message)

    @staticmethod
    def fail(message: str) -> JobOutcome:
        return JobOutcome("failed", 0, message)


@dataclass
class JobContext:
    info: JobInfo
    worker_id: str
    _progress: dict[str, Any] = field(default_factory=dict)

    async def report_progress(self, **values: Any) -> None:
        """Persist progress so the UI (and a resumed job) can see it."""
        self._progress.update(values)
        async with tenant_session(SecurityContext.system(())) as session:
            await session.execute(
                text("UPDATE jobs SET progress = CAST(:p AS jsonb), updated_at = now() WHERE id = :id"),
                {"p": _json(self._progress), "id": self.info.id},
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
    """Make waiting jobs eligible immediately (the 'Retry now' button)."""
    result = await session.execute(
        text(
            "UPDATE jobs SET run_after = now(), status = 'queued', updated_at = now() "
            "WHERE kind = :k AND status IN ('queued', 'waiting', 'failed') AND payload ->> :pk = :pv"
        ),
        {"k": str(kind), "pk": payload_key, "pv": payload_value},
    )
    return result.rowcount or 0


async def queue_counts(session: AsyncSession) -> dict[str, int]:
    rows = (await session.execute(text("SELECT status, count(*) AS n FROM jobs GROUP BY status"))).all()
    return {r.status: int(r.n) for r in rows}
