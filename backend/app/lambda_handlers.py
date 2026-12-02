"""Entry points for AWS Lambda (the same container image; not deployed in this project).

    API          the AWS Lambda Web Adapter starts gunicorn ("app:create_app()") - no code here
    sqs_handler  the worker: each SQS message names one job (JOB_DISPATCH=sqs sends them after
                 commit, app/worker/dispatch.py); the job runs through the same runner as on
                 EC2, so retries, waits, locks and failure hooks behave identically
    migrate_handler    `alembic upgrade head`, as a one-off call before a release
    scheduled_handler  the worker's periodic clean-up (EventBridge schedule): email outbox,
                       expired records, stale jobs, and due jobs sent to SQS again

Every invocation runs its own event loop (asyncio.run), and the database engine uses
NullPool (app/db/session.py), so no connection is kept between invocations.

Still to do when the project moves to Lambda (the "certain changes"; see the deployment
guide, section 5.3): the API function can use this image as it is (the Web Adapter starts
gunicorn). The three functions below need the AWS Lambda runtime interface client
(`awslambdaric`, command `python -m awslambdaric app.lambda_handlers.sqs_handler`) in an
image WITHOUT the Web Adapter (a second Dockerfile target that skips the
/opt/extensions/lambda-adapter copy), because the adapter would otherwise wait for a web
server that these functions do not start.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from pathlib import Path
from typing import Any

from app.logging_setup import setup_logging

log = logging.getLogger("pitchfund.lambda")

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _job_id(record: dict[str, Any]) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(json.loads(record.get("body") or "{}")["job_id"]))
    except (KeyError, TypeError, ValueError):
        return None


async def _run_jobs(job_ids: list[uuid.UUID]) -> int:
    from app.worker.runner import run_job_by_id

    ran = 0
    for job_id in job_ids:
        if await run_job_by_id(job_id):
            ran += 1
    return ran


def sqs_handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Run the jobs named in an SQS batch. A message for a job that is already done, running
    elsewhere or not due yet changes nothing; the job's outcome (including a retry) is kept
    in the jobs table, so every message is acknowledged (no batch item failures)."""
    setup_logging()
    from app.rag import embeddings

    embeddings.enable_local_model()  # the jobs function plays the worker: it makes the vectors
    records = event.get("Records") or []
    job_ids = [job_id for job_id in (_job_id(record) for record in records) if job_id is not None]
    if len(job_ids) != len(records):
        log.warning("ignored %s SQS message(s) without a valid job id", len(records) - len(job_ids))
    ran = asyncio.run(_run_jobs(job_ids)) if job_ids else 0
    return {"batchItemFailures": [], "jobs": len(job_ids), "ran": ran}


def migrate_handler(event: dict[str, Any] | None = None, context: Any = None) -> dict[str, Any]:
    """Apply the database migrations (the advisory lock in migrations/env.py makes two
    concurrent calls safe)."""
    setup_logging()
    from alembic import command
    from alembic.config import Config

    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    command.upgrade(config, "head")
    return {"status": "ok"}


def scheduled_handler(event: dict[str, Any] | None = None, context: Any = None) -> dict[str, Any]:
    """The periodic clean-up (app/worker/maintenance.py), for an EventBridge schedule."""
    setup_logging()
    from app.worker.maintenance import run_maintenance

    return {"status": "ok", "report": asyncio.run(run_maintenance())}
