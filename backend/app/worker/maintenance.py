"""Periodic clean-up, run every few minutes by the worker process and, on AWS Lambda, by
the scheduled handler (app/lambda_handlers.scheduled_handler):

  * email outbox      messages older than EMAIL_OUTBOX_DAYS (SC2)
  * rate-limit hits   expired counters (SC1)
  * sessions, links   sign-in sessions and one-time email links that ended more than
                      RECORD_RETENTION_DAYS ago: operational records are not kept longer than
                      they are useful (PDPA 2010, NFR11)
  * jobs              finished jobs older than RECORD_RETENTION_DAYS
  * stale jobs        a running job whose worker died goes back to the queue
  * SQS               with JOB_DISPATCH=sqs, jobs that are due but were never picked up (a
                      long wait, a failed send) are sent to the queue again
  * campaigns         archived campaigns whose retention period (retention_days after
                      archiving, stated in the data notice) has ended are deleted with all
                      their data (app.services.deletion); the audit log keeps a record.
"""

from __future__ import annotations

import logging

from sqlalchemy import text

from app.core.email import purge_expired
from app.db.session import SecurityContext, tenant_session
from app.services.deletion import purge_expired_campaigns
from app.worker.dispatch import send_jobs, sqs_enabled
from app.worker.runner import recover_stale_jobs

log = logging.getLogger("pitchfund.worker.maintenance")

RECORD_RETENTION_DAYS = 30

_PURGES = {
    "rate_limit_hits": "DELETE FROM rate_limit_hits WHERE expires_at <= now()",
    "auth_sessions": (
        "DELETE FROM auth_sessions WHERE COALESCE(revoked_at, expires_at) < now() - make_interval(days => :days)"
    ),
    "email_tokens": (
        "DELETE FROM email_tokens WHERE COALESCE(used_at, expires_at) < now() - make_interval(days => :days)"
    ),
    "jobs": (
        "DELETE FROM jobs WHERE status IN ('done', 'failed', 'cancelled') "
        "AND finished_at < now() - make_interval(days => :days)"
    ),
}


async def run_maintenance() -> dict[str, int]:
    """One round of clean-up. Returns how many rows each step touched."""
    report: dict[str, int] = {}
    async with tenant_session(SecurityContext.system(())) as session:
        report["email_outbox"] = await purge_expired(session)
        for name, sql in _PURGES.items():
            result = await session.execute(text(sql), {"days": RECORD_RETENTION_DAYS})
            report[name] = int(result.rowcount or 0)
    report["stale_jobs"] = await recover_stale_jobs()
    report["expired_campaigns"] = await purge_expired_campaigns()
    if sqs_enabled():
        async with tenant_session(SecurityContext.system(())) as session:
            due = (
                await session.execute(
                    text("SELECT id FROM jobs WHERE status IN ('queued', 'waiting') AND run_after <= now()")
                )
            ).scalars().all()
        report["sqs_resent"] = send_jobs(due)
    if any(report.values()):
        log.info("maintenance: %s", report)
    return report
