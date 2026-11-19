"""Module A: demo mode - the account list on the sign-in page, one-click sign-in, "switch
account" and "reset demo data".

Demo routes exist only while DEMO_MODE is on, and only accounts that carry a demo_key can
be entered without a password; real accounts on the same server must stay out of reach."""

from __future__ import annotations

import json

import pytest

from app.config import settings
from app.core import ratelimit
from app.seed import seed
from app.services import auth as auth_service
from tests.conftest import login
from tests.test_auth import COOKIE, browser, session_rows, set_cookie_header


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    """In-memory counters live for the whole test process; start every test at zero."""
    ratelimit.reset_all()
    yield
    ratelimit.reset_all()


async def demo_story(factory, owner_db) -> dict:
    """One seeded demo account per role, plus a REAL cohort that must never show up."""
    admin = await factory.user("admin", name="Nurul Huda", demo_key="admin")
    lecturer = await factory.user("lecturer", name="Dr. Aisha Rahman", demo_key="lecturer")
    student = await factory.user("student", name="Amir Hakim", demo_key="student")
    investor = await factory.user("investor", name="Mr. Tan Wei Kiat", demo_key="investor")
    await owner_db.execute(
        "UPDATE users SET investor_type = 'alumni', organisation = 'APU Alumni Network' WHERE id = $1", investor["id"]
    )
    campaign = await factory.campaign(lecturer["id"], title="ENT301 Startup Challenge")
    team = await factory.team(campaign, lecturer["id"], name="Bubble Tea Bros", members=[student["id"]])
    await factory.team(campaign, lecturer["id"], name="EcoWrap")
    await factory.advance(campaign, "funding")

    real_lecturer = await factory.user("lecturer", name="Real Lecturer")
    await factory.campaign(real_lecturer["id"], title="Real cohort 2026", status="open")
    real_student = await factory.user("student", name="Real Student")
    return {
        "admin": admin, "lecturer": lecturer, "student": student, "investor": investor,
        "campaign": campaign, "team": team, "real_lecturer": real_lecturer, "real_student": real_student,
    }


async def idle_transactions(owner_db) -> int:
    """API connections sitting inside an open transaction right now."""
    return await owner_db.fetchval(
        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
        "AND application_name = 'pitchfund-api' AND state LIKE 'idle in transaction%'"
    )


# =============================================================================
# The sign-in page
# =============================================================================
async def test_demo_accounts_lists_only_seeded_accounts(client, factory, owner_db):
    await demo_story(factory, owner_db)
    await factory.user("student", name="Retired Demo", demo_key="retired", active=False)
    response = await client.get("/api/demo/accounts")
    assert response.status_code == 200
    body = response.json()
    assert [(a["demo_key"], a["role"], a["role_label"], a["blurb"]) for a in body["accounts"]] == [
        ("admin", "admin", "Admin", "Manages lecturer accounts"),
        ("lecturer", "lecturer", "Lecturer", "Owns ENT301 Startup Challenge"),
        ("student", "student", "Student team", "Bubble Tea Bros · ENT301 Startup Challenge"),
        ("investor", "investor", "Investor", "Alumni investor · APU Alumni Network"),
    ]
    assert body["demo_password"] == settings.demo_password
    assert body["showcase"] == {
        "campaign_title": "ENT301 Startup Challenge", "status": "funding", "teams": 2, "invested": 0,
    }
    for hidden in ("Real Lecturer", "Real cohort", "Real Student", "Retired Demo"):
        assert hidden not in response.text


async def test_showcase_follows_the_funding_visibility_setting(client, factory, owner_db):
    """FR17: the public sign-in page never shows more funding than a participant would see."""
    story = await demo_story(factory, owner_db)
    wallet = await factory.wallet(story["campaign"], story["investor"]["id"], story["lecturer"]["id"], kind="investor")
    await owner_db.execute(
        """INSERT INTO ledger_entries (wallet_id, team_id, campaign_id, owner_lecturer_id, amount, entry_type)
           VALUES ($1, $2, $3, $4, 300, 'INVEST')""",
        wallet, story["team"], story["campaign"], story["lecturer"]["id"],
    )

    async def showcase() -> dict:
        return (await client.get("/api/demo/accounts")).json()["showcase"]

    assert (await showcase())["invested"] == 300  # default: live totals
    await owner_db.execute("UPDATE campaigns SET funding_visibility = 'lecturer_only' WHERE id = $1", story["campaign"])
    assert (await showcase())["invested"] is None
    await owner_db.execute("UPDATE campaigns SET funding_visibility = 'revealed_at_close' WHERE id = $1", story["campaign"])
    assert (await showcase())["invested"] is None
    await factory.advance(story["campaign"], "locked")
    assert await showcase() == {"campaign_title": "ENT301 Startup Challenge", "status": "locked", "teams": 2, "invested": 300}


async def test_no_showcase_without_a_running_demo_campaign(client, factory):
    await factory.user("lecturer", demo_key="lecturer")
    body = (await client.get("/api/demo/accounts")).json()
    assert body["showcase"] is None and body["accounts"][0]["blurb"] == "No campaigns yet"


# =============================================================================
# One-click sign-in
# =============================================================================
async def test_demo_login_signs_in_with_one_click(client, factory, owner_db):
    story = await demo_story(factory, owner_db)
    response = await client.post("/api/demo/login", json={"demo_key": "student"})
    assert response.status_code == 200, response.text
    assert response.json()["user"]["email"] == story["student"]["email"]
    header = set_cookie_header(response).lower()
    assert "httponly" in header and "samesite=lax" in header and "max-age" not in header

    me = (await client.get("/api/auth/me")).json()
    assert me["user"]["role"] == "student" and me["demo_mode"] is True and me["impersonating"] is False
    assert [(m["title"], m["team_name"]) for m in me["memberships"]] == [("ENT301 Startup Challenge", "Bubble Tea Bros")]

    # A staff demo sign-in is audited like a password sign-in, and replaces the browser's session.
    await client.post("/api/demo/login", json={"demo_key": "lecturer"})
    entry = await owner_db.fetchrow("SELECT * FROM audit_log WHERE action = 'auth.login'")
    assert entry["actor_user_id"] == story["lecturer"]["id"] and json.loads(entry["payload"])["method"] == "demo"
    assert (await session_rows(owner_db, story["student"]["id"]))[0]["revoked_at"] is not None


@pytest.mark.parametrize("key", ["ghost", "retired", "Real Lecturer", "real.lecturer@apu.edu.my"])
async def test_demo_login_refuses_anything_but_an_active_demo_account(client, factory, owner_db, key):
    await demo_story(factory, owner_db)
    await factory.user("student", demo_key="retired", active=False)
    response = await client.post("/api/demo/login", json={"demo_key": key})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "DEMO_ACCOUNT_NOT_FOUND" and response.json()["error"]["field"] == "demo_key"
    assert COOKIE not in client.cookies


async def test_demo_login_validation_and_rate_limit(client, factory, owner_db, monkeypatch):
    await demo_story(factory, owner_db)
    assert (await client.post("/api/demo/login", json={"demo_key": ""})).status_code == 422
    assert (await client.post("/api/demo/login", json={})).status_code == 422
    monkeypatch.setattr(auth_service.DEMO_LOGIN_LIMITER, "limit", 1)
    assert (await client.post("/api/demo/login", json={"demo_key": "student"})).status_code == 200
    blocked = await client.post("/api/demo/login", json={"demo_key": "student"})
    assert blocked.status_code == 429 and blocked.json()["error"]["code"] == "RATE_LIMITED"


async def test_demo_routes_do_not_exist_when_demo_mode_is_off(client, factory, owner_db, monkeypatch):
    story = await demo_story(factory, owner_db)
    await login(client, story["lecturer"]["email"])
    monkeypatch.setattr(settings, "demo_mode", False)
    calls = [
        ("GET", "/api/demo/accounts", None),
        ("POST", "/api/demo/login", {"demo_key": "student"}),
        ("POST", "/api/demo/switch", {"demo_key": "student"}),
        ("POST", "/api/demo/reset", None),
    ]
    async with browser() as anonymous:
        for http in (client, anonymous):  # signed in or not: the routes simply are not there
            for method, path, body in calls:
                response = await http.request(method, path, json=body)
                assert response.status_code == 404, (method, path)
                assert response.json()["error"]["code"] == "DEMO_MODE_OFF"
    assert (await client.get("/api/auth/me")).json()["demo_mode"] is False


# =============================================================================
# Switch account
# =============================================================================
async def test_switch_account_remembers_who_switched(client, factory, owner_db):
    story = await demo_story(factory, owner_db)
    lecturer_id = story["lecturer"]["id"]
    await login(client, story["lecturer"]["email"])
    lecturer_token = client.cookies.get(COOKIE)

    switched = await client.post("/api/demo/switch", json={"demo_key": "student"})
    assert switched.status_code == 200, switched.text
    assert switched.json()["user"]["role"] == "student" and switched.json()["impersonating"] is True
    assert client.cookies.get(COOKIE) != lecturer_token
    me = (await client.get("/api/auth/me")).json()
    assert me["user"]["id"] == str(story["student"]["id"])
    assert me["impersonating"] is True and me["impersonated_by_name"] == "Dr. Aisha Rahman"
    async with browser(lecturer_token) as old:
        assert (await old.get("/api/auth/me")).status_code == 401  # the previous session was revoked
    assert (await session_rows(owner_db, story["student"]["id"]))[-1]["impersonated_by"] == lecturer_id

    # Switching on remembers the ORIGINAL account, not the one in between.
    await client.post("/api/demo/switch", json={"demo_key": "investor"})
    assert (await session_rows(owner_db, story["investor"]["id"]))[-1]["impersonated_by"] == lecturer_id

    # Switching back to the original account ends the impersonation.
    back = await client.post("/api/demo/switch", json={"demo_key": "lecturer"})
    assert back.json()["impersonating"] is False
    me = (await client.get("/api/auth/me")).json()
    assert me["user"]["id"] == str(lecturer_id) and me["impersonating"] is False and me["impersonated_by_name"] is None

    entries = await owner_db.fetch("SELECT * FROM audit_log WHERE action = 'demo.switch' ORDER BY id")
    assert [json.loads(e["payload"])["original_user_id"] for e in entries] == [str(lecturer_id)] * 3
    assert [e["actor_user_id"] for e in entries] == [lecturer_id, story["student"]["id"], story["investor"]["id"]]


async def test_switch_needs_a_session_and_a_demo_target(client, factory, owner_db):
    story = await demo_story(factory, owner_db)
    anonymous = await client.post("/api/demo/switch", json={"demo_key": "student"})
    assert anonymous.status_code == 401 and anonymous.json()["error"]["code"] == "NOT_AUTHENTICATED"

    await login(client, story["student"]["email"])
    for key in ("ghost", "Real Student"):
        response = await client.post("/api/demo/switch", json={"demo_key": key})
        assert response.status_code == 404 and response.json()["error"]["code"] == "DEMO_ACCOUNT_NOT_FOUND"
    same = await client.post("/api/demo/switch", json={"demo_key": "student"})
    assert same.status_code == 200 and same.json()["impersonating"] is False
    assert len(await session_rows(owner_db, story["student"]["id"])) == 1  # nothing changed
    assert (await client.get("/api/auth/me")).status_code == 200


async def test_switch_keeps_remember_me(client, factory, owner_db):
    story = await demo_story(factory, owner_db)
    remembered = await client.post(
        "/api/auth/login", json={"email": story["lecturer"]["email"], "password": "Passw0rd!", "remember": True}
    )
    assert remembered.status_code == 200
    switched = await client.post("/api/demo/switch", json={"demo_key": "student"})
    assert f"max-age={settings.remember_me_days * 86400}" in set_cookie_header(switched).lower()
    row = (await session_rows(owner_db, story["student"]["id"]))[-1]
    assert (row["expires_at"] - row["created_at"]).days >= settings.remember_me_days - 1


# =============================================================================
# Reset demo data
# =============================================================================
@pytest.fixture
def fake_reset(monkeypatch, owner_db):
    """Replace the (heavy) seed with a recorder that also checks the API holds no
    transaction while the reset runs (it truncates tables and would deadlock otherwise)."""
    calls: list[int] = []

    async def reset_demo() -> None:
        calls.append(await idle_transactions(owner_db))

    monkeypatch.setattr(seed, "reset_demo", reset_demo)
    return calls


async def test_demo_reset_restores_the_story_and_signs_back_in(client, factory, owner_db, fake_reset):
    story = await demo_story(factory, owner_db)
    await client.post("/api/demo/login", json={"demo_key": "student"})
    old_token = client.cookies.get(COOKIE)

    response = await client.post("/api/demo/reset")
    assert response.status_code == 200, response.text
    assert response.json()["message"] == "The demo data has been reset."
    assert response.json()["user"]["id"] == str(story["student"]["id"])
    assert fake_reset == [0]  # called once, with no transaction held by the API
    assert client.cookies.get(COOKIE) not in (None, old_token)
    async with browser(old_token) as old:
        assert (await old.get("/api/auth/me")).status_code == 401
    assert (await client.get("/api/auth/me")).json()["user"]["role"] == "student"
    assert await owner_db.fetchval("SELECT count(*) FROM audit_log WHERE action = 'demo.reset'") == 1


async def test_demo_reset_is_only_for_demo_accounts(client, factory, owner_db, fake_reset):
    story = await demo_story(factory, owner_db)
    assert (await client.post("/api/demo/reset")).status_code == 401
    await login(client, story["real_student"]["email"])
    response = await client.post("/api/demo/reset")
    assert response.status_code == 403 and response.json()["error"]["code"] == "DEMO_ACCOUNT_REQUIRED"
    assert fake_reset == []


async def test_demo_reset_asks_to_sign_in_again_when_the_persona_is_gone(client, factory, owner_db, monkeypatch):
    story = await demo_story(factory, owner_db)

    async def reset_without_the_student() -> None:
        await owner_db.execute("UPDATE users SET is_active = false WHERE id = $1", story["student"]["id"])

    monkeypatch.setattr(seed, "reset_demo", reset_without_the_student)
    await client.post("/api/demo/login", json={"demo_key": "student"})
    response = await client.post("/api/demo/reset")
    assert response.status_code == 200 and response.json()["user"] is None
    assert "sign in again" in response.json()["message"]
    assert COOKIE not in client.cookies


async def test_demo_reset_is_rate_limited(client, factory, owner_db, fake_reset, monkeypatch):
    await demo_story(factory, owner_db)
    monkeypatch.setattr(auth_service.DEMO_RESET_LIMITER, "limit", 1)
    await client.post("/api/demo/login", json={"demo_key": "lecturer"})
    assert (await client.post("/api/demo/reset")).status_code == 200
    blocked = await client.post("/api/demo/reset")
    assert blocked.status_code == 429 and fake_reset == [0]
