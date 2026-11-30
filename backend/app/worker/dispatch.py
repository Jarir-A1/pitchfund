"""How a queued job reaches a worker (setting JOB_DISPATCH).

    database  (default) the worker process polls the jobs table (SELECT ... FOR UPDATE SKIP
              LOCKED). Nothing to send.
    sqs       on AWS Lambda there is no process that polls. After the transaction that
              queued a job COMMITS, its id is sent to the SQS queue SQS_QUEUE_URL; each
              message starts the worker Lambda (app/lambda_handlers.sqs_handler), which runs
              that job through the same runner. The jobs table stays the source of truth:
              a message for a job that is already done (or not due yet) is simply ignored,
              and the scheduled handler re-sends jobs that are due but were never picked up.

Why after commit: a worker that receives the id before the commit would not find the job.
A failed send is logged and never breaks the request; the scheduled handler sends the job
later.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings

log = logging.getLogger("pitchfund.worker.dispatch")

SQS_MAX_DELAY_S = 900  # SQS DelaySeconds limit; longer waits are re-sent by the scheduler
_PENDING = "pf_pending_dispatch"
_client: Any = None


def sqs_enabled() -> bool:
    return settings.job_dispatch == "sqs"


def sqs_client() -> Any:
    """The boto3 SQS client (created on first use; boto3 comes with the `s3` extra). Its
    region is the one in the queue URL (https://sqs.<region>.amazonaws.com/...)."""
    global _client
    if _client is None:
        import boto3

        url = settings.sqs_queue_url or ""
        host = url.split("://", 1)[-1].split("/", 1)[0]
        region = host.split(".")[1] if host.startswith("sqs.") else None
        _client = boto3.client("sqs", region_name=region)
    return _client


def send_jobs(job_ids: Iterable[uuid.UUID | str], *, delay_s: float = 0) -> int:
    """Send one SQS message per job id. Returns how many were sent; never raises."""
    if not settings.sqs_queue_url:
        log.error("JOB_DISPATCH=sqs but SQS_QUEUE_URL is not set: the jobs wait for the scheduled handler")
        return 0
    sent = 0
    delay = max(0, min(int(delay_s), SQS_MAX_DELAY_S))
    for job_id in job_ids:
        try:
            sqs_client().send_message(
                QueueUrl=settings.sqs_queue_url, MessageBody=json.dumps({"job_id": str(job_id)}), DelaySeconds=delay
            )
            sent += 1
        except Exception:  # noqa: BLE001 - the scheduled handler re-sends due jobs
            log.exception("could not send job %s to SQS", job_id)
    return sent


def _send_pending(session: Any) -> None:
    for job_id, delay_s in session.info.pop(_PENDING, []):
        send_jobs([job_id], delay_s=delay_s)


def _forget_pending(session: Any) -> None:
    session.info.pop(_PENDING, None)


def dispatch_after_commit(session: AsyncSession, job_id: uuid.UUID, *, delay_s: float = 0) -> None:
    """With JOB_DISPATCH=sqs, send `job_id` once this session's transaction commits (and
    never if it rolls back). Does nothing with JOB_DISPATCH=database."""
    if not sqs_enabled():
        return
    sync_session = session.sync_session
    pending = sync_session.info.setdefault(_PENDING, [])
    if not pending:
        event.listen(sync_session, "after_commit", _send_pending, once=True)
        event.listen(sync_session, "after_rollback", _forget_pending, once=True)
    pending.append((job_id, delay_s))
