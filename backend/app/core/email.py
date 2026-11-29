"""Transactional email (invites, verification, password reset).

EMAIL_BACKEND=console  nothing is sent; the message (with its link) is logged and kept in
                       an in-memory outbox. API responses that create a link also return it
                       as `dev_link` while this backend is active, so a lecturer can copy an
                       invite link before any email service is set up.
EMAIL_BACKEND=smtp     any SMTP server (e.g. Gmail with an app password, Outlook, Brevo)
EMAIL_BACKEND=resend   Resend HTTP API (RESEND_API_KEY)
"""

from __future__ import annotations

import asyncio
import logging
import smtplib
import ssl
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.message import EmailMessage as MimeMessage

import httpx

from app.config import settings

log = logging.getLogger("pitchfund.email")


@dataclass
class OutgoingEmail:
    to: str
    subject: str
    text: str
    link: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    # Set when a real backend (smtp/resend) failed, so the outbox can show why.
    error: str | None = None


@dataclass
class SendResult:
    delivered: bool
    backend: str
    error: str | None = None


# Most recent console-backend messages (newest last). Shown to administrators on the
# System page and used by the tests.
OUTBOX: deque[OutgoingEmail] = deque(maxlen=100)


def app_link(path: str) -> str:
    """Absolute link into the web app, e.g. app_link('/invite/abc')."""
    return settings.public_base_url.rstrip("/") + "/" + path.lstrip("/")


def console_mode() -> bool:
    return settings.email_backend == "console"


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


async def send_email(message: OutgoingEmail) -> SendResult:
    """Send (or, in console mode, record) one email. Never raises: a failed email must not
    roll back the action that triggered it; the failure is returned and logged."""
    backend = settings.email_backend
    try:
        if backend == "smtp":
            await asyncio.to_thread(_send_smtp, message)
        elif backend == "resend":
            await _send_resend(message)
        else:
            OUTBOX.append(message)
            log.info("[console email] to=%s subject=%r link=%s", message.to, message.subject, message.link)
        return SendResult(delivered=backend != "console", backend=backend)
    except Exception as exc:  # pragma: no cover - depends on external services
        log.warning("email to %s failed via %s: %s", message.to, backend, exc)
        message.error = str(exc)[:300]
        OUTBOX.append(message)
        return SendResult(delivered=False, backend=backend, error=str(exc))
