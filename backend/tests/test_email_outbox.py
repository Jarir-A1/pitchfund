"""SC2, B3 and S4: the durable, encrypted email outbox and the email worker job.

* Every email is a row written in the transaction of the action that caused it; console
  mode keeps it for the administrator, smtp/resend queue a SEND_EMAIL job instead of
  sending inside the request (B3).
* Body and link are encrypted at rest and deleted once the message is sent.
* The administrator's outbox never shows a STAFF password-reset link (S4), and production
  logs never contain a raw token link."""

from __future__ import annotations

import logging
import uuid
from typing import Any

import pytest

from app.config import settings
from app.core import email as email_module
from app.core import ratelimit
from app.core.email import decrypt, redact_link
from app.db.enums import JobKind
from app.worker import email_jobs
from app.worker.queue import JobContext, JobInfo
from tests.conftest import login, outbox


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    ratelimit.reset_all()
    yield
    ratelimit.reset_all()


@pytest.fixture
def smtp_mode(monkeypatch) -> list[Any]:
    """EMAIL_BACKEND=smtp with a fake email service that records what it was given."""
    delivered: list[Any] = []

    async def fake_deliver(message: Any) -> None:
        delivered.append(message)

    monkeypatch.setattr(settings, "email_backend", "smtp")
    monkeypatch.setattr(email_jobs, "deliver", fake_deliver)
    return delivered


async def _job_for(owner_db, email_id: uuid.UUID, *, attempts: int = 1, max_attempts: int = 8) -> JobInfo:
    row = await owner_db.fetchrow(
        "SELECT * FROM jobs WHERE kind = $1 AND payload->>'email_id' = $2", JobKind.SEND_EMAIL.value, str(email_id)
    )
    assert row is not None, "no SEND_EMAIL job was queued"
    return JobInfo(
        id=row["id"], kind=row["kind"], campaign_id=None, owner_lecturer_id=None, payload={"email_id": str(email_id)},
        attempts=attempts, max_attempts=max_attempts, progress={},
    )


async def _run(job: JobInfo) -> Any:
    return await email_jobs.send_email_job(job, JobContext(info=job, worker_id="test"))


async def _form_team(client, factory, emails: list[str]) -> Any:
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(lecturer["id"], status="open")
    await login(client, lecturer["email"])
    response = await client.post(f"/api/campaigns/{campaign}/teams", json={"name": "Alpha", "member_emails": emails})
    assert response.status_code == 201, response.text
    return response


# =============================================================================
# Storage
# =============================================================================
async def test_messages_are_encrypted_at_rest(client, factory, owner_db):
    response = await _form_team(client, factory, ["tp055001@mail.apu.edu.my"])
    link = response.json()["invites"][0]["dev_link"]
    row = await owner_db.fetchrow("SELECT * FROM email_outbox")
    assert row["status"] == "console" and row["kind"] == "invite" and row["recipient_role"] == "student"
    token = link.rsplit("/", 1)[-1]
    assert token not in row["link_encrypted"] and token not in row["body_encrypted"]
    assert decrypt(row["link_encrypted"]) == link and token in decrypt(row["body_encrypted"])
    assert await owner_db.fetchval("SELECT count(*) FROM jobs") == 0  # console mode sends nothing


async def test_requests_cannot_read_the_outbox(factory):
    """Row-level security: anyone may queue a message, only admin and system may read it."""
    from sqlalchemy import text

    from app.db.session import SecurityContext, tenant_session, user_session

    lecturer = await factory.user("lecturer")
    async with tenant_session(SecurityContext.anonymous()) as session:
        await email_module.queue_email(session, email_module.OutgoingEmail(to="a@b.example", subject="s", text="t"))
    async with user_session(lecturer["id"], "lecturer") as (session, _):
        assert (await session.execute(text("SELECT count(*) FROM email_outbox"))).scalar_one() == 0
    async with tenant_session(SecurityContext.system(())) as session:
        assert (await session.execute(text("SELECT count(*) FROM email_outbox"))).scalar_one() == 1


# =============================================================================
# Delivery by the worker (B3)
# =============================================================================
async def test_smtp_mode_queues_a_job_and_never_sends_inside_the_request(client, factory, owner_db, smtp_mode):
    response = await _form_team(client, factory, ["tp055001@mail.apu.edu.my", "tp055002@mail.apu.edu.my"])
    assert smtp_mode == []  # nothing was sent while the lecturer waited
    assert response.json()["invites"][0]["dev_link"] is None  # links are emailed, not shown
    rows = await owner_db.fetch("SELECT id, status FROM email_outbox ORDER BY created_at")
    assert [r["status"] for r in rows] == ["queued", "queued"]

    for row in rows:
        outcome = await _run(await _job_for(owner_db, row["id"]))
        assert outcome.status == "done"
    assert sorted(m.to for m in smtp_mode) == ["tp055001@mail.apu.edu.my", "tp055002@mail.apu.edu.my"]
    assert all("/invite/" in m.text and m.link for m in smtp_mode)
    sent = await owner_db.fetch("SELECT * FROM email_outbox")
    # PDPA: once sent, only recipient, subject and status remain.
    assert {(r["status"], r["body_encrypted"], r["link_encrypted"], r["attempts"]) for r in sent} == {("sent", None, None, 1)}
    assert all(r["sent_at"] is not None for r in sent)

    # Idempotent: a job picked up again does not send twice.
    again = await _run(await _job_for(owner_db, rows[0]["id"]))
    assert again.status == "done" and len(smtp_mode) == 2


async def test_a_failing_email_service_is_retried_then_shown_to_the_administrator(
    client, factory, owner_db, monkeypatch
):
    async def broken(message: Any) -> None:
        raise ConnectionError("smtp.example.com refused the connection")

    monkeypatch.setattr(settings, "email_backend", "smtp")
    monkeypatch.setattr(email_jobs, "deliver", broken)
    await _form_team(client, factory, ["tp055001@mail.apu.edu.my"])
    email_id = await owner_db.fetchval("SELECT id FROM email_outbox")

    first = await _run(await _job_for(owner_db, email_id, attempts=1, max_attempts=3))
    assert first.status == "retry" and first.delay_s == email_jobs.retry_delay(1)
    row = await owner_db.fetchrow("SELECT * FROM email_outbox WHERE id = $1", email_id)
    assert row["status"] == "queued" and row["attempts"] == 1 and "refused" in row["error"]

    last = await _run(await _job_for(owner_db, email_id, attempts=3, max_attempts=3))
    assert last.status == "failed"
    assert await owner_db.fetchval("SELECT status FROM email_outbox WHERE id = $1", email_id) == "failed"

    admin = await factory.user("admin")
    await login(client, admin["email"])
    [message] = (await client.get("/api/admin/email-outbox")).json()["messages"]
    assert message["status"] == "failed" and "/invite/" in message["link"] and "refused" in message["error"]


async def test_the_failure_hook_marks_a_message_failed(client, factory, owner_db, monkeypatch):
    """E.g. the worker crashed on every attempt: the message must not stay 'queued' for ever."""
    monkeypatch.setattr(settings, "email_backend", "smtp")
    await _form_team(client, factory, ["tp055001@mail.apu.edu.my"])
    email_id = await owner_db.fetchval("SELECT id FROM email_outbox")
    await email_jobs.send_email_failed(await _job_for(owner_db, email_id), "Gave up after 8 attempts.")
    row = await owner_db.fetchrow("SELECT status, error FROM email_outbox WHERE id = $1", email_id)
    assert (row["status"], row["error"]) == ("failed", "Gave up after 8 attempts.")


async def test_nothing_is_queued_for_an_action_that_rolls_back(client, factory, owner_db, smtp_mode):
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(lecturer["id"], status="open")
    staff = await factory.user("lecturer", email="tp055009@mail.apu.edu.my")  # a student address on a staff account
    await login(client, lecturer["email"])
    response = await client.post(
        f"/api/campaigns/{campaign}/teams", json={"name": "Alpha", "member_emails": ["tp055001@mail.apu.edu.my", staff["email"]]}
    )
    assert response.status_code == 409
    assert await owner_db.fetchval("SELECT count(*) FROM email_outbox") == 0
    assert await owner_db.fetchval("SELECT count(*) FROM jobs") == 0


# =============================================================================
# The administrator's outbox (S4) and retention
# =============================================================================
async def test_staff_password_reset_links_are_never_shown_to_the_administrator(client, factory, owner_db):
    lecturer = await factory.user("lecturer")
    student = await factory.user("student")
    for email in (lecturer["email"], student["email"]):
        assert (await client.post("/api/auth/forgot-password", json={"email": email})).status_code == 200
    admin = await factory.user("admin")
    await login(client, admin["email"])

    body = (await client.get("/api/admin/email-outbox")).json()

    by_to = {m["to"]: m for m in body["messages"]}
    staff, own = by_to[lecturer["email"]], by_to[student["email"]]
    assert staff["kind"] == "reset_password" and staff["link"] is None and staff["link_withheld"] is True
    assert "never shown" in staff["note"]
    assert own["link_withheld"] is False and "/reset-password/" in own["link"]
    payload = await owner_db.fetchval("SELECT payload FROM audit_log WHERE action = 'admin.outbox_viewed'")
    assert '"links_withheld": 1' in payload


async def test_messages_older_than_the_retention_are_purged(client, factory, owner_db):
    await _form_team(client, factory, ["tp055001@mail.apu.edu.my"])
    await owner_db.execute(
        "UPDATE email_outbox SET created_at = now() - make_interval(days => $1)", settings.email_outbox_days + 1
    )
    await _form_team(client, factory, ["tp055002@mail.apu.edu.my"])
    admin = await factory.user("admin")
    await login(client, admin["email"])

    messages = (await client.get("/api/admin/email-outbox")).json()["messages"]

    assert [m["to"] for m in messages] == ["tp055002@mail.apu.edu.my"]
    assert [m.to for m in await outbox(owner_db)] == ["tp055002@mail.apu.edu.my"]  # deleted, not just hidden


# =============================================================================
# Logs (S4)
# =============================================================================
def test_redact_link_removes_only_the_token():
    token = "x" * 43
    assert redact_link(f"https://pitchfund.example/reset-password/{token}") == "https://pitchfund.example/reset-password/[redacted]"
    assert redact_link("https://pitchfund.example/login") == "https://pitchfund.example/login"
    assert redact_link(None) is None


async def test_production_logs_never_contain_a_token_link(client, factory, owner_db, monkeypatch, caplog):
    student = await factory.user("student")
    monkeypatch.setattr(settings, "environment", "production")
    with caplog.at_level(logging.INFO, logger="pitchfund.email"):
        assert (await client.post("/api/auth/forgot-password", json={"email": student["email"]})).status_code == 200
    link = (await outbox(owner_db))[-1].link
    token = link.rsplit("/", 1)[-1]
    assert "[redacted]" in caplog.text and token not in caplog.text
