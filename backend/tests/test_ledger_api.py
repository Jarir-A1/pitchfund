"""Module D: investing, withdrawing and the lecturer's wallet and ledger views
(FR13-FR15, FR31, NFR2; SPEC 4.4).

Every refusal is checked by its stable error code, because the frontend switches on the
code, not on the message. Setup uses the factory (direct inserts); money only moves
through the real API, so the friendly pre-checks AND the database trigger both run.

`World` and the helpers below are reused by the other module D test files."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

from tests.conftest import login
from tests.test_campaigns import activity, audit_rows, balance_of, error_of, invest, moved


# =============================================================================
# Shared setup (imported by test_pitches, test_pulse, test_integrity, ...)
# =============================================================================
@dataclass
class World:
    lecturer: dict[str, Any]
    campaign: uuid.UUID
    students: list[dict[str, Any]]  # students[i] is the lead of teams[i]
    teams: list[uuid.UUID]
    wallets: list[uuid.UUID]        # wallets[i] belongs to students[i]

    @property
    def owner(self) -> uuid.UUID:
        return self.lecturer["id"]


TEAM_NAMES = ("Alpha", "Bravo", "Charlie", "Delta")


async def build_world(factory: Any, *, teams: int = 3, status: str = "funding", opening: int = 1000, **fields: Any) -> World:
    """A campaign with `teams` one-member teams, each member holding a student wallet.

    Teams and wallets are created while the campaign is open, then the campaign walks the
    permitted lifecycle path to `status` (the database guard forbids jumps)."""
    lecturer = await factory.user("lecturer", name="Dr Lee")
    campaign = await factory.campaign(lecturer["id"], status="open", **fields)
    students, team_ids, wallets = [], [], []
    for name in TEAM_NAMES[:teams]:
        student = await factory.user("student", name=f"{name} Lead")
        team_ids.append(await factory.team(campaign, lecturer["id"], name=name, members=[student["id"]]))
        wallets.append(await factory.wallet(campaign, student["id"], lecturer["id"], opening=opening))
        students.append(student)
    if status != "open":
        await factory.advance(campaign, status)
    return World(lecturer, campaign, students, team_ids, wallets)


async def add_investor(factory: Any, world: World, *, opening: int = 2000) -> tuple[dict[str, Any], uuid.UUID]:
    investor = await factory.user("investor", name="Ivy Investor", email=f"ivy{uuid.uuid4().hex[:6]}@example.com")
    wallet = await factory.wallet(world.campaign, investor["id"], world.owner, kind="investor", opening=opening)
    return investor, wallet


async def seed_invest(owner_db: Any, world: World, wallet: uuid.UUID, team: uuid.UUID, amount: int) -> uuid.UUID:
    """An INVEST row written as the database owner (the trigger still validates it)."""
    return await invest(owner_db, wallet=wallet, team=team, campaign=world.campaign, owner=world.owner, amount=amount)


async def api_invest(client: httpx.AsyncClient, campaign: uuid.UUID, team: uuid.UUID | str, amount: Any) -> httpx.Response:
    return await client.post(f"/api/campaigns/{campaign}/investments", json={"team_id": str(team), "amount": amount})


# =============================================================================
# Happy paths
# =============================================================================
async def test_invest_then_withdraw_updates_wallet_team_audit_and_live_events(client, factory, owner_db):
    world = await build_world(factory)
    alice, bravo = world.students[0], world.teams[1]
    await login(client, alice["email"])

    before = await activity(owner_db, world.campaign)
    response = await api_invest(client, world.campaign, bravo, 200)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["message"] == "You invested V$200 in Bravo."
    assert body["wallet"]["balance"] == 800 and body["wallet"]["invested"] == 200 and body["wallet"]["distinct_teams"] == 1
    assert body["team"] == {
        "team_id": str(bravo), "display_name": "Bravo", "total": 200, "backers": 1, "totals_visible": True,
        "my_investment": 200, "cap_left": 300,
    }
    assert body["entry"]["entry_type"] == "INVEST" and body["entry"]["can_withdraw"] is True
    # The funding counter moved in the same transaction (NFR2): open pages refetch on their
    # next pulse. Bravo is listed for investors, so their counter moved as well (FR20).
    assert moved(before, await activity(owner_db, world.campaign)) == {"seq": 1, "funding_seq": 1, "funding_listed_seq": 1}
    [entry] = await audit_rows(owner_db, world.campaign, "ledger.invest")
    assert entry["payload"]["amount"] == 200 and entry["payload"]["balance_after"] == 800

    wallet = (await client.get(f"/api/campaigns/{world.campaign}/wallet")).json()
    assert [(h["display_name"], h["amount"], h["cap_left"]) for h in wallet["holdings"]] == [("Bravo", 200, 300)]
    assert wallet["can_invest"] is True and wallet["remaining_to_complete"] == 1  # 2 other teams, min 3 -> 2 needed

    invest_id = body["entry"]["id"]
    response = await client.post(f"/api/investments/{invest_id}/withdraw")
    assert response.status_code == 201, response.text
    assert response.json()["wallet"]["balance"] == 1000 and response.json()["team"]["total"] == 0
    assert await balance_of(owner_db, world.wallets[0]) == 1000

    entries = (await client.get(f"/api/campaigns/{world.campaign}/wallet")).json()["entries"]
    by_type = {e["entry_type"]: e for e in entries}
    assert by_type["INVEST"]["reversed"] is True and by_type["INVEST"]["can_withdraw"] is False
    assert by_type["REVERSAL"]["reversal_of"] == invest_id
    assert len(await audit_rows(owner_db, world.campaign, "ledger.withdraw")) == 1


async def test_an_investment_can_be_withdrawn_only_once(client, factory, owner_db):
    world = await build_world(factory)
    await login(client, world.students[0]["email"])
    entry_id = (await api_invest(client, world.campaign, world.teams[1], 100)).json()["entry"]["id"]
    # Two simultaneous clicks: the wallet lock lets one through, the other gets a friendly refusal.
    first, second = await asyncio.gather(*(client.post(f"/api/investments/{entry_id}/withdraw") for _ in range(2)))
    assert sorted((first.status_code, second.status_code)) == [201, 409]
    reversal, refused = (first, second) if first.status_code == 201 else (second, first)
    error_of(refused, 409, "ALREADY_WITHDRAWN")
    error_of(await client.post(f"/api/investments/{entry_id}/withdraw"), 409, "ALREADY_WITHDRAWN")
    error_of(await client.post(f"/api/investments/{reversal.json()['entry']['id']}/withdraw"), 409, "NOT_AN_INVESTMENT")
    assert await balance_of(owner_db, world.wallets[0]) == 1000


# =============================================================================
# Every refusal code
# =============================================================================
async def test_investing_outside_the_funding_window_is_funding_closed(client, factory, owner_db):
    world = await build_world(factory, status="open")
    await login(client, world.students[0]["email"])
    error = error_of(await api_invest(client, world.campaign, world.teams[1], 100), 409, "FUNDING_CLOSED")
    assert "has not started yet" in error["message"] and error["details"]["status_label"]

    await factory.advance(world.campaign, "locked")
    error = error_of(await api_invest(client, world.campaign, world.teams[1], 100), 409, "FUNDING_CLOSED")
    assert error["message"].startswith("Investing is closed")


async def test_withdrawing_after_the_window_closed_is_funding_closed(client, factory, owner_db):
    world = await build_world(factory)
    entry = await seed_invest(owner_db, world, world.wallets[0], world.teams[1], 100)
    await factory.advance(world.campaign, "locked")
    await login(client, world.students[0]["email"])
    error_of(await client.post(f"/api/investments/{entry}/withdraw"), 409, "FUNDING_CLOSED")


async def test_investing_in_your_own_team_is_refused(client, factory, owner_db):
    world = await build_world(factory)
    await login(client, world.students[0]["email"])
    error_of(await api_invest(client, world.campaign, world.teams[0], 100), 409, "SELF_INVESTMENT", "team_id")


async def test_amount_must_be_a_positive_whole_number(client, factory, owner_db):
    world = await build_world(factory)
    await login(client, world.students[0]["email"])
    for amount in (0, -50):
        error_of(await api_invest(client, world.campaign, world.teams[1], amount), 422, "INVALID_AMOUNT", "amount")
    for amount in (2.5, "ten", True):
        error_of(await api_invest(client, world.campaign, world.teams[1], amount), 422, "VALIDATION_ERROR", "amount")
    # A number far beyond any wallet is refused by the balance pre-check, never by a database overflow.
    error_of(await api_invest(client, world.campaign, world.teams[1], 10**30), 409, "INSUFFICIENT_BALANCE")
    assert await balance_of(owner_db, world.wallets[0]) == 1000


async def test_unknown_or_foreign_team_is_team_not_found(client, factory, owner_db):
    world = await build_world(factory)
    other = await build_world(factory)
    await login(client, world.students[0]["email"])
    error_of(await api_invest(client, world.campaign, uuid.uuid4(), 100), 404, "TEAM_NOT_FOUND", "team_id")
    error_of(await api_invest(client, world.campaign, other.teams[0], 100), 404, "TEAM_NOT_FOUND", "team_id")


async def test_investing_more_than_the_balance_is_insufficient_balance(client, factory, owner_db):
    world = await build_world(factory, investment_cap=600)
    await login(client, world.students[0]["email"])
    assert (await api_invest(client, world.campaign, world.teams[1], 600)).status_code == 201
    error = error_of(await api_invest(client, world.campaign, world.teams[2], 500), 409, "INSUFFICIENT_BALANCE", "amount")
    assert error["details"] == {"balance": 400, "amount": 500}


async def test_going_over_the_per_team_cap_is_cap_exceeded(client, factory, owner_db):
    world = await build_world(factory)  # default cap V$500
    await login(client, world.students[0]["email"])
    assert (await api_invest(client, world.campaign, world.teams[1], 400)).status_code == 201
    error = error_of(await api_invest(client, world.campaign, world.teams[1], 150), 409, "CAP_EXCEEDED", "amount")
    assert error["details"] == {"cap": 500, "invested": 400, "room_left": 100}
    assert (await api_invest(client, world.campaign, world.teams[1], 100)).status_code == 201
    error = error_of(await api_invest(client, world.campaign, world.teams[1], 1), 409, "CAP_EXCEEDED")
    assert "already invested the maximum" in error["message"]


async def test_a_revoked_wallet_cannot_move_money(client, factory, owner_db):
    world = await build_world(factory)
    await owner_db.execute("UPDATE wallets SET revoked_at = now() WHERE id = $1", world.wallets[0])
    await login(client, world.students[0]["email"])
    error_of(await api_invest(client, world.campaign, world.teams[1], 100), 403, "WALLET_REVOKED")
    wallet = (await client.get(f"/api/campaigns/{world.campaign}/wallet")).json()
    assert wallet["revoked"] is True and wallet["can_invest"] is False


async def test_a_removed_investor_loses_access_to_the_campaign(client, factory, owner_db):
    world = await build_world(factory, external_investors_enabled=True)
    investor, wallet = await add_investor(factory, world)
    await owner_db.execute("UPDATE wallets SET revoked_at = now() WHERE id = $1", wallet)
    await login(client, investor["email"])
    # A revoked wallet drops the campaign from the investor's memberships (RLS layer 2).
    error_of(await api_invest(client, world.campaign, world.teams[0], 100), 404, "NOT_FOUND")


async def test_investors_cannot_invest_when_external_investors_are_disabled(client, factory, owner_db):
    world = await build_world(factory, external_investors_enabled=False)
    investor, _ = await add_investor(factory, world)
    await login(client, investor["email"])
    error_of(await api_invest(client, world.campaign, world.teams[0], 100), 403, "INVESTORS_DISABLED")
    error_of(await client.get(f"/api/campaigns/{world.campaign}/wallet"), 403, "INVESTORS_DISABLED")


async def test_withdrawing_someone_elses_investment_is_not_found(client, factory, owner_db):
    world = await build_world(factory)
    entry = await seed_invest(owner_db, world, world.wallets[1], world.teams[0], 100)
    await login(client, world.students[2]["email"])
    error_of(await client.post(f"/api/investments/{entry}/withdraw"), 404, "ENTRY_NOT_FOUND")


async def test_lecturers_have_no_wallet_to_invest_from(client, factory, owner_db):
    world = await build_world(factory)
    await login(client, world.lecturer["email"])
    error_of(await api_invest(client, world.campaign, world.teams[0], 100), 403, "FORBIDDEN")


async def test_wallet_history_marks_rows_whose_pitch_is_no_longer_shown(client, factory, owner_db):
    """History rows carry the same `listed` flag as holdings, so the interface only links
    to pitches the viewer may still open: not removed teams, and for investors not
    low-visibility teams (FR20)."""
    world = await build_world(factory, external_investors_enabled=True)
    alpha, bravo, charlie = world.teams
    investor, wallet = await add_investor(factory, world)
    for team in world.teams:
        await seed_invest(owner_db, world, wallet, team, 100)
    await seed_invest(owner_db, world, world.wallets[2], alpha, 100)  # Charlie's lead backs Alpha
    await owner_db.execute("UPDATE teams SET low_visibility = true WHERE id = $1", alpha)
    await login(client, world.lecturer["email"])
    assert (await client.delete(f"/api/teams/{bravo}")).status_code == 200  # refunds Bravo's backers

    await login(client, investor["email"])
    entries = (await client.get(f"/api/campaigns/{world.campaign}/wallet")).json()["entries"]
    assert {(e["team_id"], e["entry_type"]): e["listed"] for e in entries} == {
        (str(alpha), "INVEST"): False,  # low visibility: hidden from investors
        (str(bravo), "INVEST"): False,  # removed by the lecturer
        (str(bravo), "REVERSAL"): False,  # the refund for the removal
        (str(charlie), "INVEST"): True,
    }

    await login(client, world.students[2]["email"])
    [entry] = (await client.get(f"/api/campaigns/{world.campaign}/wallet")).json()["entries"]
    assert entry["team_id"] == str(alpha) and entry["listed"] is True  # students still see the pitch


# =============================================================================
# Concurrency (NFR2)
# =============================================================================
async def test_twenty_concurrent_investments_never_overdraw_the_wallet(client, factory, owner_db):
    """Twenty simultaneous V$100 requests from a V$1,000 wallet: exactly ten succeed and the
    rest are refused with a friendly INSUFFICIENT_BALANCE, never an overdraft or a 500."""
    world = await build_world(factory, investment_cap=1000)
    await login(client, world.students[0]["email"])
    responses = await asyncio.gather(*(api_invest(client, world.campaign, world.teams[1], 100) for _ in range(20)))
    statuses = sorted(r.status_code for r in responses)
    assert statuses == [201] * 10 + [409] * 10, [r.text for r in responses if r.status_code not in (201, 409)]
    assert {r.json()["error"]["code"] for r in responses if r.status_code == 409} == {"INSUFFICIENT_BALANCE"}
    assert await balance_of(owner_db, world.wallets[0]) == 0
    assert await owner_db.fetchval("SELECT count(*) FROM ledger_entries WHERE wallet_id = $1", world.wallets[0]) == 10


# =============================================================================
# Lecturer views
# =============================================================================
async def test_lecturer_sees_every_wallet_with_completeness(client, factory, owner_db):
    world = await build_world(factory, min_distinct_allocations=2, external_investors_enabled=True)
    investor, investor_wallet = await add_investor(factory, world)
    await seed_invest(owner_db, world, world.wallets[0], world.teams[1], 100)
    await seed_invest(owner_db, world, world.wallets[0], world.teams[2], 50)
    await seed_invest(owner_db, world, investor_wallet, world.teams[0], 300)

    await login(client, world.lecturer["email"])
    response = await client.get(f"/api/campaigns/{world.campaign}/wallets")
    assert response.status_code == 200, response.text
    body = response.json()
    rows = {row["owner_name"]: row for row in body["wallets"]}
    assert rows["Alpha Lead"]["team_name"] == "Alpha" and rows["Alpha Lead"]["balance"] == 850
    assert rows["Alpha Lead"]["distinct_teams"] == 2 and rows["Alpha Lead"]["complete"] is True
    assert rows["Bravo Lead"]["complete"] is False and rows["Bravo Lead"]["last_activity_at"] is None
    assert rows["Ivy Investor"]["kind"] == "investor" and rows["Ivy Investor"]["invested"] == 300
    assert [row["kind"] for row in body["wallets"]] == ["student"] * 3 + ["investor"]  # students first
    assert body["totals"] == {
        "wallets": 4, "active": 4, "complete": 1, "completion_rate": 0.25,
        "opening_total": 5000, "invested_total": 450, "balance_total": 4550,
    }


async def test_lecturer_pages_and_filters_the_ledger_newest_first(client, factory, owner_db):
    world = await build_world(factory)
    first = await seed_invest(owner_db, world, world.wallets[0], world.teams[1], 100)
    await seed_invest(owner_db, world, world.wallets[1], world.teams[2], 200)
    last = await seed_invest(owner_db, world, world.wallets[2], world.teams[1], 300)

    await login(client, world.lecturer["email"])
    page = (await client.get(f"/api/campaigns/{world.campaign}/ledger", params={"limit": 2})).json()
    assert page["total"] == 3 and page["has_more"] is True and len(page["items"]) == 2
    assert page["items"][0]["id"] == str(last)
    assert page["items"][0]["investor_name"] == "Charlie Lead" and page["items"][0]["team_name"] == "Bravo"
    rest = (await client.get(f"/api/campaigns/{world.campaign}/ledger", params={"limit": 2, "offset": 2})).json()
    assert [item["id"] for item in rest["items"]] == [str(first)] and rest["has_more"] is False

    only_bravo = (await client.get(f"/api/campaigns/{world.campaign}/ledger", params={"team_id": str(world.teams[1])})).json()
    assert only_bravo["total"] == 2
    by_owner = (await client.get(f"/api/campaigns/{world.campaign}/ledger", params={"user_id": str(world.students[1]["id"])})).json()
    assert [item["amount"] for item in by_owner["items"]] == [200]
    assert (await client.get(f"/api/campaigns/{world.campaign}/ledger", params={"entry_type": "REVERSAL"})).json()["total"] == 0
    error_of(await client.get(f"/api/campaigns/{world.campaign}/ledger", params={"limit": 0}), 422, "VALIDATION_ERROR")
    # Regression: an offset beyond PostgreSQL's BIGINT used to reach the database and fail as a 500.
    error_of(await client.get(f"/api/campaigns/{world.campaign}/ledger", params={"offset": 10**20}), 422,
             "VALIDATION_ERROR", "offset")
    assert (await client.get(f"/api/campaigns/{world.campaign}/ledger", params={"offset": 2**63 - 1})).json()["items"] == []

    export = await client.get(f"/api/campaigns/{world.campaign}/ledger/export.csv")
    assert export.status_code == 200 and export.headers["content-type"].startswith("text/csv")
    lines = export.text.lstrip("﻿").strip().splitlines()
    assert lines[0].startswith("id,created_at,entry_type") and len(lines) == 4
    assert lines[1].startswith(str(first))  # oldest first, like an account statement


async def test_participants_cannot_call_the_lecturer_ledger_endpoints(client, factory, owner_db):
    world = await build_world(factory, external_investors_enabled=True)
    investor, _ = await add_investor(factory, world)
    paths = (f"/api/campaigns/{world.campaign}/wallets", f"/api/campaigns/{world.campaign}/ledger",
             f"/api/campaigns/{world.campaign}/ledger/export.csv")
    for email in (investor["email"], world.students[0]["email"]):
        await login(client, email)
        for path in paths:
            error_of(await client.get(path), 403, "FORBIDDEN")

    stranger = await factory.user("lecturer")
    await login(client, stranger["email"])
    for path in paths:  # another lecturer's campaign is invisible (RLS, NFR1)
        error_of(await client.get(path), 404, "NOT_FOUND")
