"""S1 and S8: nobody can end up in an account whose password a stranger chose, and
password changes or resets really end every older session.

The attack (S1): a stranger signs up with a classmate's university address and chooses the
password. The address is never verified, but sign-in works. If the lecturer then forms a
team with that address, the classmate's team, wallet and project room would belong to an
account the stranger can open. The fix: staff attaching an UNVERIFIED account first reset
it (password, sessions, chosen name), audit that, and send a real invitation."""

from __future__ import annotations

import pytest

from app.config import settings
from app.core import ratelimit
from app.services import auth as auth_service
from tests.conftest import login, outbox
from tests.test_auth import browser, link_token, set_cookie_header
from tests.test_campaigns import error_of

COOKIE = settings.session_cookie_name
VICTIM = "tp077001@mail.apu.edu.my"
STRANGERS_PASSWORD = "Stolen2026"


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    ratelimit.reset_all()
    yield
    ratelimit.reset_all()


async def _stranger_signs_up(email: str = VICTIM) -> str:
    """In the stranger's own browser: sign up with someone else's address (never verified)
    and sign in, which works before verification. Returns the stranger's session token."""
    async with browser() as stranger:
        response = await stranger.post(
            "/api/auth/signup", json={"full_name": "Not The Owner", "email": email, "password": STRANGERS_PASSWORD}
        )
        assert response.status_code == 201, response.text
        await login(stranger, email, STRANGERS_PASSWORD)
        return stranger.cookies.get(COOKIE)


async def _lecturer_and_campaign(factory, **fields):
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(lecturer["id"], status="open", **fields)
    return lecturer, campaign


async def test_forming_a_team_resets_an_account_a_stranger_registered(client, factory, owner_db):
    stolen_session = await _stranger_signs_up()
    lecturer, campaign = await _lecturer_and_campaign(factory)
    await login(client, lecturer["email"])

    response = await client.post(f"/api/campaigns/{campaign}/teams", json={"name": "Alpha", "member_emails": [VICTIM]})

    assert response.status_code == 201, response.text
    [invite] = response.json()["invites"]
    # A REAL invitation (set a password), not "sign in here" to the stranger's account.
    assert invite["created"] is False and invite["needs_activation"] is True and "/invite/" in invite["dev_link"]
    user = await owner_db.fetchrow("SELECT * FROM users WHERE email = $1", VICTIM)
    assert user["password_hash"] is None and user["email_verified_at"] is None
    assert user["full_name"] == "TP077001"  # the name the stranger chose is gone too
    mail = (await outbox(owner_db))[-1]
    assert mail.to == VICTIM and mail.kind == "invite" and mail.link == invite["dev_link"]

    # The stranger is signed out and can no longer sign in with the password they chose.
    async with browser(stolen_session) as stranger:
        assert (await stranger.get("/api/auth/me")).status_code == 401
        refused = await stranger.post("/api/auth/login", json={"email": VICTIM, "password": STRANGERS_PASSWORD})
        error_of(refused, 403, "ACCOUNT_NOT_ACTIVATED")

    entry = await owner_db.fetchrow("SELECT * FROM audit_log WHERE action = 'account.unverified_reset'")
    assert entry["owner_lecturer_id"] is None and entry["actor_user_id"] == lecturer["id"]
    assert entry["entity_id"] == str(user["id"])
    assert await owner_db.fetchval("SELECT payload->>'via' FROM audit_log WHERE id = $1", entry["id"]) == "team.formed"

    # The owner of the address opens the invitation, chooses a password and is in the team.
    async with browser() as owner:
        token = link_token(invite["dev_link"])
        accepted = await owner.post(f"/api/auth/invite/{token}/accept", json={"full_name": "Real Owner", "password": "Mine2026x"})
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["user"]["email_verified"] is True
        me = (await owner.get("/api/auth/me")).json()
        assert [m["team_name"] for m in me["memberships"]] == ["Alpha"]


async def test_adding_a_member_also_resets_an_unverified_account(client, factory, owner_db):
    lecturer, campaign = await _lecturer_and_campaign(factory)
    stranger = await factory.user("student", email=VICTIM, verified=False)  # password set, never verified
    team = await factory.team(campaign, lecturer["id"], name="Alpha")
    await login(client, lecturer["email"])

    response = await client.post(f"/api/teams/{team}/members", json={"email": VICTIM})

    assert response.status_code == 201, response.text
    assert response.json()["invite"]["needs_activation"] is True
    assert await owner_db.fetchval("SELECT password_hash FROM users WHERE id = $1", stranger["id"]) is None
    via = await owner_db.fetchval("SELECT payload->>'via' FROM audit_log WHERE action = 'account.unverified_reset'")
    assert via == "team.member_added"


async def test_inviting_an_investor_also_resets_an_unverified_account(client, factory, owner_db):
    lecturer, campaign = await _lecturer_and_campaign(factory, external_investors_enabled=True)
    investor = await factory.user("investor", email="grace@example.com", verified=False)
    await login(client, lecturer["email"])
    body = {"full_name": "Grace Hopper", "email": "grace@example.com", "investor_type": "industry"}

    response = await client.post(f"/api/campaigns/{campaign}/investors", json=body)

    assert response.status_code == 201, response.text
    assert response.json()["invite"]["needs_activation"] is True
    row = await owner_db.fetchrow("SELECT password_hash, full_name FROM users WHERE id = $1", investor["id"])
    assert row["password_hash"] is None and row["full_name"] == "Grace Hopper"  # the lecturer's name for them
    assert await owner_db.fetchval("SELECT count(*) FROM audit_log WHERE action = 'account.unverified_reset'") == 1


async def test_verified_accounts_are_never_reset(client, factory, owner_db):
    lecturer, campaign = await _lecturer_and_campaign(factory)
    student = await factory.user("student", email=VICTIM)  # verified (the normal case)
    before = await owner_db.fetchval("SELECT password_hash FROM users WHERE id = $1", student["id"])
    await login(client, lecturer["email"])

    response = await client.post(f"/api/campaigns/{campaign}/teams", json={"name": "Alpha", "member_emails": [VICTIM]})

    [invite] = response.json()["invites"]
    assert invite["needs_activation"] is False and invite["dev_link"].endswith("/login")
    assert await owner_db.fetchval("SELECT password_hash FROM users WHERE id = $1", student["id"]) == before
    assert await owner_db.fetchval("SELECT count(*) FROM audit_log WHERE action = 'account.unverified_reset'") == 0
    await login(client, VICTIM)  # still signs in with their own password


async def test_sign_up_verify_sign_in_and_join_by_code_still_works(client, factory, owner_db):
    """The end-to-end path of a self-registered student (the Playwright journey)."""
    lecturer, campaign = await _lecturer_and_campaign(factory)
    team = await factory.team(campaign, lecturer["id"], name="Fix It")
    code = await owner_db.fetchval("SELECT join_code FROM teams WHERE id = $1", team)

    signup = await client.post("/api/auth/signup", json={"full_name": "Sara Lim", "email": VICTIM, "password": "Kopi4Life"})
    verify = await client.post("/api/auth/verify-email", json={"token": link_token(signup.json()["dev_link"])})
    assert verify.status_code == 200 and verify.json()["verified"] is True
    await login(client, VICTIM, "Kopi4Life")
    joined = await client.post("/api/auth/join", json={"join_code": code})

    assert joined.status_code == 200, joined.text
    assert joined.json()["team_id"] == str(team) and joined.json()["wallet_created"] is True


async def test_a_password_reset_proves_the_address_ends_every_session_and_clears_the_lockout(
    client, factory, owner_db, monkeypatch
):
    """The real owner of a pre-registered address takes it back with 'Forgot password'."""
    stranger_session = await _stranger_signs_up()
    monkeypatch.setattr(auth_service.ACCOUNT_LOGIN_LIMITER, "limit", 2)
    async with browser() as guesser:  # failed guesses lock the account for a while
        for _ in range(2):
            await guesser.post("/api/auth/login", json={"email": VICTIM, "password": "guess12345"})
        assert (await guesser.post("/api/auth/login", json={"email": VICTIM, "password": "guess12345"})).status_code == 429

    async with browser() as owner:
        sent = await owner.post("/api/auth/forgot-password", json={"email": VICTIM})
        reset = await owner.post(
            "/api/auth/reset-password", json={"token": link_token(sent.json()["dev_link"]), "password": "Mine2026x"}
        )
        assert reset.status_code == 200, reset.text
        assert reset.json()["user"]["email_verified"] is True
    assert await owner_db.fetchval("SELECT email_verified_at FROM users WHERE email = $1", VICTIM) is not None
    async with browser(stranger_session) as stranger:
        assert (await stranger.get("/api/auth/me")).status_code == 401
    # S8: the lockout built by someone else's guesses no longer blocks the owner.
    async with browser() as owner:
        assert (await owner.post("/api/auth/login", json={"email": VICTIM, "password": "Mine2026x"})).status_code == 200


async def test_changing_the_password_replaces_this_browsers_session_token(client, factory, owner_db):
    student = await factory.user("student")
    response = await client.post(
        "/api/auth/login", json={"email": student["email"], "password": "Passw0rd!", "remember": True}
    )
    assert response.status_code == 200
    old_token = client.cookies.get(COOKIE)
    async with browser() as laptop:
        await login(laptop, student["email"])

        changed = await client.post("/api/me/password", json={"current_password": "Passw0rd!", "new_password": "Fresh2026x"})

        assert changed.status_code == 200, changed.text
        assert changed.json()["other_sessions_revoked"] == 1
        new_header = set_cookie_header(changed)
        new_token = client.cookies.get(COOKIE)
        assert new_token and new_token != old_token
        assert f"max-age={settings.remember_me_days * 86400}" in new_header.lower()  # "remember me" is kept
        assert (await laptop.get("/api/auth/me")).status_code == 401  # other browsers: signed out
    assert (await client.get("/api/auth/me")).status_code == 200  # this browser stays signed in
    async with browser(old_token) as copied:  # a copy of the OLD cookie no longer works
        assert (await copied.get("/api/auth/me")).status_code == 401

    rows = await owner_db.fetch(
        "SELECT revoked_at, expires_at - created_at AS lifetime FROM auth_sessions WHERE user_id = $1 ORDER BY created_at",
        student["id"],
    )
    assert [r["revoked_at"] is None for r in rows] == [False, False, True]
    payload = await owner_db.fetchval("SELECT payload FROM audit_log WHERE action = 'auth.password_changed'")
    assert '"session_rotated": true' in payload
