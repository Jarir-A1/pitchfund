"""The job queue itself (app.worker.runner / queue): heartbeat, fencing, waits that do not
use attempts, the wait budget, failure hooks, shutdown and 'Retry now' (NFR14).

Test handlers are registered for made-up job kinds, so these tests do not depend on any
real handler."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from app.ai.base import ProviderUnavailable
from app.config import settings
from app.db.session import SecurityContext, tenant_session
from app.worker import runner
from app.worker.queue import FAILURE_HOOKS, HANDLERS, JobContext, JobInfo, JobOutcome, wake_jobs
from app.worker.runner import WORKER_ID, requeue_own_jobs, run_pending_jobs


async def add_job(db: Any, kind: str, **columns: Any) -> Any:
    names = ["kind", *columns]
    values = [kind, *columns.values()]
    placeholders = ", ".join(f"${i + 1}" for i in range(len(values)))
    return await db.fetchval(f"INSERT INTO jobs ({', '.join(names)}) VALUES ({placeholders}) RETURNING id", *values)


async def job(db: Any, job_id: Any) -> Any:
    return await db.fetchrow("SELECT * FROM jobs WHERE id = $1", job_id)


async def test_heartbeat_keeps_a_long_job_locked(owner_db, monkeypatch):
    monkeypatch.setattr(settings, "worker_heartbeat_s", 0.1)
    seen: list[tuple[Any, Any]] = []

    async def slow(info: JobInfo, ctx: JobContext) -> JobOutcome:
        first = await owner_db.fetchval("SELECT locked_at FROM jobs WHERE id = $1", info.id)
        await asyncio.sleep(0.6)
        seen.append((first, await owner_db.fetchval("SELECT locked_at FROM jobs WHERE id = $1", info.id)))
        return JobOutcome.done("ok")

    monkeypatch.setitem(HANDLERS, "test_slow", slow)
    job_id = await add_job(owner_db, "test_slow")
    await run_pending_jobs()
    first, later = seen[0]
    assert later > first  # refreshed while the job ran, so it never looks stale
    row = await job(owner_db, job_id)
    assert row["status"] == "done" and row["locked_by"] is None


async def test_a_worker_that_lost_its_lock_writes_no_outcome(owner_db, monkeypatch):
    hooks: list[str] = []

    async def taken_over(info: JobInfo, ctx: JobContext) -> JobOutcome:
        await owner_db.execute("UPDATE jobs SET locked_by = 'other-worker' WHERE id = $1", info.id)
        return JobOutcome.fail("this outcome belongs to nobody")

    async def hook(info: JobInfo, message: str) -> None:
        hooks.append(message)

    monkeypatch.setitem(HANDLERS, "test_lost", taken_over)
    monkeypatch.setitem(FAILURE_HOOKS, "test_lost", hook)
    job_id = await add_job(owner_db, "test_lost")
    await run_pending_jobs()
    row = await job(owner_db, job_id)
    assert row["status"] == "running" and row["locked_by"] == "other-worker" and row["last_error"] is None
    assert hooks == []


async def test_waits_keep_attempts_and_progress_then_the_budget_fails_the_job(owner_db, monkeypatch):
    hooks: list[str] = []

    async def unavailable(info: JobInfo, ctx: JobContext) -> JobOutcome:
        await ctx.report_progress(step=3)
        raise ProviderUnavailable("rate limited", retry_after=7)

    async def hook(info: JobInfo, message: str) -> None:
        hooks.append(message)

    monkeypatch.setitem(HANDLERS, "test_wait", unavailable)
    monkeypatch.setitem(FAILURE_HOOKS, "test_wait", hook)
    job_id = await add_job(owner_db, "test_wait", max_attempts=1)
    for expected_waits in (1, 2, 3):
        await run_pending_jobs()
        row = await job(owner_db, job_id)
        progress = json.loads(row["progress"])
        # A wait is not an attempt: with max_attempts = 1, the old code failed it at once.
        assert row["status"] == "waiting" and row["attempts"] == 0
        assert progress["waits"] == expected_waits and progress["step"] == 3 and progress["waiting_since"]
        assert 3 < (row["run_after"] - datetime.now(UTC)).total_seconds() <= 7.5
        await owner_db.execute("UPDATE jobs SET run_after = now() WHERE id = $1", job_id)

    since = (datetime.now(UTC) - timedelta(hours=settings.ai_wait_budget_hours + 1)).isoformat()
    await owner_db.execute(
        "UPDATE jobs SET progress = jsonb_set(progress, '{waiting_since}', to_jsonb($2::text)) WHERE id = $1", job_id, since
    )
    await run_pending_jobs()
    row = await job(owner_db, job_id)
    assert row["status"] == "failed" and "Stopped after waiting" in row["last_error"]
    assert len(hooks) == 1 and "rate limited" in hooks[0]


async def test_wake_jobs_starts_a_failed_job_afresh(owner_db):
    progress = json.dumps({"waiting_since": datetime.now(UTC).isoformat(), "waits": 4, "completed": 3})
    job_id = await add_job(
        owner_db, "judge_run", status="failed", attempts=200, payload=json.dumps({"run_id": "r-1"}), progress=progress
    )
    async with tenant_session(SecurityContext.system(())) as session:
        assert await wake_jobs(session, kind="judge_run", payload_key="run_id", payload_value="r-1") == 1
    row = await job(owner_db, job_id)
    assert row["status"] == "queued" and row["attempts"] == 0 and row["finished_at"] is None
    assert json.loads(row["progress"]) == {"completed": 3}


async def test_full_long_job_slots_leave_quick_jobs_a_free_slot(owner_db):
    """Two judging runs in progress: a third waits, but a Coach request is still claimed."""
    older = datetime.now(UTC) - timedelta(minutes=1)
    judge = await add_job(owner_db, "judge_run", run_after=older)
    coach = await add_job(owner_db, "coach_request", run_after=datetime.now(UTC) - timedelta(seconds=1))
    claimed = await runner._claim(skip_kinds=runner.LONG_JOB_KINDS)
    assert claimed is not None and claimed.id == coach  # the older judging run was passed over
    assert (await job(owner_db, judge))["status"] == "queued"
    assert (await runner._claim())  # with a free long slot the judging run is claimed as usual
    assert (await job(owner_db, judge))["status"] == "running"


async def test_requeue_own_jobs_gives_the_attempt_back(owner_db):
    mine = await add_job(owner_db, "test_requeue", status="running", locked_by=WORKER_ID, attempts=3, locked_at=datetime.now(UTC))
    theirs = await add_job(owner_db, "test_requeue", status="running", locked_by="other", attempts=1, locked_at=datetime.now(UTC))
    assert await requeue_own_jobs() == 1
    row = await job(owner_db, mine)
    assert row["status"] == "queued" and row["attempts"] == 2 and row["locked_by"] is None
    assert (await job(owner_db, theirs))["status"] == "running"


async def test_stop_worker_cancels_and_requeues_a_running_job(owner_db, monkeypatch):
    monkeypatch.setattr(runner, "SHUTDOWN_GRACE_S", 0.2)
    monkeypatch.setattr(settings, "worker_poll_interval_s", 0.05)
    started = asyncio.Event()

    async def endless(info: JobInfo, ctx: JobContext) -> JobOutcome:
        started.set()
        await asyncio.sleep(3600)
        return JobOutcome.done()

    monkeypatch.setitem(HANDLERS, "test_endless", endless)
    job_id = await add_job(owner_db, "test_endless")
    await runner.start_worker()
    try:
        await asyncio.wait_for(started.wait(), timeout=10)
    finally:
        await runner.stop_worker()
    row = await job(owner_db, job_id)
    assert row["status"] == "queued" and row["attempts"] == 0 and row["locked_by"] is None
