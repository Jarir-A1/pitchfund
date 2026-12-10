"""Module A: administrator pages - lecturer accounts (FR1) and platform health.

The admin role must never see campaign content (IR 3.6.4): these tests check both the
account operations and that nothing from a lecturer's cohort reaches an admin response.
The AI connection test runs offline or against a fake client: no test touches the network."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from app.ai.base import (
    AIConfig,
    LLMResponse,
    ModelSpec,
    ProviderConfigError,
    ProviderOutputError,
    ProviderUnavailable,
)
from app.config import Settings, settings
from app.core import audit, ratelimit
from app.db.session import user_session
from app.services import admin as admin_service
from app.web.blueprints import admin as admin_routes
from tests.conftest import login, outbox
from tests.test_auth import _raw_invite, browser, link_token


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    """In-memory counters live for the whole test process; start every test at zero."""
    ratelimit.reset_all()
    yield
    ratelimit.reset_all()


@pytest.fixture
async def admin(client, factory):
    """A signed-in administrator (the `client` carries the session cookie)."""
    user = await factory.user("admin", name="Nurul Huda")
    await login(client, user["email"])
    return user


def by_email(listing: dict) -> dict[str, dict]:
    return {row["email"]: row for row in listing["lecturers"]}


# =============================================================================
# Roles
# =============================================================================
ADMIN_CALLS = [
    ("GET", "/api/admin/lecturers", None),
    ("POST", "/api/admin/lecturers", {"full_name": "Dr X", "email": "x@apu.edu.my"}),
    ("POST", f"/api/admin/lecturers/{uuid.uuid4()}/deactivate", None),
    ("POST", f"/api/admin/lecturers/{uuid.uuid4()}/reactivate", None),
    ("POST", f"/api/admin/lecturers/{uuid.uuid4()}/resend-invite", None),
    ("GET", "/api/admin/system", None),
    ("GET", "/api/admin/email-outbox", None),
    ("POST", "/api/admin/system/test-ai", {"role": "coach"}),
]


async def test_admin_routes_need_a_session(client):
    for method, path, body in ADMIN_CALLS:
        response = await client.request(method, path, json=body)
        assert response.status_code == 401, (method, path)


@pytest.mark.parametrize("role", ["lecturer", "student", "investor"])
async def test_admin_routes_refuse_every_other_role(client, factory, owner_db, role):
    user = await factory.user(role)
    await login(client, user["email"])
    for method, path, body in ADMIN_CALLS:
        response = await client.request(method, path, json=body)
        assert response.status_code == 403, (method, path)
        assert response.json()["error"]["code"] == "FORBIDDEN"
    assert await owner_db.fetchval("SELECT count(*) FROM users WHERE email = 'x@apu.edu.my'") == 0


# =============================================================================
# Listing lecturers
# =============================================================================
async def test_lecturer_list_shows_status_campaign_counts_and_totals(client, factory, owner_db):
    active = await factory.user("lecturer", name="Aisha Rahman")
    invited = await factory.user("lecturer", name="Chong Mei Wah", password=None)
    stale = await factory.user("lecturer", name="Lim Kok Wai", password=None)
    gone = await factory.user("lecturer", name="Zainal Abidin", active=False)
    for status in ("draft", "open", "funding", "archived"):
        await factory.campaign(active["id"], status=status)
    await factory.campaign(gone["id"], status="published")
    await _raw_invite(owner_db, invited["id"])
    await _raw_invite(owner_db, stale["id"], expires="now() - interval '1 day'")
    await login(client, active["email"])  # sets last_login_at

    admin = await factory.user("admin")
    await login(client, admin["email"])
    listing = (await client.get("/api/admin/lecturers")).json()
    rows = by_email(listing)
    assert [r["full_name"] for r in listing["lecturers"]] == ["Aisha Rahman", "Chong Mei Wah", "Lim Kok Wai", "Zainal Abidin"]

    a = rows[active["email"]]
    assert (a["status"], a["campaigns"], a["live_campaigns"], a["archived_campaigns"]) == ("active", 4, 2, 1)
    assert a["last_login_at"] is not None and a["invite_expires_at"] is None
    assert rows[invited["email"]]["status"] == "invited" and rows[invited["email"]]["invite_expired"] is False
    assert rows[invited["email"]]["invite_expires_at"] is not None
    assert rows[stale["email"]]["invite_expired"] is True
    assert (rows[gone["email"]]["status"], rows[gone["email"]]["campaigns"]) == ("deactivated", 1)
    assert listing["totals"] == {
        "lecturers": 4, "active": 1, "invited": 2, "deactivated": 1, "campaigns": 5, "live_campaigns": 2,
    }

    only_invited = (await client.get("/api/admin/lecturers", params={"status": "invited"})).json()
    assert {r["email"] for r in only_invited["lecturers"]} == {invited["email"], stale["email"]}
    assert only_invited["totals"]["lecturers"] == 4  # totals always cover everyone
    searched = (await client.get("/api/admin/lecturers", params={"q": "chong"})).json()
    assert [r["email"] for r in searched["lecturers"]] == [invited["email"]]
    bad = await client.get("/api/admin/lecturers", params={"status": "sleeping"})
    assert bad.status_code == 422 and bad.json()["error"]["field"] == "status"


async def test_admin_never_receives_campaign_content(client, factory, admin):
    """IR 3.6.4: an admin manages accounts and sees COUNTS, never a cohort's content."""
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(lecturer["id"], title="Secret Cohort ENT301", status="funding")
    student = await factory.user("student", name="Hidden Student")
    await factory.team(campaign, lecturer["id"], name="Hidden Team Kopi", members=[student["id"]])

    responses = [
        await client.get("/api/admin/lecturers"),
        await client.get("/api/admin/system"),
        await client.get("/api/auth/me"),
    ]
    assert all(r.status_code == 200 for r in responses)
    for response in responses:
        for secret in ("Secret Cohort", "Hidden Team", str(campaign)):
            assert secret not in response.text
    assert by_email(responses[0].json())[lecturer["email"]]["live_campaigns"] == 1
    assert responses[2].json()["memberships"] == []
    assert (await client.get(f"/api/me/notices/{campaign}")).status_code == 403


# =============================================================================
# Inviting lecturers (FR1)
# =============================================================================
async def test_invite_lecturer_creates_an_invited_account_with_a_copyable_link(client, admin, owner_db):
    response = await client.post(
        "/api/admin/lecturers",
        json={"full_name": " Dr  Sarah Lim ", "email": "Sarah.Lim@APU.edu.my", "department": "School of Computing"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["lecturer"]["email"] == "sarah.lim@apu.edu.my" and body["lecturer"]["full_name"] == "Dr Sarah Lim"
    assert body["lecturer"]["status"] == "invited" and body["lecturer"]["department"] == "School of Computing"
    assert body["invite"]["created"] is True and body["invite"]["needs_activation"] is True
    mail = (await outbox(owner_db))[-1]
    assert body["invite"]["dev_link"] == mail.link and mail.to == "sarah.lim@apu.edu.my"
    assert "Nurul Huda" in mail.text and mail.kind == "invite"

    row = await owner_db.fetchrow("SELECT * FROM users WHERE email = 'sarah.lim@apu.edu.my'")
    assert row["role"] == "lecturer" and row["password_hash"] is None
    entry = await owner_db.fetchrow("SELECT * FROM audit_log WHERE action = 'lecturer.invited'")
    assert entry["owner_lecturer_id"] is None and entry["actor_user_id"] == admin["id"]

    async with browser() as newcomer:
        token = link_token(body["invite"]["dev_link"])
        details = (await newcomer.get(f"/api/auth/invite/{token}")).json()
        assert details["valid"] is True and details["role"] == "lecturer" and details["invited_by"] == "Nurul Huda"
        accepted = await newcomer.post(f"/api/auth/invite/{token}/accept", json={"password": "Rubric2026"})
        assert accepted.status_code == 200
    assert by_email((await client.get("/api/admin/lecturers")).json())["sarah.lim@apu.edu.my"]["status"] == "active"


async def test_inviting_again_before_activation_replaces_the_old_link(client, admin):
    first = (await client.post("/api/admin/lecturers", json={"full_name": "Dr Lim", "email": "lim@apu.edu.my"})).json()
    second = await client.post(
        "/api/admin/lecturers", json={"full_name": "Dr Lim Kok Wai", "email": "lim@apu.edu.my", "department": "SoB"}
    )
    assert second.status_code == 201 and second.json()["invite"]["created"] is False
    assert second.json()["lecturer"]["full_name"] == "Dr Lim Kok Wai"  # the admin may fix a typo
    old = (await client.get(f"/api/auth/invite/{link_token(first['invite']['dev_link'])}")).json()
    assert old["valid"] is False and old["code"] == "INVITE_USED" and "replaced" in old["message"]
    new = (await client.get(f"/api/auth/invite/{link_token(second.json()['invite']['dev_link'])}")).json()
    assert new["valid"] is True


@pytest.mark.parametrize(
    ("body", "status", "code", "field"),
    [
        ({"full_name": "Dr X", "email": "tp012345@mail.apu.edu.my"}, 422, "STUDENT_EMAIL_FOR_LECTURER", "email"),
        ({"full_name": "Dr X", "email": "not-an-email"}, 422, "VALIDATION_ERROR", "email"),
        ({"full_name": "  ", "email": "x@apu.edu.my"}, 422, "VALIDATION_ERROR", "full_name"),
        ({"full_name": "Dr X", "email": "x@apu.edu.my", "department": "d" * 201}, 422, "VALIDATION_ERROR", "department"),
    ],
)
async def test_invite_validation(client, admin, owner_db, body, status, code, field):
    response = await client.post("/api/admin/lecturers", json=body)
    assert response.status_code == status
    assert response.json()["error"]["code"] == code and response.json()["error"]["field"] == field
    assert await owner_db.fetchval("SELECT count(*) FROM users WHERE role = 'lecturer'") == 0


async def test_invite_conflicts_with_existing_accounts(client, factory, admin, owner_db):
    active = await factory.user("lecturer")
    deactivated = await factory.user("lecturer", active=False)
    investor = await factory.user("investor", email="tan.wk@alumni.example.com")
    cases = [(active, "LECTURER_EXISTS"), (deactivated, "LECTURER_DEACTIVATED"), (investor, "EMAIL_ROLE_CONFLICT")]
    for user, code in cases:
        response = await client.post("/api/admin/lecturers", json={"full_name": "Someone", "email": user["email"]})
        assert response.status_code == 409 and response.json()["error"]["code"] == code
        assert response.json()["error"]["field"] == "email"
    assert await outbox(owner_db) == []  # nobody was emailed


# =============================================================================
# Deactivate, reactivate, resend invitation
# =============================================================================
async def test_deactivation_signs_the_lecturer_out_everywhere_and_keeps_their_campaigns(client, factory, owner_db, admin):
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(lecturer["id"], status="open")
    async with browser() as office:
        await login(office, lecturer["email"])
        response = await client.post(f"/api/admin/lecturers/{lecturer['id']}/deactivate", json={"reason": "Left APU"})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["changed"] is True and body["sessions_revoked"] == 1
        assert body["lecturer"]["status"] == "deactivated" and body["lecturer"]["deactivated_at"] is not None
        assert (await office.get("/api/auth/me")).status_code == 401  # signed out at once

    blocked = await client.post("/api/auth/login", json={"email": lecturer["email"], "password": "Passw0rd!"})
    assert blocked.status_code == 403 and blocked.json()["error"]["code"] == "ACCOUNT_DEACTIVATED"
    assert await owner_db.fetchval("SELECT status FROM campaigns WHERE id = $1", campaign) == "open"
    entry = await owner_db.fetchrow("SELECT * FROM audit_log WHERE action = 'lecturer.deactivated'")
    assert entry["owner_lecturer_id"] is None and '"Left APU"' in entry["payload"]

    again = (await client.post(f"/api/admin/lecturers/{lecturer['id']}/deactivate")).json()
    assert again["changed"] is False and "already" in again["message"]


async def test_reactivation_lets_the_lecturer_sign_in_again(client, factory, owner_db, admin):
    lecturer = await factory.user("lecturer", active=False)
    response = await client.post(f"/api/admin/lecturers/{lecturer['id']}/reactivate")
    assert response.status_code == 200 and response.json()["changed"] is True
    assert response.json()["lecturer"]["status"] == "active" and response.json()["lecturer"]["deactivated_at"] is None
    async with browser() as office:
        await login(office, lecturer["email"])
    again = (await client.post(f"/api/admin/lecturers/{lecturer['id']}/reactivate")).json()
    assert again["changed"] is False
    assert await owner_db.fetchval("SELECT count(*) FROM audit_log WHERE action = 'lecturer.reactivated'") == 1


async def test_deactivation_retires_pending_invitations(client, admin):
    invited = (await client.post("/api/admin/lecturers", json={"full_name": "Dr Ng", "email": "ng@apu.edu.my"})).json()
    lecturer_id, old_token = invited["lecturer"]["id"], link_token(invited["invite"]["dev_link"])
    await client.post(f"/api/admin/lecturers/{lecturer_id}/deactivate")
    details = (await client.get(f"/api/auth/invite/{old_token}")).json()
    assert details["valid"] is False and details["code"] == "ACCOUNT_DEACTIVATED"
    refused = await client.post(f"/api/admin/lecturers/{lecturer_id}/resend-invite")
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "LECTURER_DEACTIVATED"

    reactivated = (await client.post(f"/api/admin/lecturers/{lecturer_id}/reactivate")).json()
    assert "has not set a password" in reactivated["message"] and reactivated["lecturer"]["status"] == "invited"
    assert (await client.get(f"/api/auth/invite/{old_token}")).json()["code"] == "INVITE_USED"  # stays retired
    resent = await client.post(f"/api/admin/lecturers/{lecturer_id}/resend-invite")
    assert resent.status_code == 200 and resent.json()["invite"]["dev_link"]
    assert (await client.get(f"/api/auth/invite/{link_token(resent.json()['invite']['dev_link'])}")).json()["valid"]


async def test_resend_invite_only_for_accounts_that_are_not_activated(client, factory, owner_db, admin):
    active = await factory.user("lecturer")
    response = await client.post(f"/api/admin/lecturers/{active['id']}/resend-invite")
    assert response.status_code == 409 and response.json()["error"]["code"] == "ALREADY_ACTIVATED"
    pending = await factory.user("lecturer", password=None)
    resent = await client.post(f"/api/admin/lecturers/{pending['id']}/resend-invite")
    assert resent.status_code == 200 and resent.json()["changed"] is True
    mail = (await outbox(owner_db))[-1]
    assert mail.to == pending["email"] and resent.json()["invite"]["dev_link"] == mail.link
    assert await owner_db.fetchval("SELECT count(*) FROM audit_log WHERE action = 'lecturer.invite_resent'") == 1


async def test_lecturer_actions_validate_the_target(client, factory, admin):
    student = await factory.user("student")
    for target in (uuid.uuid4(), student["id"]):
        for action in ("deactivate", "reactivate", "resend-invite"):
            response = await client.post(f"/api/admin/lecturers/{target}/{action}")
            assert response.status_code == 404 and response.json()["error"]["code"] == "LECTURER_NOT_FOUND"
    assert (await client.post("/api/admin/lecturers/not-a-uuid/deactivate")).status_code == 422
    response = await client.post(f"/api/admin/lecturers/{admin['id']}/deactivate")
    assert response.status_code == 409 and response.json()["error"]["code"] == "CANNOT_DEACTIVATE_SELF"


async def test_admin_actions_form_an_intact_platform_audit_chain(client, factory, admin):
    lecturer = await factory.user("lecturer")
    await client.post("/api/admin/lecturers", json={"full_name": "Dr Ng", "email": "ng@apu.edu.my"})
    await client.post(f"/api/admin/lecturers/{lecturer['id']}/deactivate", json={"reason": "test"})
    await client.post(f"/api/admin/lecturers/{lecturer['id']}/reactivate")
    async with user_session(admin["id"], "admin") as (session, _):
        result = await audit.verify_chain(session, None)
    # auth.login (admin) + invited + deactivated + reactivated, all on the platform chain.
    assert result["intact"] is True and result["checked"] == 4


# =============================================================================
# System health
# =============================================================================
async def test_system_status_reports_configuration(client, owner_db, admin):
    await owner_db.execute("INSERT INTO jobs (kind, status) VALUES ('judge_run', 'waiting'), ('judge_run', 'done')")
    response = await client.get("/api/admin/system")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["environment"] == "test" and "demo_mode" not in body
    assert body["ai"]["preset"] == "offline" and body["ai"]["coach"]["provider"] == "offline"
    assert body["ai"]["judge"]["provider"] == "offline" and body["ai"]["errors"] == []
    assert body["database"]["ok"] is True and body["database"]["vector_search"] is True
    # No software versions leave the server: they only help an attacker pick an exploit.
    assert "postgres_version" not in body["database"] and "sdk_versions" not in body and "python_version" not in body
    assert body["storage"]["backend"] == "local" and body["email"]["backend"] == "console"
    assert body["embeddings"]["model"] == settings.embedding_model and body["embeddings"]["dimension"] == 384
    assert body["jobs"]["waiting"] == 1 and body["jobs"]["done"] == 1 and body["jobs"]["queued"] == 0
    assert body["users"]["admin"] == 1 and body["users"]["lecturer"] == 0
    assert body["warnings"] == []  # nothing to warn about outside production


async def test_system_status_warns_about_unsafe_production_settings(client, factory, monkeypatch):
    # Session tokens are hashed with SECRET_KEY, so set it BEFORE signing in.
    monkeypatch.setattr(settings, "secret_key", "change-me-to-a-long-random-string")  # copied from .env.example
    user = await factory.user("admin")
    await login(client, user["email"])
    monkeypatch.setattr(settings, "environment", "production")
    warnings = (await client.get("/api/admin/system")).json()["warnings"]
    joined = " ".join(warnings)
    for setting in ("SECRET_KEY", "COOKIE_SECURE", "PUBLIC_BASE_URL"):
        assert setting in joined
    assert "EMAIL_BACKEND" not in joined  # on-screen links are a supported setup, not a problem


@pytest.mark.parametrize(
    ("secret", "weak"),
    [
        (Settings.model_fields["secret_key"].default, True),  # the built-in default
        ("change-me-to-a-long-random-string", True),  # the .env.example placeholder
        ("dev-only-change-me", True),
        ("short-but-random-7Hq", True),  # under 32 characters
        ("4f1c9e2b7a6d3c8e0f5a1b2c3d4e5f60718293a4b5c6d7e8", False),  # a 48-character random hex value
    ],
)
def test_weak_secret_keys_are_recognised(secret, weak):
    assert admin_service.weak_secret_key(secret) is weak


async def test_a_strong_production_setup_has_no_warnings(client, factory, monkeypatch):
    monkeypatch.setattr(settings, "secret_key", "4f1c9e2b7a6d3c8e0f5a1b2c3d4e5f60718293a4b5c6d7e8")
    user = await factory.user("admin")
    await login(client, user["email"])  # over the test client's plain HTTP, before cookies become Secure
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "cookie_secure", True)
    monkeypatch.setattr(settings, "email_backend", "console")  # on-screen links, no email service
    monkeypatch.setattr(settings, "public_base_url", "https://pitchfund.example.com")
    assert (await client.get("/api/admin/system")).json()["warnings"] == []


# =============================================================================
# AI connection test - never holds a database transaction during the call
# =============================================================================
async def test_ai_connection_test_in_offline_mode(client, admin):
    for role in ("coach", "judge"):
        response = await client.post("/api/admin/system/test-ai", json={"role": role})
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is True and body["role"] == role and body["provider"] == "offline"
        assert "offline" in body["note"] and body["error"] is None
    invalid = await client.post("/api/admin/system/test-ai", json={"role": "teacher"})
    assert invalid.status_code == 422 and invalid.json()["error"]["field"] == "role"


class FakeClient:
    """Stands in for a provider SDK client. `outcome` is a response dict or an exception."""

    def __init__(self, outcome, owner_db=None, delay: float = 0.0) -> None:
        self.outcome = outcome
        self.owner_db = owner_db
        self.delay = delay
        self.calls: list[dict] = []
        self.open_transactions: int | None = None

    async def generate_json(self, **kwargs):
        self.calls.append(kwargs)
        if self.owner_db is not None:  # what does the API hold while the model "thinks"?
            self.open_transactions = await self.owner_db.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                "AND application_name = 'pitchfund-api' AND state LIKE 'idle in transaction%'"
            )
        if self.delay:
            await asyncio.sleep(self.delay)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return LLMResponse(data=self.outcome, raw_text="{}", provider="openai", model="gpt-test-0101", latency_ms=42)


@pytest.fixture
def online_ai(monkeypatch):
    """Pretend the Coach is an OpenAI model and the Judge a Claude model; return a setter
    that installs the fake client the next call will receive."""
    config = AIConfig(
        preset="custom",
        coach=ModelSpec("coach", "openai", "gpt-test"),
        judge=ModelSpec("judge", "anthropic", "claude-test"),
    )
    monkeypatch.setattr(admin_service, "get_ai_config", lambda: config)

    def install(fake: FakeClient) -> FakeClient:
        monkeypatch.setattr(admin_service, "get_client", lambda spec, **_: fake)
        return fake

    return install


async def test_ai_connection_test_success_holds_no_transaction(client, owner_db, admin, online_ai):
    fake = online_ai(FakeClient({"ok": True}, owner_db=owner_db))
    response = await client.post("/api/admin/system/test-ai", json={"role": "coach"})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True and body["provider"] == "openai" and body["model"] == "gpt-test-0101"
    assert body["latency_ms"] == 42 and body["family"] == "openai" and body["error"] is None
    call = fake.calls[0]
    assert call["schema"]["required"] == ["ok"] and call["schema"]["additionalProperties"] is False
    assert call["effort"] == "low" and call["max_tokens"] == 2000
    assert fake.open_transactions == 0  # SPEC 3: no transaction is held across a model call


@pytest.mark.parametrize(
    ("outcome", "kind", "message"),
    [
        (ProviderUnavailable("Anthropic is unavailable right now: RateLimitError"), "unavailable", "unavailable"),
        (ProviderConfigError("The Anthropic API key was rejected. Check ANTHROPIC_API_KEY."), "config", "API key"),
        (ProviderOutputError("The model did not return JSON."), "output", "JSON"),
        ({"ok": False}, "output", '{"ok": true}'),
        (RuntimeError("socket exploded with key sk-secret"), "unexpected", "Unexpected error"),
    ],
)
async def test_ai_connection_test_reports_provider_errors(client, admin, online_ai, outcome, kind, message):
    online_ai(FakeClient(outcome))
    response = await client.post("/api/admin/system/test-ai", json={"role": "judge"})
    assert response.status_code == 200  # a failed test is a result, not a server error
    body = response.json()
    assert body["ok"] is False and body["role"] == "judge"
    assert body["error_kind"] == kind and message in body["error"]
    assert "sk-secret" not in response.text  # unexpected errors never echo their details


async def test_ai_connection_test_times_out(client, admin, online_ai, monkeypatch):
    monkeypatch.setattr(admin_service, "AI_TEST_TIMEOUT_S", 0.05)
    online_ai(FakeClient({"ok": True}, delay=2))
    body = (await client.post("/api/admin/system/test-ai", json={"role": "coach"})).json()
    assert body["ok"] is False and body["error_kind"] == "timeout"


async def test_ai_connection_test_is_rate_limited(client, admin, monkeypatch):
    monkeypatch.setattr(admin_routes.AI_TEST_LIMITER, "limit", 1)
    assert (await client.post("/api/admin/system/test-ai", json={"role": "coach"})).status_code == 200
    blocked = await client.post("/api/admin/system/test-ai", json={"role": "coach"})
    assert blocked.status_code == 429 and blocked.json()["error"]["details"]["retry_after_seconds"] > 0


# =============================================================================
# Email outbox (console mode): lets an admin pass on links during testing
# =============================================================================
async def test_email_outbox_lists_unsent_links_newest_first_and_is_audited(client, factory, owner_db, admin):
    student = await factory.user("student")
    other = await factory.user("student")
    for email in (student["email"], other["email"]):
        sent = await client.post("/api/auth/forgot-password", json={"email": email})
        assert sent.status_code == 200, sent.text

    response = await client.get("/api/admin/email-outbox")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["backend"] == "console" and body["retention_days"] == settings.email_outbox_days
    assert [m["to"] for m in body["messages"][:2]] == [other["email"], student["email"]]  # newest first
    assert {(m["kind"], m["status"], m["link_withheld"]) for m in body["messages"]} == {("reset_password", "console", False)}
    assert all("/reset-password/" in (m["link"] or "") for m in body["messages"][:2])
    assert body["messages"][0]["error"] is None
    assert await owner_db.fetchval("SELECT count(*) FROM audit_log WHERE action = 'admin.outbox_viewed'") == 1

    assert len((await client.get("/api/admin/email-outbox", params={"limit": 1})).json()["messages"]) == 1


@pytest.mark.parametrize("role", ["lecturer", "student", "investor"])
async def test_email_outbox_is_for_admins_only(client, factory, role):
    user = await factory.user(role)
    await login(client, user["email"])
    assert (await client.get("/api/admin/email-outbox")).status_code == 403
