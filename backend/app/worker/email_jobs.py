"""Background job SEND_EMAIL: deliver one message of the durable email outbox (SC2, B3).

app.core.email.queue_email writes the message and this job inside the transaction of the
action that caused them, so the worker only ever sees messages whose action committed.
The worker runner imports this module with the other handler modules.

Steps - no database transaction is held while the email service is called:
  1. a short system transaction loads and decrypts the message, and skips it if it was
     already sent or has been purged (a job picked up again after a crash never sends a
     message that is already marked sent);
  2. deliver() hands it to SMTP or Resend;
  3. a short system transaction marks it sent and DELETES the body and the link (which
     holds a one-time token): only the recipient, subject and status stay, as a log.
On failure the error is stored on the message and the job is retried with growing delays
(about two hours in total). After the last attempt the message is marked failed, and the
administrator sees it, with its link, in the System page outbox.

Delivery is at-least-once: if a worker dies after the email service accepted a message but
before step 3, the message may be sent a second time. A duplicate invitation is harmless;
a lost one is not.
"""

from __future__ import annotations

import logging
import time
import uuid

from sqlalchemy import text

from app.core.email import OutgoingEmail, deliver, load_message, purge_expired
from app.db.enums import EmailStatus, JobKind
from app.db.session import tenant_session
from app.worker.queue import JobContext, JobInfo, JobOutcome, handler, on_failure

log = logging.getLogger("pitchfund.worker.email")

# Seconds before attempt 2, 3, ...; the last value repeats until the job's max_attempts.
RETRY_DELAYS_S = (30, 60, 120, 300, 600, 1200, 1800)
# One worker process deletes expired outbox rows at most this often.
PURGE_EVERY_S = 600.0
_next_purge = 0.0


def retry_delay(attempt: int) -> float:
    return float(RETRY_DELAYS_S[min(max(attempt, 1) - 1, len(RETRY_DELAYS_S) - 1)])


async def _set_status(job: JobInfo, email_id: uuid.UUID, sql: str, **params: object) -> None:
    async with tenant_session(job.system_context()) as session:
        await session.execute(text(sql), {"id": email_id, **params})


@handler(JobKind.SEND_EMAIL)
async def send_email_job(job: JobInfo, ctx: JobContext) -> JobOutcome:  # noqa: ARG001 - handler signature
    global _next_purge
    email_id = uuid.UUID(str(job.payload["email_id"]))

    # 1. Short read (system context: row-level security hides the outbox from requests).
    async with tenant_session(job.system_context()) as session:
        if time.monotonic() >= _next_purge:
            _next_purge = time.monotonic() + PURGE_EVERY_S
            await purge_expired(session)
        stored = await load_message(session, email_id)
    if stored is None:
        return JobOutcome.done("The message no longer exists (it was purged).")
    if stored.status == EmailStatus.SENT:
        return JobOutcome.done("Already sent.")
    if stored.text is None:
        await _set_status(
            job, email_id, "UPDATE email_outbox SET status = 'failed', error = :e WHERE id = :id",
            e="The message could not be decrypted. Was SECRET_KEY changed after it was queued?",
        )
        return JobOutcome.fail("The outbox message could not be decrypted.")

    # 2. Deliver outside any transaction (SMTP can take seconds).
    message = OutgoingEmail(
        to=stored.to, subject=stored.subject, text=stored.text, link=stored.link,
        kind=stored.kind, recipient_role=stored.recipient_role,
    )
    try:
        await deliver(message)
    except Exception as exc:  # noqa: BLE001 - every failure is recorded and retried
        error = f"{exc.__class__.__name__}: {exc}"[:300]
        final = job.attempts >= job.max_attempts
        log.warning("email %s failed (attempt %s of %s): %s", email_id, job.attempts, job.max_attempts, error)
        await _set_status(
            job, email_id,
            "UPDATE email_outbox SET attempts = attempts + 1, error = :e, "
            "status = CASE WHEN CAST(:final AS boolean) THEN 'failed' ELSE status END WHERE id = :id AND status <> 'sent'",
            e=error, final=final,
        )
        if final:
            return JobOutcome.fail(f"Gave up after {job.attempts} attempts. Last error: {error}")
        return JobOutcome.retry(retry_delay(job.attempts), error)

    # 3. Sent: keep only the recipient, subject and status (PDPA: the token link goes).
    await _set_status(
        job, email_id,
        "UPDATE email_outbox SET status = 'sent', sent_at = now(), attempts = attempts + 1, error = NULL, "
        "body_encrypted = NULL, link_encrypted = NULL WHERE id = :id",
    )
    return JobOutcome.done("Sent.")


@on_failure(JobKind.SEND_EMAIL)
async def send_email_failed(job: JobInfo, message: str) -> None:
    """The job failed for good (also when the worker crashed on every attempt): show the
    message to the administrator instead of leaving it 'queued' for ever."""
    email_id = job.payload.get("email_id")
    if not email_id:
        return
    await _set_status(
        job, uuid.UUID(str(email_id)),
        "UPDATE email_outbox SET status = 'failed', error = COALESCE(error, :e) WHERE id = :id AND status <> 'sent'",
        e=message[:300],
    )


__all__ = ["retry_delay", "send_email_failed", "send_email_job"]
