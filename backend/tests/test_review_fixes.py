"""Correctness fixes in scoring, review and the lifecycle:

B1  the funding signal caps the FR15 minimum per wallet, like every wallet page does
B2  teams without any judge score are listed with the reason (their R stays 0)
B4  revising published results clears published_at, so archiving cannot re-publish them
B5  reopening or archiving cancels active judging runs and their queued jobs"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from app.db.enums import JobKind
from app.db.models import Campaign
from app.db.session import SecurityContext, tenant_session, user_session
from app.services import awards
from app.services.awards import _unscored_reason
from app.services.funding import funding_signal
from tests.conftest import login
from tests.test_awards_api import COMPLETE, judged_review
from tests.test_campaigns import audit_rows, error_of, make_lecturer, seed_judge_run
from tests.test_ledger_api import add_investor, build_world, seed_invest


# =============================================================================
# B1: FR15 cap in the funding signal
# =============================================================================
async def _signal(world) -> dict[str, int]:
    async with tenant_session(SecurityContext.system([world.owner])) as session:
        campaign = await session.get(Campaign, world.campaign)
        signal = await funding_signal(
            session, campaign.id, min_distinct=campaign.min_distinct_allocations,
            exclude_incomplete=campaign.exclude_incomplete_wallets,
        )
    names = dict(zip(world.teams, ("Alpha", "Bravo", "Charlie"), strict=True))
    return {names[team]: total for team, total in signal.items()}


async def test_three_teams_with_default_rules_keep_complete_student_wallets(client, factory, owner_db):
    """Defaults: at least 3 distinct teams, incomplete wallets excluded. With three teams a
    student can back only the two OTHER teams, so two is complete for a student."""
    world = await build_world(factory, teams=3, status="funding")
    alpha, bravo, charlie = world.teams
    await seed_invest(owner_db, world, world.wallets[0], bravo, 100)    # Alpha's lead: both other teams -> complete
    await seed_invest(owner_db, world, world.wallets[0], charlie, 100)
    await seed_invest(owner_db, world, world.wallets[1], alpha, 50)     # Bravo's lead: one of two -> incomplete
    _, full = await add_investor(factory, world)
    for team in (alpha, bravo, charlie):                                # investor: all three -> complete
        await seed_invest(owner_db, world, full, team, 10)
    _, partial = await add_investor(factory, world)
    await seed_invest(owner_db, world, partial, alpha, 7)               # investor: two of three -> incomplete
    await seed_invest(owner_db, world, partial, bravo, 7)

    assert await _signal(world) == {"Alpha": 10, "Bravo": 110, "Charlie": 110}

    # The lecturer's wallet table says exactly which wallets count.
    await login(client, world.lecturer["email"])
    wallets = (await client.get(f"/api/campaigns/{world.campaign}/wallets")).json()["wallets"]
    assert sorted((w["kind"], w["min_required"], w["complete"]) for w in wallets if w["invested"]) == [
        ("investor", 3, False), ("investor", 3, True), ("student", 2, False), ("student", 2, True),
    ]

    # Investors cannot see a low-visibility team (FR20), so two teams complete their wallet.
    await owner_db.execute("UPDATE teams SET low_visibility = true WHERE id = $1", charlie)
    assert await _signal(world) == {"Alpha": 17, "Bravo": 117, "Charlie": 110}


# =============================================================================
# B2: teams without any judge score
# =============================================================================
async def test_teams_without_scores_are_listed_with_the_reason(client, factory, owner_db):
    judged = await judged_review(factory, owner_db, COMPLETE)
    delta = await factory.team(judged.campaign, judged.world.owner, name="Delta")  # formed late, nothing uploaded
    async with tenant_session(SecurityContext.system([judged.world.owner])) as session:
        rows = await awards.refresh_proposals(session, await session.get(Campaign, judged.campaign))
    assert {r.team_id: float(r.rubric_score) for r in rows}[delta] == 0.0  # the value stays 0

    await login(client, judged.world.lecturer["email"])
    body = (await client.get(f"/api/campaigns/{judged.campaign}/awards/unscored")).json()

    assert body["judge_run_id"] == str(judged.run_id)
    [team] = body["unscored_teams"]
    assert (team["team_id"], team["team_name"], team["reason"]) == (str(delta), "Delta", "no_proposal")
    assert "counts as 0" in team["message"]

    await login(client, judged.world.students[0]["email"])
    error_of(await client.get(f"/api/campaigns/{judged.campaign}/awards/unscored"), 403, "FORBIDDEN")
    stranger = await factory.user("lecturer")
    await login(client, stranger["email"])
    error_of(await client.get(f"/api/campaigns/{judged.campaign}/awards/unscored"), 404, "NOT_FOUND")


async def test_a_fully_scored_campaign_has_no_unscored_teams(client, factory, owner_db):
    judged = await judged_review(factory, owner_db, COMPLETE)
    await login(client, judged.world.lecturer["email"])
    assert (await client.get(f"/api/campaigns/{judged.campaign}/awards/unscored")).json()["unscored_teams"] == []


@pytest.mark.parametrize(
    ("in_run", "status", "reason"),
    [
        (True, "ready", "not_scored"),
        (False, None, "no_proposal"),
        (False, "none", "no_proposal"),
        (False, "processing", "proposal_processing"),
        (False, "failed", "proposal_failed"),
        (False, "ready", "not_in_run"),
    ],
)
def test_unscored_reasons(in_run, status, reason):
    assert _unscored_reason(in_run, status) == reason


# =============================================================================
# B4: revising clears published_at
# =============================================================================
async def test_archiving_after_a_revision_does_not_publish_the_scores_again(client, factory, owner_db):
    judged = await judged_review(factory, owner_db, COMPLETE)
    campaign, alpha_student = judged.campaign, judged.world.students[0]
    await login(client, judged.world.lecturer["email"])
    assert (await client.post(f"/api/campaigns/{campaign}/awards/publish", json={"acknowledge_integrity": True})).status_code == 200
    assert (await client.post(f"/api/campaigns/{campaign}/awards/revise", json={"reason": "Appeal"})).status_code == 200

    assert await owner_db.fetchval("SELECT published_at FROM campaigns WHERE id = $1", campaign) is None
    response = await client.post(f"/api/campaigns/{campaign}/transition", json={"to": "archived", "reason": "Term over"})
    assert response.status_code == 200, response.text

    assert await owner_db.fetchval("SELECT app_campaign_published($1)", campaign) is False
    async with user_session(alpha_student["id"], "student") as (session, _):
        visible = (await session.execute(text("SELECT count(*) FROM judge_scores"))).scalar_one()
    assert visible == 0  # row-level security: the revised (unpublished) scores stay private


# =============================================================================
# B5: reopen and archive cancel active judging runs
# =============================================================================
async def _job(owner_db, run_id, status: str):
    return await owner_db.fetchval(
        "INSERT INTO jobs (kind, payload, status) VALUES ($1, $2::jsonb, $3) RETURNING id",
        JobKind.JUDGE_RUN.value, json.dumps({"run_id": str(run_id)}), status,
    )


async def test_reopening_cancels_active_runs_and_their_queued_jobs(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], status="locked")
    done = await seed_judge_run(owner_db, campaign, lecturer["id"])
    running = await seed_judge_run(owner_db, campaign, lecturer["id"], status="running")
    waiting = await seed_judge_run(owner_db, campaign, lecturer["id"], status="waiting_for_model", purpose="consistency")
    queued_job, waiting_job = await _job(owner_db, running, "queued"), await _job(owner_db, waiting, "waiting")
    busy_job = await _job(owner_db, running, "running")  # a task already talking to the model
    other = await seed_judge_run(owner_db, await factory.campaign(lecturer["id"], status="locked"), lecturer["id"], status="running")
    await login(client, lecturer["email"])

    response = await client.post(f"/api/campaigns/{campaign}/transition", json={"to": "funding", "reason": "Late investors"})

    assert response.status_code == 200, response.text
    assert response.json()["cancelled_judge_runs"] == 2 and response.json()["stale_judge_runs"] == 3
    runs = {r["id"]: r for r in await owner_db.fetch("SELECT * FROM judge_runs")}
    assert runs[done]["status"] == "completed"
    for run_id in (running, waiting):
        assert runs[run_id]["status"] == "cancelled" and runs[run_id]["finished_at"] is not None
        assert "reopened" in runs[run_id]["status_message"]
    assert runs[other]["status"] == "running"  # another campaign is untouched
    jobs = {r["id"]: r["status"] for r in await owner_db.fetch("SELECT id, status FROM jobs")}
    assert (jobs[queued_job], jobs[waiting_job], jobs[busy_job]) == ("cancelled", "cancelled", "running")
    [entry] = await audit_rows(owner_db, campaign, "campaign.transition")
    assert sorted(entry["payload"]["cancelled_judge_runs"]) == sorted([str(running), str(waiting)])


async def test_archiving_cancels_active_runs(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], status="locked")
    queued = await seed_judge_run(owner_db, campaign, lecturer["id"], status="queued")
    job = await _job(owner_db, queued, "queued")
    await login(client, lecturer["email"])

    response = await client.post(f"/api/campaigns/{campaign}/transition", json={"to": "archived", "reason": "Module cancelled"})

    assert response.status_code == 200 and response.json()["cancelled_judge_runs"] == 1
    assert await owner_db.fetchval("SELECT status FROM judge_runs WHERE id = $1", queued) == "cancelled"
    assert await owner_db.fetchval("SELECT status FROM jobs WHERE id = $1", job) == "cancelled"


async def test_a_forward_move_does_not_cancel_runs(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], status="funding")
    await login(client, lecturer["email"])
    response = await client.post(f"/api/campaigns/{campaign}/transition", json={"to": "locked"})
    assert response.status_code == 200 and response.json()["cancelled_judge_runs"] == 0
