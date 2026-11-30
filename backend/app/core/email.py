"""Transactional email (invitations, verification, password reset) through a durable outbox.

Every message is written to the table email_outbox INSIDE the transaction of the action
that caused it (`queue_email`). That gives three guarantees:
  * a rolled-back action never sends an email, and a committed one is never lost, even if
    the server restarts between the commit and the sending;
  * no request waits for an SMTP server: the background worker sends the message after the
    commit (job SEND_EMAIL, app/worker/email_jobs.py) and retries while the email service
    is down;
  * it works the same with several API servers behind a load balancer.

EMAIL_BACKEND=console  nothing is sent. The message stays in the outbox for EMAIL_OUTBOX_DAYS
                       days and is listed for the administrator on the System page (staff
                       password-reset links excepted, see services/admin.email_outbox). API
                       responses that create a link also return it as `dev_link`, so a
                       lecturer can copy an invitation before any email service is set up.
EMAIL_BACKEND=smtp     any SMTP server (e.g. Gmail with an app password, Outlook, Brevo)
EMAIL_BACKEND=resend   Resend HTTP API (RESEND_API_KEY)

Privacy (PDPA 2010): the body and the link (which carries a one-time token) are encrypted
at rest with Fernet, under a key derived from SECRET_KEY, and both are deleted as soon as
the message has been sent. Production logs never contain a raw token link.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import smtplib
import ssl
import uuid
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage as MimeMessage
from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import func, insert, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.enums import EmailKind, EmailStatus, JobKind
from app.db.models import EmailOutbox
from app.worker.queue import enqueue

log = logging.getLogger("pitchfund.email")

# A failing email service is retried for about two hours (see app/worker/email_jobs.py),
# then the message is marked failed and shown to the administrator with its link.
EMAIL_MAX_ATTEMPTS = 8


@dataclass
class OutgoingEmail:
    to: str
    subject: str
    text: str
    link: str | None = None
    kind: str = EmailKind.NOTICE
    # Role of the account the message is about, when there is one (S4: the administrator's
    # outbox never shows the password-reset link of a lecturer or administrator).
    recipient_role: str | None = None


@dataclass(frozen=True)
class StoredEmail:
    """One outbox row with its body and link decrypted (None once sent or unreadable)."""

    id: uuid.UUID
    to: str
    subject: str
    kind: str
    recipient_role: str | None
    status: str
    attempts: int
    error: str | None
    created_at: datetime
    sent_at: datetime | None
    text: str | None
    link: str | None


def app_link(path: str) -> str:
    """Absolute link into the web app, e.g. app_link('/invite/abc')."""
    return settings.public_base_url.rstrip("/") + "/" + path.lstrip("/")


def console_mode() -> bool:
    return settings.email_backend == "console"


# ----------------------------------------------------------------------------- encryption at rest
@lru_cache(maxsize=4)
def _fernet(secret_key: str) -> Fernet:
    """Fernet key derived from SECRET_KEY with HKDF, so the outbox key is never the secret
    itself (the secret also peppers session tokens) and changing SECRET_KEY retires both."""
    derived = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"pitchfund email outbox v1").derive(
        secret_key.encode()
    )
    return Fernet(base64.urlsafe_b64encode(derived))


def encrypt(value: str) -> str:
    return _fernet(settings.secret_key).encrypt(value.encode()).decode()


def decrypt(token: str | None) -> str | None:
    """The plain text, or None when there is nothing stored or it cannot be decrypted (for
    example after SECRET_KEY was changed)."""
    if not token:
        return None
    try:
        return _fernet(settings.secret_key).decrypt(token.encode()).decode()
    except InvalidToken:
        log.warning("an outbox message could not be decrypted (was SECRET_KEY changed?)")
        return None


# ----------------------------------------------------------------------------- logging without tokens
def redact_link(link: str | None) -> str | None:
    """'https://app/reset-password/abc...' -> 'https://app/reset-password/[redacted]'. Links
    without a token (e.g. /login) are unchanged."""
    if not link:
        return link
    parts = urlsplit(link)
    head, _, last = parts.path.rpartition("/")
    if len(last) < 16:  # one-time tokens are 43 characters; '/login' has no token
        return link
    return urlunsplit(parts._replace(path=f"{head}/[redacted]", query="", fragment=""))


def loggable_link(link: str | None) -> str | None:
    """Full links help on a laptop; in production a log line must never let its reader take
    over an account (S4), so the token is removed."""
    return redact_link(link) if settings.is_production else link


# ----------------------------------------------------------------------------- queueing
async def queue_email(session: AsyncSession, message: OutgoingEmail) -> uuid.UUID:
    """Write the message to the outbox inside the caller's transaction (see module docstring).

    Console mode keeps it for the administrator; smtp/resend also queue a SEND_EMAIL job in
    the same transaction, which the worker can only see once the transaction has committed.
    Plain INSERT without RETURNING: row-level security lets every caller queue a message,
    but only the administrator and background jobs may read one back."""
    email_id = uuid.uuid4()
    status = EmailStatus.CONSOLE if console_mode() else EmailStatus.QUEUED
    await session.execute(
        insert(EmailOutbox).values(
            id=email_id,
            recipient=message.to,
            recipient_role=message.recipient_role,
            subject=message.subject[:300],
            kind=str(message.kind),
            body_encrypted=encrypt(message.text),
            link_encrypted=encrypt(message.link) if message.link else None,
            status=status.value,
            # clock_timestamp(), not now(): messages queued by one request (a team of four)
            # keep the order in which they were written.
            created_at=func.clock_timestamp(),
        )
    )
    if status == EmailStatus.CONSOLE:
        log.info("[console email] to=%s subject=%r link=%s", message.to, message.subject, loggable_link(message.link))
    else:
        await enqueue(session, JobKind.SEND_EMAIL, {"email_id": str(email_id)}, max_attempts=EMAIL_MAX_ATTEMPTS)
    return email_id


# ----------------------------------------------------------------------------- reading and purging
_SELECT_MESSAGES = """
SELECT id, recipient, subject, kind, recipient_role, status, attempts, error, created_at, sent_at,
       body_encrypted, link_encrypted
  FROM email_outbox
"""


def _stored(row: Any) -> StoredEmail:
    return StoredEmail(
        id=row.id,
        to=row.recipient,
        subject=row.subject,
        kind=row.kind,
        recipient_role=row.recipient_role,
        status=row.status,
        attempts=int(row.attempts),
        error=row.error,
        created_at=row.created_at,
        sent_at=row.sent_at,
        text=decrypt(row.body_encrypted),
        link=decrypt(row.link_encrypted),
    )


async def load_message(session: AsyncSession, email_id: uuid.UUID, *, for_update: bool = False) -> StoredEmail | None:
    """One message (administrator or system context only, row-level security)."""
    sql = _SELECT_MESSAGES + " WHERE id = :id" + (" FOR UPDATE" if for_update else "")
    row = (await session.execute(text(sql), {"id": email_id})).first()
    return _stored(row) if row is not None else None


async def recent_messages(session: AsyncSession, *, statuses: tuple[str, ...], limit: int) -> list[StoredEmail]:
    """Newest first (administrator or system context only, row-level security)."""
    rows = (
        await session.execute(
            text(_SELECT_MESSAGES + " WHERE status = ANY(:statuses) ORDER BY created_at DESC, id LIMIT :limit"),
            {"statuses": list(statuses), "limit": limit},
        )
    ).all()
    return [_stored(row) for row in rows]


async def purge_expired(session: AsyncSession) -> int:
    """Delete messages older than EMAIL_OUTBOX_DAYS (administrator or system context).
    Called when the administrator opens the outbox, by the email job and at start-up."""
    result = await session.execute(
        text("DELETE FROM email_outbox WHERE created_at < now() - make_interval(days => :days)"),
        {"days": max(1, settings.email_outbox_days)},
    )
    return int(result.rowcount or 0)


# ----------------------------------------------------------------------------- delivery (worker only)
def _send_smtp(message: OutgoingEmail) -> None:
    mime = MimeMessage()
    mime["From"] = settings.email_from
    mime["To"] = message.to
    mime["Subject"] = message.subject
    mime.set_content(message.text)
    host = settings.smtp_host or "localhost"
    if settings.smtp_port == 465:
        with smtplib.SMTP_SSL(host, settings.smtp_port, context=ssl.create_default_context(), timeout=20) as smtp:
            if settings.smtp_username:
                smtp.login(settings.smtp_username, settings.smtp_password or "")
            smtp.send_message(mime)
    else:
        with smtplib.SMTP(host, settings.smtp_port, timeout=20) as smtp:
            if settings.smtp_starttls:
                smtp.starttls(context=ssl.create_default_context())
            if settings.smtp_username:
                smtp.login(settings.smtp_username, settings.smtp_password or "")
            smtp.send_message(mime)


async def _send_resend(message: OutgoingEmail) -> None:
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {settings.resend_api_key}"},
            json={"from": settings.email_from, "to": [message.to], "subject": message.subject, "text": message.text},
        )
        response.raise_for_status()


async def deliver(message: OutgoingEmail) -> None:
    """Hand one message to the configured email service. Raises on failure; called only by
    the background worker, never inside a request (B3)."""
    if settings.email_backend == "smtp":
        await asyncio.to_thread(_send_smtp, message)
    elif settings.email_backend == "resend":
        await _send_resend(message)
    else:  # pragma: no cover - console messages are never queued for delivery
        raise RuntimeError("EMAIL_BACKEND=console does not send email")
