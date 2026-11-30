"""Module H: the AI Judge run end to end (SPEC 4.9; FR22-FR24, NFR3, NFR5, NFR13, NFR14).

Real ingestion (extract -> sanitise -> chunk -> embed) and real hybrid retrieval feed the
offline judge; the evidence gate and the database trigger check every stored quotation.
Provider behaviour (fabricated quotes, outages) is simulated with a fake client.
"""

from __future__ import annotations

import dataclasses
import uuid
from pathlib import Path
from typing import Any

from app.ai.base import LLMResponse, ProviderUnavailable, get_ai_config
from app.config import settings
from app.db.models import Campaign, Submission
from app.db.session import SecurityContext, tenant_session
from app.rag import ingest
from app.services import judge as judge_service
from app.worker.runner import run_pending_jobs
from tests.conftest import login
from tests.test_campaigns import audit_rows, error_of

FIXTURES = Path(__file__).parent / "fixtures" / "rag"
PROPOSALS = ("proposal_campuscrate.md", "proposal_reloop.md")


async def judged_campaign(factory: Any, teams: int = 2) -> dict[str, Any]:
    """A locked campaign with a confirmed rubric (4 criteria) and `teams` ingested proposals."""
    lecturer = await factory.user("lecturer")
    campaign_id = await factory.campaign(lecturer["id"], status="open")
    team_ids = [await factory.team(campaign_id, lecturer["id"]) for _ in range(teams)]
    async with tenant_session(SecurityContext.system([lecturer["id"]])) as session:
        campaign = await session.get(Campaign, campaign_id)
        rubric = await ingest.ingest_rubric_text(session, campaign=campaign, text=(FIXTURES / "rubric.md").read_text("utf-8"))
        await ingest.confirm_rubric(session, rubric)
        for team_id, name in zip(team_ids, PROPOSALS, strict=False):
            submission = Submission(
                team_id=team_id, campaign_id=campaign_id, owner_lecturer_id=lecturer["id"], version_no=1,
                proposal_status="processing", proposal_filename=name,
            )
            session.add(submission)
            await session.flush()
            await ingest.ingest_proposal(session, submission, (FIXTURES / name).read_bytes(), name, None)
    await factory.advance(campaign_id, "locked")
    return {"lecturer": lecturer, "campaign": campaign_id, "teams": team_ids}


async def start(client: Any, world: dict[str, Any]) -> dict[str, Any]:
    response = await client.post(f"/api/campaigns/{world['campaign']}/judging/runs")
    assert response.status_code == 202, response.text
    return response.json()


class FakeJudge:
    """Stands in for a provider client: fabricates quotations, or is unavailable after
    `ok_calls` answers (an answer with no evidence)."""

    provider, model, family, supports_temperature = "fake", "fake-judge", "fake", True

    def __init__(self, mode: str, ok_calls: int = 0) -> None:
        self.mode, self.ok_calls, self.prompts = mode, ok_calls, []

    async def generate_json(self, **kwargs: Any) -> LLMResponse:
        self.prompts.append(kwargs["user"])
        if self.mode == "down" and len(self.prompts) > self.ok_calls:
            raise ProviderUnavailable("rate limited (429)")
        if self.mode == "down":
            data = {"evidence_found": False, "score": None, "rubric_quote": None, "proposal_quote": None}
        else:
            data = {
                "evidence_found": True,
                "score": 10,
                "rubric_quote": "Target segment precisely defined and validated by research",
                "proposal_quote": "Our venture has already signed ten thousand paying customers across Asia.",
            }
        return LLMResponse(data=data, raw_text="", provider="fake", model="fake-judge", latency_ms=1)


# =============================================================================
# Happy path
# =============================================================================
async def test_offline_run_scores_every_task_with_verified_evidence(client, factory, owner_db):
    world = await judged_campaign(factory)
    await login(client, world["lecturer"]["email"])
    run = await start(client, world)
    assert run["status"] == "queued" and run["total_tasks"] == 8
    assert run["provider"] == "offline" and run["prompt_version"] and run["random_seed"] > 0  # NFR13
    assert sorted(run["submission_order"]) == sorted(
        str(r["id"]) for r in await owner_db.fetch("SELECT id FROM submissions WHERE campaign_id = $1", world["campaign"])
    )

    await run_pending_jobs()
    run = (await client.get(f"/api/judge-runs/{run['id']}")).json()
    assert run["status"] == "completed", run
    assert run["completed_tasks"] == 8 and run["verified_count"] + run["escalated_count"] == 8
    assert run["verified_count"] > 0

    rows = await owner_db.fetch(
        """SELECT js.*, s.proposal_text, r.canonical_text, rc.char_start AS c_start, rc.char_end AS c_end
             FROM judge_scores js JOIN submissions s ON s.id = js.submission_id
             JOIN rubric_criteria rc ON rc.id = js.criterion_id JOIN rubrics r ON r.id = rc.rubric_id
            WHERE js.run_id = $1""",
        uuid.UUID(run["id"]),
    )
    assert len(rows) == 8
    for row in rows:
        if row["status"] == "verified":  # FR23: exact substrings at the stored offsets
            assert row["proposal_text"][row["char_start"] : row["char_end"]] == row["proposal_quote"]
            assert row["canonical_text"][row["rubric_char_start"] : row["rubric_char_end"]] == row["rubric_quote"]
            assert row["c_start"] <= row["rubric_char_start"] < row["rubric_char_end"] <= row["c_end"]
            assert row["quote_verified"] and 0 <= row["score"] <= row["max_score"]
        else:
            assert row["score"] is None and row["failure_log"] != "[]"
    # NFR5: every submission gets every criterion exactly once, in a recorded position.
    assert {r["criterion_position"] for r in rows} == {0, 1, 2, 3}

    overview = (await client.get(f"/api/campaigns/{world['campaign']}/judging")).json()
    assert overview["proposals_run_id"] == run["id"] and len(overview["proposals"]) == 2
    assert overview["trust"]["verified"] == run["verified_count"]
    assert overview["trust"]["citations_checked"] == 2 * run["verified_count"]
    assert [a["action"] for a in await audit_rows(owner_db, world["campaign"]) if a["action"].startswith("judge.run")] == [
        "judge.run_started",
        "judge.run_completed",
    ]

    team = world["teams"][0]
    card = (await client.get(f"/api/campaigns/{world['campaign']}/judging/teams/{team}")).json()
    verified = [c for c in card["criteria"] if c["status"] == "verified"]
    for item in verified:
        ctx = item["context"]
        assert ctx["text"][ctx["quote_start"] : ctx["quote_end"]] == item["proposal_quote"]


# =============================================================================
# Evidence gate failures and provider outages
# =============================================================================
async def test_fabricated_quotes_are_retried_then_escalated(client, factory, owner_db, monkeypatch):
    world = await judged_campaign(factory, teams=1)
    fake = FakeJudge("fabricate")
    monkeypatch.setattr(judge_service, "get_client", lambda spec: fake)
    await login(client, world["lecturer"]["email"])
    run = await start(client, world)
    await run_pending_jobs()

    rows = await owner_db.fetch("SELECT status, score, attempts, failure_log FROM judge_scores WHERE run_id = $1", uuid.UUID(run["id"]))
    assert len(rows) == 4 and all(r["status"] == "escalated" and r["score"] is None for r in rows)
    assert all(r["attempts"] == 3 for r in rows) and len(fake.prompts) == 12  # FR24: max attempts, then escalate
    assert any("Attempt 2 of 3" in p for p in fake.prompts) and any("last attempt" in p for p in fake.prompts)
    run = (await client.get(f"/api/judge-runs/{run['id']}")).json()
    assert run["status"] == "completed" and run["escalated_count"] == 4 and run["first_attempt_pass"] == 0
    assert len(await audit_rows(owner_db, world["campaign"], "judge.score_escalated")) == 4
    overview = (await client.get(f"/api/campaigns/{world['campaign']}/judging")).json()
    assert overview["proposals"][0]["is_complete"] is False and overview["proposals"][0]["escalations"] == 4


async def test_provider_outage_waits_then_resumes_without_rescoring(client, factory, owner_db, monkeypatch):
    world = await judged_campaign(factory)
    # No second, wider look after "no evidence" here: each answered call stores one task.
    monkeypatch.setattr(settings, "judge_wide_top_k", settings.retrieval_top_k)
    monkeypatch.setattr(judge_service, "get_client", lambda spec: FakeJudge("down", ok_calls=2))
    await login(client, world["lecturer"]["email"])
    run = await start(client, world)
    await run_pending_jobs()

    waiting = (await client.get(f"/api/judge-runs/{run['id']}")).json()
    assert waiting["status"] == "waiting_for_model" and "not available" in waiting["status_message"]  # NFR14
    assert await owner_db.fetchval("SELECT status FROM jobs WHERE kind = 'judge_run'") == "waiting"
    before = await owner_db.fetch("SELECT id FROM judge_scores WHERE run_id = $1", uuid.UUID(run["id"]))
    assert 0 < len(before) < 8

    monkeypatch.setattr(judge_service, "get_client", lambda spec: None)  # the provider is back (offline judge)
    response = await client.post(f"/api/judge-runs/{run['id']}/retry")
    assert response.status_code == 200 and response.json()["status"] == "queued"
    await run_pending_jobs()

    done = (await client.get(f"/api/judge-runs/{run['id']}")).json()
    assert done["status"] == "completed" and done["completed_tasks"] == 8
    after = {r["id"] for r in await owner_db.fetch("SELECT id FROM judge_scores WHERE run_id = $1", uuid.UUID(run["id"]))}
    assert {r["id"] for r in before} <= after and len(after) == 8  # earlier scores kept, nothing scored twice


# =============================================================================
# Refusals
# =============================================================================
async def test_nfr3_block_refuses_to_start(client, factory, monkeypatch):
    world = await judged_campaign(factory, teams=1)
    blocked = dataclasses.replace(get_ai_config(), errors=("The Coach and the Judge come from the same model family.",))
    monkeypatch.setattr(judge_service, "get_ai_config", lambda: blocked)
    await login(client, world["lecturer"]["email"])
    error = error_of(await client.post(f"/api/campaigns/{world['campaign']}/judging/runs"), 409, "NFR3_BLOCKED")
    assert "same model family" in error["message"]


async def test_start_requires_lock_lecturer_and_no_active_run(client, factory):
    lecturer = await factory.user("lecturer")
    open_campaign = await factory.campaign(lecturer["id"], status="open")
    await login(client, lecturer["email"])
    error_of(await client.post(f"/api/campaigns/{open_campaign}/judging/runs"), 409, "INVALID_STATE")

    world = await judged_campaign(factory, teams=1)
    student = await factory.user("student")
    await login(client, student["email"])
    error_of(await client.post(f"/api/campaigns/{world['campaign']}/judging/runs"), 403, "FORBIDDEN")
    await login(client, lecturer["email"])  # another lecturer: the campaign is invisible (NFR1)
    error_of(await client.post(f"/api/campaigns/{world['campaign']}/judging/runs"), 404, "NOT_FOUND")

    await login(client, world["lecturer"]["email"])
    await start(client, world)
    error_of(await client.post(f"/api/campaigns/{world['campaign']}/judging/runs"), 409, "RUN_IN_PROGRESS")


async def test_cancel_stops_a_queued_run(client, factory, owner_db):
    world = await judged_campaign(factory, teams=1)
    await login(client, world["lecturer"]["email"])
    run = await start(client, world)
    response = await client.post(f"/api/judge-runs/{run['id']}/cancel")
    assert response.status_code == 200 and response.json()["status"] == "cancelled"
    await run_pending_jobs()
    assert await owner_db.fetchval("SELECT count(*) FROM judge_scores") == 0
    assert await owner_db.fetchval("SELECT count(*) FROM awards") == 0
    error_of(await client.post(f"/api/judge-runs/{run['id']}/cancel"), 409, "RUN_NOT_ACTIVE")
    assert len(await audit_rows(owner_db, world["campaign"], "judge.run_cancelled")) == 1
