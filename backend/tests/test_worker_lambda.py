"""The worker as its own process, its clean-up, and the AWS Lambda entry points.

  heartbeat     python -m app.worker touches WORKER_HEARTBEAT_FILE (Docker's health check)
  maintenance   expired operational records are purged (outbox, rate limits, sessions, jobs)
  JOB_DISPATCH  =sqs sends a job id to SQS only after its transaction commits
  Lambda        sqs_handler runs the named jobs through the normal runner;
                scheduled_handler runs the clean-up; migrate_handler upgrades the schema

AWS is never called: a fake SQS client records what would have been sent."""

from __future__ import annotations

import asyncio
import json
import logging.config
import uuid
from pathlib import Path
from typing import Any

import pytest

from app import lambda_handlers
from app.config import settings
from app.db.enums import JobKind
from app.db.session import SecurityContext, tenant_session
from app.worker import dispatch, process, runner
from app.worker.maintenance import RECORD_RETENTION_DAYS, run_maintenance
from app.worker.queue import HANDLERS, JobOutcome, enqueue

QUEUE_URL = "https://sqs.ap-southeast-1.amazonaws.com/123456789012/pitchfund-jobs"
KIND = JobKind.PURGE_RETENTION.value  # its handler is replaced by a recording fake below


class FakeSQS:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    def send_message(self, **message: Any) -> dict[str, Any]:
        self.sent.append(message)
        return {"MessageId": str(uuid.uuid4())}

    def job_ids(self) -> list[str]:
        return [json.loads(m["MessageBody"])["job_id"] for m in self.sent]


@pytest.fixture
def sqs(monkeypatch) -> FakeSQS:
    fake = FakeSQS()
    monkeypatch.setattr(settings, "job_dispatch", "sqs")
    monkeypatch.setattr(settings, "sqs_queue_url", QUEUE_URL)
    monkeypatch.setattr(dispatch, "_client", fake)
    return fake


@pytest.fixture
def no_lambda_logging(monkeypatch) -> None:
    monkeypatch.setattr(lambda_handlers, "setup_logging", lambda: None)


class Recorder:
    """A job handler that records the jobs it ran and returns the queued outcomes (done
    when none is queued)."""

    def __init__(self) -> None:
        self.ran: list[uuid.UUID] = []
        self.outcomes: list[JobOutcome] = []

    async def __call__(self, job: Any, ctx: Any) -> JobOutcome:
        self.ran.append(job.id)
        return self.outcomes.pop(0) if self.outcomes else JobOutcome.done()


@pytest.fixture
def recorder(monkeypatch) -> Recorder:
    """Replace the handler of KIND (after the real handlers are registered)."""
    runner._load_handlers()
    fake = Recorder()
    monkeypatch.setitem(HANDLERS, KIND, fake)
    return fake


async def queue_job(owner_db, *, run_after: str = "now()") -> uuid.UUID:
    return await owner_db.fetchval(
        f"INSERT INTO jobs (kind, payload, status, run_after) VALUES ($1, '{{}}'::jsonb, 'queued', {run_after}) RETURNING id",
        KIND,
    )


# =============================================================================
# Heartbeat and the worker loop
# =============================================================================
def test_the_heartbeat_file_is_written_or_the_failure_reported(tmp_path):
    target = tmp_path / "run" / "pf-worker-alive"
    assert process.touch_heartbeat(str(target)) is True
    assert target.read_text(encoding="utf-8") == runner.WORKER_ID
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("x", encoding="utf-8")
    assert process.touch_heartbeat(str(blocker / "alive")) is False  # logged, never raised


async def test_the_worker_process_beats_and_stops_cleanly(tmp_path, monkeypatch):
    heartbeat = tmp_path / "alive"
    monkeypatch.setattr(settings, "worker_heartbeat_file", str(heartbeat))
    stop = asyncio.Event()
    worker = asyncio.create_task(process.run(stop, warm_up=False))
    for _ in range(100):
        if heartbeat.exists():
            break
        await asyncio.sleep(0.05)
    assert heartbeat.exists(), "the worker never wrote its heartbeat"
    stop.set()
    await asyncio.wait_for(worker, timeout=20)


# =============================================================================
# Maintenance
# =============================================================================
async def test_maintenance_purges_only_expired_operational_records(factory, owner_db):
    old = f"now() - interval '{RECORD_RETENTION_DAYS + 5} days'"
    await owner_db.execute(
        "INSERT INTO rate_limit_hits (limiter, key_hash, hit_at, expires_at) VALUES "
        "('login', 'a', now() - interval '2 hours', now() - interval '1 hour'), ('login', 'b', now(), now() + interval '1 hour')"
    )
    user = await factory.user("student")
    await owner_db.execute(
        f"INSERT INTO auth_sessions (user_id, token_hash, expires_at) VALUES ($1, 'old', {old}), ($1, 'live', now() + interval '1 day')",
        user["id"],
    )
    await owner_db.execute(
        f"INSERT INTO jobs (kind, status, finished_at) VALUES ($1, 'done', {old}), ($1, 'done', now())", KIND
    )

    report = await run_maintenance()

    assert (report["rate_limit_hits"], report["auth_sessions"], report["jobs"]) == (1, 1, 1)
    assert await owner_db.fetchval("SELECT key_hash FROM rate_limit_hits") == "b"
    assert await owner_db.fetchval("SELECT token_hash FROM auth_sessions") == "live"
    assert await owner_db.fetchval("SELECT count(*) FROM jobs") == 1


# =============================================================================
# JOB_DISPATCH=sqs
# =============================================================================
async def test_a_job_goes_to_sqs_only_after_its_transaction_commits(sqs):
    async with tenant_session(SecurityContext.system(())) as session:
        job = await enqueue(session, KIND, {}, delay_s=30)
        assert sqs.sent == []  # not before the commit: the worker would not find the job
    assert sqs.job_ids() == [str(job.id)]
    assert sqs.sent[0]["QueueUrl"] == QUEUE_URL and sqs.sent[0]["DelaySeconds"] == 30

    with pytest.raises(RuntimeError):
        async with tenant_session(SecurityContext.system(())) as session:
            await enqueue(session, KIND, {})
            raise RuntimeError("the request failed")
    assert len(sqs.sent) == 1  # a rolled-back job is never sent


async def test_database_dispatch_sends_nothing(monkeypatch):
    fake = FakeSQS()
    monkeypatch.setattr(dispatch, "_client", fake)
    assert settings.job_dispatch == "database"
    async with tenant_session(SecurityContext.system(())) as session:
        await enqueue(session, KIND, {})
    assert fake.sent == []


def test_the_sqs_client_uses_the_region_of_the_queue(monkeypatch):
    import boto3

    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(boto3, "client", lambda service, **options: calls.append({"service": service, **options}) or "c")
    monkeypatch.setattr(settings, "sqs_queue_url", QUEUE_URL)
    monkeypatch.setattr(dispatch, "_client", None)
    assert dispatch.sqs_client() == "c"
    assert calls == [{"service": "sqs", "region_name": "ap-southeast-1"}]
    monkeypatch.setattr(dispatch, "_client", None)


def test_a_failed_send_never_raises(monkeypatch, caplog):
    class Down:
        def send_message(self, **_message: Any) -> None:
            raise ConnectionError("SQS unreachable")

    monkeypatch.setattr(settings, "sqs_queue_url", QUEUE_URL)
    monkeypatch.setattr(dispatch, "_client", Down())
    with caplog.at_level(logging.ERROR, logger="pitchfund.worker.dispatch"):
        assert dispatch.send_jobs([uuid.uuid4()], delay_s=5000) == 0
    assert "could not send job" in caplog.text
    monkeypatch.setattr(settings, "sqs_queue_url", None)
    assert dispatch.send_jobs([uuid.uuid4()]) == 0  # no queue configured: logged, not raised


# =============================================================================
# Lambda handlers
# =============================================================================
async def test_sqs_handler_runs_each_named_job_once(owner_db, recorder, no_lambda_logging):
    job_id = await queue_job(owner_db)
    later = await queue_job(owner_db, run_after="now() + interval '1 hour'")
    event = {"Records": [
        {"body": json.dumps({"job_id": str(job_id)})},
        {"body": json.dumps({"job_id": str(later)})},  # not due yet: left for later
        {"body": "not json"},
    ]}

    result = await asyncio.to_thread(lambda_handlers.sqs_handler, event, None)

    assert result == {"batchItemFailures": [], "jobs": 2, "ran": 1}
    assert recorder.ran == [job_id]
    assert await owner_db.fetchval("SELECT status FROM jobs WHERE id = $1", job_id) == "done"
    assert await owner_db.fetchval("SELECT status FROM jobs WHERE id = $1", later) == "queued"
    again = await asyncio.to_thread(lambda_handlers.sqs_handler, {"Records": [{"body": json.dumps({"job_id": str(job_id)})}]})
    assert again["ran"] == 0 and recorder.ran == [job_id]  # a duplicate message changes nothing


async def test_a_waiting_job_goes_back_to_sqs_with_its_delay(owner_db, recorder, sqs, no_lambda_logging):
    recorder.outcomes.append(JobOutcome.wait(60, "provider busy"))
    job_id = await queue_job(owner_db)
    result = await asyncio.to_thread(lambda_handlers.sqs_handler, {"Records": [{"body": json.dumps({"job_id": str(job_id)})}]})
    assert result["ran"] == 1
    assert await owner_db.fetchval("SELECT status FROM jobs WHERE id = $1", job_id) == "waiting"
    assert sqs.job_ids() == [str(job_id)] and sqs.sent[0]["DelaySeconds"] == 60


async def test_scheduled_handler_cleans_up_and_resends_due_jobs(owner_db, sqs, no_lambda_logging):
    due = await queue_job(owner_db)
    await queue_job(owner_db, run_after="now() + interval '1 hour'")
    result = await asyncio.to_thread(lambda_handlers.scheduled_handler, {}, None)
    assert result["status"] == "ok" and result["report"]["sqs_resent"] == 1
    assert sqs.job_ids() == [str(due)]


def test_migrate_handler_upgrades_to_head(monkeypatch, no_lambda_logging):
    # alembic's env.py would reconfigure logging for the rest of the test run.
    monkeypatch.setattr(logging.config, "fileConfig", lambda *_args, **_kwargs: None)
    assert lambda_handlers.migrate_handler({}, None) == {"status": "ok"}
    assert Path(lambda_handlers.BACKEND_DIR / "alembic.ini").exists()
