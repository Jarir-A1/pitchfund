"""Module B: the campaign audit trail, its hash-chain check and the CSV export
(FR31, FR32, NFR12).

Entries are produced by real API actions (inviting investors, investing), so these tests
also prove that those actions are audited with readable summaries."""

from __future__ import annotations

import csv
import io
from typing import Any

import pytest

from tests.conftest import login
from tests.test_campaigns import error_of
from tests.test_ledger_api import World, api_invest, build_world


async def seed_trail(client: Any, factory: Any, owner_db: Any, *, investor_names: tuple[str, ...] = ("Ann", "Ben", "Cy")) -> World:
    """Three investor invitations by the lecturer, then one investment by a student:
    four entries for the campaign, plus one entry for another campaign of the same lecturer."""
    world = await build_world(factory, teams=2, external_investors_enabled=True)
    other = await factory.campaign(world.owner, status="open", external_investors_enabled=True)
    await login(client, world.lecturer["email"])
    for name in investor_names:
        body = {"full_name": name, "email": f"{name.lower()}@example.com", "investor_type": "alumni"}
        assert (await client.post(f"/api/campaigns/{world.campaign}/investors", json=body)).status_code == 201
    other_body = {"full_name": "Other", "email": "other@example.com", "investor_type": "other"}
    assert (await client.post(f"/api/campaigns/{other}/investors", json=other_body)).status_code == 201
    await login(client, world.students[0]["email"])
    assert (await api_invest(client, world.campaign, world.teams[1], 100)).status_code == 201
    await login(client, world.lecturer["email"])
    return world


async def test_audit_trail_lists_newest_first_with_readable_summaries(client, factory, owner_db):
    world = await seed_trail(client, factory, owner_db)
    response = await client.get(f"/api/campaigns/{world.campaign}/audit")
    assert response.status_code == 200, response.text
    entries = response.json()["entries"]
    assert [e["action"] for e in entries] == ["ledger.invest"] + ["investor.invited"] * 3  # other campaign left out
    ids = [e["id"] for e in entries]
    assert ids == sorted(ids, reverse=True)
    newest = entries[0]
    code = await owner_db.fetchval("SELECT code FROM teams WHERE id = $1", world.teams[1])
    assert newest["summary"] == f"Invested V$100 in team {code}"
    assert (newest["actor_name"], newest["actor_role"]) == ("Alpha Lead", "student")
    assert entries[-1]["summary"] == "Invited investor ann@example.com with V$2,000"
    assert len(newest["hash"]) == 64 and newest["prev_hash"] != newest["hash"]


async def test_audit_trail_filters_by_action_prefix_and_pages_backwards(client, factory, owner_db):
    world = await seed_trail(client, factory, owner_db)
    url = f"/api/campaigns/{world.campaign}/audit"

    invited = (await client.get(url, params={"action": "investor."})).json()["entries"]
    assert len(invited) == 3 and {e["action"] for e in invited} == {"investor.invited"}
    # '_' is a LIKE wildcard; escaped, "investor_" must not match "investor.invited".
    assert (await client.get(url, params={"action": "investor_"})).json()["entries"] == []

    first = (await client.get(url, params={"limit": 3})).json()
    assert len(first["entries"]) == 3 and first["has_more"] is True
    assert first["next_before_id"] == first["entries"][-1]["id"]
    rest = (await client.get(url, params={"limit": 3, "before_id": first["next_before_id"]})).json()
    assert len(rest["entries"]) == 1 and rest["has_more"] is False and rest["next_before_id"] is None
    assert rest["entries"][0]["id"] < first["next_before_id"]
    error_of(await client.get(url, params={"limit": 500}), 422, "VALIDATION_ERROR", "limit")
    # Regressions: these used to reach PostgreSQL and fail as a 500 DATABASE_ERROR.
    error_of(await client.get(url, params={"before_id": 10**20}), 422, "VALIDATION_ERROR", "before_id")
    error_of(await client.get(url, params={"action": "team\x00"}), 422, "VALIDATION_ERROR", "action")
    error_of(await client.get(f"{url}/export.csv", params={"action": "a b"}), 422, "VALIDATION_ERROR", "action")


async def test_audit_chain_verifies_intact_and_detects_tampering(client, factory, owner_db):
    world = await seed_trail(client, factory, owner_db)
    url = f"/api/campaigns/{world.campaign}/audit/verify"
    result = (await client.get(url)).json()
    # The chain covers every campaign of the lecturer (5 entries); 4 belong to this one.
    assert (result["intact"], result["checked"], result["campaign_entries"]) == (True, 5, 4)
    assert result["first_broken_id"] is None and "intact" in result["message"]

    target = await owner_db.fetchval(
        "SELECT min(id) FROM audit_log WHERE campaign_id = $1 AND action = 'ledger.invest'", world.campaign
    )
    # Simulate someone editing the table directly, bypassing the append-only trigger.
    await owner_db.execute("SET session_replication_role = replica")
    try:
        await owner_db.execute("""UPDATE audit_log SET payload = payload || '{"amount": 1}' WHERE id = $1""", target)
    finally:
        await owner_db.execute("SET session_replication_role = origin")
    result = (await client.get(url)).json()
    assert result["intact"] is False and result["first_broken_id"] == target
    assert f"broken at entry #{target}" in result["message"]


async def test_audit_csv_export_is_oldest_first_and_safe_for_spreadsheets(client, factory, owner_db):
    world = await build_world(factory, teams=2)
    await owner_db.execute("UPDATE users SET full_name = '=HYPERLINK(\"x\")' WHERE id = $1", world.students[0]["id"])
    await login(client, world.students[0]["email"])
    for amount in (100, 50):
        assert (await api_invest(client, world.campaign, world.teams[1], amount)).status_code == 201

    await login(client, world.lecturer["email"])
    response = await client.get(f"/api/campaigns/{world.campaign}/audit/export.csv")
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/csv")
    assert response.headers["content-disposition"].startswith('attachment; filename="pitchfund-audit-')
    assert response.text.startswith("﻿")  # BOM so Excel reads accents correctly
    rows = list(csv.DictReader(io.StringIO(response.text.lstrip("﻿"))))
    assert [row["summary"].split(" in team")[0] for row in rows] == ["Invested V$100", "Invested V$50"]
    assert int(rows[0]["id"]) < int(rows[1]["id"])
    assert rows[0]["actor"] == "'=HYPERLINK(\"x\")"  # a leading apostrophe stops formula execution

    filtered = await client.get(f"/api/campaigns/{world.campaign}/audit/export.csv", params={"action": "investor."})
    assert filtered.text.lstrip("﻿").strip().count("\n") == 0  # header only


@pytest.mark.parametrize("suffix", ["", "/verify", "/export.csv"])
async def test_only_the_owning_lecturer_reads_the_audit_trail(client, factory, owner_db, suffix):
    world = await build_world(factory, teams=1)
    url = f"/api/campaigns/{world.campaign}/audit{suffix}"
    await login(client, world.students[0]["email"])
    error_of(await client.get(url), 403, "FORBIDDEN")
    stranger = await factory.user("lecturer")
    await login(client, stranger["email"])
    error_of(await client.get(url), 404, "NOT_FOUND")
