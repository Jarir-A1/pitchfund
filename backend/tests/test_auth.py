"""Module A: sign-in sessions, sign-up, email links, password reset and joining a team.

Every test goes through the real HTTP API (and therefore the real security context and
row-level security). Database state is checked as the owner through `owner_db`."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import timedelta

import httpx
import pytest
from argon2 import PasswordHasher

from app.config import settings
from app.core import ratelimit
from app.core.errors import RateLimited
from app.core.ratelimit import SlidingWindowLimiter
from app.core.security import hash_token
from app.schemas.teams import MAX_TEAM_SIZE
from app.services import auth as auth_service
from tests.conftest import login, outbox
from tests.test_campaigns import invest, withdraw

COOKIE = settings.session_cookie_name


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    """In-memory counters live for the whole test process; start every test at zero."""
    ratelimit.reset_all()
    yield
    ratelimit.reset_all()


@asynccontextmanager
async def browser(token: str | None = None):
    """A second, independent browser (own cookie jar), optionally holding a session token."""
    from app.main import app

    headers = {"X-PF-Request": "1"}
    if token:
        headers["Cookie"] = f"{COOKIE}={token}"
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver", headers=headers) as c:
        yield c


def set_cookie_header(response: httpx.Response) -> str:
    headers = [h for h in response.headers.get_list("set-cookie") if h.startswith(f"{COOKIE}=")]
    assert headers, "the response did not set the session cookie"
    return headers[-1]


def link_token(link: str) -> str:
    return link.rstrip("/").rsplit("/", 1)[-1]


async def session_rows(owner_db, user_id):
    return await owner_db.fetch(
        "SELECT * FROM auth_sessions WHERE user_id = $1 ORDER BY created_at", user_id
    )


# =============================================================================
# Sign-in and sessions
# =============================================================================
async def test_login_sets_httponly_session_cookie_and_stores_only_a_hash(client, factory, owner_db):
    student = await factory.user("student", name="Amir Hakim")
    response = await login(client, student["email"])

    body = response.json()
    assert body["user"]["email"] == student["email"]
    assert body["user"]["role"] == "student" and body["user"]["email_verified"] is True
    header = set_cookie_header(response).lower()
    assert "httponly" in header and "samesite=lax" in header and "path=/" in header
    assert "max-age" not in header  # no "remember me": a browser-session cookie
    assert "secure" not in header  # COOKIE_SECURE is off in tests (plain http)

    token = client.cookies.get(COOKIE)
    rows = await session_rows(owner_db, student["id"])
    assert len(rows) == 1
    assert rows[0]["token_hash"] == hash_token(token) and rows[0]["token_hash"] != token
    lifetime = rows[0]["expires_at"] - rows[0]["created_at"]
    assert abs(lifetime - timedelta(hours=settings.session_hours)) < timedelta(minutes=1)
    assert await owner_db.fetchval("SELECT last_login_at FROM users WHERE id = $1", student["id"]) is not None


async def test_remember_me_sets_a_persistent_cookie(client, factory, owner_db):
    student = await factory.user("student")
    response = await client.post(
        "/api/auth/login", json={"email": student["email"], "password": "Passw0rd!", "remember": True}
    )
    assert response.status_code == 200
    assert f"max-age={settings.remember_me_days * 86400}" in set_cookie_header(response).lower()
    row = (await session_rows(owner_db, student["id"]))[0]
    assert row["expires_at"] - row["created_at"] > timedelta(days=settings.remember_me_days - 1)


async def test_cookie_is_marked_secure_when_configured(client, factory, monkeypatch):
    student = await factory.user("student")
    monkeypatch.setattr(settings, "cookie_secure", True)
    response = await client.post("/api/auth/login", json={"email": student["email"], "password": "Passw0rd!"})
    assert response.status_code == 200
    assert "secure" in set_cookie_header(response).lower()


async def test_unknown_email_and_wrong_password_get_the_same_answer(client, factory):
    student = await factory.user("student")
    wrong = await client.post("/api/auth/login", json={"email": student["email"], "password": "nope12345"})
    unknown = await client.post("/api/auth/login", json={"email": "ghost@mail.apu.edu.my", "password": "nope12345"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    error = wrong.json()["error"]
    assert error["code"] == "INVALID_CREDENTIALS" and error["field"] == "password"
    assert error["message"] == "The email or password is incorrect."
    assert COOKIE not in client.cookies


async def test_login_email_is_case_insensitive_and_validated(client, factory):
    student = await factory.user("student")
    ok = await client.post("/api/auth/login", json={"email": "  " + student["email"].upper(), "password": "Passw0rd!"})
    assert ok.status_code == 200
    bad = await client.post("/api/auth/login", json={"email": "not-an-email", "password": "x"})
    assert bad.status_code == 422 and bad.json()["error"]["field"] == "email"


async def test_invited_account_is_told_to_activate(client, factory):
    invited = await factory.user("lecturer", password=None)
    response = await client.post("/api/auth/login", json={"email": invited["email"], "password": "whatever1"})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "ACCOUNT_NOT_ACTIVATED"
    assert "invitation" in response.json()["error"]["message"]


async def test_deactivated_account_is_only_revealed_with_the_right_password(client, factory):
    lecturer = await factory.user("lecturer", active=False)
    wrong = await client.post("/api/auth/login", json={"email": lecturer["email"], "password": "wrong1234"})
    assert wrong.status_code == 401 and wrong.json()["error"]["code"] == "INVALID_CREDENTIALS"
    right = await client.post("/api/auth/login", json={"email": lecturer["email"], "password": "Passw0rd!"})
    assert right.status_code == 403 and right.json()["error"]["code"] == "ACCOUNT_DEACTIVATED"


async def test_login_is_rate_limited_per_address_and_email(client, factory):
    student = await factory.user("student")
    other = await factory.user("student")
    limit = settings.login_rate_limit_per_minute
    for _ in range(limit):
        r = await client.post("/api/auth/login", json={"email": student["email"], "password": "wrong1234"})
        assert r.status_code == 401
    blocked = await client.post("/api/auth/login", json={"email": student["email"], "password": "Passw0rd!"})
    assert blocked.status_code == 429
    error = blocked.json()["error"]
    assert error["code"] == "RATE_LIMITED" and 0 < error["details"]["retry_after_seconds"] <= 60
    assert "wait" in error["message"]
    # Another account from the same network is not punished.
    assert (await client.post("/api/auth/login", json={"email": other["email"], "password": "Passw0rd!"})).status_code == 200


async def test_successful_login_clears_the_failure_counter(client, factory):
    student = await factory.user("student")
    for _ in range(settings.login_rate_limit_per_minute - 1):
        await client.post("/api/auth/login", json={"email": student["email"], "password": "wrong1234"})
    await login(client, student["email"])
    for _ in range(settings.login_rate_limit_per_minute - 1):
        r = await client.post("/api/auth/login", json={"email": student["email"], "password": "wrong1234"})
        assert r.status_code == 401  # the earlier failures no longer count


async def test_sliding_window_limiter_unit():
    now = [1000.0]
    limiter = SlidingWindowLimiter(
        "unit", limit=2, window_s=60, message="Wait {wait}.", clock=lambda: now[0], max_keys=3, backend="memory"
    )
    await limiter.hit("a")
    now[0] += 10
    await limiter.hit("a")
    with pytest.raises(RateLimited) as refused:
        await limiter.hit("a")
    assert refused.value.details["retry_after_seconds"] == 50 and refused.value.message == "Wait 50 seconds."
    assert await limiter.try_hit("a") is False
    now[0] += 50.5  # the first attempt left the window
    assert await limiter.retry_after("a") == 0 and await limiter.try_hit("a") is True
    await limiter.reset("a")
    await limiter.check("a")  # no error
    for key in ("k1", "k2", "k3", "k4"):
        await limiter.hit(key)
    assert len(limiter) <= 3  # least recently used keys are evicted
    assert ratelimit.human_wait(1) == "1 second" and ratelimit.human_wait(61) == "2 minutes"


async def test_logout_revokes_the_session_and_deletes_the_cookie(client, factory, owner_db):
    student = await factory.user("student")
    await login(client, student["email"])
    token = client.cookies.get(COOKIE)
    response = await client.post("/api/auth/logout")
    assert response.status_code == 200
    header = set_cookie_header(response).lower()
    assert "max-age=0" in header or "expires=thu, 01 jan 1970" in header
    assert (await session_rows(owner_db, student["id"]))[0]["revoked_at"] is not None
    async with browser(token) as old:
        assert (await old.get("/api/auth/me")).status_code == 401
    # Signing out without a session still succeeds (e.g. after it expired).
    assert (await client.post("/api/auth/logout")).status_code == 200


async def test_expired_session_is_rejected(client, factory, owner_db):
    student = await factory.user("student")
    await login(client, student["email"])
    await owner_db.execute("UPDATE auth_sessions SET expires_at = now() - interval '1 minute' WHERE user_id = $1", student["id"])
    response = await client.get("/api/auth/me")
    assert response.status_code == 401 and response.json()["error"]["code"] == "NOT_AUTHENTICATED"


async def test_signing_in_again_replaces_the_browsers_previous_session(client, factory, owner_db):
    student = await factory.user("student")
    await login(client, student["email"])
    await login(client, student["email"])
    rows = await session_rows(owner_db, student["id"])
    assert len(rows) == 2 and rows[0]["revoked_at"] is not None and rows[1]["revoked_at"] is None


async def test_outdated_password_hash_is_upgraded_on_login(client, factory, owner_db):
    student = await factory.user("student")
    weak = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash("Passw0rd!")
    await owner_db.execute("UPDATE users SET password_hash = $2 WHERE id = $1", student["id"], weak)
    await login(client, student["email"])
    upgraded = await owner_db.fetchval("SELECT password_hash FROM users WHERE id = $1", student["id"])
    assert upgraded != weak and "m=65536" in upgraded
    await client.post("/api/auth/logout")
    await login(client, student["email"])  # the new hash still accepts the password


async def test_staff_sign_ins_are_audited_and_student_sign_ins_are_not(client, factory, owner_db):
    lecturer = await factory.user("lecturer")
    student = await factory.user("student")
    await login(client, lecturer["email"])
    await login(client, student["email"])
    rows = await owner_db.fetch("SELECT action, owner_lecturer_id, actor_user_id FROM audit_log")
    assert [(r["action"], r["owner_lecturer_id"], r["actor_user_id"]) for r in rows] == [
        ("auth.login", None, lecturer["id"])
    ]


# =============================================================================
# GET /auth/me - row-level security decides the memberships (NFR1)
# =============================================================================
async def test_me_requires_a_session(client):
    response = await client.get("/api/auth/me")
    assert response.status_code == 401 and response.json()["error"]["code"] == "NOT_AUTHENTICATED"


async def test_me_shows_each_role_only_its_own_campaigns(client, factory):
    lecturer_a = await factory.user("lecturer", name="Dr. Aisha")
    lecturer_b = await factory.user("lecturer", name="Mr. Rahman")
    c1 = await factory.campaign(lecturer_a["id"], title="ENT301 Startup Challenge", status="open")
    c2 = await factory.campaign(lecturer_a["id"], title="Another cohort", status="open")
    c3 = await factory.campaign(lecturer_b["id"], title="B's campaign", status="open")
    student = await factory.user("student")
    team = await factory.team(c1, lecturer_a["id"], name="Bubble Tea Bros", members=[student["id"]])
    await factory.team(c2, lecturer_a["id"], name="Not mine")

    await login(client, student["email"])
    me = (await client.get("/api/auth/me")).json()
    assert [m["title"] for m in me["memberships"]] == ["ENT301 Startup Challenge"]
    membership = me["memberships"][0]
    assert membership["team_id"] == str(team) and membership["team_name"] == "Bubble Tea Bros"
    assert membership["owner_name"] == "Dr. Aisha" and membership["role"] == "student"
    assert membership["notice_acknowledged"] is False
    assert set(me) == {"user", "memberships"}  # no demo-mode fields any more

    await login(client, lecturer_a["email"])
    titles = {m["title"] for m in (await client.get("/api/auth/me")).json()["memberships"]}
    assert titles == {"ENT301 Startup Challenge", "Another cohort"}
    await login(client, lecturer_b["email"])
    memberships = (await client.get("/api/auth/me")).json()["memberships"]
    assert [m["campaign_id"] for m in memberships] == [str(c3)]


async def test_me_lists_investor_campaigns_only_while_external_investors_are_enabled(client, factory, owner_db):
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(lecturer["id"], status="funding", external_investors_enabled=True)
    investor = await factory.user("investor")
    await factory.wallet(campaign, investor["id"], lecturer["id"], kind="investor")
    await login(client, investor["email"])
    memberships = (await client.get("/api/auth/me")).json()["memberships"]
    assert [(m["campaign_id"], m["role"], m["team_id"]) for m in memberships] == [(str(campaign), "investor", None)]

    await owner_db.execute("UPDATE campaigns SET external_investors_enabled = false WHERE id = $1", campaign)
    assert (await client.get("/api/auth/me")).json()["memberships"] == []


# =============================================================================
# Sign-up and email verification (FR1, FR5)
# =============================================================================
async def test_signup_creates_an_unverified_student_and_sends_a_verification_link(client, owner_db):
    response = await client.post(
        "/api/auth/signup",
        json={"full_name": "  Siti   Aminah ", "email": "TP090001@mail.apu.edu.my", "password": "Kopi4Life"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["email"] == "tp090001@mail.apu.edu.my" and body["dev_link"]
    row = await owner_db.fetchrow("SELECT * FROM users WHERE email = 'tp090001@mail.apu.edu.my'")
    assert row["role"] == "student" and row["full_name"] == "Siti Aminah" and row["email_verified_at"] is None
    mail = (await outbox(owner_db))[-1]
    assert mail.to == "tp090001@mail.apu.edu.my" and mail.link == body["dev_link"] and mail.kind == "verify_email"
    assert COOKIE not in client.cookies  # sign-up does not sign in (it must not reveal existing accounts)

    signed_in = await login(client, "tp090001@mail.apu.edu.my", "Kopi4Life")
    assert signed_in.json()["user"]["email_verified"] is False  # may sign in before verifying

    verify = await client.post("/api/auth/verify-email", json={"token": link_token(body["dev_link"])})
    assert verify.status_code == 200 and verify.json() == {
        "email": "tp090001@mail.apu.edu.my", "verified": True, "already_verified": False,
    }
    again = await client.post("/api/auth/verify-email", json={"token": link_token(body["dev_link"])})
    assert again.status_code == 200 and again.json()["already_verified"] is True
    assert (await client.get("/api/auth/me")).json()["user"]["email_verified"] is True
    actions = [r["action"] for r in await owner_db.fetch("SELECT action FROM audit_log ORDER BY id")]
    assert actions == ["auth.signup", "auth.email_verified"]


async def test_signup_is_for_university_students_only(client):
    """FR1: no self-service account can get lecturer rights; sign-up needs a student domain."""
    response = await client.post(
        "/api/auth/signup", json={"full_name": "Pretend Lecturer", "email": "boss@apu.edu.my", "password": "Kopi4Life"}
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "NOT_UNIVERSITY_EMAIL" and response.json()["error"]["field"] == "email"


@pytest.mark.parametrize(
    ("password", "hint"),
    [("short1", "at least 8"), ("password", "too common"), ("onlyletters", "letters and numbers"), ("xtp090002x9", "email name")],
)
async def test_signup_rejects_weak_passwords(client, password, hint):
    response = await client.post(
        "/api/auth/signup", json={"full_name": "Siti", "email": "tp090002@mail.apu.edu.my", "password": password}
    )
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "WEAK_PASSWORD" and error["field"] == "password" and hint in error["message"]


async def test_signup_form_validation(client):
    empty_name = await client.post(
        "/api/auth/signup", json={"full_name": "   ", "email": "tp090003@mail.apu.edu.my", "password": "Kopi4Life"}
    )
    assert empty_name.status_code == 422 and empty_name.json()["error"]["field"] == "full_name"
    assert empty_name.json()["error"]["message"] == "Enter your full name."
    bad_email = await client.post("/api/auth/signup", json={"full_name": "A", "email": "tp@", "password": "Kopi4Life"})
    assert bad_email.status_code == 422 and bad_email.json()["error"]["field"] == "email"


async def test_signup_with_a_registered_email_reveals_nothing(client, factory, owner_db):
    student = await factory.user("student")
    invited = await factory.user("student", password=None)
    before = await owner_db.fetchval("SELECT password_hash FROM users WHERE id = $1", student["id"])
    fresh = await client.post(
        "/api/auth/signup", json={"full_name": "New", "email": "tp090004@mail.apu.edu.my", "password": "Kopi4Life"}
    )
    taken = await client.post(
        "/api/auth/signup", json={"full_name": "Imposter", "email": student["email"], "password": "Kopi4Life"}
    )
    assert taken.status_code == fresh.status_code == 201
    assert taken.json()["message"] == fresh.json()["message"].replace("tp090004@mail.apu.edu.my", student["email"])
    assert taken.json()["dev_link"] is None
    assert await owner_db.fetchval("SELECT password_hash FROM users WHERE id = $1", student["id"]) == before
    mail = (await outbox(owner_db))[-1]
    assert mail.to == student["email"] and "already have" in mail.subject

    # An invited (not yet activated) account gets a fresh invitation, never a password.
    await client.post("/api/auth/signup", json={"full_name": "X", "email": invited["email"], "password": "Kopi4Life"})
    assert await owner_db.fetchval("SELECT password_hash FROM users WHERE id = $1", invited["id"]) is None
    assert "/invite/" in (await outbox(owner_db))[-1].link


async def test_signup_is_rate_limited_per_network(client, monkeypatch):
    monkeypatch.setattr(auth_service.SIGNUP_LIMITER, "limit", 2)
    for i in range(2):
        r = await client.post(
            "/api/auth/signup", json={"full_name": "S", "email": f"tp09100{i}@mail.apu.edu.my", "password": "Kopi4Life"}
        )
        assert r.status_code == 201
    third = await client.post(
        "/api/auth/signup", json={"full_name": "S", "email": "tp091009@mail.apu.edu.my", "password": "Kopi4Life"}
    )
    assert third.status_code == 429 and "retry_after_seconds" in third.json()["error"]["details"]


async def test_verification_link_errors(client, factory, owner_db):
    unknown = await client.post("/api/auth/verify-email", json={"token": "made-up-token-value"})
    assert unknown.status_code == 404 and unknown.json()["error"]["code"] == "VERIFY_INVALID"

    student = await factory.user("student", verified=False)
    await login(client, student["email"])
    sent = await client.post("/api/auth/verify-email/resend")
    assert sent.status_code == 200 and sent.json()["dev_link"]
    await owner_db.execute("UPDATE email_tokens SET expires_at = now() - interval '1 hour'")
    expired = await client.post("/api/auth/verify-email", json={"token": link_token(sent.json()["dev_link"])})
    assert expired.status_code == 410 and expired.json()["error"]["code"] == "VERIFY_EXPIRED"


async def test_resend_verification(client, factory, monkeypatch):
    verified = await factory.user("student")
    await login(client, verified["email"])
    response = await client.post("/api/auth/verify-email/resend")
    assert response.status_code == 200 and response.json()["dev_link"] is None
    assert "already verified" in response.json()["message"]

    unverified = await factory.user("student", verified=False)
    await login(client, unverified["email"])
    monkeypatch.setattr(auth_service.VERIFY_RESEND_LIMITER, "limit", 1)
    assert (await client.post("/api/auth/verify-email/resend")).status_code == 200
    assert (await client.post("/api/auth/verify-email/resend")).status_code == 429


# =============================================================================
# Invitations (end to end through the console email outbox)
# =============================================================================
async def test_invitation_flow_end_to_end(client, factory, owner_db):
    admin = await factory.user("admin", name="Nurul Huda")
    await login(client, admin["email"])
    invited = await client.post(
        "/api/admin/lecturers", json={"full_name": "Dr Chong", "email": "chong.mw@apu.edu.my", "department": "SoB"}
    )
    assert invited.status_code == 201
    email = (await outbox(owner_db))[-1]
    assert email.to == "chong.mw@apu.edu.my" and email.link == invited.json()["invite"]["dev_link"]
    token = link_token(email.link)

    async with browser() as newcomer:
        details = await newcomer.get(f"/api/auth/invite/{token}")
        assert details.status_code == 200
        assert details.json() | {"expires_at": None} == {
            "valid": True, "code": None, "message": None, "email": "chong.mw@apu.edu.my", "full_name": "Dr Chong",
            "role": "lecturer", "campaign_title": None, "team_name": None, "invited_by": "Nurul Huda",
            "expires_at": None,
        }
        accepted = await newcomer.post(
            f"/api/auth/invite/{token}/accept", json={"full_name": "Dr. Chong Mei Wah", "password": "Rubric2026"}
        )
        assert accepted.status_code == 200
        assert accepted.json()["user"]["role"] == "lecturer" and accepted.json()["user"]["email_verified"] is True
        me = (await newcomer.get("/api/auth/me")).json()
        assert me["user"]["full_name"] == "Dr. Chong Mei Wah"

        used = await newcomer.post(f"/api/auth/invite/{token}/accept", json={"password": "Rubric2027"})
        assert used.status_code == 410 and used.json()["error"]["code"] == "INVITE_USED"
        again = (await newcomer.get(f"/api/auth/invite/{token}")).json()
        assert again["valid"] is False and again["code"] == "INVITE_USED"
    assert (await login(client, "chong.mw@apu.edu.my", "Rubric2026")).status_code == 200
    actions = [r["action"] for r in await owner_db.fetch("SELECT action FROM audit_log ORDER BY id")]
    assert "lecturer.invited" in actions and "auth.invite_accepted" in actions


async def _raw_invite(owner_db, user_id, *, created_by=None, payload="{}", expires="now() + interval '7 days'") -> str:
    raw = f"raw-test-token-{user_id}"
    await owner_db.execute(
        f"""INSERT INTO email_tokens (user_id, purpose, token_hash, payload, expires_at, created_by)
            VALUES ($1, 'invite', $2, $3::jsonb, {expires}, $4)""",
        user_id, hash_token(raw), payload, created_by,
    )
    return raw


async def test_expired_and_unknown_invitations(client, factory, owner_db):
    lecturer = await factory.user("lecturer", name="Dr. Aisha")
    student = await factory.user("student", password=None)
    token = await _raw_invite(owner_db, student["id"], created_by=lecturer["id"], expires="now() - interval '1 day'")
    details = (await client.get(f"/api/auth/invite/{token}")).json()
    assert details["valid"] is False and details["code"] == "INVITE_EXPIRED" and "Dr. Aisha" in details["message"]
    accept = await client.post(f"/api/auth/invite/{token}/accept", json={"password": "Kopi4Life"})
    assert accept.status_code == 410 and accept.json()["error"]["code"] == "INVITE_EXPIRED"

    for request in (client.get("/api/auth/invite/no-such-token"), client.post("/api/auth/invite/no-such-token/accept", json={"password": "Kopi4Life"})):
        response = await request
        assert response.status_code == 404 and response.json()["error"]["code"] == "INVITE_INVALID"


async def test_invite_details_resolve_campaign_names_only_inside_the_inviters_tenant(client, factory, owner_db):
    lecturer_a = await factory.user("lecturer", name="Dr. Aisha")
    lecturer_b = await factory.user("lecturer")
    campaign_a = await factory.campaign(lecturer_a["id"], title="ENT301 Startup Challenge")
    team_a = await factory.team(campaign_a, lecturer_a["id"], name="Bubble Tea Bros")
    campaign_b = await factory.campaign(lecturer_b["id"], title="Secret cohort of B")
    student = await factory.user("student", password=None)
    token = await _raw_invite(
        owner_db, student["id"], created_by=lecturer_a["id"], payload=f'{{"team_id": "{team_a}"}}'
    )
    details = (await client.get(f"/api/auth/invite/{token}")).json()
    assert (details["campaign_title"], details["team_name"]) == ("ENT301 Startup Challenge", "Bubble Tea Bros")

    other = await factory.user("student", password=None)
    crafted = await _raw_invite(
        owner_db, other["id"], created_by=lecturer_a["id"], payload=f'{{"campaign_id": "{campaign_b}"}}'
    )
    assert (await client.get(f"/api/auth/invite/{crafted}")).json()["campaign_title"] is None


async def test_accepting_an_invitation_validates_the_password_and_the_account(client, factory, owner_db):
    student = await factory.user("student", password=None)
    token = await _raw_invite(owner_db, student["id"])
    weak = await client.post(f"/api/auth/invite/{token}/accept", json={"password": "password"})
    assert weak.status_code == 422 and weak.json()["error"]["field"] == "password"
    assert (await client.get(f"/api/auth/invite/{token}")).json()["valid"] is True  # still usable

    await owner_db.execute("UPDATE users SET is_active = false WHERE id = $1", student["id"])
    blocked = await client.post(f"/api/auth/invite/{token}/accept", json={"password": "Kopi4Life"})
    assert blocked.status_code == 403 and blocked.json()["error"]["code"] == "ACCOUNT_DEACTIVATED"


# =============================================================================
# Forgotten password
# =============================================================================
async def test_forgot_password_never_reveals_whether_an_account_exists(client, factory, owner_db):
    student = await factory.user("student")
    unknown = await client.post("/api/auth/forgot-password", json={"email": "ghost@mail.apu.edu.my"})
    known = await client.post("/api/auth/forgot-password", json={"email": student["email"]})
    assert unknown.status_code == known.status_code == 200
    assert unknown.json()["message"].replace("ghost@mail.apu.edu.my", "X") == known.json()["message"].replace(
        student["email"], "X"
    )
    assert unknown.json()["dev_link"] is None
    assert [m.to for m in await outbox(owner_db)] == [student["email"]]


async def test_password_reset_end_to_end_revokes_every_other_session(client, factory, owner_db):
    student = await factory.user("student")
    async with browser() as laptop:
        await login(laptop, student["email"])
        sent = await client.post("/api/auth/forgot-password", json={"email": student["email"]})
        token = link_token(sent.json()["dev_link"])
        assert (await outbox(owner_db))[-1].link == sent.json()["dev_link"]

        reset = await client.post("/api/auth/reset-password", json={"token": token, "password": "NewKopi2026"})
        assert reset.status_code == 200 and reset.json()["user"]["id"] == str(student["id"])
        assert (await client.get("/api/auth/me")).status_code == 200  # this browser is signed in
        assert (await laptop.get("/api/auth/me")).status_code == 401  # the other one is signed out

    old = await client.post("/api/auth/login", json={"email": student["email"], "password": "Passw0rd!"})
    assert old.status_code == 401
    await login(client, student["email"], "NewKopi2026")
    reused = await client.post("/api/auth/reset-password", json={"token": token, "password": "Another2026"})
    assert reused.status_code == 410 and reused.json()["error"]["code"] == "RESET_USED"
    assert "auth.password_reset" in [r["action"] for r in await owner_db.fetch("SELECT action FROM audit_log")]


async def test_reset_link_errors(client, factory, owner_db):
    student = await factory.user("student")
    invalid = await client.post("/api/auth/reset-password", json={"token": "nope-nope-nope", "password": "Kopi4Life"})
    assert invalid.status_code == 404 and invalid.json()["error"]["code"] == "RESET_INVALID"
    sent = await client.post("/api/auth/forgot-password", json={"email": student["email"]})
    token = link_token(sent.json()["dev_link"])
    weak = await client.post("/api/auth/reset-password", json={"token": token, "password": "12345678"})
    assert weak.status_code == 422 and weak.json()["error"]["code"] == "WEAK_PASSWORD"
    await owner_db.execute("UPDATE email_tokens SET expires_at = now() - interval '1 minute'")
    expired = await client.post("/api/auth/reset-password", json={"token": token, "password": "Kopi4Life"})
    assert expired.status_code == 410 and expired.json()["error"]["code"] == "RESET_EXPIRED"


async def test_forgot_password_for_an_unactivated_account_sends_an_invitation(client, factory, owner_db):
    invited = await factory.user("lecturer", password=None)
    response = await client.post("/api/auth/forgot-password", json={"email": invited["email"]})
    assert response.status_code == 200 and "/invite/" in (await outbox(owner_db))[-1].link
    assert await owner_db.fetchval("SELECT count(*) FROM email_tokens WHERE purpose = 'reset_password'") == 0


async def test_forgot_password_stops_emailing_one_address_silently(client, factory, monkeypatch, owner_db):
    student = await factory.user("student")
    monkeypatch.setattr(auth_service.INBOX_LIMITER, "limit", 1)
    first = await client.post("/api/auth/forgot-password", json={"email": student["email"]})
    second = await client.post("/api/auth/forgot-password", json={"email": student["email"]})
    assert first.status_code == second.status_code == 200
    assert len(await outbox(owner_db)) == 1 and second.json()["dev_link"] is None


async def test_self_service_links_are_never_returned_in_production(client, factory, monkeypatch, owner_db):
    """With EMAIL_BACKEND=console in production, returning the link would let anyone reset
    anyone's password, so the link stays in the server log only."""
    student = await factory.user("student")
    monkeypatch.setattr(settings, "environment", "production")
    response = await client.post("/api/auth/forgot-password", json={"email": student["email"]})
    assert response.status_code == 200 and response.json()["dev_link"] is None
    assert (await outbox(owner_db))[-1].to == student["email"]  # the email itself is still produced


# =============================================================================
# Joining a team by code (FR5)
# =============================================================================
async def _open_campaign_with_team(factory, *, status="open", **fields):
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(lecturer["id"], status=status, **fields)
    team = await factory.team(campaign, lecturer["id"], name="Bubble Tea Bros")
    code = await factory.db.fetchval("SELECT join_code FROM teams WHERE id = $1", team)
    return lecturer, campaign, team, code


async def test_verified_student_joins_with_a_code_and_gets_a_wallet(client, factory, owner_db):
    lecturer, campaign, team, code = await _open_campaign_with_team(factory, student_opening_balance=750)
    student = await factory.user("student")
    await login(client, student["email"])

    response = await client.post("/api/auth/join", json={"join_code": f"  {code.lower()} "})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["team_id"] == str(team) and body["team_name"] == "Bubble Tea Bros"
    assert body["campaign_id"] == str(campaign) and body["wallet_created"] is True and body["notice_required"] is True

    member = await owner_db.fetchrow("SELECT * FROM team_members WHERE user_id = $1", student["id"])
    assert member["team_id"] == team and member["role_in_team"] == "member"
    wallet = await owner_db.fetchrow("SELECT * FROM wallets WHERE user_id = $1", student["id"])
    assert wallet["kind"] == "student" and wallet["opening_balance"] == 750
    audit = await owner_db.fetchrow("SELECT * FROM audit_log WHERE action = 'team.member_joined'")
    assert audit["owner_lecturer_id"] == lecturer["id"] and audit["actor_user_id"] == student["id"]
    assert audit["campaign_id"] == campaign

    me = (await client.get("/api/auth/me")).json()
    assert [(m["campaign_id"], m["team_name"]) for m in me["memberships"]] == [(str(campaign), "Bubble Tea Bros")]


async def test_unverified_student_cannot_join(client, factory):
    _, _, _, code = await _open_campaign_with_team(factory)
    student = await factory.user("student", verified=False)
    await login(client, student["email"])
    response = await client.post("/api/auth/join", json={"join_code": code})
    assert response.status_code == 403 and response.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"


async def test_a_student_joins_at_most_one_team_per_campaign(client, factory, owner_db):
    lecturer, campaign, team, code = await _open_campaign_with_team(factory)
    student = await factory.user("student")
    await factory.team(campaign, lecturer["id"], name="Kopi Kiosk", members=[student["id"]])
    await login(client, student["email"])
    response = await client.post("/api/auth/join", json={"join_code": code})
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "ALREADY_IN_TEAM" and "Kopi Kiosk" in error["message"]
    assert await owner_db.fetchval("SELECT count(*) FROM team_members WHERE user_id = $1", student["id"]) == 1


async def test_joining_follows_the_campaign_lifecycle(client, factory):
    _, _, _, code = await _open_campaign_with_team(factory, status="locked")
    student = await factory.user("student")
    await login(client, student["email"])
    response = await client.post("/api/auth/join", json={"join_code": code})
    assert response.status_code == 409 and response.json()["error"]["code"] == "INVALID_STATE"
    assert "Locked" in response.json()["error"]["message"]


async def test_join_code_errors_and_roles(client, factory):
    _, _, _, code = await _open_campaign_with_team(factory)
    student = await factory.user("student")
    await login(client, student["email"])
    unknown = await client.post("/api/auth/join", json={"join_code": "PF-NOTREAL1"})
    assert unknown.status_code == 404 and unknown.json()["error"]["code"] == "JOIN_CODE_INVALID"
    assert unknown.json()["error"]["field"] == "join_code"
    empty = await client.post("/api/auth/join", json={"join_code": ""})
    assert empty.status_code == 422

    investor = await factory.user("investor")
    await login(client, investor["email"])
    assert (await client.post("/api/auth/join", json={"join_code": code})).status_code == 403


async def test_join_guessing_is_rate_limited(client, factory, monkeypatch):
    student = await factory.user("student")
    await login(client, student["email"])
    monkeypatch.setattr(auth_service.JOIN_LIMITER, "limit", 2)
    for _ in range(2):
        assert (await client.post("/api/auth/join", json={"join_code": "PF-WRONG234"})).status_code == 404
    assert (await client.post("/api/auth/join", json={"join_code": "PF-WRONG234"})).status_code == 429


async def test_a_full_team_cannot_be_joined_by_code(client, factory, owner_db):
    """Same limit as the lecturer's add-member path (TEAM_FULL)."""
    lecturer, campaign, team, code = await _open_campaign_with_team(factory)
    for _ in range(MAX_TEAM_SIZE):
        member = await factory.user("student")
        await owner_db.execute(
            """INSERT INTO team_members (team_id, user_id, campaign_id, owner_lecturer_id, role_in_team)
               VALUES ($1, $2, $3, $4, 'member')""",
            team, member["id"], campaign, lecturer["id"],
        )
    student = await factory.user("student")
    await login(client, student["email"])

    full = await client.post("/api/auth/join", json={"join_code": code})
    assert full.status_code == 409, full.text
    error = full.json()["error"]
    assert error["code"] == "TEAM_FULL" and error["field"] == "join_code"
    assert f"maximum of {MAX_TEAM_SIZE} members" in error["message"]
    assert await owner_db.fetchval("SELECT count(*) FROM team_members WHERE user_id = $1", student["id"]) == 0

    # Once a place is free, a normal join works again.
    await owner_db.execute(
        "UPDATE team_members SET removed_at = now() WHERE id = (SELECT id FROM team_members WHERE team_id = $1 LIMIT 1)",
        team,
    )
    joined = await client.post("/api/auth/join", json={"join_code": code})
    assert joined.status_code == 200, joined.text
    assert joined.json()["team_id"] == str(team)


async def test_a_student_with_money_in_a_team_cannot_join_it_by_code(client, factory, owner_db):
    """A team may not invest in itself (FR14), so the stake must be withdrawn first."""
    lecturer, campaign, team, code = await _open_campaign_with_team(factory, status="funding")
    student = await factory.user("student")
    wallet = await factory.wallet(campaign, student["id"], lecturer["id"])  # e.g. left another team earlier
    stake = await invest(owner_db, wallet=wallet, team=team, campaign=campaign, owner=lecturer["id"], amount=100)
    await login(client, student["email"])

    refused = await client.post("/api/auth/join", json={"join_code": code})
    assert refused.status_code == 409, refused.text
    error = refused.json()["error"]
    assert error["code"] == "INVESTED_IN_TEAM" and error["field"] == "join_code"
    assert "V$100" in error["message"] and "Bubble Tea Bros" in error["message"]
    assert await owner_db.fetchval("SELECT count(*) FROM team_members WHERE user_id = $1", student["id"]) == 0

    await withdraw(owner_db, stake)
    joined = await client.post("/api/auth/join", json={"join_code": code})
    assert joined.status_code == 200, joined.text
    assert joined.json()["wallet_created"] is False


async def test_rejoining_keeps_the_existing_wallet(client, factory, owner_db):
    lecturer, campaign, team, code = await _open_campaign_with_team(factory)
    student = await factory.user("student")
    await factory.wallet(campaign, student["id"], lecturer["id"], opening=1000)
    await login(client, student["email"])
    response = await client.post("/api/auth/join", json={"join_code": code})
    assert response.status_code == 200 and response.json()["wallet_created"] is False
    assert await owner_db.fetchval("SELECT count(*) FROM wallets WHERE user_id = $1", student["id"]) == 1
