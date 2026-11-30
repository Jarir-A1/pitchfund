"""Module B: inviting, listing and removing external investors (FR13, FR20; SPEC 4.4).

Investor participation is opt-in per campaign (FR20). Removing an investor revokes the
wallet; the append-only ledger keeps the investments already made (IR 3.6.3)."""

from __future__ import annotations

from typing import Any

from tests.conftest import login, outbox
from tests.test_campaigns import audit_rows, error_of
from tests.test_ledger_api import add_investor, build_world, seed_invest

GRACE = {"full_name": "Grace Hopper", "email": "grace@example.com", "investor_type": "industry", "organisation": "Acme"}


async def invite(client: Any, campaign: Any, **overrides: Any) -> Any:
    return await client.post(f"/api/campaigns/{campaign}/investors", json={**GRACE, **overrides})


async def test_lecturer_invites_an_investor_who_gets_a_wallet_and_a_dev_link(client, factory, owner_db):
    world = await build_world(factory, teams=2, status="open", external_investors_enabled=True, investor_opening_balance=1500)
    await login(client, world.lecturer["email"])

    response = await invite(client, world.campaign)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["reinstated"] is False and body["invite"]["created"] is True
    assert "/invite/" in body["invite"]["dev_link"]  # console email mode: the UI offers "Copy invite link"
    investor = body["investor"]
    assert (investor["full_name"], investor["investor_type"], investor["organisation"]) == ("Grace Hopper", "industry", "Acme")
    assert investor["opening_balance"] == 1500 and investor["balance"] == 1500 and investor["activated"] is False
    assert [mail.to for mail in await outbox(owner_db)] == ["grace@example.com"]
    kind = await owner_db.fetchval("SELECT kind FROM wallets WHERE id = $1", investor["wallet_id"])
    assert kind == "investor"
    [entry] = await audit_rows(owner_db, world.campaign, "investor.invited")
    assert entry["payload"]["opening_balance"] == 1500

    custom = await invite(client, world.campaign, email="alan@example.com", full_name="Alan Turing", opening_balance=750)
    assert custom.json()["investor"]["opening_balance"] == 750

    listing = (await client.get(f"/api/campaigns/{world.campaign}/investors")).json()
    assert listing["enabled"] is True and listing["can_invite"] is True
    assert [row["email"] for row in listing["investors"]] == ["grace@example.com", "alan@example.com"]


async def test_inviting_is_refused_while_external_investors_are_switched_off(client, factory, owner_db):
    world = await build_world(factory, teams=1, status="open", external_investors_enabled=False)
    await login(client, world.lecturer["email"])
    error_of(await invite(client, world.campaign), 409, "INVESTORS_DISABLED")
    assert await owner_db.fetchval("SELECT count(*) FROM users WHERE email = $1", GRACE["email"]) == 0
    assert await outbox(owner_db) == []


async def test_invite_refusals_have_stable_codes(client, factory, owner_db):
    world = await build_world(factory, teams=1, status="open", external_investors_enabled=True)
    await login(client, world.lecturer["email"])
    error_of(await invite(client, world.campaign, email="tp099999@mail.apu.edu.my"), 422, "STUDENT_EMAIL", "email")
    error_of(await invite(client, world.campaign, investor_type="banker"), 422, "VALIDATION_ERROR", "investor_type")
    # Regression: PostgreSQL cannot store NUL, which used to surface as a 500 instead of a form error.
    for field, value in (("full_name", "Grace\x00"), ("organisation", "Ac\x00me"), ("email", "gr\x00ace@example.com")):
        error_of(await invite(client, world.campaign, **{field: value}), 422, "VALIDATION_ERROR", field)
    assert (await invite(client, world.campaign)).status_code == 201
    error_of(await invite(client, world.campaign), 409, "ALREADY_INVITED", "email")
    await factory.advance(world.campaign, "locked")
    error_of(await invite(client, world.campaign, email="late@example.com"), 409, "INVALID_STATE")


async def test_removing_an_investor_revokes_the_wallet_and_keeps_the_investments(client, factory, owner_db):
    world = await build_world(factory, teams=2, external_investors_enabled=True)
    investor, wallet = await add_investor(factory, world)
    await seed_invest(owner_db, world, wallet, world.teams[0], 300)
    await login(client, world.lecturer["email"])

    response = await client.delete(f"/api/campaigns/{world.campaign}/investors/{investor['id']}")
    assert response.status_code == 200, response.text
    assert response.json()["revoked"] is True and response.json()["invested"] == 300
    assert await owner_db.fetchval("SELECT revoked_at IS NOT NULL FROM wallets WHERE id = $1", wallet)
    assert await owner_db.fetchval("SELECT count(*) FROM ledger_entries WHERE wallet_id = $1", wallet) == 1
    # Removing twice is harmless and is audited once.
    assert (await client.delete(f"/api/campaigns/{world.campaign}/investors/{investor['id']}")).status_code == 200
    assert len(await audit_rows(owner_db, world.campaign, "investor.removed")) == 1

    await login(client, investor["email"])
    error_of(await client.get(f"/api/campaigns/{world.campaign}/wallet"), 404, "NOT_FOUND")

    await login(client, world.lecturer["email"])
    again = await invite(client, world.campaign, email=investor["email"], full_name="Ivy Investor")
    assert again.status_code == 201 and again.json()["reinstated"] is True and again.json()["investor"]["revoked"] is False


async def test_only_the_owning_lecturer_manages_investors(client, factory, owner_db):
    world = await build_world(factory, teams=1, external_investors_enabled=True)
    investor, _ = await add_investor(factory, world)
    base = f"/api/campaigns/{world.campaign}/investors"

    await login(client, world.students[0]["email"])
    error_of(await client.get(base), 403, "FORBIDDEN")
    error_of(await client.post(base, json=GRACE), 403, "FORBIDDEN")
    error_of(await client.delete(f"{base}/{investor['id']}"), 403, "FORBIDDEN")

    stranger = await factory.user("lecturer")
    await login(client, stranger["email"])
    error_of(await client.get(base), 404, "NOT_FOUND")
    error_of(await client.post(base, json=GRACE), 404, "NOT_FOUND")
    error_of(await client.delete(f"{base}/{investor['id']}"), 404, "NOT_FOUND")

    await login(client, world.lecturer["email"])
    error_of(await client.delete(f"{base}/{world.students[0]['id']}"), 404, "NOT_FOUND")  # a student is not an investor
