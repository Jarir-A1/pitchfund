"""Live updates by polling: GET /api/campaigns/{id}/pulse (replaces the SSE stream).

publish() bumps the campaign_activity counters inside the transaction of each change; the
pulse returns, per viewer, only the counters they may follow:

    funding         lecturer always; participants only while totals are visible (FR17);
                    external investors ignore low-visibility teams (FR20)
    submission      lecturer (all teams); students (their own team only, FR6)
    judge_progress  lecturer only
    lifecycle, settings, results   everyone in the campaign
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

import httpx

from tests.conftest import api_client, login
from tests.test_campaigns import activity, error_of, moved
from tests.test_ledger_api import add_investor, api_invest, build_world
from tests.test_submissions import proposal_file, team_setup

PULSE_KEYS = {"seq", "types", "ts"}


async def pulse(client: httpx.AsyncClient, campaign: Any) -> dict[str, Any]:
    response = await client.get(f"/api/campaigns/{campaign}/pulse")
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == PULSE_KEYS
    return body


@asynccontextmanager
async def signed_in(*emails: str) -> AsyncIterator[list[httpx.AsyncClient]]:
    """One browser-like client per user, each signed in."""
    async with AsyncExitStack() as stack:
        clients = []
        for email in emails:
            client = await stack.enter_async_context(api_client())
            await login(client, email)
            clients.append(client)
        yield clients


async def test_each_viewer_gets_only_the_counters_they_may_follow(client, factory, owner_db):
    world = await build_world(factory, teams=3, external_investors_enabled=True)
    alpha, bravo, charlie = world.teams
    investor, _ = await add_investor(factory, world)
    await owner_db.execute("UPDATE teams SET low_visibility = true WHERE id = $1", charlie)  # FR20

    async with signed_in(world.students[0]["email"], investor["email"], world.lecturer["email"]) as (alice, ivy, lecturer):
        start = {"alice": await pulse(alice, world.campaign), "ivy": await pulse(ivy, world.campaign)}
        assert start["alice"]["types"] == {"funding": 0, "lifecycle": 0, "results": 0, "settings": 0, "submission": 0}
        assert start["ivy"]["types"] == {"funding": 0, "lifecycle": 0, "results": 0, "settings": 0}
        assert start["alice"]["seq"] == 0

        assert (await api_invest(alice, world.campaign, bravo, 100)).status_code == 201
        assert (await api_invest(alice, world.campaign, charlie, 100)).status_code == 201

        staff = await pulse(lecturer, world.campaign)
        assert staff["types"] == {
            "funding": 2, "judge_progress": 0, "lifecycle": 0, "results": 0, "settings": 0, "submission": 0,
        }
        assert staff["seq"] == 2
        mine = await pulse(alice, world.campaign)
        assert mine["types"]["funding"] == 2 and mine["seq"] == 2
        # The investor never learns that the low-visibility team was backed (FR20).
        theirs = await pulse(ivy, world.campaign)
        assert theirs["types"]["funding"] == 1 and theirs["seq"] == 1

        # A refused change (her own team) rolls back, so no counter moves.
        before = await activity(owner_db, world.campaign)
        error_of(await api_invest(alice, world.campaign, alpha, 100), 409, "SELF_INVESTMENT")
        assert moved(before, await activity(owner_db, world.campaign)) == {}

        # Everyone follows the lifecycle.
        transition = await lecturer.post(f"/api/campaigns/{world.campaign}/transition", json={"to": "locked"})
        assert transition.status_code == 200, transition.text
        for viewer in (alice, ivy, lecturer):
            assert (await pulse(viewer, world.campaign))["types"]["lifecycle"] == 1


async def test_hidden_funding_totals_hide_the_funding_counter(factory):
    world = await build_world(factory, teams=2, funding_visibility="hidden_until_threshold", funding_threshold=2)
    bravo = world.teams[1]
    async with signed_in(world.students[0]["email"], world.lecturer["email"]) as (alice, lecturer):
        assert (await api_invest(alice, world.campaign, bravo, 50)).status_code == 201
        # One investment, threshold two: students must not even see that funding moved (FR17).
        assert "funding" not in (await pulse(alice, world.campaign))["types"]
        assert (await pulse(lecturer, world.campaign))["types"]["funding"] == 1

        assert (await api_invest(alice, world.campaign, bravo, 50)).status_code == 201
        assert (await pulse(alice, world.campaign))["types"]["funding"] == 2  # threshold reached


async def test_lecturer_only_totals_never_show_funding_to_participants(factory):
    world = await build_world(factory, teams=2, funding_visibility="lecturer_only")
    async with signed_in(world.students[0]["email"]) as (alice,):
        assert (await api_invest(alice, world.campaign, world.teams[1], 50)).status_code == 201
        body = await pulse(alice, world.campaign)
    assert "funding" not in body["types"] and body["seq"] == 0


async def test_students_follow_uploads_of_their_own_team_only(factory, owner_db):
    t = await team_setup(factory)
    async with signed_in(t["alice"]["email"], t["carol"]["email"], t["lecturer"]["email"]) as (alice, carol, lecturer):
        upload = await alice.post(f"/api/teams/{t['team_id']}/submission/proposal", files=proposal_file())
        assert upload.status_code == 200, upload.text

        assert (await pulse(alice, t["campaign_id"]))["types"]["submission"] == 1
        other = await pulse(carol, t["campaign_id"])
        assert other["types"]["submission"] == 0 and other["seq"] == 0  # another team's upload stays private (FR6)
        assert (await pulse(lecturer, t["campaign_id"]))["types"]["submission"] == 1
    counters = await activity(owner_db, t["campaign_id"])
    assert counters["team_submission_seq"] == {str(t["team_id"]): 1}


async def test_only_members_of_the_campaign_may_poll(client, factory):
    world = await build_world(factory, teams=1)
    error_of(await client.get(f"/api/campaigns/{world.campaign}/pulse"), 401, "NOT_AUTHENTICATED")

    stranger = await factory.user("student")
    await login(client, stranger["email"])
    assert (await client.get(f"/api/campaigns/{world.campaign}/pulse")).status_code in (403, 404)

    other_lecturer = await factory.user("lecturer")
    await login(client, other_lecturer["email"])
    assert (await client.get(f"/api/campaigns/{world.campaign}/pulse")).status_code in (403, 404)
