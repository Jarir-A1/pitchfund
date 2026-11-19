"""GET /api/demo/tour: twelve guided-tour steps whose progress is computed from real data.

The main test walks the whole tour on the seeded demo story, one real API interaction
per step, and checks after each action that exactly that step turned done. Seeding takes
several seconds, so the story test seeds once (module fixture) and the conftest
truncate-per-test fixture is overridden here; the small tests below it build their own
minimal data and truncate first.
"""

from __future__ import annotations

from typing import Any

import pytest_asyncio

from app.config import settings
from app.seed import seed
from app.seed.seed import slides_pdf
from app.worker.runner import run_pending_jobs
from tests.conftest import login

STEP_IDS = [
    "sign_in", "admin_adds_lecturer", "lecturer_creates_campaign", "lecturer_forms_team",
    "lecturer_invites_investor", "student_uploads_submission", "student_runs_coach", "invest_in_another_team",
    "lecturer_locks_campaign", "lecturer_runs_judge", "lecturer_publishes_awards", "views_results",
]


async def _truncate(owner_db) -> None:
    tables = await owner_db.fetch(
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
    )
    await owner_db.execute("TRUNCATE " + ", ".join(f'"{t["tablename"]}"' for t in tables) + " RESTART IDENTITY CASCADE")


@pytest_asyncio.fixture(autouse=True)
async def _clean_database() -> Any:  # overrides the conftest fixture: the story keeps its data
    from app.core import ratelimit

    ratelimit.reset_all()
    yield


@pytest_asyncio.fixture(scope="module")
async def story(owner_db) -> dict[str, Any]:
    await _truncate(owner_db)
    assert await seed.seed_if_empty()
    campaign = await owner_db.fetchrow("SELECT id FROM campaigns WHERE module_code = 'ENT301'")
    teams = {r["name"]: r["id"] for r in await owner_db.fetch("SELECT name, id FROM teams WHERE campaign_id = $1", campaign["id"])}
    return {"campaign_id": campaign["id"], "teams": teams}


async def _tour(client) -> dict[str, Any]:
    response = await client.get("/api/demo/tour")
    assert response.status_code == 200, response.text
    return response.json()


async def _done(client) -> set[str]:
    return {s["id"] for s in (await _tour(client))["steps"] if s["done"]}


async def _switch(client, demo_key: str) -> None:
    response = await client.post("/api/demo/switch", json={"demo_key": demo_key})
    assert response.status_code == 200, response.text


async def _expect_new_step(client, done_before: set[str], step: str) -> set[str]:
    done = await _done(client)
    assert done - done_before == {step}, f"expected only {step} to turn done, got {done - done_before}"
    return done


async def test_tour_reports_progress_for_every_step_of_the_demo_story(story, owner_db, client):
    cid, teams = story["campaign_id"], story["teams"]
    await client.post("/api/demo/login", json={"demo_key": "student"})

    tour = await _tour(client)
    assert [s["id"] for s in tour["steps"]] == STEP_IDS
    assert tour["campaign_title"] == "ENT301 Startup Challenge" and tour["total"] == 12
    by_id = {s["id"]: s for s in tour["steps"]}
    assert (by_id["lecturer_runs_judge"]["role"], by_id["lecturer_runs_judge"]["demo_key"]) == ("lecturer", "lecturer")
    assert by_id["lecturer_runs_judge"]["href"] == f"/lecturer/campaigns/{cid}/judging"
    assert by_id["views_results"]["href"] == f"/student/c/{cid}/results"
    # The seeded story (investments, uploads, a published ENT205) never ticks a step by itself.
    done = await _done(client)
    assert done == {"sign_in"} and tour["completed"] == 1

    await _switch(client, "admin")
    invited = await client.post(
        "/api/admin/lecturers", json={"full_name": "Dr. Lim Wei Ming", "email": "lim.wm@apu.edu.my"}
    )
    assert invited.status_code == 201, invited.text
    done = await _expect_new_step(client, done, "admin_adds_lecturer")

    await _switch(client, "lecturer")
    created = await client.post("/api/campaigns", json={"title": "ENT302 Growth Lab"})
    assert created.status_code == 201, created.text
    done = await _expect_new_step(client, done, "lecturer_creates_campaign")
    formed = await client.post(
        f"/api/campaigns/{created.json()['id']}/teams",
        json={"name": "Kuih Express", "member_emails": ["tp082001@mail.apu.edu.my"]},
    )
    assert formed.status_code == 201, formed.text
    done = await _expect_new_step(client, done, "lecturer_forms_team")
    investor = await client.post(
        f"/api/campaigns/{cid}/investors",
        json={"full_name": "Mr. Daniel Goh", "email": "daniel.goh@example.com", "investor_type": "industry"},
    )
    assert investor.status_code == 201, investor.text
    done = await _expect_new_step(client, done, "lecturer_invites_investor")

    await _switch(client, "student")
    btb = teams["Bubble Tea Bros"]
    pdf = slides_pdf("Bubble Tea Bros", "Campus bubble tea kiosk", [("Menu", ["Six drinks"])])
    slides = await client.post(f"/api/teams/{btb}/submission/slides", files={"file": ("pitch.pdf", pdf, "application/pdf")})
    assert slides.status_code == 200, slides.text
    assert await _done(client) == done  # slides alone are not a complete submission (FR7)
    video = await client.put(f"/api/teams/{btb}/submission/video", json={"url": "https://youtu.be/BubbleTea01"})
    assert video.status_code == 200, video.text
    done = await _expect_new_step(client, done, "student_uploads_submission")
    review = await client.post(f"/api/teams/{btb}/coach/review")
    assert review.status_code == 200, review.text
    done = await _expect_new_step(client, done, "student_runs_coach")
    invest = await client.post(f"/api/campaigns/{cid}/investments", json={"team_id": str(teams["StudyBuddy"]), "amount": 200})
    assert invest.status_code == 201, invest.text
    done = await _expect_new_step(client, done, "invest_in_another_team")

    await _switch(client, "lecturer")
    locked = await client.post(f"/api/campaigns/{cid}/transition", json={"to": "locked"})
    assert locked.status_code == 200, locked.text
    done = await _expect_new_step(client, done, "lecturer_locks_campaign")
    run = await client.post(f"/api/campaigns/{cid}/judging/runs")
    assert run.status_code == 202, run.text
    assert await _done(client) == done  # queued is not done: the run must complete
    await run_pending_jobs()
    done = await _expect_new_step(client, done, "lecturer_runs_judge")

    review_started = await client.post(f"/api/campaigns/{cid}/transition", json={"to": "review"})
    assert review_started.status_code == 200, review_started.text
    escalated = await owner_db.fetch(
        "SELECT id, max_score FROM judge_scores WHERE run_id = $1 AND status = 'escalated'", run.json()["id"]
    )
    for score in escalated:  # FR29/FR30: the lecturer marks every escalated criterion first
        marked = await client.post(
            f"/api/judge-scores/{score['id']}/override",
            json={"new_score": 10, "reason_category": "escalated_manual_mark", "reason_text": "Marked by hand."},
        )
        assert marked.status_code == 200, marked.text
    published = await client.post(f"/api/campaigns/{cid}/awards/publish", json={"acknowledge_integrity": True})
    assert published.status_code == 200, published.text
    done = await _expect_new_step(client, done, "lecturer_publishes_awards")

    await _switch(client, "investor")  # an investor signs in after publication and opens Results
    assert (await client.get(f"/api/campaigns/{cid}/results")).status_code == 200
    tour = await _tour(client)
    assert tour["completed"] == tour["total"] == 12 and all(s["done"] for s in tour["steps"])


async def test_tour_requires_a_signed_in_user(client):
    response = await client.get("/api/demo/tour")
    assert response.status_code == 401


async def test_tour_is_hidden_when_demo_mode_is_off(client, monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", False)
    response = await client.get("/api/demo/tour")
    assert response.status_code == 404 and response.json()["error"]["code"] == "DEMO_MODE_OFF"


async def test_tour_without_seeded_data_shows_steps_but_nothing_done(owner_db, factory, client):
    """A demo server whose data was not seeded (no demo lecturer, no seed marker) still
    answers with the twelve steps and plain role pages, instead of failing."""
    await _truncate(owner_db)
    student = await factory.user("student", demo_key="student")
    await login(client, student["email"])
    tour = await _tour(client)
    assert [s["id"] for s in tour["steps"]] == STEP_IDS
    assert tour["completed"] == 1 and tour["campaign_id"] is None
    assert {s["href"] for s in tour["steps"] if s["role"] == "lecturer"} == {"/lecturer"}


async def test_tour_reads_only_the_demo_lecturers_tenant(owner_db, factory, client):
    """NFR1: the tour reads only the DEMO lecturer's data. Another lecturer's campaign never
    becomes the tour campaign and never counts as 'the lecturer created a campaign'."""
    await _truncate(owner_db)
    await factory.user("lecturer", demo_key="lecturer")
    other = await factory.user("lecturer")
    await factory.campaign(other["id"], title="Someone else's campaign", status="funding")
    student = await factory.user("student", demo_key="student")
    await login(client, student["email"])
    tour = await _tour(client)
    assert tour["campaign_id"] is None and tour["campaign_title"] is None
    done = {s["id"] for s in tour["steps"] if s["done"]}
    assert not done & {"lecturer_creates_campaign", "lecturer_forms_team", "lecturer_locks_campaign"}
