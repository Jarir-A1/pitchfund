"""Module A: the signed-in user's own pages - profile, password, sessions, the optional
demographics declaration (NFR6) and campaign data notices (FR33).

Requests go through the real HTTP API, so the security context and row-level security
apply exactly as in production. Database state is checked as the owner via `owner_db`."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from app.core import ratelimit
from app.db.session import user_session
from app.services import auth as auth_service
from tests.conftest import login
from tests.test_auth import COOKIE, browser


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    """In-memory counters live for the whole test process; start every test at zero."""
    ratelimit.reset_all()
    yield
    ratelimit.reset_all()


async def audit_rows(owner_db, action: str):
    return await owner_db.fetch("SELECT * FROM audit_log WHERE action = $1 ORDER BY id", action)


# =============================================================================
# Profile
# =============================================================================
async def test_profile_requires_a_session(client):
    assert (await client.get("/api/me/profile")).status_code == 401
    response = await client.patch("/api/me/profile", json={"full_name": "Someone"})
    assert response.status_code == 401 and response.json()["error"]["code"] == "NOT_AUTHENTICATED"


async def test_profile_shows_and_renames_the_signed_in_user(client, factory, owner_db):
    lecturer = await factory.user("lecturer", name="Aisha Rahman")
    await owner_db.execute("UPDATE users SET department = 'School of Business' WHERE id = $1", lecturer["id"])
    await login(client, lecturer["email"])

    profile = (await client.get("/api/me/profile")).json()
    assert profile["email"] == lecturer["email"] and profile["role"] == "lecturer"
    assert profile["department"] == "School of Business" and profile["email_verified"] is True
    assert profile["last_login_at"] is not None and profile["is_demo_account"] is False

    renamed = await client.patch("/api/me/profile", json={"full_name": "  Dr.  Aisha   Rahman "})
    assert renamed.status_code == 200 and renamed.json()["full_name"] == "Dr. Aisha Rahman"
    assert (await client.get("/api/auth/me")).json()["user"]["full_name"] == "Dr. Aisha Rahman"
    rows = await audit_rows(owner_db, "account.profile_updated")
    assert len(rows) == 1 and rows[0]["owner_lecturer_id"] is None and rows[0]["actor_user_id"] == lecturer["id"]

    # Saving the same name again is not a change, so nothing new is audited.
    await client.patch("/api/me/profile", json={"full_name": "Dr. Aisha Rahman"})
    assert len(await audit_rows(owner_db, "account.profile_updated")) == 1


async def test_profile_validation(client, factory):
    student = await factory.user("student")
    await login(client, student["email"])
    blank = await client.patch("/api/me/profile", json={"full_name": "   "})
    assert blank.status_code == 422
    assert blank.json()["error"]["field"] == "full_name" and blank.json()["error"]["message"] == "Enter your full name."
    too_long = await client.patch("/api/me/profile", json={"full_name": "x" * 201})
    assert too_long.status_code == 422 and too_long.json()["error"]["code"] == "VALIDATION_ERROR"
    assert (await client.patch("/api/me/profile", json={})).status_code == 422


# =============================================================================
# Password change
# =============================================================================
async def test_password_change_signs_out_every_other_browser(client, factory, owner_db):
    student = await factory.user("student")
    async with browser() as laptop:
        await login(laptop, student["email"])
        await login(client, student["email"])
        response = await client.post(
            "/api/me/password", json={"current_password": "Passw0rd!", "new_password": "Kopi4Life2026"}
        )
        assert response.status_code == 200, response.text
        assert response.json() == {
            "message": "Your password has been changed and signed out 1 other session.",
            "other_sessions_revoked": 1,
        }
        assert (await client.get("/api/auth/me")).status_code == 200  # this browser stays signed in
        assert (await laptop.get("/api/auth/me")).status_code == 401

    assert (await client.post("/api/auth/login", json={"email": student["email"], "password": "Passw0rd!"})).status_code == 401
    await login(client, student["email"], "Kopi4Life2026")
    rows = await audit_rows(owner_db, "auth.password_changed")
    assert len(rows) == 1 and rows[0]["actor_user_id"] == student["id"]


@pytest.mark.parametrize(
    ("body", "status", "code", "field"),
    [
        ({"current_password": "wrong-one-1", "new_password": "Kopi4Life2026"}, 400, "WRONG_PASSWORD", "current_password"),
        ({"current_password": "Passw0rd!", "new_password": "short1"}, 422, "WEAK_PASSWORD", "new_password"),
        ({"current_password": "Passw0rd!", "new_password": "Passw0rd!"}, 422, "WEAK_PASSWORD", "new_password"),
        ({"current_password": "Passw0rd!"}, 422, "VALIDATION_ERROR", "new_password"),
    ],
)
async def test_password_change_errors(client, factory, owner_db, body, status, code, field):
    student = await factory.user("student")
    before = await owner_db.fetchval("SELECT password_hash FROM users WHERE id = $1", student["id"])
    await login(client, student["email"])
    response = await client.post("/api/me/password", json=body)
    assert response.status_code == status
    assert response.json()["error"]["code"] == code and response.json()["error"]["field"] == field
    assert await owner_db.fetchval("SELECT password_hash FROM users WHERE id = $1", student["id"]) == before


async def test_demo_accounts_keep_their_published_password(client, factory):
    demo = await factory.user("student", demo_key="student")
    await login(client, demo["email"])
    response = await client.post("/api/me/password", json={"current_password": "Passw0rd!", "new_password": "Kopi4Life2026"})
    assert response.status_code == 403 and response.json()["error"]["code"] == "DEMO_ACCOUNT_LOCKED"


async def test_password_change_is_rate_limited(client, factory, monkeypatch):
    student = await factory.user("student")
    await login(client, student["email"])
    monkeypatch.setattr(auth_service.PASSWORD_CHANGE_LIMITER, "limit", 2)
    for _ in range(2):
        wrong = await client.post("/api/me/password", json={"current_password": "guess1234", "new_password": "Kopi4Life2026"})
        assert wrong.status_code == 400
    blocked = await client.post("/api/me/password", json={"current_password": "Passw0rd!", "new_password": "Kopi4Life2026"})
    assert blocked.status_code == 429 and blocked.json()["error"]["code"] == "RATE_LIMITED"


# =============================================================================
# Sessions
# =============================================================================
async def test_sessions_are_listed_without_tokens_and_others_can_be_revoked(client, factory, owner_db):
    student = await factory.user("student")
    async with browser() as phone:
        await login(phone, student["email"])
        await login(client, student["email"])
        listed = (await client.get("/api/me/sessions")).json()["sessions"]
        assert len(listed) == 2 and [s["current"] for s in listed].count(True) == 1
        assert all("token" not in s and "token_hash" not in s for s in listed)
        assert client.cookies.get(COOKIE) not in str(listed)

        revoked = await client.post("/api/me/sessions/revoke-others")
        assert revoked.status_code == 200 and revoked.json()["sessions_revoked"] == 1
        assert (await phone.get("/api/auth/me")).status_code == 401
    remaining = (await client.get("/api/me/sessions")).json()["sessions"]
    assert len(remaining) == 1 and remaining[0]["current"] is True
    assert len(await audit_rows(owner_db, "auth.sessions_revoked")) == 1

    # Nothing left to revoke: still a success, and nothing is audited.
    again = await client.post("/api/me/sessions/revoke-others")
    assert again.json()["sessions_revoked"] == 0
    assert len(await audit_rows(owner_db, "auth.sessions_revoked")) == 1


# =============================================================================
# Demographics (NFR6) - optional, consented, readable only by the person
# =============================================================================
async def test_demographics_round_trip(client, factory, owner_db):
    student = await factory.user("student")
    await login(client, student["email"])

    empty = (await client.get("/api/me/demographics")).json()
    assert empty["declared"] is False and empty["language_background"] is None
    assert "english_additional" in empty["language_options"] and "international" in empty["residency_options"]
    assert "fewer than three teams" in empty["purpose"]

    saved = await client.put(
        "/api/me/demographics",
        json={"language_background": "english_additional", "residency": "international", "consent": True},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["declared"] is True and saved.json()["residency"] == "international"
    assert saved.json()["consented_at"] is not None

    updated = await client.put(
        "/api/me/demographics", json={"language_background": "english_first", "residency": "prefer_not", "consent": True}
    )
    assert updated.json()["language_background"] == "english_first"
    row = await owner_db.fetchrow("SELECT * FROM user_demographics WHERE user_id = $1", student["id"])
    assert (row["language_background"], row["residency"]) == ("english_first", "prefer_not")

    # The audit trail records THAT consent was given, never the answers themselves.
    consents = await audit_rows(owner_db, "account.demographics_consented")
    assert len(consents) == 2 and all(r["payload"] in ("{}", {}) for r in consents)
    assert "english" not in str([dict(r) for r in consents])

    withdrawn = await client.delete("/api/me/demographics")
    assert withdrawn.status_code == 200 and withdrawn.json()["declared"] is False
    assert await owner_db.fetchval("SELECT count(*) FROM user_demographics") == 0
    assert len(await audit_rows(owner_db, "account.demographics_withdrawn")) == 1
    # Deleting again is harmless.
    assert (await client.delete("/api/me/demographics")).status_code == 200


async def test_demographics_need_explicit_consent_and_valid_answers(client, factory, owner_db):
    student = await factory.user("student")
    await login(client, student["email"])
    no_consent = await client.put(
        "/api/me/demographics", json={"language_background": "english_first", "residency": "domestic", "consent": False}
    )
    assert no_consent.status_code == 422
    assert no_consent.json()["error"]["code"] == "CONSENT_REQUIRED" and no_consent.json()["error"]["field"] == "consent"
    missing = await client.put("/api/me/demographics", json={"language_background": "english_first", "residency": "domestic"})
    assert missing.status_code == 422 and missing.json()["error"]["field"] == "consent"
    invalid = await client.put(
        "/api/me/demographics", json={"language_background": "klingon", "residency": "domestic", "consent": True}
    )
    assert invalid.status_code == 422 and invalid.json()["error"]["field"] == "language_background"
    assert await owner_db.fetchval("SELECT count(*) FROM user_demographics") == 0


@pytest.mark.parametrize("role", ["lecturer", "investor", "admin"])
async def test_demographics_are_for_students_only(client, factory, role):
    user = await factory.user(role)
    await login(client, user["email"])
    assert (await client.get("/api/me/demographics")).status_code == 403
    response = await client.put(
        "/api/me/demographics", json={"language_background": "english_first", "residency": "domestic", "consent": True}
    )
    assert response.status_code == 403 and response.json()["error"]["code"] == "FORBIDDEN"


async def test_nobody_else_can_read_an_individual_declaration(client, factory):
    """Row-level security (policy pf_own_row): even the student's own lecturer cannot read
    the row; the fairness audit only ever sees k-anonymous team groups."""
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(lecturer["id"], status="open")
    student, classmate = await factory.user("student"), await factory.user("student")
    await factory.team(campaign, lecturer["id"], members=[student["id"], classmate["id"]])
    await login(client, student["email"])
    await client.put(
        "/api/me/demographics", json={"language_background": "english_additional", "residency": "domestic", "consent": True}
    )
    for user_id, role in ((lecturer["id"], "lecturer"), (classmate["id"], "student")):
        async with user_session(user_id, role) as (session, _):
            assert (await session.execute(text("SELECT count(*) FROM user_demographics"))).scalar() == 0
    async with user_session(student["id"], "student") as (session, _):
        assert (await session.execute(text("SELECT count(*) FROM user_demographics"))).scalar() == 1


# =============================================================================
# Data notices (FR33)
# =============================================================================
async def _campaign_with_student(factory, *, status="open", **fields):
    lecturer = await factory.user("lecturer", name="Dr. Aisha Rahman")
    campaign = await factory.campaign(lecturer["id"], title="ENT301 Startup Challenge", **fields)
    student = await factory.user("student")
    await factory.team(campaign, lecturer["id"], name="Bubble Tea Bros", members=[student["id"]])
    if status != "draft":
        await factory.advance(campaign, status)
    return lecturer, campaign, student


async def test_participant_reads_and_acknowledges_the_default_notice(client, factory, owner_db):
    lecturer, campaign, student = await _campaign_with_student(factory, retention_days=180)
    await login(client, student["email"])

    notice = (await client.get(f"/api/me/notices/{campaign}")).json()
    assert notice["is_default_text"] is True and notice["settings_version"] == 1
    assert "ENT301 Startup Challenge" in notice["text"] and "Dr. Aisha Rahman" in notice["text"]
    assert "kept for 180 days" in notice["text"] and "never used to train" in notice["text"]
    assert (notice["acknowledged"], notice["can_acknowledge"], notice["last_acknowledged_version"]) == (False, True, None)

    acked = await client.post(f"/api/me/notices/{campaign}/ack")
    assert acked.status_code == 200, acked.text
    body = acked.json()
    assert body["acknowledged"] is True and body["acknowledged_at"] and body["can_acknowledge"] is False
    assert body["last_acknowledged_version"] == 1

    rows = await audit_rows(owner_db, "notice.acknowledged")
    assert len(rows) == 1 and rows[0]["owner_lecturer_id"] == lecturer["id"] and rows[0]["campaign_id"] == campaign
    memberships = (await client.get("/api/auth/me")).json()["memberships"]
    assert memberships[0]["notice_acknowledged"] is True

    # Idempotent: a second click (or a second tab) adds nothing.
    assert (await client.post(f"/api/me/notices/{campaign}/ack")).status_code == 200
    assert await owner_db.fetchval("SELECT count(*) FROM notice_acknowledgements") == 1
    assert len(await audit_rows(owner_db, "notice.acknowledged")) == 1


async def test_a_settings_change_asks_for_a_new_acknowledgement(client, factory, owner_db):
    _, campaign, student = await _campaign_with_student(factory)
    await login(client, student["email"])
    await client.post(f"/api/me/notices/{campaign}/ack")
    await owner_db.execute("UPDATE campaigns SET settings_version = 2 WHERE id = $1", campaign)

    notice = (await client.get(f"/api/me/notices/{campaign}")).json()
    assert (notice["settings_version"], notice["acknowledged"], notice["last_acknowledged_version"]) == (2, False, 1)
    assert (await client.get("/api/auth/me")).json()["memberships"][0]["notice_acknowledged"] is False
    await client.post(f"/api/me/notices/{campaign}/ack")
    versions = await owner_db.fetch("SELECT settings_version FROM notice_acknowledgements ORDER BY settings_version")
    assert [r["settings_version"] for r in versions] == [1, 2]


async def test_custom_notice_text_and_investor_acknowledgement(client, factory):
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(
        lecturer["id"], status="funding", external_investors_enabled=True, data_notice="  Our own wording.  "
    )
    investor = await factory.user("investor")
    await factory.wallet(campaign, investor["id"], lecturer["id"], kind="investor")
    await login(client, investor["email"])
    notice = (await client.get(f"/api/me/notices/{campaign}")).json()
    assert notice["text"] == "Our own wording." and notice["is_default_text"] is False
    assert (await client.post(f"/api/me/notices/{campaign}/ack")).json()["acknowledged"] is True


async def test_notices_stay_inside_the_campaign_and_the_tenant(client, factory):
    lecturer_a, campaign, _ = await _campaign_with_student(factory)
    outsider = await factory.user("student")
    lecturer_b = await factory.user("lecturer")
    admin = await factory.user("admin")

    # Row-level security hides the campaign completely: not even its existence leaks.
    for user in (outsider, lecturer_b):
        await login(client, user["email"])
        response = await client.get(f"/api/me/notices/{campaign}")
        assert response.status_code == 404 and response.json()["error"]["code"] == "NOT_FOUND"
        assert (await client.post(f"/api/me/notices/{campaign}/ack")).status_code in (403, 404)

    await login(client, admin["email"])
    assert (await client.get(f"/api/me/notices/{campaign}")).status_code == 403

    # The owning lecturer may preview the notice but has nothing to acknowledge.
    await login(client, lecturer_a["email"])
    preview = (await client.get(f"/api/me/notices/{campaign}")).json()
    assert preview["can_acknowledge"] is False
    assert (await client.post(f"/api/me/notices/{campaign}/ack")).status_code == 403


async def test_investor_cannot_open_a_notice_when_external_investors_are_off(client, factory):
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(lecturer["id"], status="funding", external_investors_enabled=False)
    investor = await factory.user("investor")
    await factory.wallet(campaign, investor["id"], lecturer["id"], kind="investor")
    await login(client, investor["email"])
    response = await client.get(f"/api/me/notices/{campaign}")
    assert response.status_code == 403 and "External investors" in response.json()["error"]["message"]


async def test_archived_campaign_notice_is_read_only(client, factory, owner_db):
    _, campaign, student = await _campaign_with_student(factory, status="archived")
    await login(client, student["email"])
    notice = (await client.get(f"/api/me/notices/{campaign}")).json()
    assert notice["acknowledged"] is False and notice["can_acknowledge"] is False
    response = await client.post(f"/api/me/notices/{campaign}/ack")
    assert response.status_code == 409 and response.json()["error"]["code"] == "INVALID_STATE"
    assert "Archived" in response.json()["error"]["message"]
    assert await owner_db.fetchval("SELECT count(*) FROM notice_acknowledgements") == 0


async def test_notice_rejects_a_malformed_campaign_id(client, factory):
    student = await factory.user("student")
    await login(client, student["email"])
    response = await client.get("/api/me/notices/not-a-uuid")
    assert response.status_code == 422 and response.json()["error"]["field"] == "campaign_id"
