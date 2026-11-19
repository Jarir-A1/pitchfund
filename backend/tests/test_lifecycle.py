"""Module B: the campaign lifecycle (IR Figure 3, SPEC 4.1).

    draft -> open -> funding -> locked -> review   (published only via the awards endpoints)
    locked -> funding (reopen, reason required, judge runs become stale)
    any state except archived -> archived (final)

Preconditions are checked by the service for clear messages; the database trigger
pf_campaign_lifecycle_guard refuses any other move even if the service had a bug."""

from __future__ import annotations

import pytest

from tests.conftest import login
from tests.test_campaigns import (
    audit_rows,
    error_of,
    make_lecturer,
    seed_brief,
    seed_judge_run,
    seed_rubric,
    sse_events,
    wait_for_event,
)
from tests.test_rubric_api import upload as upload_rubric


async def _ready_draft(factory, owner_db):
    """A draft that meets the opening preconditions: confirmed rubric + brief."""
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], title="Venture Lab")
    await seed_rubric(owner_db, campaign, lecturer["id"])
    await seed_brief(owner_db, campaign, lecturer["id"])
    return lecturer, campaign


async def _move(client, campaign, to, reason=None):
    body = {"to": to} if reason is None else {"to": to, "reason": reason}
    return await client.post(f"/api/campaigns/{campaign}/transition", json=body)


# =============================================================================
# draft -> open: the Coach needs the rubric and the brief from the first minute
# =============================================================================
async def test_draft_cannot_open_without_a_confirmed_rubric_and_a_brief(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"])
    await login(client, lecturer["email"])

    nothing = error_of(await _move(client, campaign, "open"), 409, "PRECONDITIONS_NOT_MET")
    problems = nothing["details"]["problems"]
    assert len(problems) == 2 and "rubric" in problems[0] and "brief" in problems[1]

    await seed_rubric(owner_db, campaign, lecturer["id"], status="parsed")
    await seed_brief(owner_db, campaign, lecturer["id"])
    parsed = error_of(await _move(client, campaign, "open"), 409, "PRECONDITIONS_NOT_MET")
    assert parsed["details"]["problems"] == ["Check the parsed rubric criteria and confirm them."]

    empty = await factory.campaign(lecturer["id"])
    await seed_rubric(owner_db, empty, lecturer["id"], criteria=())
    await seed_brief(owner_db, empty, lecturer["id"], status="processing")
    no_criteria = error_of(await _move(client, empty, "open"), 409, "PRECONDITIONS_NOT_MET")
    assert "no criteria" in no_criteria["details"]["problems"][0]
    assert "still being processed" in no_criteria["details"]["problems"][1]
    assert await owner_db.fetchval("SELECT count(*) FROM campaigns WHERE status = 'draft'") == 2
    assert await owner_db.fetchval("SELECT count(*) FROM audit_log WHERE action = 'campaign.transition'") == 0


async def test_opening_records_timestamp_audit_entry_and_live_event(client, factory, owner_db):
    lecturer, campaign = await _ready_draft(factory, owner_db)
    await login(client, lecturer["email"])

    async with sse_events() as received:
        response = await _move(client, campaign, "open")
        assert response.status_code == 200, response.text
        event = await wait_for_event(received, "lifecycle")

    body = response.json()
    assert (body["from_status"], body["to_status"]) == ("draft", "open")
    assert body["campaign"]["status"] == "open" and body["campaign"]["status_label"] == "Open"
    assert body["campaign"]["timeline"]["opened_at"] is not None
    assert any("No teams have been formed yet" in w for w in body["warnings"])
    assert event["data"]["from"] == "draft" and event["data"]["to"] == "open"
    [entry] = await audit_rows(owner_db, campaign, "campaign.transition")
    assert entry["payload"]["from"] == "draft" and entry["payload"]["to"] == "open"
    assert entry["payload"]["reason"] is None and entry["actor_user_id"] == lecturer["id"]
    assert await owner_db.fetchval("SELECT opened_at FROM campaigns WHERE id = $1", campaign) is not None


async def test_forward_path_sets_every_timestamp(client, factory, owner_db):
    lecturer, campaign = await _ready_draft(factory, owner_db)
    await login(client, lecturer["email"])

    for target in ("open", "funding", "locked"):
        response = await _move(client, campaign, target, reason=f"Moving to {target}")
        assert response.status_code == 200, response.text
    await seed_judge_run(owner_db, campaign, lecturer["id"])
    review = await _move(client, campaign, "review")
    assert review.status_code == 200, review.text

    row = await owner_db.fetchrow("SELECT * FROM campaigns WHERE id = $1", campaign)
    assert row["status"] == "review"
    assert row["opened_at"] <= row["funding_started_at"] <= row["locked_at"] <= row["review_started_at"]
    reasons = [e["payload"]["reason"] for e in await audit_rows(owner_db, campaign, "campaign.transition")]
    assert reasons == ["Moving to open", "Moving to funding", "Moving to locked", None]


# =============================================================================
# open -> funding: the rubric locks, so a newer version must be confirmed first
# =============================================================================
async def test_funding_waits_until_a_new_rubric_version_is_confirmed(client, factory, owner_db):
    lecturer, campaign = await _ready_draft(factory, owner_db)
    url = f"/api/campaigns/{campaign}"
    await login(client, lecturer["email"])
    assert (await _move(client, campaign, "open")).status_code == 200
    draft = (await upload_rubric(client, url)).json()["rubric"]
    assert draft["status"] == "parsed" and draft["version_no"] == 2

    blocked = error_of(await _move(client, campaign, "funding"), 409, "PRECONDITIONS_NOT_MET")
    assert blocked["details"]["problems"] == [
        "A new rubric version is waiting for your check. Confirm it before you start the investment window."
    ]
    moves = {m["to"]: m for m in (await client.get(url)).json()["manage"]["transitions"]}
    assert moves["funding"]["allowed"] is False and "new rubric version" in moves["funding"]["problems"][0]
    assert await owner_db.fetchval("SELECT status FROM campaigns WHERE id = $1", campaign) == "open"

    assert (await client.post(f"{url}/rubric/confirm")).status_code == 200
    response = await _move(client, campaign, "funding")
    assert response.status_code == 200, response.text


# =============================================================================
# locked -> review: there must be current judge scores to review
# =============================================================================
async def test_review_needs_a_completed_current_official_judging_run(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], status="locked")
    await login(client, lecturer["email"])

    def problem(response):
        return error_of(response, 409, "PRECONDITIONS_NOT_MET")["details"]["problems"][0]

    assert "Run the AI Judge" in problem(await _move(client, campaign, "review"))
    running = await seed_judge_run(owner_db, campaign, lecturer["id"], status="running")
    assert "still working" in problem(await _move(client, campaign, "review"))
    # An evaluation-study run is not the official marking run.
    await seed_judge_run(owner_db, campaign, lecturer["id"], purpose="consistency")
    assert "still working" in problem(await _move(client, campaign, "review"))
    await owner_db.execute("UPDATE judge_runs SET status = 'failed' WHERE id = $1", running)
    assert "did not finish" in problem(await _move(client, campaign, "review"))
    await seed_judge_run(owner_db, campaign, lecturer["id"], stale=True)
    assert "out of date" in problem(await _move(client, campaign, "review"))

    await seed_judge_run(owner_db, campaign, lecturer["id"])
    response = await _move(client, campaign, "review")
    assert response.status_code == 200, response.text
    assert await owner_db.fetchval("SELECT status FROM campaigns WHERE id = $1", campaign) == "review"


async def test_publishing_and_revising_use_the_awards_endpoints(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    in_review = await factory.campaign(lecturer["id"], status="review")
    published = await factory.campaign(lecturer["id"], status="published")
    await login(client, lecturer["email"])

    assert "Awards page" in error_of(await _move(client, in_review, "published"), 409, "USE_PUBLISH")["message"]
    assert "Revise results" in error_of(await _move(client, published, "review"), 409, "USE_REVISE")["message"]
    statuses = {r["id"]: r["status"] for r in await owner_db.fetch("SELECT id, status FROM campaigns")}
    assert statuses == {in_review: "review", published: "published"}


@pytest.mark.parametrize(
    ("start", "target", "code"),
    [
        ("draft", "funding", "INVALID_TRANSITION"),
        ("draft", "locked", "INVALID_TRANSITION"),
        ("open", "review", "INVALID_TRANSITION"),
        ("open", "draft", "INVALID_TRANSITION"),
        ("funding", "open", "INVALID_TRANSITION"),
        ("review", "locked", "INVALID_TRANSITION"),
        ("open", "open", "NO_CHANGE"),
        ("archived", "draft", "ARCHIVED"),
        ("archived", "archived", "ARCHIVED"),
    ],
)
async def test_jumps_outside_the_lifecycle_are_refused(client, factory, owner_db, start, target, code):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], status=start)
    await login(client, lecturer["email"])

    error = error_of(await _move(client, campaign, target, reason="Testing"), 409, code)

    assert error["message"]
    assert await owner_db.fetchval("SELECT status FROM campaigns WHERE id = $1", campaign) == start


# =============================================================================
# locked -> funding: reopening is allowed but audited, and stales the judging
# =============================================================================
async def test_reopen_needs_a_reason_and_marks_every_judging_run_stale(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], status="locked")
    await seed_judge_run(owner_db, campaign, lecturer["id"])
    await seed_judge_run(owner_db, campaign, lecturer["id"], purpose="consistency")
    await login(client, lecturer["email"])

    error_of(await _move(client, campaign, "funding"), 422, "REASON_REQUIRED", "reason")
    error_of(await _move(client, campaign, "funding", reason="  "), 422, "REASON_REQUIRED", "reason")
    assert await owner_db.fetchval("SELECT count(*) FROM judge_runs WHERE is_stale") == 0

    response = await _move(client, campaign, "funding", reason="Two investors could not sign in on Friday")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["to_status"] == "funding" and body["stale_judge_runs"] == 2
    assert any("out of date" in w for w in body["warnings"])
    assert await owner_db.fetchval("SELECT bool_and(is_stale) FROM judge_runs WHERE campaign_id = $1", campaign)
    assert await owner_db.fetchval("SELECT funding_started_at FROM campaigns WHERE id = $1", campaign) is not None
    [entry] = await audit_rows(owner_db, campaign, "campaign.transition")
    assert entry["payload"]["reason"] == "Two investors could not sign in on Friday"
    assert entry["payload"]["stale_judge_runs"] == 2

    # The old run no longer describes the campaign: review needs a fresh run.
    assert (await _move(client, campaign, "locked")).status_code == 200
    stale = error_of(await _move(client, campaign, "review"), 409, "PRECONDITIONS_NOT_MET")
    assert "out of date" in stale["details"]["problems"][0]


async def test_archiving_is_possible_from_any_state_and_is_final(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    campaign = await factory.campaign(lecturer["id"], status="funding")
    await login(client, lecturer["email"])

    response = await _move(client, campaign, "archived", reason="Module cancelled")

    assert response.status_code == 200, response.text
    assert any("not been published" in w for w in response.json()["warnings"])
    assert response.json()["campaign"]["manage"]["transitions"] == []
    assert await owner_db.fetchval("SELECT archived_at FROM campaigns WHERE id = $1", campaign) is not None
    error_of(await _move(client, campaign, "funding", reason="Undo"), 409, "ARCHIVED")
    error_of(await client.patch(f"/api/campaigns/{campaign}", json={"title": "x", "reason": "y"}), 409, "ARCHIVED")


async def test_only_the_owning_lecturer_moves_a_campaign(client, factory, owner_db):
    lecturer, campaign = await _ready_draft(factory, owner_db)
    other = await factory.user("lecturer")
    student = await factory.user("student")
    await factory.team(campaign, lecturer["id"], members=[student["id"]])

    await login(client, student["email"])
    error_of(await _move(client, campaign, "open"), 403, "FORBIDDEN")
    await login(client, other["email"])
    error_of(await _move(client, campaign, "open"), 404, "NOT_FOUND")
    await login(client, lecturer["email"])
    error_of(await _move(client, campaign, "graded"), 422, "VALIDATION_ERROR", "to")
    error_of(await client.post(f"/api/campaigns/{campaign}/transition", json={}), 422, "VALIDATION_ERROR", "to")
    assert await owner_db.fetchval("SELECT status FROM campaigns WHERE id = $1", campaign) == "draft"


async def test_detail_lists_each_possible_move_with_its_blockers(client, factory, owner_db):
    lecturer = await make_lecturer(factory)
    draft = await factory.campaign(lecturer["id"])
    locked = await factory.campaign(lecturer["id"], status="locked")
    await login(client, lecturer["email"])

    moves = (await client.get(f"/api/campaigns/{draft}")).json()["manage"]["transitions"]
    assert [(m["to"], m["kind"], m["allowed"]) for m in moves] == [("open", "advance", False), ("archived", "archive", True)]
    assert len(moves[0]["problems"]) == 2

    moves = {m["to"]: m for m in (await client.get(f"/api/campaigns/{locked}")).json()["manage"]["transitions"]}
    assert list(moves) == ["review", "funding", "archived"]
    assert moves["review"]["allowed"] is False and "Run the AI Judge" in moves["review"]["problems"][0]
    assert moves["funding"]["kind"] == "reopen" and moves["funding"]["requires_reason"] is True
    assert moves["funding"]["label"] == "Reopen investing" and moves["funding"]["allowed"] is True
